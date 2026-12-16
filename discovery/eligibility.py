"""Sponsored / featured eligibility.

A promoted placement is advertising, not proof of quality. Eligibility only
gates *visibility*; performance ranking decides order among eligible promoted
items. Advertising spend never adds to the organic score.
"""

from payments.ad_views import _campaign_live_queryset


def product_is_eligible(product):
    if not product.is_active:
        return False
    profile = getattr(product, 'profile', None)
    if not profile or not profile.store_visible or not profile.user.is_active:
        return False
    if product.is_physical() and product.inventory_count is not None and product.inventory_count <= 0:
        return False
    return True


def store_is_eligible(store):
    return bool(store.store_visible and store.user.is_active)


def live_campaign_products(placement_slugs):
    """Products from live product campaigns in the given placements."""
    campaigns = (
        _campaign_live_queryset()
        .filter(object_type='product', placement__slug__in=placement_slugs)
        .select_related('product', 'seller')
    )
    ids = [c.product_id for c in campaigns if c.product_id]
    return ids


def live_campaign_stores(placement_slugs):
    """Store profiles from live store campaigns in the given placements."""
    campaigns = (
        _campaign_live_queryset()
        .filter(object_type='store', placement__slug__in=placement_slugs)
        .select_related('seller')
    )
    return [c.seller_id for c in campaigns]


def promoted_product_ids(placement_slugs):
    """Promoted product ids: products with a live campaign in the given placements.

    A product is sponsored only while its campaign is live (approved, paid,
    and inside its scheduled window); the cached ``is_sponsored`` flag alone
    never makes a product promoted.
    """
    return set(live_campaign_products(placement_slugs))


def promoted_store_ids(placement_slugs):
    """Promoted store ids: stores with a live campaign in the given placements."""
    return set(live_campaign_stores(placement_slugs))