"""Product performance scoring.

Gathers signals from existing models (Review, Order/OrderItem, ProductBookmark,
ProductSearchEvent, RankingActivity) and blends normalized components into a
0-100 score. No advertising flag contributes to the score.
"""

from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from .scoring import bayesian_rating, blend, normalize_group


def _search_index(now=None, days=90, limit=4000):
    """Map query -> count for recent product searches (best-effort proxy)."""
    from products.models import ProductSearchEvent
    cutoff = timezone.now() - timedelta(days=days)
    rows = (
        ProductSearchEvent.objects.filter(created_at__gte=cutoff)
        .values_list('query', flat=True)[:limit]
    )
    index = {}
    for q in rows:
        key = (q or '').strip().lower()
        if key:
            index[key] = index.get(key, 0) + 1
    return index


def _product_search_interest(product, index):
    if not index:
        return 0
    title = (product.title or '').lower()
    if not title:
        return 0
    total = 0
    for query, count in index.items():
        if query in title or title in query:
            total += count
    return total


def score_products(queryset, config, now=None, search_index=None):
    """Return a list of dicts: {product, score, breakdown, components}.

    The queryset is annotated in the database; normalization and blending run
    in Python within the comparison group.
    """
    now = now or timezone.localdate()
    recent_since = timezone.now() - timedelta(days=config.recent_days)
    if search_index is None:
        search_index = _search_index(now)

    qs = queryset.annotate(
        rating_avg=Avg('reviews__rating', filter=Q(reviews__is_approved=True)),
        review_count=Count('reviews', filter=Q(reviews__is_approved=True), distinct=True),
        purchase_count=Count(
            'order_items__order',
            filter=Q(order_items__order__is_paid=True) & ~Q(order_items__order__status='cancelled'),
            distinct=True,
        ),
        save_count=Count('bookmarks', distinct=True),
        view_count=Count(
            'ranking_activities',
            filter=Q(ranking_activities__kind='product_view', ranking_activities__day__gte=recent_since),
            distinct=True,
        ),
        recent_purchase_count=Count(
            'order_items__order',
            filter=Q(order_items__order__is_paid=True)
            & ~Q(order_items__order__status='cancelled')
            & Q(order_items__order__created_at__gte=recent_since),
            distinct=True,
        ),
    )

    global_prior = (
        qs.aggregate(a=Avg('rating_avg'))['a']
        if qs.exists() else 0
    ) or 4.0

    rows = []
    for product in qs:
        review_count = product.review_count or 0
        rating = bayesian_rating(product.rating_avg or 0, review_count, global_prior)
        search_interest = _product_search_interest(product, search_index)
        recent = (product.recent_purchase_count or 0) + (product.save_count or 0) + (product.view_count or 0)
        rows.append({
            'product': product,
            'signals': {
                'rating': rating,
                'purchases': product.purchase_count or 0,
                'saves': product.save_count or 0,
                'search': search_interest,
                'views': product.view_count or 0,
                'recent': recent,
            },
        })

    # Normalize each signal within the group, then blend.
    keys = ['rating', 'purchases', 'saves', 'search', 'views', 'recent']
    normalized = {key: normalize_group({r['product'].pk: r['signals'][key] for r in rows}) for key in keys}

    weights = config.weights or {}
    for row in rows:
        pk = row['product'].pk
        components = {key: normalized[key].get(pk, 0.0) for key in keys}
        row['components'] = components
        row['breakdown'] = dict(row['signals'])
        row['score'] = blend(components, weights)

    rows.sort(key=lambda r: (-r['score'], -r['signals']['purchases'], r['product'].pk))
    return rows