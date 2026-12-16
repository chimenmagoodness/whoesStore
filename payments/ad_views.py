import hashlib
import urllib.error
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from uuid import uuid4

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Exists, F, OuterRef
from django.db.models import Sum
from django.db.models import Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST
import stripe

from accounts.access import seller_required
from products.models import Product
from .models import (
    AdCampaign, AdCampaignEvent, AdInteraction, AdvertisingPackage,
    AdvertisingPayment, AdvertisingPlacement, FinancialLedgerEntry, SellerAdBalanceEntry,
)
from .ad_targeting import campaign_matches_search, parse_keyword_list
from .forms import AdCampaignEditForm
from .views import _minor_units, _paystack_request
from .ad_limits import minimum_cpc_for


def _campaign_live_queryset():
    expire_ad_campaigns()
    now = timezone.now()
    return AdCampaign.objects.filter(
        status='approved', scheduled_start__lte=now, scheduled_end__gt=now,
        placement__is_active=True,
    ).annotate(
        has_successful_payment=Exists(
            AdvertisingPayment.objects.filter(campaign_id=OuterRef('pk'), status='success')
        ),
    ).filter(
        Q(object_type=AdCampaign.OBJECT_PRODUCT, product__is_active=True, seller__store_visible=True)
        | Q(object_type=AdCampaign.OBJECT_STORE, seller__store_visible=True)
    ).filter(
        Q(pricing_model=AdCampaign.PRICING_CPC, placement__slug__in=['product_search', 'store_search'])
        | Q(pricing_model=AdCampaign.PRICING_FIXED, has_successful_payment=True)
    ).filter(seller__user__is_active=True).select_related('seller', 'product', 'placement').distinct()


def expire_ad_campaigns():
    now = timezone.now()
    expired_ids = list(AdCampaign.objects.filter(status='approved', scheduled_end__lte=now).values_list('pk', flat=True))
    if not expired_ids:
        return 0
    expired_campaigns = list(AdCampaign.objects.filter(pk__in=expired_ids).select_related('seller', 'product'))
    AdCampaign.objects.filter(pk__in=expired_ids).update(status='completed', updated_at=now)
    AdCampaignEvent.objects.bulk_create([
        AdCampaignEvent(campaign_id=campaign_id, event_type='expired', previous_status='approved', new_status='completed')
        for campaign_id in expired_ids
    ])
    # Notify sellers and remove sponsored tag if no other active campaigns exist.
    from accounts.models import notify_user
    for campaign in expired_campaigns:
        try:
            notify_user(
                campaign.seller.user,
                f'Campaign expired: {campaign.name}',
                f'Your sponsored campaign "{campaign.name}" has expired. You can renew it from your ads dashboard.',
                target_url='/dashboard/ads/',
                kind='ad_campaign',
                email=True,
            )
        except Exception:
            pass
        # Remove sponsored tag if no other active campaigns for this product/store
        if campaign.object_type == AdCampaign.OBJECT_PRODUCT and campaign.product:
            other_active = AdCampaign.objects.filter(
                product=campaign.product, status='approved', scheduled_end__gt=now,
            ).exclude(pk=campaign.pk).exists()
            if not other_active:
                campaign.product.is_sponsored = False
                campaign.product.save(update_fields=['is_sponsored'])
        elif campaign.object_type == AdCampaign.OBJECT_STORE:
            other_active = AdCampaign.objects.filter(
                seller=campaign.seller, object_type=AdCampaign.OBJECT_STORE,
                status='approved', scheduled_end__gt=now,
            ).exclude(pk=campaign.pk).exists()
            if not other_active:
                campaign.seller.is_sponsored = False
                campaign.seller.save(update_fields=['is_sponsored'])
    # Notify sellers about campaigns expiring soon (deduplicated per campaign).
    notify_expiring_campaigns()
    return len(expired_ids)


def notify_expiring_campaigns():
    """Notify sellers about campaigns expiring within 24 hours (deduplicated)."""
    now = timezone.now()
    soon = now + timezone.timedelta(hours=24)
    expiring = AdCampaign.objects.filter(
        status='approved', scheduled_end__gt=now, scheduled_end__lte=soon,
    ).select_related('seller')
    from accounts.models import notify_user
    from django.core.cache import cache
    count = 0
    for campaign in expiring:
        cache_key = f'campaign-expiry-notified:{campaign.pk}'
        if cache.get(cache_key):
            continue
        try:
            notify_user(
                campaign.seller.user,
                f'Campaign expiring soon: {campaign.name}',
                f'Your sponsored campaign "{campaign.name}" expires on {campaign.scheduled_end.strftime("%b %d, %Y %H:%M")}. Renew it to keep your placement active.',
                target_url='/dashboard/ads/',
                kind='ad_campaign',
                email=True,
            )
        except Exception:
            pass
        cache.set(cache_key, True, 86400)
        count += 1
    return count


def _campaign_destination(campaign):
    if campaign.product_id:
        return reverse('product_detail', args=[campaign.product_id])
    return reverse('public_profile', args=[campaign.seller.username_slug])


def minimum_ad_amount(currency):
    """NGN 10,000 converted using the platform's configured USD FX rates."""
    currency = (currency or '').upper()
    if currency == 'NGN':
        return Decimal('10000.00')
    try:
        ngn_per_usd = Decimal(str(settings.USD_TO_NGN_RATE))
        target_per_usd = Decimal(str(getattr(settings, f'USD_TO_{currency}_RATE')))
        if ngn_per_usd <= 0 or target_per_usd <= 0:
            return None
        return (Decimal('10000') * target_per_usd / ngn_per_usd).quantize(Decimal('0.01'), rounding=ROUND_CEILING)
    except (AttributeError, TypeError, ValueError, ArithmeticError):
        return None


def ad_balance(seller, currency):
    totals = SellerAdBalanceEntry.objects.filter(seller=seller, currency=currency, status='success').values('entry_type').annotate(total=Sum('amount'))
    amounts = {row['entry_type']: row['total'] or Decimal('0') for row in totals}
    return max(Decimal('0'), amounts.get('deposit', Decimal('0')) + amounts.get('refund', Decimal('0')) - amounts.get('campaign_charge', Decimal('0')))


def _positive_campaign_amount(raw_value, field_label):
    try:
        amount = Decimal(raw_value).quantize(Decimal('0.01'))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f'Enter a valid {field_label}.')
    if not amount.is_finite() or amount <= 0 or amount > Decimal('9999999999.99'):
        raise ValueError(f'Enter a {field_label} greater than zero within the supported amount limit.')
    return amount


def cpc_campaign_can_spend(
    campaign,
    seller=None,
    available_balance=None,
    chargeable_click_count=None,
):
    seller = seller or campaign.seller
    available_balance = (
        ad_balance(seller, campaign.currency)
        if available_balance is None
        else available_balance
    )
    return (
        campaign.pricing_model == AdCampaign.PRICING_CPC
        and campaign.max_cpc > 0
        and (
            campaign.remaining_budget >= campaign.max_cpc
            if chargeable_click_count is None
            else (
                campaign.campaign_budget
                - campaign.max_cpc * chargeable_click_count
            ) >= campaign.max_cpc
        )
        and available_balance >= campaign.max_cpc
    )


def _normalized_cpc_bid(campaign):
    if campaign.currency == 'USD':
        return campaign.max_cpc
    try:
        rate = Decimal(str(getattr(settings, f'USD_TO_{campaign.currency}_RATE')))
    except (AttributeError, TypeError, ValueError, ArithmeticError):
        rate = Decimal('0')
    if rate.is_finite() and rate > 0:
        return campaign.max_cpc / rate
    if campaign.currency == settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper():
        return campaign.max_cpc
    return Decimal('0')


def search_campaigns_for_query(
    query,
    limit=3,
    campaign_queryset=None,
    category='',
    object_type=AdCampaign.OBJECT_PRODUCT,
):
    if not query.strip() or limit <= 0:
        return []
    placement_slug = (
        'store_search' if object_type == AdCampaign.OBJECT_STORE else 'product_search'
    )
    campaigns = (campaign_queryset if campaign_queryset is not None else _campaign_live_queryset()).filter(
        placement__slug=placement_slug,
        object_type=object_type,
        pricing_model=AdCampaign.PRICING_CPC,
    )
    if object_type == AdCampaign.OBJECT_PRODUCT and category and category != 'all':
        campaigns = campaigns.filter(product__category=category)
    balances = {}
    matching = []
    for campaign in campaigns:
        if not campaign_matches_search(campaign, query):
            continue
        balance_key = (campaign.seller_id, campaign.currency)
        if balance_key not in balances:
            balances[balance_key] = ad_balance(campaign.seller, campaign.currency)
        if cpc_campaign_can_spend(campaign, available_balance=balances[balance_key]):
            matching.append(campaign)
    ranked_campaigns = sorted(
        matching,
        key=lambda campaign: (-_normalized_cpc_bid(campaign), -campaign.pk),
    )
    selected = []
    selected_listing_ids = set()
    for campaign in ranked_campaigns:
        listing_id = campaign.product_id if object_type == AdCampaign.OBJECT_PRODUCT else campaign.seller_id
        if listing_id in selected_listing_ids:
            continue
        selected.append(campaign)
        selected_listing_ids.add(listing_id)
        if len(selected) >= limit:
            break
    return selected


@seller_required
def campaigns_view(request):
    expire_ad_campaigns()
    seller = request.user.profile
    currency = seller.store_currency.upper()
    minimum = minimum_ad_amount(currency)
    packages = AdvertisingPackage.objects.filter(is_active=True, currency=currency)
    placements = AdvertisingPlacement.objects.filter(is_active=True)
    if request.method == 'POST':
        placement = get_object_or_404(placements, pk=request.POST.get('placement'))
        package = get_object_or_404(packages, pk=request.POST.get('package'))
        object_type = request.POST.get('object_type')
        product = None
        if object_type == AdCampaign.OBJECT_PRODUCT:
            product = get_object_or_404(Product, pk=request.POST.get('product'), profile=seller, is_active=True)
        elif object_type != AdCampaign.OBJECT_STORE or not seller.store_visible:
            messages.error(request, 'Choose an active product or a visible store that you own.')
            return redirect('seller_ad_campaigns')
        is_search_campaign = placement.slug in {'product_search', 'store_search'}
        expected_search_object_type = (
            AdCampaign.OBJECT_STORE
            if placement.slug == 'store_search'
            else AdCampaign.OBJECT_PRODUCT
        )
        is_recommended_products = placement.slug == 'recommended_products'
        if is_recommended_products and object_type != AdCampaign.OBJECT_PRODUCT:
            messages.error(request, 'Recommended product campaigns must promote one of your active products.')
            return redirect('seller_ad_campaigns')
        if is_search_campaign and object_type != expected_search_object_type:
            target = 'visible storefront' if expected_search_object_type == AdCampaign.OBJECT_STORE else 'active product'
            messages.error(request, f'This search placement must promote your {target}.')
            return redirect('seller_ad_campaigns')
        if is_search_campaign and not seller.store_visible:
            messages.error(request, 'Your storefront must be visible to run search-result campaigns.')
            return redirect('seller_ad_campaigns')
        name = request.POST.get('name', '').strip()[:120]
        if not name:
            messages.error(request, 'Enter a campaign name.')
            return redirect('seller_ad_campaigns')
        target_keywords = []
        negative_keywords = []
        keyword_match_type = request.POST.get('keyword_match_type', 'broad')
        negative_match_type = request.POST.get('negative_match_type', 'phrase')
        max_cpc = Decimal('0')
        campaign_budget = Decimal('0')
        if is_search_campaign:
            allowed_match_types = dict(AdCampaign.MATCH_TYPE_CHOICES)
            if keyword_match_type not in allowed_match_types or negative_match_type not in allowed_match_types:
                messages.error(request, 'Choose a supported keyword match type.')
                return redirect('seller_ad_campaigns')
            try:
                target_keywords = parse_keyword_list(request.POST.get('target_keywords', ''))
                negative_keywords = parse_keyword_list(request.POST.get('negative_keywords', ''))
                max_cpc = _positive_campaign_amount(request.POST.get('max_cpc', ''), 'maximum cost per click')
                campaign_budget = _positive_campaign_amount(request.POST.get('campaign_budget', ''), 'campaign budget')
            except ValueError as error:
                messages.error(request, str(error))
                return redirect('seller_ad_campaigns')
            if not target_keywords:
                messages.error(request, 'Add at least one targeted keyword for a search-result campaign.')
                return redirect('seller_ad_campaigns')
            minimum_cpc = minimum_cpc_for(minimum)
            if minimum_cpc is not None and max_cpc < minimum_cpc:
                messages.error(request, f'The minimum CPC bid is {currency} {minimum_cpc:,.2f}.')
                return redirect('seller_ad_campaigns')
            if campaign_budget < max_cpc:
                messages.error(request, 'The total campaign budget must be at least one CPC bid.')
                return redirect('seller_ad_campaigns')
        elif minimum is None or package.price < minimum:
            messages.error(request, f'Campaigns in {currency} require a minimum spend equivalent to NGN 10,000. FX conversion is not configured for this currency.')
            return redirect('seller_ad_campaigns')
        starts_at_value = request.POST.get('scheduled_start', '').strip()
        starts_at = parse_datetime(starts_at_value) if starts_at_value else timezone.now()
        if starts_at is None:
            messages.error(request, 'Choose a valid campaign start date and time.')
            return redirect('seller_ad_campaigns')
        if timezone.is_naive(starts_at):
            starts_at = timezone.make_aware(starts_at, timezone.get_current_timezone())
        if starts_at < timezone.now():
            starts_at = timezone.now()
        campaign = AdCampaign.objects.create(
            seller=seller, placement=placement, package=package, product=product,
            object_type=object_type, name=name,
            objective=request.POST.get('objective', '').strip()[:120],
            pricing_model=AdCampaign.PRICING_CPC if is_search_campaign else AdCampaign.PRICING_FIXED,
            target_keywords=target_keywords, negative_keywords=negative_keywords,
            keyword_match_type=keyword_match_type if is_search_campaign else 'broad',
            negative_match_type=negative_match_type if is_search_campaign else 'phrase',
            max_cpc=max_cpc, campaign_budget=campaign_budget,
            status='pending_payment',
            price_snapshot=campaign_budget if is_search_campaign else package.price,
            currency=package.currency.upper(), scheduled_start=starts_at,
            scheduled_end=starts_at + timedelta(days=package.duration_days),
        )
        AdCampaignEvent.objects.create(campaign=campaign, actor=request.user, event_type='created', new_status='pending_payment')
        if is_search_campaign:
            messages.success(request, 'Search campaign created. Add funds to your ad balance, then activate it for review.')
        else:
            messages.success(request, 'Campaign created. Add funds to your ad balance, then pay for the campaign.')
        return redirect('seller_ad_campaigns')

    campaigns = AdCampaign.objects.filter(seller=seller).select_related('placement', 'package', 'product').prefetch_related('payments')
    return render(request, 'payments/ad_campaigns.html', {
        'packages': packages, 'placements': placements,
        'products': seller.products.filter(is_active=True), 'campaigns': campaigns,
        'ad_balance': ad_balance(seller, currency), 'ad_currency': currency,
        'minimum_ad_amount': minimum,
        'minimum_cpc': minimum_cpc_for(minimum),
    })


@seller_required
def campaign_detail_view(request, campaign_id):
    campaign = get_object_or_404(
        AdCampaign.objects.select_related('placement', 'package', 'product')
        .prefetch_related('payments', 'events'),
        pk=campaign_id, seller=request.user.profile,
    )
    can_edit = campaign.status == 'pending_payment' and not campaign.payments.exists()
    can_stop = campaign.status in {'pending_review', 'approved'}
    can_delete = (
        campaign.status == 'pending_payment'
        and not campaign.payments.exists()
        and not campaign.balance_entries.exists()
        and not campaign.interactions.exists()
    )
    return render(request, 'payments/ad_campaign_detail.html', {
        'campaign': campaign,
        'can_edit': can_edit,
        'can_stop': can_stop,
        'can_delete': can_delete,
    })


@seller_required
def campaign_edit_view(request, campaign_id):
    campaign = get_object_or_404(AdCampaign, pk=campaign_id, seller=request.user.profile)
    # Allow editing of pending (unpaid) campaigns, running (approved) campaigns, and completed campaigns (for re-activation).
    editable_statuses = {'pending_payment', 'approved', 'completed', 'paused'}
    if campaign.status not in editable_statuses:
        messages.error(request, 'This campaign cannot be edited in its current status.')
        return redirect('seller_ad_campaign_detail', campaign.pk)
    # For running campaigns, amount cannot be changed.
    is_running = campaign.status == 'approved'

    seller = request.user.profile
    minimum = minimum_ad_amount(seller.store_currency)
    campaign_minimum = minimum_ad_amount(campaign.currency)
    minimum_cpc = minimum_cpc_for(campaign_minimum)
    form = AdCampaignEditForm(
        request.POST or None, instance=campaign, seller=seller, minimum=minimum,
        minimum_cpc=minimum_cpc,
    )
    if request.method == 'POST' and form.is_valid():
        previous_values = {
            'name': campaign.name,
            'object_type': campaign.object_type,
            'product_id': campaign.product_id,
            'placement_id': campaign.placement_id,
            'package_id': campaign.package_id,
            'objective': campaign.objective,
            'target_keywords': campaign.target_keywords,
            'negative_keywords': campaign.negative_keywords,
            'max_cpc': str(campaign.max_cpc),
            'campaign_budget': str(campaign.campaign_budget),
        }
        campaign = form.save(commit=False)
        campaign.product = campaign.product if campaign.object_type == AdCampaign.OBJECT_PRODUCT else None
        campaign.pricing_model = (
            AdCampaign.PRICING_CPC
            if campaign.placement.slug in {'product_search', 'store_search'}
            else AdCampaign.PRICING_FIXED
        )
        starts_at = form.cleaned_data['scheduled_start'] or timezone.now()
        if timezone.is_naive(starts_at):
            starts_at = timezone.make_aware(starts_at, timezone.get_current_timezone())
        campaign.scheduled_start = max(starts_at, timezone.now())
        campaign.scheduled_end = campaign.scheduled_start + timedelta(days=campaign.package.duration_days)
        if is_running:
            # Keep the original amount for running campaigns.
            campaign.price_snapshot = campaign.price_snapshot
            campaign.campaign_budget = campaign.campaign_budget
        else:
            campaign.price_snapshot = (
                campaign.campaign_budget
                if campaign.pricing_model == AdCampaign.PRICING_CPC
                else campaign.package.price
            )
        campaign.currency = campaign.package.currency.upper()
        campaign.save()
        current_values = {
            'name': campaign.name,
            'object_type': campaign.object_type,
            'product_id': campaign.product_id,
            'placement_id': campaign.placement_id,
            'package_id': campaign.package_id,
            'objective': campaign.objective,
            'target_keywords': campaign.target_keywords,
            'negative_keywords': campaign.negative_keywords,
            'max_cpc': str(campaign.max_cpc),
            'campaign_budget': str(campaign.campaign_budget),
        }
        AdCampaignEvent.objects.create(
            campaign=campaign, actor=request.user, event_type='seller_edited',
            previous_status=campaign.status, new_status=campaign.status,
            metadata={'changes': {
                key: {'from': previous_values[key], 'to': current_values[key]}
                for key in previous_values if previous_values[key] != current_values[key]
            }},
        )
        messages.success(request, 'Campaign changes saved.')
        return redirect('seller_ad_campaign_detail', campaign.pk)

    return render(request, 'payments/ad_campaign_edit.html', {
        'campaign': campaign, 'form': form,
        'search_placement_ids': list(AdvertisingPlacement.objects.filter(
            slug__in=['product_search', 'store_search'],
        ).values_list('pk', flat=True)),
        'minimum_ad_amount': campaign_minimum,
        'minimum_cpc': minimum_cpc,
    })


@seller_required
@require_POST
def campaign_stop_view(request, campaign_id):
    campaign = get_object_or_404(AdCampaign, pk=campaign_id, seller=request.user.profile)
    if campaign.status not in {'pending_review', 'approved'}:
        messages.error(request, 'Only campaigns awaiting review or currently running can be stopped.')
        return redirect('seller_ad_campaign_detail', campaign.pk)
    previous = campaign.status
    campaign.status = 'paused'
    campaign.save(update_fields=['status', 'updated_at'])
    AdCampaignEvent.objects.create(
        campaign=campaign, actor=request.user, event_type='seller_stopped',
        previous_status=previous, new_status=campaign.status,
    )
    messages.success(request, 'Campaign stopped. It will no longer be shown to visitors.')
    return redirect('seller_ad_campaign_detail', campaign.pk)


@seller_required
@require_POST
def campaign_delete_view(request, campaign_id):
    campaign = get_object_or_404(AdCampaign, pk=campaign_id, seller=request.user.profile)
    if (
        campaign.status != 'pending_payment'
        or campaign.payments.exists()
        or campaign.balance_entries.exists()
        or campaign.interactions.exists()
    ):
        messages.error(request, 'Only unpaid campaigns with no payment or activity records can be deleted. Stop a paid campaign instead.')
        return redirect('seller_ad_campaign_detail', campaign.pk)
    campaign.events.all().delete()
    campaign.delete()
    messages.success(request, 'Unpaid campaign deleted.')
    return redirect('seller_ad_campaigns')


@seller_required
@require_POST
def campaign_pay_view(request, campaign_id):
    campaign = get_object_or_404(AdCampaign, pk=campaign_id, seller=request.user.profile)
    if campaign.status != 'pending_payment':
        messages.error(request, 'This campaign is not awaiting payment.')
        return redirect('seller_ad_campaigns')
    seller = request.user.profile
    if campaign.pricing_model == AdCampaign.PRICING_CPC:
        with transaction.atomic():
            locked_seller = type(seller).objects.select_for_update().get(pk=seller.pk)
            campaign = AdCampaign.objects.select_for_update().select_related('placement', 'package').get(pk=campaign.pk)
            if campaign.status != 'pending_payment':
                messages.error(request, 'This campaign is not awaiting activation.')
                return redirect('seller_ad_campaigns')
            minimum_cpc = minimum_cpc_for(minimum_ad_amount(campaign.currency))
            if minimum_cpc is not None and campaign.max_cpc < minimum_cpc:
                messages.error(
                    request,
                    f'The minimum CPC bid is {campaign.currency} {minimum_cpc:,.2f}. Edit the campaign to raise your bid.',
                )
                return redirect('seller_ad_campaign_edit', campaign.pk)
            if not cpc_campaign_can_spend(campaign, locked_seller):
                messages.error(
                    request,
                    f'Your {campaign.currency} ad balance must cover one CPC bid ({campaign.max_cpc:,.2f}) before this campaign can run.',
                )
                return redirect('seller_ad_campaigns')
            now = timezone.now()
            previous = campaign.status
            campaign.status = 'pending_review' if campaign.placement.requires_moderation else 'approved'
            campaign.scheduled_start = max(campaign.scheduled_start or now, now)
            campaign.scheduled_end = campaign.scheduled_start + timedelta(days=campaign.package.duration_days)
            if campaign.status == 'approved':
                campaign.approved_at = now
            campaign.save(update_fields=['status', 'scheduled_start', 'scheduled_end', 'approved_at', 'updated_at'])
            AdCampaignEvent.objects.create(
                campaign=campaign,
                actor=request.user,
                event_type='cpc_campaign_activated',
                previous_status=previous,
                new_status=campaign.status,
                metadata={
                    'cpc_bid': str(campaign.max_cpc),
                    'budget': str(campaign.campaign_budget),
                    'currency': campaign.currency,
                },
            )
        messages.success(request, 'Search campaign submitted for review. Click charges will come from your ad balance.')
        return redirect('seller_ad_campaigns')

    with transaction.atomic():
        type(seller).objects.select_for_update().get(pk=seller.pk)
        balance = ad_balance(seller, campaign.currency)
        if balance < campaign.price_snapshot:
            messages.error(request, f'Your {campaign.currency} ad balance is {balance:,.2f}. Add funds to cover the {campaign.price_snapshot:,.2f} campaign cost.')
            return redirect('seller_ad_campaigns')
        charge_reference = f'lh-ad-charge-{campaign.pk}-{uuid4().hex}'
        SellerAdBalanceEntry.objects.create(
            seller=seller, campaign=campaign, reference=charge_reference,
            provider='balance', entry_type='campaign_charge', status='success',
            amount=campaign.price_snapshot, currency=campaign.currency, completed_at=timezone.now(),
        )
        payment = AdvertisingPayment.objects.create(
            campaign=campaign, reference=charge_reference, amount=campaign.price_snapshot,
            currency=campaign.currency, provider='balance', status='success', paid_at=timezone.now(),
            metadata={'balance_reference': charge_reference},
        )
        now = timezone.now()
        previous = campaign.status
        campaign.status = 'pending_review' if campaign.placement.requires_moderation else 'approved'
        campaign.scheduled_start = max(campaign.scheduled_start or now, now)
        campaign.scheduled_end = campaign.scheduled_start + timedelta(days=campaign.package.duration_days)
        if campaign.status == 'approved':
            campaign.approved_at = now
        campaign.save(update_fields=['status', 'scheduled_start', 'scheduled_end', 'approved_at', 'updated_at'])
        FinancialLedgerEntry.objects.get_or_create(
            reference=f'{charge_reference}:ad-revenue',
            defaults={'seller': seller, 'advertising_payment': payment, 'kind': 'advertising',
                      'amount': payment.amount, 'currency': payment.currency,
                      'description': f'Advertising campaign: {campaign.name}'},
        )
        AdCampaignEvent.objects.create(campaign=campaign, actor=request.user,
            event_type='payment_succeeded', previous_status=previous,
            new_status=campaign.status, metadata={'payment_reference': charge_reference})
    messages.success(request, 'Campaign paid from your ad balance and submitted for review.')
    return redirect('seller_ad_campaigns')


@seller_required
@require_POST
def ad_balance_topup_view(request):
    seller = request.user.profile
    currency = seller.store_currency.upper()
    minimum = minimum_ad_amount(currency)
    if not settings.PAYSTACK_SECRET_KEY or currency not in {'NGN', 'GHS', 'KES', 'ZAR'}:
        messages.error(request, 'Paystack deposits are unavailable for your store currency.')
        return redirect('seller_ad_campaigns')
    try:
        amount = Decimal(request.POST.get('amount', '').strip()).quantize(Decimal('0.01'))
    except Exception:
        messages.error(request, 'Enter a valid deposit amount.')
        return redirect('seller_ad_campaigns')
    if amount <= 0 or minimum is None or amount < minimum:
        messages.error(request, 'The minimum ad balance deposit is the equivalent of NGN 10,000.')
        return redirect('seller_ad_campaigns')
    entry = SellerAdBalanceEntry.objects.create(
        seller=seller, reference=f'lh-ad-deposit-{seller.pk}-{uuid4().hex}',
        provider='paystack', entry_type='deposit', amount=amount, currency=currency,
        metadata={'purpose': 'ad_balance_topup'},
    )
    try:
        result = _paystack_request('/transaction/initialize', method='POST', payload={
            'email': request.user.email, 'amount': _minor_units(amount, currency),
            'currency': currency, 'reference': entry.reference,
            'callback_url': settings.SITE_URL + reverse('ad_balance_paystack_callback'),
            'metadata': {'purpose': 'ad_balance_topup', 'balance_entry_id': entry.pk, 'seller_id': seller.pk},
        })
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError):
        SellerAdBalanceEntry.objects.filter(pk=entry.pk, status='pending').update(status='failed')
        messages.error(request, 'Could not start the Paystack deposit. Please try again.')
        return redirect('seller_ad_campaigns')
    return redirect(result['authorization_url'])


def confirm_ad_balance_deposit(reference, verified):
    with transaction.atomic():
        entry = SellerAdBalanceEntry.objects.select_for_update().filter(reference=reference, entry_type='deposit').first()
        if entry and entry.status in {'pending', 'success'}:
            if entry.status == 'success':
                return entry
            metadata = verified.get('metadata') or {}
            try:
                amount = int(verified.get('amount') or 0)
            except (TypeError, ValueError):
                amount = 0
            valid = (
                verified.get('status') == 'success'
                and verified.get('reference') == entry.reference
                and amount == _minor_units(entry.amount, entry.currency)
                and (verified.get('currency') or '').upper() == entry.currency
                and metadata.get('purpose') == 'ad_balance_topup'
                and str(metadata.get('seller_id')) == str(entry.seller_id)
            )
            if valid:
                entry.status = 'success'
                entry.provider_reference = str(verified.get('id') or '')
                entry.completed_at = timezone.now()
                entry.metadata = {**entry.metadata, 'channel': verified.get('channel', '')}
                entry.save(update_fields=['status', 'provider_reference', 'completed_at', 'metadata'])
            else:
                entry.status = 'failed'
                entry.save(update_fields=['status'])
        return entry


def ad_balance_paystack_callback_view(request):
    reference = request.GET.get('reference', '')
    if not reference or not settings.PAYSTACK_SECRET_KEY:
        return HttpResponseBadRequest('Missing payment reference or provider configuration.')
    try:
        verified = _paystack_request(f'/transaction/verify/{reference}')
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Your deposit could not be verified yet. Refresh this page shortly.')
        return redirect('seller_ad_campaigns')
    entry = confirm_ad_balance_deposit(reference, verified)
    if entry and entry.status == 'success':
        messages.success(request, f'{entry.amount:,.2f} {entry.currency} was added to your ad balance.')
    else:
        messages.error(request, 'Paystack did not confirm this ad balance deposit.')
    return redirect('seller_ad_campaigns')


def confirm_ad_payment(reference, verified):
    with transaction.atomic():
        payment = AdvertisingPayment.objects.select_for_update().select_related('campaign', 'campaign__seller', 'campaign__placement').filter(reference=reference).first()
        if payment is None:
            return None
        if payment.status == 'success':
            return payment
        try:
            amount = int(verified.get('amount') or 0)
        except (TypeError, ValueError):
            return None
        metadata = verified.get('metadata') or {}
        if (verified.get('status') != 'success' or verified.get('reference') != payment.reference
                or amount != _minor_units(payment.amount, payment.currency)
                or (verified.get('currency') or '').upper() != payment.currency
                or str(metadata.get('campaign_id')) != str(payment.campaign_id)
                or metadata.get('purpose') != 'advertising_campaign'):
            return None
        campaign = AdCampaign.objects.select_for_update().get(pk=payment.campaign_id)
        now = timezone.now()
        payment.status = 'success'
        payment.provider_reference = str(verified.get('id') or '')
        payment.paid_at = now
        payment.metadata = {
            **payment.metadata,
            'channel': verified.get('channel', ''),
            'gateway_response': verified.get('gateway_response', ''),
            **({'payment_intent': verified.get('payment_intent')} if verified.get('payment_intent') else {}),
        }
        payment.save(update_fields=['status', 'provider_reference', 'paid_at', 'metadata'])
        previous = campaign.status
        campaign.status = 'pending_review' if campaign.placement.requires_moderation else 'approved'
        campaign.scheduled_start = max(campaign.scheduled_start or now, now)
        campaign.scheduled_end = campaign.scheduled_start + timedelta(days=campaign.package.duration_days)
        if campaign.status == 'approved':
            campaign.approved_at = now
        campaign.save(update_fields=['status', 'scheduled_start', 'scheduled_end', 'approved_at', 'updated_at'])
        FinancialLedgerEntry.objects.get_or_create(
            reference=f'{payment.reference}:ad-revenue',
            defaults={
                'seller': campaign.seller, 'advertising_payment': payment,
                'kind': 'advertising', 'amount': payment.amount,
                'currency': payment.currency, 'description': f'Advertising campaign: {campaign.name}',
            },
        )
        AdCampaignEvent.objects.create(campaign=campaign, event_type='payment_succeeded', previous_status=previous, new_status=campaign.status, metadata={'payment_reference': payment.reference})
        return payment


def ad_payment_callback_view(request):
    reference = request.GET.get('reference', '')
    session_id = request.GET.get('session_id', '')
    if session_id and settings.STRIPE_SECRET_KEY:
        try:
            stripe.api_key = settings.STRIPE_SECRET_KEY
            session = stripe.checkout.Session.retrieve(session_id)
            payment = AdvertisingPayment.objects.filter(reference=session.client_reference_id, provider='stripe', metadata__stripe_session_id=session_id).first()
            if session.payment_status == 'paid' and payment:
                verified = {'status': 'success', 'reference': payment.reference, 'amount': session.amount_total,
                            'currency': session.currency.upper(), 'id': session.id,
                            'payment_intent': str(session.payment_intent or ''),
                            'metadata': dict(session.metadata or {})}
                confirmed = confirm_ad_payment(payment.reference, verified)
                if confirmed:
                    messages.success(request, 'Payment confirmed. Your campaign is queued for review.')
                else:
                    messages.error(request, 'Stripe payment did not match this campaign.')
            else:
                messages.error(request, 'Stripe has not confirmed campaign payment.')
        except stripe.error.StripeError:
            messages.error(request, 'Stripe campaign payment could not be verified yet.')
        return redirect('seller_ad_campaigns')
    if not reference or not settings.PAYSTACK_SECRET_KEY:
        return HttpResponseBadRequest('Missing payment reference or provider configuration.')
    try:
        verified = _paystack_request(f'/transaction/verify/{reference}')
    except (urllib.error.URLError, TimeoutError, ValueError):
        messages.error(request, 'Campaign payment could not be verified yet.')
        return redirect('seller_ad_campaigns')
    payment = confirm_ad_payment(reference, verified)
    if payment is None:
        messages.error(request, 'Paystack did not confirm the campaign payment.')
    else:
        messages.success(request, 'Payment confirmed. Your campaign is queued for review.')
    return redirect('seller_ad_campaigns')


def request_campaign_refund(campaign, reason):
    payment = campaign.payments.filter(status__in=['success', 'refund_requested']).order_by('-created_at').first()
    if not payment:
        raise ValueError('This campaign has no successful payment to refund.')
    if payment.status == 'refund_requested':
        return payment
    if payment.provider == 'balance':
        refund_reference = f'{payment.reference}:balance-refund'
        with transaction.atomic():
            locked = AdvertisingPayment.objects.select_for_update().get(pk=payment.pk)
            if locked.status == 'refunded':
                return locked
            SellerAdBalanceEntry.objects.get_or_create(
                reference=refund_reference,
                defaults={'seller': campaign.seller, 'campaign': campaign,
                          'provider': 'balance', 'entry_type': 'refund',
                          'status': 'success', 'amount': locked.amount,
                          'currency': locked.currency, 'completed_at': timezone.now(),
                          'metadata': {'reason': reason[:200], 'payment_reference': locked.reference}},
            )
            FinancialLedgerEntry.objects.get_or_create(
                reference=f'{refund_reference}:ledger',
                defaults={'seller': campaign.seller, 'advertising_payment': locked,
                          'kind': 'refund', 'amount': -locked.amount,
                          'currency': locked.currency,
                          'description': f'Ad balance refund: {campaign.name}'},
            )
            locked.status = 'refunded'
            locked.refunded_amount = locked.amount
            locked.refund_reference = refund_reference
            locked.save(update_fields=['status', 'refunded_amount', 'refund_reference'])
            return locked
    elif payment.provider == 'stripe':
        intent = payment.metadata.get('payment_intent')
        if not intent or not settings.STRIPE_SECRET_KEY:
            raise ValueError('Stripe payment intent is unavailable; refund from Stripe and reconcile the refund event.')
        stripe.api_key = settings.STRIPE_SECRET_KEY
        refund = stripe.Refund.create(payment_intent=intent, reason='requested_by_customer', metadata={
            'campaign_id': str(campaign.pk), 'reason': reason[:200],
        })
        reference = refund.id
    else:
        if not settings.PAYSTACK_SECRET_KEY or not payment.provider_reference:
            raise ValueError('Paystack transaction reference is unavailable for refund.')
        result = _paystack_request('/refund', method='POST', payload={
            'transaction': payment.provider_reference,
            'amount': _minor_units(payment.amount - payment.refunded_amount, payment.currency),
            'customer_note': reason[:200],
            'merchant_note': f'Whosestore campaign refund {campaign.pk}',
        })
        reference = str(result.get('id') or result.get('refund_reference') or '')
    payment.status = 'refund_requested'
    payment.refund_reference = reference
    payment.save(update_fields=['status', 'refund_reference'])
    return payment


def ad_impression_view(request, campaign_id):
    campaign = _campaign_live_queryset().filter(pk=campaign_id).first()
    if campaign and (
        campaign.pricing_model != AdCampaign.PRICING_CPC
        or cpc_campaign_can_spend(campaign)
    ):
        key = _ad_visitor_key(request)
        interaction, created = AdInteraction.objects.get_or_create(
            campaign=campaign,
            kind='impression',
            visitor_key=key,
        )
        if created:
            AdCampaign.objects.filter(pk=campaign.pk).update(impressions=F('impressions') + 1)
    return HttpResponse(status=204)


def _ad_visitor_key(request):
    source = (
        f'{request.META.get("REMOTE_ADDR", "")}:'
        f'{request.META.get("HTTP_USER_AGENT", "")[:160]}:'
        f'{timezone.localdate()}'
    )
    return hashlib.sha256(source.encode()).hexdigest()


def ad_click_view(request, campaign_id):
    campaign = get_object_or_404(_campaign_live_queryset(), pk=campaign_id)
    key = _ad_visitor_key(request)
    if campaign.pricing_model == AdCampaign.PRICING_CPC:
        with transaction.atomic():
            campaign = AdCampaign.objects.select_for_update().select_related(
                'seller', 'placement',
            ).get(pk=campaign.pk)
            seller = type(campaign.seller).objects.select_for_update().get(pk=campaign.seller_id)
            is_advertiser = (
                request.user.is_authenticated
                and request.user.pk == campaign.seller.user_id
            )
            if not is_advertiser and cpc_campaign_can_spend(
                campaign,
                seller,
                chargeable_click_count=AdInteraction.objects.filter(
                    campaign=campaign,
                    kind='click',
                ).count(),
            ):
                interaction, created = AdInteraction.objects.get_or_create(
                    campaign=campaign,
                    kind='click',
                    visitor_key=key,
                )
                if created:
                    charge_reference = f'lh-cpc-{campaign.pk}-{key}'
                    charge = SellerAdBalanceEntry.objects.create(
                        seller=seller,
                        campaign=campaign,
                        reference=charge_reference,
                        provider='balance',
                        entry_type='campaign_charge',
                        status='success',
                        amount=campaign.max_cpc,
                        currency=campaign.currency,
                        completed_at=timezone.now(),
                        metadata={'kind': 'search_ad_click', 'interaction_id': interaction.pk},
                    )
                    FinancialLedgerEntry.objects.create(
                        seller=seller,
                        kind='advertising',
                        amount=campaign.max_cpc,
                        currency=campaign.currency,
                        reference=f'{charge_reference}:revenue',
                        description=f'Search ad click: {campaign.name}',
                        metadata={
                            'campaign_id': campaign.pk,
                            'balance_entry_id': charge.pk,
                            'interaction_id': interaction.pk,
                        },
                    )
                    AdCampaign.objects.filter(pk=campaign.pk).update(clicks=F('clicks') + 1)
    else:
        _interaction, created = AdInteraction.objects.get_or_create(
            campaign=campaign,
            kind='click',
            visitor_key=key,
        )
        if created:
            AdCampaign.objects.filter(pk=campaign.pk).update(clicks=F('clicks') + 1)
    return redirect(_campaign_destination(campaign))
