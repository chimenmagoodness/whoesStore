"""Snapshot calculation and publication.

Recomputes leaderboards from current data, publishes them transactionally, and
recalculates badge eligibility. The previous published snapshot is retained for
history/movement but marked unpublished.
"""

from django.db import transaction
from django.utils import timezone

from .badge_service import BADGE_LABELS  # noqa: F401 (kept for API parity)
from .models import (
    RankingBadge, RankingCalculationLog, RankingConfiguration, RankingSnapshot,
)
from .product_ranking import score_products, _search_index
from .scoring import is_africa, is_nigeria
from .store_ranking import score_stores

TOP_N = 100


def _store_country(store):
    from payments.models import SellerPayoutAccount
    acct = (
        SellerPayoutAccount.objects.filter(seller=store)
        .exclude(country_code='').order_by('-id').first()
    )
    if acct and acct.country_code:
        return acct.country_code.upper()
    text = (store.store_location or '').lower()
    for code, name in _COUNTRY_NAMES.items():
        if name.lower() in text:
            return code
    return ''


_COUNTRY_NAMES = {
    'NG': 'Nigeria', 'GH': 'Ghana', 'KE': 'Kenya', 'ZA': 'South Africa',
    'US': 'United States', 'GB': 'United Kingdom', 'UK': 'United Kingdom',
}


def _product_country(product):
    return _store_country(product.profile)


def _publish(entity_type, scope, scope_key, period, rows, config_version, id_getter,
             country_getter, category_getter):
    """Filter rows by scope, take top N, publish a snapshot."""
    if scope == 'nigeria':
        filtered = [r for r in rows if is_nigeria(country_getter(id_getter(r)))]
    elif scope == 'africa':
        filtered = [r for r in rows if is_africa(country_getter(id_getter(r)))]
    elif scope == 'category':
        filtered = [r for r in rows if category_getter(id_getter(r)) == scope_key]
    else:
        filtered = list(rows)

    if period in ('30d', '90d', 'trending'):
        filtered.sort(key=lambda r: (-r['signals']['recent'], -r['score']))
    else:
        filtered.sort(key=lambda r: (-r['score'], -r['signals'].get('orders', r['signals'].get('purchases', 0))))

    filtered = filtered[:TOP_N]
    if not filtered:
        return 0

    RankingSnapshot.objects.filter(
        entity_type=entity_type, scope=scope, scope_key=scope_key,
        period=period, is_published=True,
    ).update(is_published=False)

    now = timezone.now()
    RankingSnapshot.objects.bulk_create([
        RankingSnapshot(
            entity_type=entity_type, scope=scope, scope_key=scope_key, period=period,
            entity_id=id_getter(r).pk, position=idx + 1, score=r['score'],
            config_version=config_version, is_published=True, calculated_at=now,
        )
        for idx, r in enumerate(filtered)
    ])
    return len(filtered)


def _recompute_top100_badges():
    snaps = RankingSnapshot.objects.filter(is_published=True, scope__in=['global', 'nigeria', 'africa', 'category'])
    earned = set()
    for snap in snaps:
        earned.add((snap.entity_type, snap.entity_id, snap.scope, snap.scope_key))
    # expire old top100
    RankingBadge.objects.filter(badge_type=RankingBadge.BADGE_TOP100, is_current=True).update(is_current=False)
    for entity_type, entity_id, scope, scope_key in earned:
        RankingBadge.objects.update_or_create(
            entity_type=entity_type, entity_id=entity_id,
            badge_type=RankingBadge.BADGE_TOP100, scope=scope, scope_key=scope_key,
            defaults={'is_current': True, 'last_confirmed_at': timezone.now()},
        )


def _recompute_top_rated(entity_type, rows, config, id_getter):
    RankingBadge.objects.filter(
        entity_type=entity_type, badge_type=RankingBadge.BADGE_TOP_RATED, is_current=True,
    ).update(is_current=False)
    for r in rows:
        obj = id_getter(r)
        review_count = r['signals'].get('rating_count', 0) or getattr(obj, 'review_count', 0)
        rating = r['signals']['rating']
        if review_count >= config.min_reviews and rating >= config.min_rating:
            RankingBadge.objects.update_or_create(
                entity_type=entity_type, entity_id=getattr(obj, 'pk'),
                badge_type=RankingBadge.BADGE_TOP_RATED, scope='', scope_key='',
                defaults={'is_current': True, 'last_confirmed_at': timezone.now()},
            )


def _recompute_trending(entity_type):
    ids = RankingSnapshot.objects.filter(
        entity_type=entity_type, period='trending', is_published=True,
    ).values_list('entity_id', flat=True)
    RankingBadge.objects.filter(
        entity_type=entity_type, badge_type=RankingBadge.BADGE_TRENDING, is_current=True,
    ).update(is_current=False)
    for eid in ids:
        RankingBadge.objects.update_or_create(
            entity_type=entity_type, entity_id=eid,
            badge_type=RankingBadge.BADGE_TRENDING, scope='', scope_key='',
            defaults={'is_current': True, 'last_confirmed_at': timezone.now()},
        )


def _recompute_rising(entity_type, rows, config, id_getter):
    RankingBadge.objects.filter(
        entity_type=entity_type, badge_type=RankingBadge.BADGE_RISING, is_current=True,
    ).update(is_current=False)
    now = timezone.now()
    for r in rows:
        obj = id_getter(r)
        created = getattr(obj, 'created_at', None)
        if created and (now - created).days <= config.rising_age_days and r['signals']['recent'] > 0:
            RankingBadge.objects.update_or_create(
                entity_type=entity_type, entity_id=getattr(obj, 'pk'),
                badge_type=RankingBadge.BADGE_RISING, scope='', scope_key='',
                defaults={'is_current': True, 'last_confirmed_at': now},
            )


def _notify_new_achievements(previous_badge_keys):
    current_badge_keys = set(
        RankingBadge.objects.filter(is_current=True).values_list(
            'entity_type', 'entity_id', 'badge_type', 'scope', 'scope_key'
        )
    )
    new_badges = current_badge_keys - previous_badge_keys
    if not new_badges:
        return

    from accounts.models import notify_user
    from products.models import Product

    badge_labels = {
        RankingBadge.BADGE_TOP100: 'Top 100',
        RankingBadge.BADGE_TOP_RATED: 'Top Rated',
        RankingBadge.BADGE_TRENDING: 'Trending',
        RankingBadge.BADGE_RISING: 'Rising Star',
    }

    for entity_type, entity_id, badge_type, scope, scope_key in new_badges:
        if entity_type == 'store':
            from accounts.models import UserProfile
            profile = UserProfile.objects.select_related('user').filter(pk=entity_id).first()
            if not profile:
                continue
            user = profile.user
            entity_name = profile.store_name or profile.display_name or profile.username_slug
            rank_prefix = 'Store'
        else:
            product = Product.objects.select_related('profile', 'profile__user').filter(pk=entity_id).first()
            if not product:
                continue
            user = product.profile.user
            entity_name = product.title
            rank_prefix = 'Product'

        badge_label = badge_labels.get(badge_type, 'Achievement')
        scope_label = scope_key or scope or 'Global'
        position = None
        if badge_type == RankingBadge.BADGE_TOP100:
            snapshot = RankingSnapshot.objects.filter(
                entity_type=entity_type,
                entity_id=entity_id,
                scope=scope,
                scope_key=scope_key,
                period=RankingSnapshot.PERIOD_ALL,
                is_published=True,
            ).order_by('position').first()
            if snapshot:
                position = snapshot.position

        stable_body = f"achievement:{entity_type}:{entity_id}:{badge_type}:{scope}:{scope_key}"
        if user.notifications.filter(is_read=False, kind='achievement', body=stable_body).exists():
            continue

        if position:
            title = f'{rank_prefix} #{position} in Top 100'
            body = f'{entity_name} earned a {badge_label} achievement in {scope_label} at position #{position}. {stable_body}'
        else:
            title = f'{rank_prefix} earned {badge_label}'
            body = f'{entity_name} earned a {badge_label} achievement. {stable_body}'

        notify_user(
            user,
            title,
            body,
            target_url='/dashboard/achievements/',
            kind='achievement',
        )


@transaction.atomic
def calculate_all(initiated_by=None):
    """Full recalculation: score, publish snapshots, recompute badges."""
    log = RankingCalculationLog.objects.create(
        calculation_type='full', initiated_by=initiated_by,
    )
    previous_badge_keys = set(
        RankingBadge.objects.filter(is_current=True).values_list(
            'entity_type', 'entity_id', 'badge_type', 'scope', 'scope_key'
        )
    )
    processed = 0
    try:
        now = timezone.now()
        search_index = _search_index(now.date())

        # Products
        pconf = RankingConfiguration.for_type(RankingConfiguration.RANKING_PRODUCT)
        prows = score_products(_base_products(), pconf, now=now.date(), search_index=search_index)
        for scope in ('global', 'nigeria', 'africa'):
            processed += _publish('product', scope, '', 'all', prows, pconf.version,
                                  lambda r: r['product'], _product_country,
                                  lambda p: p.category)
        for period in ('trending', '30d', '90d'):
            processed += _publish('product', 'global', '', period, prows, pconf.version,
                                  lambda r: r['product'], _product_country, lambda p: p.category)
        for cat in _categories(prows, lambda r: r['product'].category):
            processed += _publish('product', 'category', cat, 'all', prows, pconf.version,
                                  lambda r: r['product'], _product_country, lambda p: p.category)
        _recompute_top_rated('product', prows, pconf, lambda r: r['product'])

        # Stores
        sconf = RankingConfiguration.for_type(RankingConfiguration.RANKING_STORE)
        srows = score_stores(_base_stores(), sconf, now=now.date())
        for scope in ('global', 'nigeria', 'africa'):
            processed += _publish('store', scope, '', 'all', srows, sconf.version,
                                  lambda r: r['store'], _store_country, lambda s: '')
        for period in ('trending', '30d', '90d'):
            processed += _publish('store', 'global', '', period, srows, sconf.version,
                                  lambda r: r['store'], _store_country, lambda s: '')
        for cat in _categories(srows, lambda r: _store_category(r['store'])):
            processed += _publish('store', 'category', cat, 'all', srows, sconf.version,
                                  lambda r: r['store'], _store_country, lambda s: _store_category(s))
        _recompute_top_rated('store', srows, sconf, lambda r: r['store'])

        _recompute_top100_badges()
        _recompute_trending('product')
        _recompute_trending('store')
        _recompute_rising('product', prows, pconf, lambda r: r['product'])
        _recompute_rising('store', srows, sconf, lambda r: r['store'])
        _notify_new_achievements(previous_badge_keys)

        log.status = 'success'
        log.entities_processed = processed
    except Exception as exc:  # noqa: BLE001
        log.status = 'failed'
        log.errors = str(exc)
        raise
    finally:
        log.completed_at = timezone.now()
        log.save(update_fields=['status', 'entities_processed', 'errors', 'completed_at'])
    return log


def _base_products():
    from products.models import Product
    return Product.objects.filter(
        is_active=True, profile__store_visible=True, profile__user__is_active=True,
    ).select_related('profile').prefetch_related('images')


def _base_stores():
    from accounts.models import UserProfile
    return UserProfile.objects.filter(store_visible=True, user__is_active=True).select_related('user')


def _categories(rows, getter):
    return sorted({getter(r) for r in rows if getter(r)})


def _store_category(store):
    from products.models import Product
    cat = (
        Product.objects.filter(profile=store, is_active=True)
        .exclude(category='other').order_by('category').values_list('category', flat=True).first()
    )
    return cat or ''