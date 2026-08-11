from ..models import Category


def build_active_category_tree():
    categories = list(
        Category.objects.filter(is_active=True)
        .select_related("tax_category", "return_policy")
        .order_by("sort_order", "name")
    )
    nodes = {
        category.id: {
            "id": category.id,
            "name": category.name,
            "slug": category.slug,
            "description": category.description,
            "image_url": category.image_url,
            "banner_url": category.banner_url,
            "icon_url": category.icon_url,
            "sort_order": category.sort_order,
            "seo_title": category.seo_title,
            "seo_description": category.seo_description,
            "commission_rate": category.commission_rate,
            "tax_category": (
                category.tax_category.code if category.tax_category else None
            ),
            "return_policy": (
                category.return_policy.code if category.return_policy else None
            ),
            "children": [],
        }
        for category in categories
    }
    roots = []
    for category in categories:
        node = nodes[category.id]
        if category.parent_id is None:
            roots.append(node)
        elif category.parent_id in nodes:
            nodes[category.parent_id]["children"].append(node)
    return roots
