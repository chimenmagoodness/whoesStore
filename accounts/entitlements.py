from calendar import monthrange
from datetime import date

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone


class StorageUsageUnavailable(OSError):
    pass


def current_subscription(profile):
    from payments.models import Subscription

    now = timezone.now()
    return Subscription.objects.filter(
        seller=profile,
        status__in=Subscription.LIVE_STATUSES,
    ).filter(
        Q(
            status='grace_period',
            grace_period_ends_at__gt=now,
        )
        | (
            ~Q(status='grace_period')
            & (Q(current_period_end__isnull=True) | Q(current_period_end__gt=now))
        )
    ).select_related('plan').order_by('-created_at').first()


def plan_for_profile(profile):
    from payments.models import SubscriptionPlan

    subscription = current_subscription(profile)
    if subscription:
        return subscription.plan
    has_subscription_history = profile.subscriptions.exclude(
        status__in=('pending', 'incomplete'),
    ).exists()
    if has_subscription_history:
        return SubscriptionPlan.objects.filter(slug='free', is_active=True).first()
    has_legacy_paid_plan = (
        profile.is_premium
        or profile.subscription_status in {'active', 'trialing', 'grace_period', 'cancel_at_period_end'}
    )
    slug = 'pro' if has_legacy_paid_plan else 'free'
    return SubscriptionPlan.objects.filter(slug=slug, is_active=True).first()


def has_paid_entitlement(profile):
    subscription = current_subscription(profile)
    if subscription:
        return True
    has_subscription_history = profile.subscriptions.exclude(
        status__in=('pending', 'incomplete'),
    ).exists()
    if has_subscription_history:
        return False
    return bool(
        profile.is_premium
        or profile.subscription_status in {'active', 'trialing', 'grace_period', 'cancel_at_period_end'}
    )


def can_add_product(profile):
    plan = plan_for_profile(profile)
    if plan is None:
        return profile.products.count() < profile.FREE_PRODUCT_LIMIT
    return plan.max_products is None or profile.products.count() < plan.max_products


def can_add_link(profile):
    plan = plan_for_profile(profile)
    if plan is None:
        return profile.links.count() < profile.FREE_LINK_LIMIT
    return plan.max_links is None or profile.links.count() < plan.max_links


def storage_limit_mb(profile):
    plan = plan_for_profile(profile)
    return plan.storage_limit_mb if plan else 100


def storage_usage_bytes(profile):
    total = 0
    fields = [profile.avatar, profile.cover_image, profile.store_logo]
    products = profile.products.only('file', 'thumbnail').prefetch_related('images')
    for product in products:
        fields.extend((product.file, product.thumbnail))
        fields.extend(image.image for image in product.images.all())
    try:
        for field in fields:
            if field:
                total += field.size or 0
    except OSError as exc:
        raise StorageUsageUnavailable('Existing file storage could not be measured.') from exc
    return total


def can_store_uploads(profile, uploads):
    upload_list = list(uploads)
    if not upload_list:
        return True
    limit_bytes = storage_limit_mb(profile) * 1024 * 1024
    return storage_usage_bytes(profile) + sum(upload.size for upload in upload_list) <= limit_bytes


def get_ai_usage_limit(profile):
    plan = plan_for_profile(profile)
    return plan.ai_requests_per_month if plan else profile.FREE_MESSAGE_LIMIT


def ai_usage_period_start(today=None):
    today = today or date.today()
    return today.replace(day=1)


def reserve_ai_request(profile):
    from payments.models import AIUsage

    limit = get_ai_usage_limit(profile)
    if limit <= 0:
        return None
    period_start = ai_usage_period_start()
    with transaction.atomic():
        usage, _ = AIUsage.objects.get_or_create(seller=profile, period_start=period_start)
        updated = AIUsage.objects.filter(
            pk=usage.pk,
            request_count__lt=limit,
        ).update(request_count=F('request_count') + 1)
        if not updated:
            return None
    return usage.pk


def mark_ai_request_failed(usage_id):
    from payments.models import AIUsage

    AIUsage.objects.filter(pk=usage_id).update(failed_request_count=F('failed_request_count') + 1)


def add_ai_token_usage(usage_id, input_tokens=0, output_tokens=0):
    from payments.models import AIUsage

    AIUsage.objects.filter(pk=usage_id).update(
        input_tokens=F('input_tokens') + max(0, int(input_tokens or 0)),
        output_tokens=F('output_tokens') + max(0, int(output_tokens or 0)),
    )


def can_use_feature(profile, feature):
    plan = plan_for_profile(profile)
    return bool(plan and plan.features.get(feature, False))


def can_use_custom_domain(profile):
    plan = plan_for_profile(profile)
    return bool(plan and plan.custom_domain)


def current_period_end(start, interval):
    if interval == 'annual':
        year = start.year + 1
        day = min(start.day, monthrange(year, start.month)[1])
        return start.replace(year=year, day=day)
    month = start.month + 1
    year = start.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(start.day, monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)
