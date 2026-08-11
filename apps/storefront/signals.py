from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache import invalidate_homepage_cache
from .models import HomepageSection


@receiver((post_save, post_delete), sender=HomepageSection)
def clear_homepage_cache(**kwargs):
    invalidate_homepage_cache()
