"""Discovery orchestration for the four public surfaces.

Each function returns ranked results with the first N positions reserved for
eligible promoted (sponsored/featured) listings, ranked by performance, and the
remainder organic. Advertising never adds to the organic score and promoted
items never bypass filters.
"""

from datetime import timedelta

from django.core.paginator import Paginator
from django.utils import timezone

from .badge_service import attach_badges
from .eligibility import promoted_product_ids, promoted_store_ids
from .models import RankingActivity, RankingConfiguration
from .product_ranking import score_products, _search_index
from .store_ranking import score_stores

PROMOTED_SLOTS = 5


def _base_products():
    from products.models import Product
    return Product.objects.filter(
        is_active=True, profile__store_visible=True, profile__user__is_active=True,
    ).select_related('profile').prefetch_related('images')


def _base_stores():
    from accounts.models import UserProfile
    return UserProfile.objects.filter(
        store_visible=True, user__is_active=True,
    ).select_related('user')


def _finalize(rows, promoted_ids, limit, entity_type, id_getter, promoted_slots=PROMOTED_SLOTS):
    promoted = [r for r in rows if id_getter(r).pk in promoted_ids][:promoted_slots]
    promoted_set = set(promoted_ids)  # all promoted are excluded from organic
    organic = [r for r in rows if id_getter(r).pk not in promoted_set]
    combined = (promoted + organic)[:limit]
    objects = [id_getter(r) for r in combined]
    for r in combined:
        obj = id_getter(r)
        obj.rank_score = r['score']
        obj.is_promoted = obj.pk in promoted_set
    attach_badges(entity_type, objects)
    return combined


# ── Products ────────────────────────────────────────────────────────────────

def home_products(limit=50):
    config = RankingConfiguration.for_type(RankingConfiguration.RANKING_PRODUCT)
    rows = score_products(_base_products(), config)
    promoted_ids = promoted_product_ids(['homepage', 'product_discovery'])
    combined = _finalize(rows, promoted_ids, limit, 'product', lambda r: r['product'])
    return [r['product'] for r in combined]


def explore_products(query='', category='', page=1, per_page=24, excluded_product_ids=None):
    config = RankingConfiguration.for_type(RankingConfiguration.RANKING_PRODUCT)
    qs = _base_products()
    if query:
        from django.db.models import Q
        qs = qs.filter(
            Q(title__icontains=query) | Q(description__icontains=query)
            | Q(profile__display_name__icontains=query)
        )
    if category and category != 'all':
        qs = qs.filter(category=category)
    if excluded_product_ids:
        qs = qs.exclude(pk__in=excluded_product_ids)

    rows = score_products(qs, config, search_index=_search_index(timezone.localdate()))
    promoted_ids = promoted_product_ids(['product_discovery'])
    combined = _finalize(rows, promoted_ids, len(rows), 'product', lambda r: r['product'])
    paginator = Paginator([r['product'] for r in combined], per_page)
    page_obj = paginator.get_page(page)
    return page_obj


# ── Stores ──────────────────────────────────────────────────────────────────

def home_stores(limit=50):
    config = RankingConfiguration.for_type(RankingConfiguration.RANKING_STORE)
    rows = score_stores(_base_stores(), config)
    promoted_ids = promoted_store_ids(['homepage', 'store_discovery'])
    combined = _finalize(rows, promoted_ids, limit, 'store', lambda r: r['store'])
    return [r['store'] for r in combined]


def explore_stores(query='', page=1, per_page=24, excluded_store_ids=None):
    config = RankingConfiguration.for_type(RankingConfiguration.RANKING_STORE)
    qs = _base_stores()
    if query:
        from django.db.models import Q
        qs = qs.filter(
            Q(display_name__icontains=query) | Q(username_slug__icontains=query)
            | Q(bio__icontains=query) | Q(store_name__icontains=query)
            | Q(store_description__icontains=query)
        )
    if excluded_store_ids:
        qs = qs.exclude(pk__in=excluded_store_ids)
    rows = score_stores(qs, config)
    promoted_ids = promoted_store_ids(['store_discovery'])
    combined = _finalize(rows, promoted_ids, len(rows), 'store', lambda r: r['store'])
    paginator = Paginator([r['store'] for r in combined], per_page)
    page_obj = paginator.get_page(page)
    return page_obj


# ── Tracking helpers (idempotent, qualified) ────────────────────────────────

def _visitor(request):
    if request.user.is_authenticated:
        return {'user': request.user, 'session_key': ''}
    if not request.session.session_key:
        request.session.create()
    return {'user': None, 'session_key': request.session.session_key}


def record_product_view(request, product):
    owner = _visitor(request)
    RankingActivity.objects.get_or_create(
        kind=RankingActivity.KIND_PRODUCT_VIEW, product=product,
        day=timezone.localdate(), **owner,
    )


def record_store_visit(request, store):
    owner = _visitor(request)
    RankingActivity.objects.get_or_create(
        kind=RankingActivity.KIND_STORE_VISIT, store=store,
        day=timezone.localdate(), **owner,
    )


def record_store_search(request, query):
    if not query:
        return
    owner = _visitor(request)
    RankingActivity.objects.get_or_create(
        kind=RankingActivity.KIND_STORE_SEARCH, day=timezone.localdate(), **owner,
    )