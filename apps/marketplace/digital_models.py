from django.db import models

from .models import Record


class DigitalCreator(Record):
    seller = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    name = models.CharField(max_length=150)
    biography = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "name"), name="digital_creator_store_name_unique"
            )
        ]

    def __str__(self):
        return self.name


class PublishingHouse(Record):
    seller = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    name = models.CharField(max_length=150)
    website = models.URLField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("seller", "name"), name="digital_publisher_store_name_unique"
            )
        ]

    def __str__(self):
        return self.name


class DigitalProductMetadata(Record):
    product = models.OneToOneField(
        "products.Product", on_delete=models.PROTECT, related_name="digital_metadata"
    )
    authors = models.ManyToManyField(DigitalCreator, blank=True)
    publishing_houses = models.ManyToManyField(PublishingHouse, blank=True)
    isbn = models.CharField(max_length=32, blank=True)
    language = models.CharField(max_length=30, blank=True)
    edition = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return str(self.product_id)


class DigitalOrderFile(Record):
    order_item = models.OneToOneField(
        "orders.OrderItem",
        on_delete=models.PROTECT,
        related_name="assigned_digital_file",
    )
    asset = models.ForeignKey("common.MediaAsset", on_delete=models.PROTECT)
    assigned_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    note = models.CharField(max_length=500, blank=True)

    def __str__(self):
        return str(self.order_item_id)
