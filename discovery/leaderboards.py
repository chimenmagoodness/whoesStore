"""Read-side leaderboard access (from published snapshots)."""

from django.db.models import Max

from .models import RankingSnapshot


def get_leaderboard(entity_type, scope, scope_key='', period='all', limit=100):
    """Return published snapshot rows ordered by position (latest published)."""
    return list(
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True,
        ).select_related().order_by('position')[:limit]
    )


def previous_position(entity_type, scope, scope_key, period, entity_id):
    """Position in the most recent *older* published snapshot, if any."""
    from django.db.models import Min
    latest = (
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True,
        ).aggregate(latest=Max('calculated_at'))['latest']
    )
    if not latest:
        return None
    prev = (
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True, entity_id=entity_id,
            calculated_at__lt=latest,
        ).order_by('-calculated_at').first()
    )
    return prev.position if prev else None


def active_product_categories():
    from products.models import Product
    return (
        Product.objects.filter(is_active=True)
        .values_list('category', flat=True).distinct()
    )