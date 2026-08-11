from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache import bump_assignment_cache
from .models import Theme, ThemeAssignment


@receiver((post_save, post_delete), sender=ThemeAssignment)
def invalidate_assignment_cache(sender, instance, **kwargs):
    bump_assignment_cache(instance.scope, instance.target_id)


@receiver(post_save, sender=Theme)
def invalidate_theme_assignment_caches(sender, instance, **kwargs):
    assignments = instance.versions.values_list(
        "assignments__scope", "assignments__target_id"
    ).distinct()
    for scope, target_id in assignments:
        if scope:
            bump_assignment_cache(scope, target_id)
