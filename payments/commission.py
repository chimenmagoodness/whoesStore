from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q
from django.utils import timezone

from accounts.entitlements import plan_for_profile
from .models import CommissionException, CommissionRule


def resolve_commission(product, currency, country=''):
    """Resolve a transaction's rate once; callers persist the returned snapshots."""
    from .models import CommissionSettings

    seller = product.profile
    plan = plan_for_profile(seller)
    exception = CommissionException.objects.filter(seller=seller).first()
    base_percent = (
        exception.commission_percent if exception
        else plan.commission_percent if plan
        else CommissionSettings.current().commission_percent
    )
    now = timezone.now()
    candidates = CommissionRule.objects.filter(is_active=True).filter(
        Q(seller__isnull=True) | Q(seller=seller),
        Q(product_category='') | Q(product_category=product.category),
        Q(country_code='') | Q(country_code=(country or '').upper()[:2]),
        Q(currency='') | Q(currency=(currency or '').upper()[:3]),
    ).filter(Q(effective_from__isnull=True) | Q(effective_from__lte=now)).filter(
        Q(effective_until__isnull=True) | Q(effective_until__gt=now)
    ).order_by('-priority', '-updated_at')
    rule = max(
        candidates,
        key=lambda item: (
            item.priority,
            sum(bool(value) for value in (item.seller_id, item.product_category, item.country_code, item.currency)),
            item.updated_at,
        ),
        default=None,
    )
    return {
        'percent': rule.commission_percent if rule and rule.commission_percent is not None else base_percent,
        'fixed': rule.fixed_amount if rule else Decimal('0.00'),
        'rule_id': rule.pk if rule else None,
        'plan_name': plan.name if plan else '',
        'plan_slug': plan.slug if plan else '',
    }


def calculate_commission(gross, percent, fixed=Decimal('0.00')):
    gross = Decimal(gross).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    variable = (gross * Decimal(percent) / Decimal('100')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return min(gross, variable + Decimal(fixed).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
