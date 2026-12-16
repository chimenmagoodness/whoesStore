"""Store performance scoring (separate formula from products).

Uses approved product reviews for store rating, qualifying paid orders, store
saves (StoreBookmark), store search interest and qualified visits. A consistency
factor prevents a single popular product from dominating an otherwise inactive
store. Suspended / hidden stores are excluded by the caller's queryset.
"""

from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from .scoring import bayesian_rating, blend, normalize_group


def score_stores(queryset, config, now=None):
    now = now or timezone.localdate()
    recent_since = timezone.now() - timedelta(days=config.recent_days)

    qs = queryset.annotate(
        rating_avg=Avg('products__reviews__rating', filter=Q(products__reviews__is_approved=True)),
        review_count=Count('products__reviews', filter=Q(products__reviews__is_approved=True), distinct=True),
        order_count=Count(
            'products__order_items__order',
            filter=Q(products__order_items__order__is_paid=True)
            & ~Q(products__order_items__order__status='cancelled'),
            distinct=True,
        ),
        save_count=Count('bookmarks', distinct=True),
        search_count=Count(
            'ranking_activities',
            filter=Q(ranking_activities__kind='store_search'),
            distinct=True,
        ),
        visit_count=Count(
            'ranking_activities',
            filter=Q(ranking_activities__kind='store_visit', ranking_activities__day__gte=recent_since),
            distinct=True,
        ),
        recent_order_count=Count(
            'products__order_items__order',
            filter=Q(products__order_items__order__is_paid=True)
            & ~Q(products__order_items__order__status='cancelled')
            & Q(products__order_items__order__created_at__gte=recent_since),
            distinct=True,
        ),
        products_total=Count('products', filter=Q(products__is_active=True), distinct=True),
        products_with_orders=Count(
            'products',
            filter=Q(products__is_active=True, products__order_items__order__is_paid=True)
            & ~Q(products__order_items__order__status='cancelled'),
            distinct=True,
        ),
    )

    global_prior = (qs.aggregate(a=Avg('rating_avg'))['a'] if qs.exists() else 0) or 4.0

    rows = []
    for store in qs:
        review_count = store.review_count or 0
        rating = bayesian_rating(store.rating_avg or 0, review_count, global_prior)
        recent = (store.recent_order_count or 0) + (store.save_count or 0) + (store.visit_count or 0)
        products_total = store.products_total or 0
        consistency = (store.products_with_orders / products_total) if products_total else 0.0
        rows.append({
            'store': store,
            'consistency': consistency,
            'signals': {
                'rating': rating,
                'orders': store.order_count or 0,
                'saves': store.save_count or 0,
                'search': store.search_count or 0,
                'visits': store.visit_count or 0,
                'recent': recent,
            },
        })

    keys = ['rating', 'orders', 'saves', 'search', 'visits', 'recent']
    normalized = {key: normalize_group({r['store'].pk: r['signals'][key] for r in rows}) for key in keys}

    weights = config.weights or {}
    for row in rows:
        pk = row['store'].pk
        components = {key: normalized[key].get(pk, 0.0) for key in keys}
        base = blend(components, weights)
        row['components'] = components
        row['breakdown'] = dict(row['signals'])
        row['score'] = round(base * (0.9 + 0.1 * row['consistency']), 4)

    rows.sort(key=lambda r: (-r['score'], -r['signals']['orders'], r['store'].pk))
    return rows