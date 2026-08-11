from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache import invalidate_category_tree
from .models import Category


@receiver((post_save, post_delete), sender=Category)
def clear_category_tree_cache(**kwargs):
    invalidate_category_tree()
