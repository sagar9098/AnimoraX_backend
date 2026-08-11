from django.core.cache import cache

CATEGORY_TREE_CACHE_KEY = "catalogue:active-category-tree:v1"


def invalidate_category_tree():
    cache.delete(CATEGORY_TREE_CACHE_KEY)
