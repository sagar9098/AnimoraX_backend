from django.db.models.signals import post_delete, post_save, pre_save

from .storage_tasks import schedule_asset_relocation, schedule_retirement

_asset_fields = {}


def remember_image(sender, instance, **kwargs):
    if not kwargs.get("raw") and instance.pk:
        instance._previous_storage_assets = (
            sender.objects.filter(pk=instance.pk).values(*_asset_fields[sender]).first()
        ) or {}


def image_saved(sender, instance, **kwargs):
    if kwargs.get("raw"):
        return
    for field in _asset_fields[sender]:
        old = getattr(instance, "_previous_storage_assets", {}).get(field)
        current = getattr(instance, field)
        if old and old != current:
            schedule_retirement(old)
        schedule_asset_relocation(current)


def image_deleted(sender, instance, **kwargs):
    for field in _asset_fields[sender]:
        schedule_retirement(getattr(instance, field))


def product_saved(sender, instance, **kwargs):
    if kwargs.get("raw") or kwargs.get("created"):
        return
    for asset_id in instance.images.exclude(asset_id=None).values_list(
        "asset_id", flat=True
    ):
        schedule_asset_relocation(asset_id)


def connect():
    from apps.products.models import Product

    from .models import MediaAsset

    _asset_fields.clear()
    for relation in MediaAsset._meta.related_objects:
        if relation.one_to_one or relation.one_to_many:
            _asset_fields.setdefault(relation.related_model, []).append(
                relation.field.attname
            )
    for model in _asset_fields:
        pre_save.connect(
            remember_image,
            sender=model,
            dispatch_uid=f"media-previous-{model._meta.label}",
        )
        post_save.connect(
            image_saved, sender=model, dispatch_uid=f"media-storage-{model._meta.label}"
        )
        post_delete.connect(
            image_deleted,
            sender=model,
            dispatch_uid=f"media-retire-{model._meta.label}",
        )
    post_save.connect(
        product_saved, sender=Product, dispatch_uid="media-product-storage"
    )
