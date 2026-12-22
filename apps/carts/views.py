from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsCustomer
from apps.promotions.models import Coupon

from .models import Cart, CartItem
from .permissions import IsGuestOrCustomer
from .serializers import (
    AddCartItemSerializer,
    CartItemSerializer,
    CartMergeSerializer,
    CartSessionSerializer,
    CartSummarySerializer,
    CouponRequestSerializer,
    UpdateCartItemSerializer,
)
from .services.cart import (
    CartError,
    CartNotFound,
    add_cart_item,
    create_guest_cart,
    get_or_create_customer_cart,
    merge_guest_cart,
    resolve_cart,
    update_cart_item,
    validate_variant,
)
from .services.pricing import CouponInvalid, CouponProductsInvalid, calculate_cart_total


def _default_destination(cart):
    """Estimate tax with the customer's default address when one exists."""
    if not cart.user_id:
        return None
    from apps.checkout.models import Address

    address = (
        Address.objects.filter(user_id=cart.user_id)
        .order_by("-is_default", "-updated_at")
        .first()
    )
    return address.snapshot() if address else None


def _guest_token(request):
    return request.headers.get("X-Cart-Token")


def _translate_error(error):
    if isinstance(error, CartNotFound):
        raise NotFound(str(error)) from error
    if isinstance(error, (CartError, CouponInvalid)):
        raise ValidationError({"cart": str(error)}) from error
    raise error


def _resolve(request, *, for_update=False):
    try:
        return resolve_cart(
            user=request.user,
            guest_token=_guest_token(request),
            for_update=for_update,
        )
    except CartError as error:
        _translate_error(error)


def _summary(cart):
    cart = (
        Cart.objects.select_related("coupon", "user")
        .prefetch_related(
            "items__variant__product__images",
            "items__variant__product__base_unit",
            "items__variant__product__category__tax_category",
            "items__variant__product__seller",
        )
        .get(pk=cart.pk)
    )
    active_items = []
    saved_items = []
    for item in cart.items.all():
        if item.saved_for_later:
            saved_items.append(item)
            continue
        validate_variant(item.variant, item.quantity, check_stock=True)
        active_items.append(item)
    destination = _default_destination(cart)
    try:
        pricing = calculate_cart_total(cart, destination=destination)
    except CouponProductsInvalid:
        # Removing the final eligible item must not make the cart unreadable.
        # Do not overwrite a newer coupon applied concurrently in another tab.
        Cart.objects.filter(pk=cart.pk, coupon_id=cart.coupon_id).update(coupon=None)
        cart.refresh_from_db(fields=["coupon"])
        pricing = calculate_cart_total(cart, destination=destination)
    pricing["lines"] = [
        {
            **line,
            "item_id": line["item"].id,
        }
        for line in pricing["lines"]
    ]
    data = {
        "id": cart.id,
        "status": cart.status,
        "currency": pricing["currency"],
        "coupon": cart.coupon.code if cart.coupon else None,
        "items": active_items,
        "saved_for_later": saved_items,
        "pricing": pricing,
    }
    return CartSummarySerializer(data).data


class CartSessionView(APIView):
    permission_classes = (IsGuestOrCustomer,)
    serializer_class = CartSessionSerializer

    @extend_schema(request=None, responses=CartSessionSerializer)
    def post(self, request):
        if request.user and request.user.is_authenticated:
            cart = get_or_create_customer_cart(request.user)
            token = None
            owner_type = "customer"
        else:
            cart, token = create_guest_cart()
            owner_type = "guest"
        data = {
            "cart_id": cart.id,
            "guest_token": token,
            "owner_type": owner_type,
        }
        return Response(
            {"status": "success", "data": CartSessionSerializer(data).data},
            status=status.HTTP_201_CREATED,
        )


class CartDetailView(APIView):
    permission_classes = (IsGuestOrCustomer,)
    serializer_class = CartSummarySerializer

    @extend_schema(responses=CartSummarySerializer)
    def get(self, request):
        try:
            data = _summary(_resolve(request))
        except (CartError, CouponInvalid) as error:
            _translate_error(error)
        return Response({"status": "success", "data": data})


class CartItemCollectionView(APIView):
    permission_classes = (IsGuestOrCustomer,)
    serializer_class = AddCartItemSerializer

    @extend_schema(
        request=AddCartItemSerializer,
        responses=CartItemSerializer,
    )
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            item = add_cart_item(
                cart=_resolve(request),
                **serializer.validated_data,
            )
        except CartError as error:
            _translate_error(error)
        return Response(
            {
                "status": "success",
                "data": CartItemSerializer(item).data,
            },
            status=status.HTTP_201_CREATED,
        )


class CartItemDetailView(APIView):
    permission_classes = (IsGuestOrCustomer,)
    serializer_class = UpdateCartItemSerializer

    def _item(self, request, item_id):
        return get_object_or_404(
            CartItem.objects.select_related("variant__product__base_unit"),
            id=item_id,
            cart=_resolve(request),
        )

    @extend_schema(
        request=UpdateCartItemSerializer,
        responses=CartItemSerializer,
    )
    def patch(self, request, item_id):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            item = update_cart_item(
                item=self._item(request, item_id),
                **serializer.validated_data,
            )
        except CartError as error:
            _translate_error(error)
        return Response({"status": "success", "data": CartItemSerializer(item).data})

    @extend_schema(responses={204: None})
    def delete(self, request, item_id):
        self._item(request, item_id).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class CartCouponView(APIView):
    permission_classes = (IsGuestOrCustomer,)
    serializer_class = CouponRequestSerializer

    @extend_schema(
        request=CouponRequestSerializer,
        responses=CartSummarySerializer,
    )
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        coupon = get_object_or_404(
            Coupon,
            code__iexact=serializer.validated_data["code"].strip(),
        )
        cart = _resolve(request)
        original_coupon = cart.coupon
        cart.coupon = coupon
        try:
            # Validate against precisely the same eligible lines as checkout,
            # before persisting a potentially inapplicable coupon on the cart.
            calculate_cart_total(cart, destination=_default_destination(cart))
        except CouponInvalid as error:
            cart.coupon = original_coupon
            _translate_error(error)
        cart.coupon = coupon
        cart.save(update_fields=("coupon", "updated_at"))
        return Response({"status": "success", "data": _summary(cart)})

    @extend_schema(responses=CartSummarySerializer)
    def delete(self, request):
        cart = _resolve(request)
        cart.coupon = None
        cart.save(update_fields=("coupon", "updated_at"))
        return Response({"status": "success", "data": _summary(cart)})


class CartMergeView(APIView):
    permission_classes = (IsCustomer,)
    serializer_class = CartMergeSerializer

    @extend_schema(
        request=CartMergeSerializer,
        responses=CartSummarySerializer,
    )
    def post(self, request):
        serializer = self.serializer_class(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            cart = merge_guest_cart(
                guest_token=serializer.validated_data["guest_token"],
                user=request.user,
            )
        except CartError as error:
            _translate_error(error)
        return Response({"status": "success", "data": _summary(cart)})
