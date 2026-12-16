"""Public /rankings/ page."""

from django.db.models import Max
from django.shortcuts import render

from products.models import Product

from .badge_service import attach_badges
from .leaderboards import active_product_categories, get_leaderboard
from .models import (
    RankingBadge,
    RankingConfiguration,
    RankingSnapshot,
)

REGIONS = ('global', 'nigeria', 'africa')
PERIODS = ('all', '30d', '90d', 'trending')
BOARD_SIZE = 100
# When a category is combined with Nigeria/Africa we filter a region board in
# Python, so we need to read deeper than BOARD_SIZE to still end up with a full list.
REGION_FETCH_LIMIT = 500


def _previous_positions(entity_type, scope, scope_key, period):
    latest = (
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True,
        ).aggregate(latest=Max('calculated_at'))['latest']
    )
    if not latest:
        return {}
    prev = (
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True, calculated_at__lt=latest,
        ).order_by('-calculated_at').first()
    )
    if not prev:
        return {}
    return dict(
        RankingSnapshot.objects.filter(
            entity_type=entity_type, scope=scope, scope_key=scope_key,
            period=period, is_published=True, calculated_at=prev.calculated_at,
        ).values_list('entity_id', 'position')
    )


def _category_options(values):
    """Turn raw category keys into {value, label} pairs for the filter row.

    Uses the model's own choice labels when it has them, otherwise falls back
    to "beauty_personal_care" -> "Beauty Personal Care".
    """
    try:
        names = dict(Product._meta.get_field('category').flatchoices)
    except Exception:
        names = {}
    options = [
        {'value': v, 'label': names.get(v) or v.replace('_', ' ').title()}
        for v in values
    ]
    return sorted(options, key=lambda o: str(o['label']).lower())


def _load_entities(entity_type, ids):
    if entity_type == 'product':
        return Product.objects.filter(pk__in=ids).select_related('profile').prefetch_related('images')
    from accounts.models import UserProfile
    return UserProfile.objects.filter(pk__in=ids).select_related('user')


def _badge_section(entity_type, badge_type):
    ids = list(
        RankingBadge.objects.filter(
            entity_type=entity_type, badge_type=badge_type, is_current=True,
        ).values_list('entity_id', flat=True)[:10]
    )
    if not ids:
        return []
    objs = list(_load_entities(entity_type, ids))
    for obj in objs:
        obj.rank_position = None
        obj.rank_score = None
        obj.previous_position = None
    attach_badges(entity_type, objs)
    return objs


def rankings_view(request):
    entity_type = request.GET.get('type') or 'product'
    if entity_type not in ('product', 'store'):
        entity_type = 'product'

    # `scope` is now ONLY the region. Category is its own, independent filter.
    # Old links with ?scope=category fall back to "global" here.
    scope = request.GET.get('scope') or 'global'
    if scope not in REGIONS:
        scope = 'global'

    period = request.GET.get('period') or 'all'
    if period not in PERIODS:
        period = 'all'

    category_values = sorted(set(active_product_categories())) if entity_type == 'product' else []
    category = request.GET.get('category') or ''
    if category not in category_values:
        category = ''
    categories = _category_options(category_values)

    # Pick which stored leaderboard to read.
    filter_in_python = False
    if category and scope == 'global':
        # Precomputed per-category board (all regions).
        snap_scope, snap_key, fetch_limit = 'category', category, BOARD_SIZE
    elif category:
        # Region + category: no stored board exists, so read the region board
        # and keep only products in the chosen category.
        snap_scope, snap_key, fetch_limit = scope, '', REGION_FETCH_LIMIT
        filter_in_python = True
    else:
        snap_scope, snap_key, fetch_limit = scope, '', BOARD_SIZE

    snaps = sorted(
        get_leaderboard(entity_type, snap_scope, snap_key, period, limit=fetch_limit),
        key=lambda s: s.position,
    )

    objects = []
    trending_objects = []
    rising_objects = []
    if snaps:
        mapping = {obj.pk: obj for obj in _load_entities(entity_type, [s.entity_id for s in snaps])}
        prev = _previous_positions(entity_type, snap_scope, snap_key, period)

        rows = []
        for snap in snaps:
            obj = mapping.get(snap.entity_id)
            if not obj:
                continue
            if filter_in_python and getattr(obj, 'category', None) != category:
                continue
            rows.append((snap, obj))
        rows = rows[:BOARD_SIZE]

        if filter_in_python:
            # Re-rank inside the filtered list, and do the same for last
            # snapshot's positions so the up/down arrows stay meaningful.
            kept = {obj.pk for _, obj in rows}
            old_order = sorted((pos, pk) for pk, pos in prev.items() if pk in kept)
            prev = {pk: i for i, (_, pk) in enumerate(old_order, 1)}

        for i, (snap, obj) in enumerate(rows, 1):
            obj.rank_position = i if filter_in_python else snap.position
            obj.rank_score = snap.score
            obj.previous_position = prev.get(snap.entity_id)
            objects.append(obj)
        attach_badges(entity_type, objects)

        # Trending and Rising Stars discovery sections (badge-driven).
        trending_objects = _badge_section(entity_type, RankingBadge.BADGE_TRENDING)
        rising_objects = _badge_section(entity_type, RankingBadge.BADGE_RISING)

    context = {
        'entity_type': entity_type,
        'scope': scope,
        'period': period,
        'category': category,
        'categories': categories,
        'objects': objects,
        'trending_objects': trending_objects,
        'rising_objects': rising_objects,
        'config_product': RankingConfiguration.for_type(RankingConfiguration.RANKING_PRODUCT),
        'config_store': RankingConfiguration.for_type(RankingConfiguration.RANKING_STORE),
    }
    return render(request, 'discovery/rankings.html', context)