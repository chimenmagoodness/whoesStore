from datetime import datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, CharField, Count, F, Sum, When, Q
from django.db.models.functions import TruncDate, TruncDay, TruncMonth, TruncYear
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from chat.models import ChatMessage, Conversation
from links.models import LinkClick
from payments.models import (
    AIUsage, CommissionSettings, FinancialAuditLog, FinancialLedgerEntry, PaystackPayment,
    PaystackWebhookEvent, SellerPayout, SellerPayoutAccount, SellerPayoutChangeRequest,
    SubaccountCreationAttempt, SellerPayoutAccountHistory, PaystackSettlement, Subscription, SubscriptionPayment,
    SubscriptionPlan, AdCampaign, AdCampaignEvent, AdvertisingPackage, AdvertisingPlacement, AdvertisingPayment,
    StripePayment, SubscriptionEvent, CommissionRule,
)
from products.models import Order, Product, Review
from .models import (
    PlatformSettings, UserProfile, notify_user, ANNOUNCEMENT_DURATIONS,
    announcement_duration_choices, announcement_duration_initial, announcement_expires_at,
)
from payments.payout_services import (
    apply_bank_change, create_seller_subaccount, reconcile_subaccount_creation, set_account_active,
)
from payments.paystack import fetch_subaccount
from payments.settlements import sync_seller_settlements


class PlatformSettingsForm(forms.ModelForm):
    announcement_duration = forms.ChoiceField(
        required=False, choices=ANNOUNCEMENT_DURATIONS,
        widget=forms.Select(attrs={'class': 'control-input'}),
    )
    announcement_bg_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color', 'class': 'control-input'}))
    announcement_text_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color', 'class': 'control-input'}))
    announcement_border_color = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'type': 'color', 'class': 'control-input'}))
    announcement_image = forms.URLField(required=False, max_length=500, widget=forms.URLInput(attrs={'class': 'control-input', 'placeholder': 'https://...'}))
    announcement_height = forms.CharField(required=False, max_length=20, widget=forms.TextInput(attrs={'class': 'control-input', 'placeholder': 'e.g. auto, 60px'}))

    class Meta:
        model = PlatformSettings
        fields = ['registrations_enabled', 'maintenance_mode', 'announcement', 'home_video_url']
        widgets = {
            'announcement': forms.TextInput(attrs={'class': 'control-input', 'placeholder': 'Share a message with everyone…'}),
            'home_video_url': forms.URLInput(attrs={'class': 'control-input', 'placeholder': 'https://www.youtube.com/embed/...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._current_announcement_expires_at = getattr(self.instance, 'announcement_expires_at', None)
        self.fields['announcement_duration'].choices = announcement_duration_choices(self._current_announcement_expires_at)
        self.fields['announcement_duration'].initial = announcement_duration_initial(self._current_announcement_expires_at)
        self.fields['announcement_bg_color'].initial = self.instance.announcement_bg_color or '#0f172a'
        self.fields['announcement_text_color'].initial = self.instance.announcement_text_color or '#ffffff'
        self.fields['announcement_border_color'].initial = self.instance.announcement_border_color or 'transparent'
        self.fields['announcement_image'].initial = self.instance.announcement_image or ''
        self.fields['announcement_height'].initial = self.instance.announcement_height or 'auto'

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.announcement_expires_at = announcement_expires_at(
            self.cleaned_data.get('announcement'),
            self.cleaned_data.get('announcement_duration'),
            self._current_announcement_expires_at,
        )
        instance.announcement_bg_color = self.cleaned_data.get('announcement_bg_color') or '#0f172a'
        instance.announcement_text_color = self.cleaned_data.get('announcement_text_color') or '#ffffff'
        instance.announcement_border_color = self.cleaned_data.get('announcement_border_color') or 'transparent'
        instance.announcement_image = self.cleaned_data.get('announcement_image') or ''
        instance.announcement_height = self.cleaned_data.get('announcement_height') or 'auto'
        if commit:
            instance.save()
        return instance


class CommissionSettingsForm(forms.ModelForm):
    class Meta:
        model = CommissionSettings
        fields = ['commission_percent', 'supported_currencies', 'supported_countries', 'payment_fee_allocation', 'payouts_suspended']
        widgets = {
            'commission_percent': forms.NumberInput(attrs={'class': 'control-input', 'min': '0', 'max': '100', 'step': '0.01'}),
            'supported_currencies': forms.TextInput(attrs={'class': 'control-input', 'placeholder': 'NGN,GHS,KES,ZAR'}),
            'supported_countries': forms.TextInput(attrs={'class': 'control-input', 'placeholder': 'NG,GH,KE,ZA'}),
            'payment_fee_allocation': forms.Select(attrs={'class': 'control-input'}),
        }

    def clean_supported_currencies(self):
        allowed = {'NGN', 'GHS', 'KES', 'ZAR'}
        currencies = [value.strip().upper() for value in self.cleaned_data['supported_currencies'].split(',') if value.strip()]
        invalid = sorted(set(currencies) - allowed)
        if invalid:
            raise forms.ValidationError(f"Unsupported Paystack currency code(s): {', '.join(invalid)}")
        if not currencies:
            raise forms.ValidationError('Enable at least one Paystack currency.')
        return ','.join(dict.fromkeys(currencies))

    def clean_supported_countries(self):
        allowed = {'NG', 'GH', 'KE', 'ZA'}
        countries = [value.strip().upper() for value in self.cleaned_data['supported_countries'].split(',') if value.strip()]
        invalid = sorted(set(countries) - allowed)
        if invalid:
            raise forms.ValidationError(f"Unsupported Paystack country code(s): {', '.join(invalid)}")
        if not countries:
            raise forms.ValidationError('Enable at least one supported Paystack settlement country.')
        return ','.join(dict.fromkeys(countries))


class SubscriptionPlanForm(forms.ModelForm):
    class Meta:
        model = SubscriptionPlan
        fields = [
            'name', 'slug', 'description', 'monthly_price', 'annual_price', 'currency',
            'commission_percent', 'max_products', 'max_links', 'ai_requests_per_month',
            'storage_limit_mb', 'team_member_limit', 'custom_domain', 'trial_days',
            'features', 'is_visible', 'is_active', 'display_order',
        ]
        widgets = {
            'description': forms.Textarea(attrs={'class': 'control-input', 'rows': 3}),
            'features': forms.Textarea(attrs={'class': 'control-input font-mono', 'rows': 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault('class', 'control-input')

    def clean_features(self):
        return self.cleaned_data.get('features') or {}


class AdvertisingPackageForm(forms.ModelForm):
    class Meta:
        model = AdvertisingPackage
        fields = ['name', 'description', 'duration_days', 'price', 'currency', 'pricing_model', 'is_active', 'display_order']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'control-input'


class AdvertisingPlacementForm(forms.ModelForm):
    class Meta:
        model = AdvertisingPlacement
        fields = ['slug', 'name', 'description', 'is_active', 'requires_moderation', 'max_active_campaigns']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'control-input'


class FinancialAdjustmentForm(forms.Form):
    seller = forms.ModelChoiceField(queryset=UserProfile.objects.select_related('user').order_by('username_slug'))
    amount = forms.DecimalField(min_value=Decimal('0.01'), max_digits=12, decimal_places=2)
    currency = forms.ChoiceField(choices=[(code, code) for code in ('NGN', 'GHS', 'KES', 'ZAR', 'USD')])
    direction = forms.ChoiceField(choices=[('credit', 'Credit'), ('debit', 'Debit')])
    reason = forms.CharField(max_length=240, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'control-input'


class ComplimentarySubscriptionForm(forms.Form):
    seller = forms.ModelChoiceField(queryset=UserProfile.objects.select_related('user').filter(account_type='seller').order_by('username_slug'))
    plan = forms.ModelChoiceField(queryset=SubscriptionPlan.objects.filter(is_active=True).order_by('display_order', 'monthly_price'))
    duration_days = forms.IntegerField(min_value=1, max_value=3650, initial=30)
    reason = forms.CharField(max_length=240)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'control-input'


class CommissionRuleForm(forms.ModelForm):
    product_category = forms.ChoiceField(choices=[('', 'All categories')] + list(Product.CATEGORY_CHOICES), required=False)

    class Meta:
        model = CommissionRule
        fields = ['seller', 'product_category', 'country_code', 'currency', 'commission_percent', 'fixed_amount', 'priority', 'effective_from', 'effective_until', 'is_active', 'reason']
        widgets = {
            'effective_from': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
            'effective_until': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'control-input'
        self.fields['seller'].required = False
        self.fields['country_code'].required = False
        self.fields['currency'].required = False
        self.fields['commission_percent'].required = False

    def clean(self):
        data = super().clean()
        data['country_code'] = (data.get('country_code') or '').strip().upper()
        data['currency'] = (data.get('currency') or '').strip().upper()
        if data['country_code'] and len(data['country_code']) != 2:
            self.add_error('country_code', 'Use a two-letter country code, such as NG or GH.')
        if data['currency'] and len(data['currency']) != 3:
            self.add_error('currency', 'Use a three-letter ISO currency code.')
        if data.get('fixed_amount') and not data.get('currency'):
            self.add_error('currency', 'Set a currency when using a fixed commission amount.')
        if data.get('effective_from') and data.get('effective_until') and data['effective_until'] <= data['effective_from']:
            self.add_error('effective_until', 'The end date must be after the start date.')
        return data


def _record_admin_action(request, object_type, object_id, action, changes=None):
    FinancialAuditLog.objects.create(
        actor=request.user,
        object_type=object_type,
        object_id=str(object_id),
        action=action,
        changes=changes or {},
    )


def _order_revenue_by_currency(queryset):
    return queryset.annotate(
        currency_code=Case(
            When(currency='', then=F('product__currency')),
            default=F('currency'),
            output_field=CharField(),
        )
    ).values('currency_code').annotate(total=Sum('amount_paid'), orders=Count('id')).order_by('currency_code')


def _daily_series(queryset, date_field, days=14):
    """Daily row counts for the last ``days`` days, oldest first (zeros filled)."""
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    rows = (
        queryset.filter(**{f'{date_field}__date__gte': start})
        .annotate(day=TruncDate(date_field))
        .values('day')
        .annotate(n=Count('id'))
        .order_by('day')
    )
    counts = {row['day']: row['n'] for row in rows}
    return [counts.get(start + timedelta(days=offset), 0) for offset in range(days)]


def _daily_revenue_series(paid_orders, days=14):
    """Daily paid-order revenue for the top currency by total revenue."""
    totals = list(_order_revenue_by_currency(paid_orders))
    if not totals:
        return [], ''
    currency_code = max(totals, key=lambda row: row['total'] or 0)['currency_code'] or ''
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    rows = (
        paid_orders.annotate(
            currency_code=Case(
                When(currency='', then=F('product__currency')),
                default=F('currency'),
                output_field=CharField(),
            )
        )
        .filter(currency_code=currency_code, created_at__date__gte=start)
        .annotate(day=TruncDate('created_at'))
        .values('day')
        .annotate(total=Sum('amount_paid'))
        .order_by('day')
    )
    amounts = {row['day']: float(row['total'] or 0) for row in rows}
    return [amounts.get(start + timedelta(days=offset), 0) for offset in range(days)], currency_code


def _projected_recurring_revenue():
    totals = {}
    for subscription in Subscription.objects.filter(status__in=Subscription.LIVE_STATUSES).select_related('plan'):
        value = subscription.price
        if subscription.billing_interval == Subscription.BILLING_ANNUAL:
            value = value / Decimal('12')
        totals[subscription.currency] = totals.get(subscription.currency, Decimal('0')) + value
    return [{'currency': currency, 'total': total.quantize(Decimal('0.01'))} for currency, total in sorted(totals.items())]


EARNINGS_PERIOD_OPTIONS = [
    ('30d', 'Last 30 days'),
    ('90d', 'Last 90 days'),
    ('12m', 'Last 12 months'),
    ('ytd', 'This year'),
    ('5y', 'Last 5 years'),
    ('custom', 'Custom range'),
]

EARNINGS_TYPE_OPTIONS = [
    ('all', 'All earnings'),
    ('subscription', 'Subscription earnings'),
    ('advertising', 'Ad earnings'),
]


def _minus_years(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _parse_earnings_date(value, fallback):
    try:
        return datetime.strptime(value or '', '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return fallback


def _earnings_context(request):
    today = timezone.localdate()
    earliest = _minus_years(today, 5)
    preset = request.GET.get('earnings_period', '12m')
    if preset not in dict(EARNINGS_PERIOD_OPTIONS):
        preset = '12m'
    earnings_type = request.GET.get('earnings_type', 'all')
    if earnings_type not in dict(EARNINGS_TYPE_OPTIONS):
        earnings_type = 'all'
    end = today
    if preset == '30d':
        start = today - timedelta(days=29)
    elif preset == '90d':
        start = today - timedelta(days=89)
    elif preset == 'ytd':
        start = today.replace(month=1, day=1)
    elif preset == '5y':
        start = earliest
    elif preset == 'custom':
        start = _parse_earnings_date(request.GET.get('earnings_start'), _minus_years(today, 1))
        end = _parse_earnings_date(request.GET.get('earnings_end'), today)
        if end < start:
            start, end = end, start
    else:
        start = _minus_years(today, 1)
    start = max(start, earliest)
    end = min(max(end, start), today)

    start_dt = timezone.make_aware(datetime.combine(start, time.min))
    end_dt = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    ledger = FinancialLedgerEntry.objects.filter(
        kind__in=['subscription', 'advertising'],
        created_at__gte=start_dt, created_at__lt=end_dt,
    )

    def share(part, total):
        if not total:
            return Decimal('0')
        return (part / total * 100).quantize(Decimal('0.1'))

    by_currency = {}
    for row in ledger.values('currency', 'kind').annotate(total=Sum('amount'), entries=Count('id')):
        bucket = by_currency.setdefault(row['currency'], {
            'currency': row['currency'],
            'subscription_total': Decimal('0'), 'subscription_entries': 0,
            'advertising_total': Decimal('0'), 'advertising_entries': 0,
        })
        if row['kind'] == 'subscription':
            bucket['subscription_total'] = row['total'] or Decimal('0')
            bucket['subscription_entries'] = row['entries']
        else:
            bucket['advertising_total'] = row['total'] or Decimal('0')
            bucket['advertising_entries'] = row['entries']
    earnings_by_currency = []
    for currency in sorted(by_currency):
        bucket = by_currency[currency]
        bucket['total'] = bucket['subscription_total'] + bucket['advertising_total']
        bucket['subscription_share'] = share(bucket['subscription_total'], bucket['total'])
        bucket['advertising_share'] = share(bucket['advertising_total'], bucket['total'])
        earnings_by_currency.append(bucket)

    by_year = {}
    year_rows = ledger.annotate(year=TruncYear('created_at')).values('currency', 'kind', 'year').annotate(total=Sum('amount'), entries=Count('id'))
    for row in year_rows:
        key = (row['year'].year, row['currency'])
        bucket = by_year.setdefault(key, {
            'year': row['year'].year, 'currency': row['currency'],
            'subscription_total': Decimal('0'), 'subscription_entries': 0,
            'advertising_total': Decimal('0'), 'advertising_entries': 0,
        })
        if row['kind'] == 'subscription':
            bucket['subscription_total'] = row['total'] or Decimal('0')
            bucket['subscription_entries'] = row['entries']
        else:
            bucket['advertising_total'] = row['total'] or Decimal('0')
            bucket['advertising_entries'] = row['entries']
    earnings_by_year = []
    for key in sorted(by_year, reverse=True):
        bucket = by_year[key]
        bucket['total'] = bucket['subscription_total'] + bucket['advertising_total']
        earnings_by_year.append(bucket)

    subs_by_currency = {row['currency']: row['subscription_total'] for row in earnings_by_currency}
    ads_by_currency = {row['currency']: row['advertising_total'] for row in earnings_by_currency}
    chart_currency = max(earnings_by_currency, key=lambda row: row['total'])['currency'] if earnings_by_currency else ''

    subscription_plans = []
    plan_rows = ledger.filter(kind='subscription').values(
        'currency', 'subscription_payment__plan_name_snapshot',
        'subscription_payment__subscription__plan__name',
    ).annotate(total=Sum('amount'), entries=Count('id'))
    for row in plan_rows:
        plan = (
            row['subscription_payment__plan_name_snapshot']
            or row['subscription_payment__subscription__plan__name']
            or 'Unknown plan'
        ).strip() or 'Unknown plan'
        total = row['total'] or Decimal('0')
        subscription_plans.append({
            'plan': plan, 'currency': row['currency'], 'total': total,
            'entries': row['entries'],
            'share': share(total, subs_by_currency.get(row['currency'], Decimal('0'))),
        })
    subscription_plans.sort(key=lambda row: (row['currency'], -row['total']))

    ad_buckets = {}

    def add_ad(placement, pricing_model, currency, total, entries):
        key = ((placement or 'Unknown type').strip() or 'Unknown type', pricing_model or 'fixed', currency)
        bucket = ad_buckets.setdefault(key, {
            'placement': key[0], 'pricing_model': key[1], 'currency': currency,
            'total': Decimal('0'), 'entries': 0,
        })
        bucket['total'] += total or Decimal('0')
        bucket['entries'] += entries

    flat_rows = ledger.filter(kind='advertising', advertising_payment__isnull=False).values(
        'currency', 'advertising_payment__campaign__placement__name',
        'advertising_payment__campaign__pricing_model',
    ).annotate(total=Sum('amount'), entries=Count('id'))
    for row in flat_rows:
        add_ad(row['advertising_payment__campaign__placement__name'], row['advertising_payment__campaign__pricing_model'], row['currency'], row['total'], row['entries'])

    cpc_entries = list(
        ledger.filter(kind='advertising', advertising_payment__isnull=True)
        .values('amount', 'currency', 'metadata')
    )
    cpc_campaign_ids = {
        entry['metadata'].get('campaign_id') for entry in cpc_entries
        if isinstance(entry['metadata'], dict) and entry['metadata'].get('campaign_id')
    }
    cpc_campaigns = {
        campaign.pk: campaign
        for campaign in AdCampaign.objects.filter(pk__in=cpc_campaign_ids).select_related('placement')
    } if cpc_campaign_ids else {}
    for entry in cpc_entries:
        metadata = entry['metadata'] if isinstance(entry['metadata'], dict) else {}
        campaign = cpc_campaigns.get(metadata.get('campaign_id'))
        add_ad(
            campaign.placement.name if campaign else 'Unknown type',
            campaign.pricing_model if campaign else AdCampaign.PRICING_CPC,
            entry['currency'], entry['amount'], 1,
        )

    placement_buckets = {}
    pricing_buckets = {}
    pricing_labels = dict(AdCampaign.PRICING_CHOICES)
    for bucket in ad_buckets.values():
        p_key = (bucket['placement'], bucket['currency'])
        p_bucket = placement_buckets.setdefault(p_key, {
            'placement': bucket['placement'], 'currency': bucket['currency'],
            'total': Decimal('0'), 'entries': 0,
        })
        p_bucket['total'] += bucket['total']
        p_bucket['entries'] += bucket['entries']
        m_key = (bucket['pricing_model'], bucket['currency'])
        m_bucket = pricing_buckets.setdefault(m_key, {
            'pricing_model': bucket['pricing_model'],
            'pricing_label': pricing_labels.get(bucket['pricing_model'], bucket['pricing_model']),
            'currency': bucket['currency'], 'total': Decimal('0'), 'entries': 0,
        })
        m_bucket['total'] += bucket['total']
        m_bucket['entries'] += bucket['entries']
    advertising_by_placement = sorted(placement_buckets.values(), key=lambda row: (row['currency'], -row['total']))
    for row in advertising_by_placement:
        row['share'] = share(row['total'], ads_by_currency.get(row['currency'], Decimal('0')))
    advertising_by_pricing = sorted(pricing_buckets.values(), key=lambda row: (row['currency'], -row['total']))
    for row in advertising_by_pricing:
        row['share'] = share(row['total'], ads_by_currency.get(row['currency'], Decimal('0')))
    earnings_most_used_placement = max(
        advertising_by_placement, key=lambda row: (row['entries'], row['total']), default=None,
    )
    earnings_most_used_pricing = max(
        advertising_by_pricing, key=lambda row: (row['entries'], row['total']), default=None,
    )

    days = (end - start).days + 1
    granularity = 'day' if days <= 62 else 'month'
    buckets = []
    if granularity == 'day':
        current = start
        while current <= end:
            buckets.append(current)
            current += timedelta(days=1)
        trunc = TruncDay('created_at')
        label_format = '%b %d'
    else:
        current = start.replace(day=1)
        while current <= end:
            buckets.append(current)
            month_index = current.year * 12 + current.month
            current = current.replace(year=month_index // 12, month=month_index % 12 + 1, day=1)
        trunc = TruncMonth('created_at')
        label_format = '%b %Y'
    trend_values = {kind: {bucket: Decimal('0') for bucket in buckets} for kind in ('subscription', 'advertising')}
    if chart_currency:
        series_rows = (
            ledger.filter(currency=chart_currency)
            .annotate(bucket=trunc)
            .values('kind', 'bucket')
            .annotate(total=Sum('amount'))
        )
        for row in series_rows:
            bucket_value = row['bucket']
            bucket_date = bucket_value.date() if hasattr(bucket_value, 'date') else bucket_value
            if granularity == 'month':
                bucket_date = bucket_date.replace(day=1)
            if bucket_date in trend_values[row['kind']]:
                trend_values[row['kind']][bucket_date] = row['total'] or Decimal('0')
    earnings_trend = {
        'labels': [bucket.strftime(label_format) for bucket in buckets],
        'subscription': [float(trend_values['subscription'][bucket]) for bucket in buckets],
        'advertising': [float(trend_values['advertising'][bucket]) for bucket in buckets],
        'currency': chart_currency,
        'granularity': granularity,
    }
    plan_chart_rows = [row for row in subscription_plans if row['currency'] == chart_currency]
    earnings_plan_chart = {
        'labels': [row['plan'] for row in plan_chart_rows],
        'values': [float(row['total']) for row in plan_chart_rows],
        'currency': chart_currency,
    }
    ad_chart_rows = [row for row in advertising_by_placement if row['currency'] == chart_currency]
    earnings_ad_chart = {
        'labels': [row['placement'] for row in ad_chart_rows],
        'values': [float(row['total']) for row in ad_chart_rows],
        'currency': chart_currency,
    }

    return {
        'earnings_preset': preset,
        'earnings_options': EARNINGS_PERIOD_OPTIONS,
        'earnings_start': start,
        'earnings_end': end,
        'earnings_today': today,
        'earnings_earliest': earliest,
        'earnings_label': f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}",
        'earnings_by_currency': earnings_by_currency,
        'earnings_by_year': earnings_by_year,
        'earnings_type': earnings_type,
        'earnings_type_options': EARNINGS_TYPE_OPTIONS,
        'subscription_plans': subscription_plans,
        'advertising_by_placement': advertising_by_placement,
        'advertising_by_pricing': advertising_by_pricing,
        'earnings_most_used_placement': earnings_most_used_placement,
        'earnings_most_used_pricing': earnings_most_used_pricing,
        'earnings_chart_currency': chart_currency,
        'earnings_trend': earnings_trend,
        'earnings_plan_chart': earnings_plan_chart,
        'earnings_ad_chart': earnings_ad_chart,
    }


@staff_member_required
@user_passes_test(lambda user: user.is_superuser or any(user.has_perm(f'payments.{permission}') for permission in (
    'manage_finance', 'manage_subscriptions', 'manage_advertising', 'manage_support', 'view_financial_reports',
)))
def dashboard_view(request, section='overview'):
    settings = PlatformSettings.current()
    commission_settings = CommissionSettings.current()
    User = get_user_model()
    valid_sections = {'overview', 'accounts', 'marketplace', 'orders', 'support', 'settings', 'payments', 'subaccounts', 'subscriptions', 'ads', 'audit', 'requests', 'reports', 'domains', 'rankings'}
    if section not in valid_sections:
        section = 'overview'
    page_url = reverse(f'custom_platform_{section}') if section != 'overview' else reverse('custom_platform_admin')
    section_permission = {
        'payments': 'payments.manage_finance', 'subaccounts': 'payments.manage_finance', 'subscriptions': 'payments.manage_subscriptions',
        'ads': 'payments.manage_advertising', 'reports': 'payments.view_financial_reports',
        'audit': 'payments.view_financial_reports', 'support': 'payments.manage_support',
        'accounts': 'auth.view_user', 'marketplace': 'products.view_product',
        'orders': 'products.view_order', 'rankings': 'products.view_product',
    }.get(section)
    if section_permission and not (request.user.is_superuser or request.user.has_perm(section_permission)):
        raise PermissionDenied
    plan_form = SubscriptionPlanForm()
    ad_package_form = AdvertisingPackageForm()
    ad_placement_form = AdvertisingPlacementForm()
    adjustment_form = FinancialAdjustmentForm()
    complimentary_form = ComplimentarySubscriptionForm()
    commission_rule_form = CommissionRuleForm()
    if request.method == 'POST':
        action = request.POST.get('action')
        action_permission = {
            'platform_settings': 'payments.manage_finance', 'set_payout_status': 'payments.manage_finance',
            'set_payout_account_status': 'payments.manage_finance', 'save_subscription_plan': 'payments.manage_subscriptions',
            'set_subaccount_active': 'payments.manage_finance', 'reconcile_subaccount': 'payments.manage_finance',
            'retry_subaccount_creation': 'payments.manage_finance', 'review_payout_change': 'payments.manage_finance',
            'sync_subaccount': 'payments.manage_finance',
            'sync_seller_settlements': 'payments.manage_finance',
            'approve_payout_onboarding': 'payments.manage_finance', 'reject_payout_onboarding': 'payments.manage_finance',
            'create_financial_adjustment': 'payments.manage_finance',
            'grant_complimentary_subscription': 'payments.manage_subscriptions',
            'set_subscription_status': 'payments.manage_subscriptions',
            'save_commission_rule': 'payments.manage_finance', 'toggle_commission_rule': 'payments.manage_finance',
            'toggle_plan': 'payments.manage_subscriptions', 'save_ad_package': 'payments.manage_advertising',
            'save_ad_placement': 'payments.manage_advertising', 'moderate_ad_campaign': 'payments.manage_advertising',
            'toggle_user': 'auth.change_user', 'toggle_store': 'accounts.change_userprofile',
            'toggle_product': 'products.change_product', 'review_action': 'products.change_review',
            'resolve_deletion_request': 'accounts.change_userprofile',
            'suspend_domain': 'payments.manage_subscriptions',
            'reactivate_domain': 'payments.manage_subscriptions',
            'remove_domain': 'payments.manage_subscriptions',
            'calculate_rankings': 'products.view_product',
        }.get(action)
        if action_permission and not (request.user.is_superuser or request.user.has_perm(action_permission)):
            raise PermissionDenied
        if action == 'calculate_rankings':
            from discovery.snapshots import calculate_all
            try:
                calculate_all(initiated_by=request.user)
                messages.success(request, 'Rankings recalculated and published.')
            except Exception as exc:  # noqa: BLE001
                messages.error(request, f'Ranking calculation failed: {exc}')
            return redirect(page_url)
        if action in {'suspend_domain', 'reactivate_domain', 'remove_domain'}:
            from accounts.models import CustomDomain
            domain_obj = CustomDomain.objects.filter(pk=request.POST.get('domain_id')).first()
            if domain_obj:
                if action == 'suspend_domain':
                    domain_obj.status = CustomDomain.STATUS_SUSPENDED
                    domain_obj.save(update_fields=['status', 'updated_at'])
                    _record_admin_action(request, 'custom_domain', domain_obj.pk, 'suspend_domain', {'domain': domain_obj.domain})
                    messages.success(request, f'Suspended {domain_obj.domain}.')
                elif action == 'reactivate_domain':
                    domain_obj.status = CustomDomain.STATUS_DNS_VERIFIED if domain_obj.is_verified else CustomDomain.STATUS_PENDING_DNS
                    domain_obj.save(update_fields=['status', 'updated_at'])
                    _record_admin_action(request, 'custom_domain', domain_obj.pk, 'reactivate_domain', {'domain': domain_obj.domain})
                    messages.success(request, f'Reactivated {domain_obj.domain}.')
                else:
                    saved = domain_obj.domain
                    domain_obj.delete()
                    _record_admin_action(request, 'custom_domain', domain_obj.pk, 'remove_domain', {'domain': saved})
                    messages.success(request, f'Removed {saved}.')
            return redirect('custom_platform_domains')
        if action == 'platform_settings':
            form = PlatformSettingsForm(request.POST, instance=settings)
            commission_form = CommissionSettingsForm(request.POST, instance=commission_settings)
            if form.is_valid() and commission_form.is_valid():
                previous = {
                    'registrations_enabled': settings.registrations_enabled,
                    'maintenance_mode': settings.maintenance_mode,
                    'announcement': settings.announcement,
                }
                form.save()
                cache.delete('whosestore:global-template-context')
                previous_commission = {
                    'commission_percent': str(commission_settings.commission_percent),
                    'supported_currencies': commission_settings.supported_currencies,
                    'supported_countries': commission_settings.supported_countries,
                    'payment_fee_allocation': commission_settings.payment_fee_allocation,
                    'payouts_suspended': str(commission_settings.payouts_suspended),
                }
                commission_form.save()
                changes = {
                    key: {'from': previous[key], 'to': getattr(settings, key)}
                    for key in previous if previous[key] != getattr(settings, key)
                }
                if changes:
                    _record_admin_action(request, 'accounts.platformsettings', settings.pk, 'updated', changes)
                commission_changes = {
                    key: {'from': previous_commission[key], 'to': str(getattr(commission_settings, key))}
                    for key in previous_commission
                    if previous_commission[key] != str(getattr(commission_settings, key))
                }
                if commission_changes:
                    _record_admin_action(request, 'payments.commissionsettings', commission_settings.pk, 'updated', commission_changes)
                messages.success(request, 'Platform controls saved.')
                return redirect(page_url)
        elif action == 'save_subscription_plan':
            plan_id = request.POST.get('plan_id')
            plan_instance = SubscriptionPlan.objects.filter(pk=plan_id).first() if plan_id else None
            previous_plan = None
            if plan_instance:
                previous_plan = {
                    field: str(getattr(plan_instance, field))
                    for field in SubscriptionPlanForm.Meta.fields
                }
            plan_form = SubscriptionPlanForm(request.POST, instance=plan_instance)
            if plan_form.is_valid():
                plan = plan_form.save()
                plan_changes = {
                    field: {'from': previous_plan[field], 'to': str(getattr(plan, field))}
                    for field in previous_plan
                    if previous_plan[field] != str(getattr(plan, field))
                } if previous_plan else {'created': True, 'name': plan.name, 'slug': plan.slug}
                _record_admin_action(request, 'payments.subscriptionplan', plan.pk, 'updated' if previous_plan else 'created', plan_changes)
                messages.success(request, f'{plan.name} plan saved.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'save_ad_package':
            package_id = request.POST.get('package_id')
            package = AdvertisingPackage.objects.filter(pk=package_id).first() if package_id else None
            ad_package_form = AdvertisingPackageForm(request.POST, instance=package)
            if ad_package_form.is_valid():
                saved_package = ad_package_form.save()
                _record_admin_action(request, 'payments.advertisingpackage', saved_package.pk, 'updated' if package else 'created', {'name': saved_package.name, 'price': str(saved_package.price), 'currency': saved_package.currency, 'duration_days': saved_package.duration_days})
                messages.success(request, f'Advertising package "{saved_package.name}" saved.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'save_ad_placement':
            placement_id = request.POST.get('placement_id')
            placement = AdvertisingPlacement.objects.filter(pk=placement_id).first() if placement_id else None
            ad_placement_form = AdvertisingPlacementForm(request.POST, instance=placement)
            if ad_placement_form.is_valid():
                saved_placement = ad_placement_form.save()
                _record_admin_action(request, 'payments.advertisingplacement', saved_placement.pk, 'updated' if placement else 'created', {'slug': saved_placement.slug, 'name': saved_placement.name, 'is_active': saved_placement.is_active})
                messages.success(request, f'Advertising placement "{saved_placement.name}" saved.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'create_financial_adjustment':
            adjustment_form = FinancialAdjustmentForm(request.POST)
            if adjustment_form.is_valid():
                data = adjustment_form.cleaned_data
                amount = data['amount'] if data['direction'] == 'credit' else -data['amount']
                entry = FinancialLedgerEntry.objects.create(
                    seller=data['seller'], kind='adjustment', amount=amount,
                    currency=data['currency'], reference=f'lh-adjust-{uuid4().hex}',
                    description=data['reason'], metadata={'actor_id': request.user.pk},
                )
                _record_admin_action(request, 'payments.financialledgerentry', entry.pk, 'adjustment_created', {
                    'seller_id': data['seller'].pk, 'amount': str(amount), 'currency': data['currency'], 'reason': data['reason'],
                })
                messages.success(request, 'Financial adjustment appended to the ledger.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'grant_complimentary_subscription':
            complimentary_form = ComplimentarySubscriptionForm(request.POST)
            if complimentary_form.is_valid():
                data = complimentary_form.cleaned_data
                now = timezone.now()
                end = now + timedelta(days=data['duration_days'])
                with transaction.atomic():
                    old_subscriptions = Subscription.objects.select_for_update().filter(seller=data['seller'], status__in=Subscription.LIVE_STATUSES)
                    for old in old_subscriptions:
                        previous_status = old.status
                        old.status = 'canceled'
                        old.cancel_at_period_end = False
                        old.canceled_at = now
                        old.save(update_fields=['status', 'cancel_at_period_end', 'canceled_at', 'updated_at'])
                        SubscriptionEvent.objects.create(subscription=old, event_type='replaced_by_complimentary_access', previous_state=previous_status, new_state='canceled', source='admin')
                    subscription = Subscription.objects.create(
                        seller=data['seller'], plan=data['plan'], billing_interval=Subscription.BILLING_MONTHLY,
                        status='active', price=Decimal('0'), currency=data['plan'].currency,
                        commission_percent=data['plan'].commission_percent, starts_at=now,
                        current_period_start=now, current_period_end=end, next_billing_at=end,
                        payment_provider='admin_complimentary', automatic_renewal=False,
                    )
                    SubscriptionEvent.objects.create(subscription=subscription, event_type='complimentary_access_granted', new_state='active', source='admin', metadata={'reason': data['reason'], 'duration_days': data['duration_days'], 'actor_id': request.user.pk})
                    data['seller'].subscription_status = 'active'
                    data['seller'].is_premium = data['plan'].slug != 'free'
                    data['seller'].save(update_fields=['subscription_status', 'is_premium', 'updated_at'])
                _record_admin_action(request, 'payments.subscription', subscription.pk, 'complimentary_access_granted', {'seller_id': data['seller'].pk, 'plan': data['plan'].slug, 'expires_at': end.isoformat(), 'reason': data['reason']})
                messages.success(request, f'Complimentary {data["plan"].name} access granted through {end:%Y-%m-%d}.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'save_commission_rule':
            rule_id = request.POST.get('rule_id')
            rule = CommissionRule.objects.filter(pk=rule_id).first() if rule_id else None
            commission_rule_form = CommissionRuleForm(request.POST, instance=rule)
            if commission_rule_form.is_valid():
                saved_rule = commission_rule_form.save()
                _record_admin_action(request, 'payments.commissionrule', saved_rule.pk, 'updated' if rule else 'created', {
                    'seller_id': saved_rule.seller_id, 'category': saved_rule.product_category,
                    'country': saved_rule.country_code, 'currency': saved_rule.currency,
                    'percent': str(saved_rule.commission_percent) if saved_rule.commission_percent is not None else None,
                    'fixed_amount': str(saved_rule.fixed_amount), 'priority': saved_rule.priority,
                    'effective_from': saved_rule.effective_from.isoformat() if saved_rule.effective_from else None,
                    'effective_until': saved_rule.effective_until.isoformat() if saved_rule.effective_until else None,
                })
                messages.success(request, 'Commission rule saved. Existing completed payments keep their snapshots.')
                return redirect(page_url)
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
        elif action == 'toggle_commission_rule':
            rule = CommissionRule.objects.filter(pk=request.POST.get('object_id')).first()
            if rule is None:
                messages.error(request, 'The selected commission rule could not be found.')
            else:
                previous = rule.is_active
                rule.is_active = not rule.is_active
                rule.save(update_fields=['is_active', 'updated_at'])
                _record_admin_action(request, 'payments.commissionrule', rule.pk, 'rule_activated' if rule.is_active else 'rule_deactivated', {'is_active': {'from': previous, 'to': rule.is_active}})
                messages.success(request, f'Commission rule {"activated" if rule.is_active else "deactivated"}.')
            return redirect(page_url)
        else:
            form = PlatformSettingsForm(instance=settings)
            commission_form = CommissionSettingsForm(instance=commission_settings)
            kind, raw_id = action or '', request.POST.get('object_id', '')
            try:
                object_id = int(raw_id)
                if kind == 'toggle_user':
                    account = User.objects.get(pk=object_id, is_superuser=False)
                    account.is_active = not account.is_active
                    account.save(update_fields=['is_active'])
                    _record_admin_action(request, 'auth.user', account.pk, 'enabled' if account.is_active else 'suspended', {'is_active': account.is_active})
                    messages.success(request, f"{account.username} {'enabled' if account.is_active else 'suspended'}.")
                elif kind == 'toggle_store':
                    store = UserProfile.objects.get(pk=object_id)
                    store.store_visible = not store.store_visible
                    store.save(update_fields=['store_visible'])
                    _record_admin_action(request, 'accounts.userprofile', store.pk, 'store_visibility_changed', {'store_visible': store.store_visible})
                    messages.success(request, f"@{store.username_slug} is now {'visible' if store.store_visible else 'hidden'}.")
                elif kind == 'toggle_product':
                    product = Product.objects.get(pk=object_id)
                    product.is_active = not product.is_active
                    product.save(update_fields=['is_active'])
                    _record_admin_action(request, 'products.product', product.pk, 'listing_visibility_changed', {'is_active': product.is_active})
                    messages.success(request, f"{product.title} is now {'live' if product.is_active else 'unlisted'}.")
                elif kind == 'review_action':
                    review = Review.objects.get(pk=object_id)
                    review.is_approved = request.POST.get('decision') == 'approve'
                    review.is_reported = False
                    review.save(update_fields=['is_approved', 'is_reported'])
                    _record_admin_action(request, 'products.review', review.pk, 'approved' if review.is_approved else 'dismissed', {'is_approved': review.is_approved, 'is_reported': False})
                    messages.success(request, 'Review moderation updated.')
                elif kind == 'toggle_plan':
                    plan = SubscriptionPlan.objects.get(pk=object_id)
                    plan.is_active = not plan.is_active
                    plan.save(update_fields=['is_active', 'updated_at'])
                    _record_admin_action(request, 'payments.subscriptionplan', plan.pk, 'plan_activated' if plan.is_active else 'plan_deactivated', {'is_active': plan.is_active})
                    messages.success(request, f"{plan.name} is now {'active' if plan.is_active else 'inactive'}.")
                elif kind == 'set_subscription_status':
                    subscription = Subscription.objects.select_related('seller', 'plan').get(pk=object_id)
                    new_status = request.POST.get('status')
                    previous = subscription.status
                    if new_status == 'suspended':
                        subscription.status = 'suspended'
                        subscription.save(update_fields=['status', 'updated_at'])
                        subscription.seller.subscription_status = 'suspended'
                        subscription.seller.is_premium = False
                        subscription.seller.save(update_fields=['subscription_status', 'is_premium', 'updated_at'])
                    elif new_status == 'active' and subscription.current_period_end and subscription.current_period_end > timezone.now():
                        subscription.status = 'active'
                        subscription.save(update_fields=['status', 'updated_at'])
                        subscription.seller.subscription_status = 'active'
                        subscription.seller.is_premium = subscription.plan.slug != 'free'
                        subscription.seller.save(update_fields=['subscription_status', 'is_premium', 'updated_at'])
                    else:
                        messages.error(request, 'Restore access only while the current billing or complimentary period is valid.')
                    if subscription.status != previous:
                        SubscriptionEvent.objects.create(subscription=subscription, event_type='admin_status_adjusted', previous_state=previous, new_state=subscription.status, source='admin', metadata={'actor_id': request.user.pk})
                        _record_admin_action(request, 'payments.subscription', subscription.pk, 'status_adjusted', {'status': {'from': previous, 'to': subscription.status}})
                        messages.success(request, f'Subscription status changed to {subscription.get_status_display()}.')
                elif kind == 'toggle_commission_rule':
                    rule = CommissionRule.objects.get(pk=object_id)
                    previous = rule.is_active
                    rule.is_active = not rule.is_active
                    rule.save(update_fields=['is_active', 'updated_at'])
                    _record_admin_action(request, 'payments.commissionrule', rule.pk, 'rule_activated' if rule.is_active else 'rule_deactivated', {'is_active': {'from': previous, 'to': rule.is_active}})
                    messages.success(request, f'Commission rule {"activated" if rule.is_active else "deactivated"}.')
                elif kind == 'moderate_ad_campaign':
                    campaign = AdCampaign.objects.select_related('package', 'placement').get(pk=object_id)
                    decision = request.POST.get('decision')
                    reason = request.POST.get('reason', '').strip()[:500]
                    previous = campaign.status
                    from payments.ad_views import cpc_campaign_can_spend

                    has_campaign_funding = (
                        cpc_campaign_can_spend(campaign)
                        if campaign.pricing_model == AdCampaign.PRICING_CPC
                        else campaign.payments.filter(status='success').exists()
                    )
                    if decision == 'approve':
                        cap = campaign.placement.max_active_campaigns
                        active_count = AdCampaign.objects.filter(placement=campaign.placement, status='approved', scheduled_end__gt=timezone.now()).exclude(pk=campaign.pk).count()
                        if campaign.status != 'pending_review' or not has_campaign_funding or (cap and active_count >= cap):
                            messages.error(request, 'Campaign must be awaiting review with valid funding and placement capacity before approval.')
                        else:
                            campaign.status = 'approved'
                            campaign.approved_at = timezone.now()
                            campaign.reviewed_by = request.user
                            campaign.moderation_reason = reason
                    elif decision == 'reject' and reason:
                        campaign.status = 'rejected'
                        campaign.reviewed_by = request.user
                        campaign.moderation_reason = reason
                        if campaign.payments.filter(status='success').exists():
                            try:
                                from payments.ad_views import request_campaign_refund
                                request_campaign_refund(campaign, reason)
                            except Exception:
                                messages.warning(request, 'Campaign rejected, but refund initiation failed. Review the payment with the provider.')
                            else:
                                messages.info(request, 'Campaign refund requested from the payment provider; final status follows provider confirmation.')
                    elif decision in {'pause', 'suspend'}:
                        campaign.status = 'paused' if decision == 'pause' else 'suspended'
                        campaign.reviewed_by = request.user
                        campaign.moderation_reason = reason
                    elif decision == 'resume' and has_campaign_funding and campaign.scheduled_end and campaign.scheduled_end > timezone.now():
                        campaign.status = 'approved'
                        campaign.reviewed_by = request.user
                        campaign.moderation_reason = reason
                    else:
                        messages.error(request, 'Choose a valid moderation action and provide a reason when rejecting.')
                    if campaign.status != previous:
                        campaign.save(update_fields=['status', 'approved_at', 'reviewed_by', 'moderation_reason', 'updated_at'])
                        AdCampaignEvent.objects.create(campaign=campaign, actor=request.user, event_type=decision, previous_status=previous, new_status=campaign.status, reason=reason)
                        _record_admin_action(request, 'payments.adcampaign', campaign.pk, decision, {'status': {'from': previous, 'to': campaign.status}, 'reason': reason})
                        from accounts.models import notify_user
                        notify_user(campaign.seller.user, f'Campaign {campaign.get_status_display().lower()}', reason or campaign.name, target_url='/dashboard/ads/', kind='payment_success')
                        messages.success(request, f'Campaign {campaign.get_status_display().lower()}.')
                elif kind == 'resolve_deletion_request':
                    profile = UserProfile.objects.select_related('user').get(pk=object_id, account_deletion_requested_at__isnull=False)
                    requested_at = profile.account_deletion_requested_at
                    profile.account_deletion_requested_at = None
                    profile.save(update_fields=['account_deletion_requested_at', 'updated_at'])
                    _record_admin_action(request, 'accounts.userprofile', profile.pk, 'deletion_request_reviewed', {'requested_at': requested_at.isoformat(), 'resolution': 'marked_handled'})
                    messages.success(request, f"Deletion request for @{profile.username_slug} marked as handled.")
                elif kind == 'set_payout_status':
                    payout = SellerPayout.objects.get(pk=object_id)
                    new_status = request.POST.get('status', '')
                    if new_status not in dict(SellerPayout.STATUS_CHOICES):
                        messages.error(request, 'Choose a valid payout status.')
                    elif new_status == 'completed' and not request.POST.get('transfer_reference', '').strip():
                        messages.error(request, 'Enter the transfer reference before marking a payout complete.')
                    else:
                        previous = {'status': payout.status, 'transfer_reference': payout.transfer_reference, 'admin_note': payout.admin_note}
                        payout.status = new_status
                        payout.transfer_reference = request.POST.get('transfer_reference', '').strip()
                        payout.admin_note = request.POST.get('admin_note', '').strip()[:500]
                        payout.completed_at = timezone.now() if new_status == 'completed' else None
                        payout.save(update_fields=['status', 'transfer_reference', 'admin_note', 'completed_at'])
                        _record_admin_action(request, 'payments.sellerpayout', payout.pk, 'status_updated', {
                            key: {'from': previous[key], 'to': getattr(payout, key)}
                            for key in previous if previous[key] != getattr(payout, key)
                        })
                        messages.success(request, f'Payout #{payout.pk} updated to {payout.get_status_display()}.')
                elif kind == 'set_payout_account_status':
                    payout_account = SellerPayoutAccount.objects.get(pk=object_id)
                    new_status = request.POST.get('status', '')
                    if new_status not in dict(SellerPayoutAccount.STATUS_CHOICES):
                        messages.error(request, 'Choose a valid payout account status.')
                    elif new_status == 'verified' and not payout_account.payment_ready:
                        messages.error(request, 'A payout account can only be marked verified after Paystack confirms an active subaccount.')
                    else:
                        old_status = payout_account.status
                        if new_status == 'suspended' and payout_account.subaccount_code:
                            set_account_active(payout_account, False, actor=request.user, reason='Suspended by administrator from Payments & payouts.')
                        else:
                            payout_account.status = new_status
                            if new_status != 'verified':
                                payout_account.is_active = False
                                payout_account.onboarding_status = 'update_required' if payout_account.subaccount_code else payout_account.onboarding_status
                            payout_account.save(update_fields=['status', 'is_active', 'onboarding_status', 'updated_at'])
                        _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'verification_status_updated', {'status': {'from': old_status, 'to': new_status}})
                        messages.success(request, f"@{payout_account.seller.username_slug}'s payout account is now {payout_account.get_status_display().lower()}.")
                elif kind == 'set_subaccount_active':
                    payout_account = SellerPayoutAccount.objects.select_related('seller', 'seller__user').get(pk=object_id)
                    active = request.POST.get('active') == '1'
                    reason = request.POST.get('reason', '').strip()[:500]
                    if not active and not reason:
                        messages.error(request, 'Enter a suspension reason before disabling this subaccount.')
                    elif active and not payout_account.is_verified:
                        messages.error(request, 'Complete seller bank verification before reactivating this account.')
                    else:
                        previous = payout_account.provider_status
                        try:
                            set_account_active(payout_account, active, actor=request.user, reason=reason)
                            _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'subaccount_activated' if active else 'subaccount_suspended', {
                                'provider_status': {'from': previous, 'to': payout_account.provider_status}, 'reason': reason,
                            })
                            notify_user(payout_account.seller.user, 'Paystack receiving account updated', 'Your seller payment account was reactivated.' if active else 'Your seller payment account was suspended. Contact Whosestore support if you need help.', target_url='/dashboard/settings/payments/', kind='payment_success')
                            messages.success(request, f"@{payout_account.seller.username_slug}'s Paystack subaccount is now {'active' if active else 'suspended'}.")
                        except (ValueError, TimeoutError, OSError) as exc:
                            messages.error(request, f'Paystack did not confirm the requested subaccount status change: {exc}')
                elif kind == 'sync_subaccount':
                    payout_account = SellerPayoutAccount.objects.select_related('seller').get(pk=object_id)
                    if not payout_account.subaccount_code:
                        messages.error(request, 'This seller has no Paystack subaccount to synchronize.')
                    else:
                        provider = fetch_subaccount(payout_account.subaccount_code)
                        if str(provider.get('subaccount_code') or '') != payout_account.subaccount_code:
                            raise ValueError('Paystack returned a different subaccount code.')
                        active = provider.get('active') is True or provider.get('active') == 1
                        previous = payout_account.provider_status
                        payout_account.provider_status = 'active' if active else 'inactive'
                        payout_account.subaccount_status = payout_account.provider_status
                        payout_account.is_active = active
                        payout_account.onboarding_status = 'active' if active else 'suspended'
                        payout_account.percentage_charge = Decimal(str(provider.get('percentage_charge', payout_account.percentage_charge)))
                        payout_account.paystack_subaccount_id = int(provider['id']) if str(provider.get('id', '')).isdigit() else payout_account.paystack_subaccount_id
                        payout_account.last_synced_at = timezone.now()
                        payout_account.save(update_fields=['provider_status', 'subaccount_status', 'is_active', 'onboarding_status', 'percentage_charge', 'paystack_subaccount_id', 'last_synced_at', 'updated_at'])
                        _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'subaccount_synchronized', {'provider_status': {'from': previous, 'to': payout_account.provider_status}})
                        messages.success(request, f"Paystack subaccount for @{payout_account.seller.username_slug} synchronized.")
                elif kind == 'sync_seller_settlements':
                    payout_account = SellerPayoutAccount.objects.select_related('seller').get(pk=object_id)
                    count = sync_seller_settlements(payout_account)
                    _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'settlements_synchronized', {'settlements_synced': count})
                    messages.success(request, f'{count} recent Paystack settlement records synchronized for @{payout_account.seller.username_slug}.')
                elif kind == 'retry_subaccount_creation':
                    payout_account = SellerPayoutAccount.objects.select_related('seller').get(pk=object_id)
                    if payout_account.subaccount_code or payout_account.creation_attempts.filter(status__in=['pending', 'uncertain']).exists():
                        messages.error(request, 'This account has a subaccount or an uncertain previous attempt. Reconcile before retrying.')
                    elif not payout_account.account_number_encrypted:
                        messages.error(request, 'The seller must submit and verify bank details before retrying.')
                    else:
                        attempt = create_seller_subaccount(payout_account, actor=request.user)
                        _record_admin_action(request, 'payments.subaccountcreationattempt', attempt.pk, 'creation_retried', {'seller_id': payout_account.seller_id, 'attempt_reference': str(attempt.request_reference)})
                        messages.success(request, f"Paystack subaccount for @{payout_account.seller.username_slug} was created.")
                elif kind in {'approve_payout_onboarding', 'reject_payout_onboarding'}:
                    payout_account = SellerPayoutAccount.objects.select_related('seller', 'seller__user').get(pk=object_id)
                    reason = request.POST.get('reason', '').strip()[:500]
                    if payout_account.onboarding_status != 'admin_review':
                        messages.error(request, 'This seller onboarding is no longer awaiting review.')
                    elif kind == 'reject_payout_onboarding' and not reason:
                        messages.error(request, 'Enter a reason before rejecting the seller onboarding request.')
                    elif kind == 'approve_payout_onboarding':
                        attempt = create_seller_subaccount(payout_account, actor=request.user)
                        _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'onboarding_approved', {'attempt_reference': str(attempt.request_reference) if attempt else None, 'reason': reason})
                        notify_user(payout_account.seller.user, 'Paystack payment account approved', 'Whosestore approved your bank account details and completed Paystack subaccount setup.', target_url='/dashboard/settings/payments/', kind='payout')
                        messages.success(request, f"Paystack account setup for @{payout_account.seller.username_slug} was approved.")
                    else:
                        payout_account.onboarding_status = 'rejected'
                        payout_account.is_active = False
                        payout_account.is_verified = False
                        payout_account.status = 'unverified'
                        payout_account.save(update_fields=['onboarding_status', 'is_active', 'is_verified', 'status', 'updated_at'])
                        from payments.payout_services import record_payout_history
                        record_payout_history(payout_account, request.user, 'onboarding_rejected', reason=reason)
                        _record_admin_action(request, 'payments.sellerpayoutaccount', payout_account.pk, 'onboarding_rejected', {'reason': reason})
                        notify_user(payout_account.seller.user, 'Paystack payment setup needs changes', reason, target_url='/dashboard/settings/payments/', kind='payout')
                        messages.success(request, f"Seller payment onboarding for @{payout_account.seller.username_slug} was rejected.")
                elif kind == 'reconcile_subaccount':
                    payout_account = SellerPayoutAccount.objects.select_related('seller').get(pk=object_id)
                    code = request.POST.get('subaccount_code', '').strip()[:120]
                    if not code:
                        messages.error(request, 'Enter the subaccount code returned by Paystack after checking the provider dashboard.')
                    else:
                        reconciled = reconcile_subaccount_creation(payout_account, code, actor=request.user)
                        _record_admin_action(request, 'payments.sellerpayoutaccount', reconciled.pk, 'uncertain_creation_reconciled', {'subaccount_code': code})
                        messages.success(request, f"Paystack subaccount for @{reconciled.seller.username_slug} reconciled against the verified receiving account.")
                elif kind == 'review_payout_change':
                    change = SellerPayoutChangeRequest.objects.select_related('payout_account', 'payout_account__seller', 'payout_account__seller__user', 'requested_by').get(pk=object_id)
                    decision = request.POST.get('decision', '')
                    reason = request.POST.get('reason', '').strip()[:500]
                    if change.status not in {'pending_review', 'failed'}:
                        messages.error(request, 'This bank-change request is no longer awaiting review.')
                    elif decision == 'reject':
                        if not reason:
                            messages.error(request, 'Enter a reason before rejecting a bank-change request.')
                        else:
                            change.status = 'rejected'
                            change.reviewed_by = request.user
                            change.reviewed_at = timezone.now()
                            change.review_reason = reason
                            change.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_reason'])
                            from payments.payout_services import record_payout_history
                            record_payout_history(change.payout_account, request.user, 'bank_change_rejected', reason=reason, metadata={'change_request_id': change.pk})
                            _record_admin_action(request, 'payments.sellerpayoutchangerequest', change.pk, 'rejected', {'seller_id': change.payout_account.seller_id, 'reason': reason})
                            notify_user(change.requested_by, 'Bank change request reviewed', reason, target_url='/dashboard/settings/payments/', kind='payment_success')
                            messages.success(request, 'Bank-change request rejected; the current Paystack subaccount remains unchanged.')
                    elif decision == 'approve':
                        change.reviewed_by = request.user
                        change.reviewed_at = timezone.now()
                        change.review_reason = reason
                        change.status = 'approved'
                        change.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_reason'])
                        try:
                            updated = apply_bank_change(change, actor=request.user)
                            _record_admin_action(request, 'payments.sellerpayoutchangerequest', change.pk, 'approved_and_applied', {'seller_id': updated.seller_id, 'bank_code': updated.bank_code, 'account_last4': updated.account_number_last4})
                            notify_user(change.requested_by, 'Bank change complete', 'Whosestore updated your verified Paystack receiving account.', target_url='/dashboard/settings/payments/', kind='payment_success')
                            messages.success(request, f"Paystack receiving account for @{updated.seller.username_slug} was updated.")
                        except (ValueError, TimeoutError, OSError) as exc:
                            change.status = 'failed'
                            change.review_reason = f'Provider update requires reconciliation: {exc}'[:500]
                            change.save(update_fields=['status', 'review_reason'])
                            payout_account = change.payout_account
                            payout_account.is_active = False
                            payout_account.onboarding_status = 'update_required'
                            payout_account.save(update_fields=['is_active', 'onboarding_status', 'updated_at'])
                            _record_admin_action(request, 'payments.sellerpayoutchangerequest', change.pk, 'provider_update_failed', {'seller_id': payout_account.seller_id, 'message': str(exc)[:300]})
                            messages.error(request, f'Paystack did not confirm the bank update. New marketplace checkouts are paused until the account is synchronized: {exc}')
                    else:
                        messages.error(request, 'Choose approve or reject for this bank-change request.')
                else:
                    messages.error(request, 'That action is not available.')
            except (User.DoesNotExist, UserProfile.DoesNotExist, Product.DoesNotExist, Review.DoesNotExist, SubscriptionPlan.DoesNotExist, Subscription.DoesNotExist, SellerPayout.DoesNotExist, SellerPayoutAccount.DoesNotExist, SellerPayoutChangeRequest.DoesNotExist, SubaccountCreationAttempt.DoesNotExist, AdCampaign.DoesNotExist, CommissionRule.DoesNotExist):
                messages.error(request, 'The selected record could not be found.')
            except (ValueError, TimeoutError, OSError) as exc:
                messages.error(request, str(exc))
            return redirect(page_url)
    else:
        form = PlatformSettingsForm(instance=settings)
        commission_form = CommissionSettingsForm(instance=commission_settings)

    query = request.GET.get('q', '').strip()
    context = {
        'section': section, 'page_url': page_url, 'query': query,
        'page_title': {
            'overview': 'Overview', 'accounts': 'Accounts & stores',
            'marketplace': 'Marketplace', 'orders': 'Orders & revenue',
            'support': 'Support & moderation', 'settings': 'Platform settings',
            'payments': 'Payments & payouts', 'subaccounts': 'Seller payment accounts', 'subscriptions': 'Subscriptions',
            'ads': 'Sponsored advertising',
            'audit': 'Admin audit log', 'requests': 'Account requests', 'reports': 'Reports & analytics',
            'domains': 'Custom domains', 'rankings': 'Rankings & discovery',
        }[section],
        'platform_settings': settings, 'form': form,
        'commission_settings': commission_settings, 'commission_form': commission_form,
        'commission_rule_form': commission_rule_form,
        'plan_form': plan_form,
        'adjustment_form': adjustment_form,
        'complimentary_form': complimentary_form,
        'nav_items': [
            ('overview', 'Overview', 'custom_platform_admin', 'layout-dashboard'),
            ('accounts', 'Accounts & stores', 'custom_platform_accounts', 'users'),
            ('marketplace', 'Marketplace', 'custom_platform_marketplace', 'store'),
            ('orders', 'Orders & revenue', 'custom_platform_orders', 'receipt'),
            ('support', 'Support & moderation', 'custom_platform_support', 'messages-square'),
            ('settings', 'Platform settings', 'custom_platform_settings', 'settings'),
            ('payments', 'Payments & payouts', 'custom_platform_payments', 'landmark'),
            ('subaccounts', 'Seller payment accounts', 'custom_platform_subaccounts', 'landmark'),
            ('subscriptions', 'Subscriptions', 'custom_platform_subscriptions', 'badge-check'),
            ('ads', 'Sponsored advertising', 'custom_platform_ads', 'megaphone'),
            ('requests', 'Account requests', 'custom_platform_requests', 'user-round-check'),
            ('domains', 'Custom domains', 'custom_platform_domains', 'globe'),
            ('rankings', 'Rankings & discovery', 'custom_platform_rankings', 'trophy'),
            ('docs', 'Documentation', 'docs_admin', 'book-open'),
            ('reports', 'Reports & analytics', 'custom_platform_reports', 'chart-no-axes-combined'),
            ('audit', 'Admin audit log', 'custom_platform_audit', 'history'),
        ],
    }
    if section == 'overview':
        today = timezone.localdate()
        month_start = today.replace(day=1)
        paid_orders = Order.objects.filter(is_paid=True)
        context.update({
            'user_count': User.objects.count(), 'active_users': User.objects.filter(is_active=True).count(),
            'store_count': UserProfile.objects.count(), 'hidden_stores': UserProfile.objects.filter(store_visible=False).count(),
            'paid_subscriptions': Subscription.objects.filter(status__in=Subscription.LIVE_STATUSES).count(),
            'product_count': Product.objects.count(), 'inactive_products': Product.objects.filter(is_active=False).count(),
            'order_count': Order.objects.count(), 'paid_order_count': paid_orders.count(),
            'revenue_by_currency': _order_revenue_by_currency(paid_orders),
            'month_revenue_by_currency': _order_revenue_by_currency(paid_orders.filter(created_at__date__gte=month_start)),
            'conversation_count': Conversation.objects.count(), 'open_handoffs': Conversation.objects.filter(handoff_requested=True).count(),
            'message_count': ChatMessage.objects.count(), 'link_clicks': LinkClick.objects.count(),
            'recent_orders': Order.objects.select_related('product', 'product__profile').order_by('-created_at')[:6],
            'recent_conversations': Conversation.objects.select_related('seller', 'seller__user').order_by('-updated_at')[:6],
            'reported_count': Review.objects.filter(is_reported=True).count(),
            'spark_accounts': _daily_series(User.objects.all(), 'date_joined'),
            'spark_stores': _daily_series(UserProfile.objects.all(), 'created_at'),
            'spark_subscriptions': _daily_series(Subscription.objects.all(), 'created_at'),
            'spark_products': _daily_series(Product.objects.all(), 'created_at'),
            'spark_orders': _daily_series(Order.objects.all(), 'created_at'),
            'spark_conversations': _daily_series(Conversation.objects.all(), 'created_at'),
            'spark_engagement': _daily_series(LinkClick.objects.all(), 'clicked_at'),
            **_earnings_context(request),
        })
        revenue_series, revenue_currency = _daily_revenue_series(paid_orders)
        context.update({'spark_revenue': revenue_series, 'spark_revenue_currency': revenue_currency})
    elif section == 'accounts':
        accounts = User.objects.select_related('profile').order_by('-date_joined')
        stores = UserProfile.objects.select_related('user').annotate(products_total=Count('products', distinct=True), orders_total=Count('products__orders', distinct=True)).order_by('-created_at')
        if query:
            accounts = accounts.filter(Q(username__icontains=query) | Q(email__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query))
            stores = stores.filter(Q(username_slug__icontains=query) | Q(display_name__icontains=query) | Q(user__email__icontains=query))
        context.update({
            'accounts': accounts[:50], 'stores': stores[:50],
            'accounts_total': User.objects.count(),
            'accounts_active': User.objects.filter(is_active=True).count(),
            'stores_total': UserProfile.objects.count(),
            'stores_visible': UserProfile.objects.filter(store_visible=True).count(),
            'spark_accounts': _daily_series(User.objects.all(), 'date_joined'),
            'spark_stores': _daily_series(UserProfile.objects.all(), 'created_at'),
        })
    elif section == 'marketplace':
        products = Product.objects.select_related('profile', 'profile__user').order_by('-created_at')
        if query:
            products = products.filter(Q(title__icontains=query) | Q(profile__username_slug__icontains=query))
        context.update({'products': products[:50], 'reported_reviews': Review.objects.filter(is_reported=True).select_related('product', 'product__profile').order_by('-created_at')[:30]})
    elif section == 'orders':
        orders = Order.objects.select_related('product', 'product__profile').order_by('-created_at')
        paid_orders = Order.objects.filter(is_paid=True)
        context.update({'orders': orders[:50], 'orders_total': Order.objects.count(), 'paid_order_count': paid_orders.count(), 'revenue_by_currency': _order_revenue_by_currency(paid_orders)})
    elif section == 'support':
        context.update({'open_handoffs': Conversation.objects.filter(handoff_requested=True).count(), 'conversations': Conversation.objects.select_related('seller', 'seller__user').order_by('-updated_at')[:50], 'reported_reviews': Review.objects.filter(is_reported=True).select_related('product', 'product__profile').order_by('-created_at')[:30]})
    elif section == 'payments':
        context.update({
            'payment_records': PaystackPayment.objects.select_related('order', 'order__product', 'order__product__profile').order_by('-created_at')[:50],
            'stripe_orders': Order.objects.filter(stripe_session_id__gt='').select_related('product', 'product__profile').order_by('-created_at')[:30],
            'stripe_payment_records': StripePayment.objects.select_related('order', 'order__product', 'order__product__profile').order_by('-created_at')[:50],
            'payouts': SellerPayout.objects.select_related('seller', 'seller__user').order_by('-created_at')[:50],
            'payout_accounts': SellerPayoutAccount.objects.select_related('seller', 'seller__user').order_by('status', 'seller__username_slug')[:50],
            'webhook_errors': PaystackWebhookEvent.objects.filter(processed=False).order_by('-received_at')[:30],
            'ledger_entries': FinancialLedgerEntry.objects.select_related('seller', 'payment').order_by('-created_at')[:30],
            'failed_payments': PaystackPayment.objects.filter(status__in=['failed', 'disputed']).count(),
            'pending_payouts': SellerPayout.objects.filter(status__in=['pending', 'processing']).count(),
            'unprocessed_webhooks': PaystackWebhookEvent.objects.filter(processed=False).count(),
            'subscription_revenue': SubscriptionPayment.objects.filter(status='success').values('currency').annotate(total=Sum('amount')).order_by('currency'),
            'advertising_revenue': AdvertisingPackage.objects.none(),
            'ledger_revenue': FinancialLedgerEntry.objects.filter(kind__in=['commission', 'fee', 'subscription', 'advertising']).values('currency', 'kind').annotate(total=Sum('amount')).order_by('currency', 'kind'),
            'commission_rules': CommissionRule.objects.select_related('seller', 'seller__user').order_by('-is_active', '-priority', '-updated_at'),
        })
        edit_rule_id = request.GET.get('edit_commission_rule')
        if edit_rule_id:
            selected_rule = CommissionRule.objects.filter(pk=edit_rule_id).first()
            if selected_rule:
                context['commission_rule_form'] = CommissionRuleForm(instance=selected_rule)
                context['editing_commission_rule'] = selected_rule
        context['advertising_revenue'] = FinancialLedgerEntry.objects.filter(
            kind='advertising',
        ).values('currency').annotate(total=Sum('amount')).order_by('currency')
    elif section == 'subaccounts':
        payment_accounts = SellerPayoutAccount.objects.select_related('seller', 'seller__user').order_by('onboarding_status', 'seller__username_slug')
        if query:
            payment_accounts = payment_accounts.filter(
                Q(seller__username_slug__icontains=query) | Q(seller__display_name__icontains=query)
                | Q(seller__store_name__icontains=query) | Q(seller__user__email__icontains=query)
                | Q(business_name__icontains=query) | Q(account_name__icontains=query)
                | Q(bank_name__icontains=query) | Q(subaccount_code__icontains=query)
            )
        selected_status = request.GET.get('status', '')
        if selected_status in dict(SellerPayoutAccount.ONBOARDING_STATUS_CHOICES):
            payment_accounts = payment_accounts.filter(onboarding_status=selected_status)
        context.update({
            'payment_accounts_page': Paginator(payment_accounts, 25).get_page(request.GET.get('page')),
            'payment_account_statuses': SellerPayoutAccount.ONBOARDING_STATUS_CHOICES,
            'selected_status': selected_status,
            'pending_change_requests': SellerPayoutChangeRequest.objects.select_related('payout_account', 'payout_account__seller', 'payout_account__seller__user', 'requested_by').filter(status__in=['pending_review', 'failed']).order_by('created_at')[:100],
            'uncertain_attempts': SubaccountCreationAttempt.objects.select_related('payout_account', 'payout_account__seller', 'payout_account__seller__user').filter(status='uncertain').order_by('created_at')[:100],
            'failed_attempts': SubaccountCreationAttempt.objects.select_related('payout_account', 'payout_account__seller').filter(status='failed').order_by('-created_at')[:100],
            'payout_account_history': SellerPayoutAccountHistory.objects.select_related('actor', 'payout_account', 'payout_account__seller').order_by('-created_at')[:100],
            'payment_account_count': SellerPayoutAccount.objects.count(),
            'unconfigured_seller_count': UserProfile.objects.filter(account_type='seller', user__is_active=True).exclude(pk__in=SellerPayoutAccount.objects.values('seller_id')).count(),
            'pending_bank_review_count': SellerPayoutChangeRequest.objects.filter(status='pending_review').count(),
            'uncertain_subaccount_count': SubaccountCreationAttempt.objects.filter(status='uncertain').count(),
            'failed_subaccount_count': SubaccountCreationAttempt.objects.filter(status='failed').count(),
            'verified_bank_count': SellerPayoutAccount.objects.filter(is_verified=True).count(),
            'pending_verification_count': SellerPayoutAccount.objects.filter(onboarding_status__in=['bank_verification_pending', 'bank_verified']).count(),
            'onboarding_review_count': SellerPayoutAccount.objects.filter(onboarding_status='admin_review', subaccount_code='').count(),
            'subaccount_created_count': SellerPayoutAccount.objects.exclude(subaccount_code='').count(),
            'active_subaccount_count': SellerPayoutAccount.objects.filter(
                is_active=True, is_verified=True, onboarding_status='active',
                provider_status='active', subaccount_status='active',
            ).exclude(subaccount_code='').count(),
            'suspended_subaccount_count': SellerPayoutAccount.objects.filter(onboarding_status='suspended').count(),
            'seller_settlements': PaystackSettlement.objects.select_related('payout_account', 'payout_account__seller').order_by('-settlement_date', '-created_at')[:100],
            'settlement_status_counts': PaystackSettlement.objects.values('status').annotate(total=Count('id')).order_by('status'),
        })
    elif section == 'subscriptions':
        subscriptions = Subscription.objects.select_related('seller', 'seller__user', 'plan').order_by('-created_at')
        if query:
            subscriptions = subscriptions.filter(Q(seller__username_slug__icontains=query) | Q(seller__user__email__icontains=query) | Q(plan__name__icontains=query))
        context.update({
            'subscriptions': subscriptions[:50],
            'subscription_payments': SubscriptionPayment.objects.select_related('seller', 'subscription', 'subscription__plan').order_by('-created_at')[:30],
            'plans': SubscriptionPlan.objects.order_by('display_order', 'monthly_price'),
            'subscription_status_counts': Subscription.objects.values('status').annotate(total=Count('id')).order_by('status'),
            'actual_subscription_revenue': SubscriptionPayment.objects.filter(status='success').values('currency').annotate(total=Sum('amount')).order_by('currency'),
            'projected_recurring_revenue': _projected_recurring_revenue(),
        })
        edit_plan_id = request.GET.get('edit_plan')
        if edit_plan_id and request.method != 'POST':
            selected_plan = SubscriptionPlan.objects.filter(pk=edit_plan_id).first()
            if selected_plan:
                context['plan_form'] = SubscriptionPlanForm(instance=selected_plan)
                context['editing_plan'] = selected_plan
    elif section == 'ads':
        context.update({
            'ad_campaigns': AdCampaign.objects.select_related('seller', 'seller__user', 'placement', 'package', 'product').prefetch_related('payments').order_by('-created_at')[:100],
            'ad_packages': AdvertisingPackage.objects.all(),
            'ad_placements': AdvertisingPlacement.objects.all(),
            'ad_package_form': ad_package_form,
            'ad_placement_form': ad_placement_form,
            'ad_revenue': FinancialLedgerEntry.objects.filter(
                kind='advertising',
            ).values('currency').annotate(total=Sum('amount')).order_by('currency'),
            'active_campaign_count': AdCampaign.objects.filter(status='approved', scheduled_end__gt=timezone.now()).count(),
            'pending_campaign_count': AdCampaign.objects.filter(status='pending_review').count(),
        })
        edit_package_id = request.GET.get('edit_package')
        edit_placement_id = request.GET.get('edit_placement')
        if edit_package_id:
            selected_package = AdvertisingPackage.objects.filter(pk=edit_package_id).first()
            if selected_package:
                context['ad_package_form'] = AdvertisingPackageForm(instance=selected_package)
                context['editing_ad_package'] = selected_package
        if edit_placement_id:
            selected_placement = AdvertisingPlacement.objects.filter(pk=edit_placement_id).first()
            if selected_placement:
                context['ad_placement_form'] = AdvertisingPlacementForm(instance=selected_placement)
                context['editing_ad_placement'] = selected_placement
    elif section == 'audit':
        context['audit_events'] = FinancialAuditLog.objects.select_related('actor').order_by('-created_at')[:100]
    elif section == 'requests':
        context['deletion_requests'] = UserProfile.objects.filter(account_deletion_requested_at__isnull=False).select_related('user').order_by('account_deletion_requested_at')[:100]
    elif section == 'reports':
        since = timezone.now() - timedelta(days=30)
        today = timezone.localdate()
        start = today - timedelta(days=13)
        ai_rows = (
            AIUsage.objects.filter(period_start__gte=start)
            .values('period_start')
            .annotate(n=Sum('request_count'), f=Sum('failed_request_count'))
            .order_by('period_start')
        )
        ai_counts = {row['period_start']: row['n'] for row in ai_rows}
        ai_fail_counts = {row['period_start']: row['f'] for row in ai_rows}
        context.update({
            'new_accounts': User.objects.filter(date_joined__gte=since).count(),
            'new_stores': UserProfile.objects.filter(created_at__gte=since).count(),
            'signups_by_day': User.objects.filter(date_joined__gte=since).annotate(day=TruncDate('date_joined')).values('day').annotate(total=Count('id')).order_by('day'),
            'sales_by_currency': _order_revenue_by_currency(Order.objects.filter(is_paid=True)),
            'subscription_revenue_by_currency': SubscriptionPayment.objects.filter(status='success').values('currency').annotate(total=Sum('amount'), payments=Count('id')).order_by('currency'),
            'top_stores': UserProfile.objects.select_related('user').annotate(orders_total=Count('products__orders', filter=Q(products__orders__is_paid=True), distinct=True)).order_by('-orders_total')[:10],
            'ai_usage_summary': AIUsage.objects.filter(period_start__gte=since.date()).aggregate(requests=Sum('request_count'), failures=Sum('failed_request_count'), input_tokens=Sum('input_tokens'), output_tokens=Sum('output_tokens')),
            'spark_new_accounts': _daily_series(User.objects.all(), 'date_joined'),
            'spark_new_stores': _daily_series(UserProfile.objects.all(), 'created_at'),
            'spark_ai_requests': [ai_counts.get(start + timedelta(days=o), 0) for o in range(14)],
            'spark_ai_failures': [ai_fail_counts.get(start + timedelta(days=o), 0) for o in range(14)],
            **_earnings_context(request),
        })
    elif section == 'domains':
        from accounts.models import CustomDomain
        domains = CustomDomain.objects.select_related('profile__user').order_by('-created_at')
        if query:
            domains = domains.filter(Q(domain__icontains=query) | Q(profile__username_slug__icontains=query))
        context['domains'] = domains[:200]
        context['domain_statuses'] = CustomDomain.STATUS_CHOICES
    elif section == 'rankings':
        from discovery.models import (
            RankingBadge, RankingCalculationLog, RankingConfiguration, RankingSnapshot,
        )
        context['ranking_configs'] = RankingConfiguration.objects.all()
        context['ranking_log'] = RankingCalculationLog.objects.first()
        context['top100_products'] = RankingSnapshot.objects.filter(
            entity_type='product', scope='global', period='all', is_published=True,
        ).order_by('position')[:10]
        context['top100_stores'] = RankingSnapshot.objects.filter(
            entity_type='store', scope='global', period='all', is_published=True,
        ).order_by('position')[:10]
        context['badge_counts'] = {
            b[0]: RankingBadge.objects.filter(badge_type=b[0], is_current=True).count()
            for b in RankingBadge.BADGE_CHOICES
        }
    return render(request, 'accounts/platform_admin.html', context)
from datetime import timedelta
