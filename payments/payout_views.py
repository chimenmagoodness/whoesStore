from decimal import Decimal
from datetime import timedelta
import csv
import re
import urllib.error
from difflib import SequenceMatcher
from cryptography.fernet import InvalidToken
from django import forms
from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.contrib import messages
from django.core.cache import cache
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST
from accounts.access import seller_required
from accounts.models import notify_user
from .models import (
    CommissionSettings, SellerPayoutAccount, SellerPayout, FinancialLedgerEntry, PaystackPayment, PaystackSettlement,
    SellerPayoutChangeRequest,
)
from .models import StripePayment
from .paystack import list_banks, resolve_bank_account
from .payout_services import create_seller_subaccount, enabled_markets, record_payout_history


class SellerPayoutOnboardingForm(forms.Form):
    BUSINESS_TYPES = [('individual', 'Sole proprietor / individual'), ('registered_business', 'Registered business'), ('nonprofit', 'Nonprofit / other')]
    business_name = forms.CharField(max_length=120, label='Business or store name')
    legal_business_name = forms.CharField(max_length=160, required=False, label='Legal recipient name (optional)')
    business_type = forms.ChoiceField(required=False, choices=[('', 'Choose if applicable'), *BUSINESS_TYPES])
    country_code = forms.ChoiceField(label='Settlement country')
    currency = forms.ChoiceField(label='Settlement currency')
    contact_name = forms.CharField(max_length=120, label='Contact name')
    contact_email = forms.EmailField(label='Contact email')
    contact_phone = forms.CharField(max_length=40, required=False, label='Contact phone')
    bank_code = forms.ChoiceField(label='Bank')
    account_number = forms.CharField(max_length=20, min_length=6, label='Bank account number', widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'off'}))

    def __init__(self, *args, markets, banks, profile, account=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.markets = markets
        self.fields['country_code'].choices = [('', 'Select country')] + [(code, item['name']) for code, item in markets.items()]
        currencies = sorted({item['currency'] for item in markets.values()})
        self.fields['currency'].choices = [('', 'Select currency')] + [(value, value) for value in currencies]
        self.fields['bank_code'].choices = [('', 'Choose a bank')] + [
            (str(item.get('code', '')), str(item.get('name', 'Bank')))
            for item in banks if isinstance(item, dict) and item.get('code') and item.get('name')
        ]
        for field in self.fields.values():
            css = 'mt-1 block w-full rounded-xl border border-yellow-200 bg-white px-3 py-2.5 text-sm text-gray-900'
            field.widget.attrs['class'] = css
        if account:
            initial = {
                'business_name': account.business_name,
                'legal_business_name': account.legal_business_name,
                'business_type': account.business_type,
                'country_code': account.country_code,
                'currency': account.currency,
                'contact_name': account.contact_name,
                'contact_email': account.contact_email,
                'contact_phone': account.contact_phone,
                'bank_code': account.bank_code,
            }
        else:
            default_market = next((code for code, item in markets.items() if item['currency'] == profile.store_currency), next(iter(markets), ''))
            initial = {
                'business_name': profile.store_name or profile.display_name or profile.username_slug,
                'country_code': default_market,
                'currency': markets.get(default_market, {}).get('currency', ''),
                'contact_name': profile.display_name or profile.user.get_full_name() or profile.user.username,
                'contact_email': profile.store_contact_email or profile.user.email,
                'contact_phone': profile.store_phone,
                'bank_code': account.bank_code if account else '',
            }
        for key, value in initial.items():
            if value and not self.is_bound:
                self.fields[key].initial = value

    def clean_account_number(self):
        value = self.cleaned_data['account_number'].strip()
        if not value.isdigit():
            raise forms.ValidationError('Enter numbers only for the account number.')
        return value

    def clean(self):
        cleaned = super().clean()
        country = cleaned.get('country_code')
        currency = cleaned.get('currency')
        market = self.markets.get(country)
        if not market or market['currency'] != currency:
            self.add_error('currency', 'Choose a country and currency enabled by Whosestore.')
        if not cleaned.get('business_name', '').strip():
            self.add_error('business_name', 'Enter your actual store or business name.')
        return cleaned


def _is_obvious_account_name_mismatch(legal_name, resolved_name):
    ignored = {'ltd', 'limited', 'llc', 'inc', 'incorporated', 'plc', 'company', 'co'}
    legal = [word for word in re.findall(r'[a-z0-9]+', legal_name.casefold()) if word not in ignored]
    resolved = [word for word in re.findall(r'[a-z0-9]+', resolved_name.casefold()) if word not in ignored]
    if not legal or not resolved:
        return True
    overlap = len(set(legal) & set(resolved)) / max(1, min(len(set(legal)), len(set(resolved))))
    similarity = SequenceMatcher(None, ' '.join(legal), ' '.join(resolved)).ratio()
    return overlap < 0.5 and similarity < 0.55


def _fernet():
    from cryptography.fernet import Fernet
    key = getattr(settings, 'PAYSTACK_ENCRYPTION_KEY', '')
    if not key:
        raise ValueError('PAYSTACK_ENCRYPTION_KEY is required for payout account storage.')
    return Fernet(key.encode())


def encrypt_account_number(value):
    return _fernet().encrypt(value.encode()).decode()


def decrypt_account_number(value):
    return _fernet().decrypt(value.encode()).decode()


def _financial_period(queryset, request):
    period = request.GET.get('period', '30d')
    today = timezone.localdate()
    if period == 'today':
        queryset = queryset.filter(created_at__date=today)
    elif period == '7d':
        queryset = queryset.filter(created_at__date__gte=today - timedelta(days=6))
    elif period == 'month':
        queryset = queryset.filter(created_at__year=today.year, created_at__month=today.month)
    elif period == 'custom':
        date_from, date_to = parse_date(request.GET.get('from', '')), parse_date(request.GET.get('to', ''))
        if date_from:
            queryset = queryset.filter(created_at__date__gte=date_from)
        if date_to:
            queryset = queryset.filter(created_at__date__lte=date_to)
    else:
        period = '30d'
        queryset = queryset.filter(created_at__date__gte=today - timedelta(days=29))
    return queryset, period


@seller_required
def payout_settings_view(request):
    profile = request.user.profile
    account = SellerPayoutAccount.objects.filter(seller=profile).first()
    commission_config = CommissionSettings.current()
    markets = enabled_markets(commission_config)
    default_country = account.country_code if account else next((code for code, market in markets.items() if market['currency'] == profile.store_currency), next(iter(markets), ''))
    selected_country = request.POST.get('country_code', default_country) if request.method == 'POST' else request.GET.get('country', default_country)
    selected_currency = request.POST.get('currency', markets.get(selected_country, {}).get('currency', '')) if request.method == 'POST' else request.GET.get('currency', markets.get(selected_country, {}).get('currency', ''))
    selected_market = markets.get(selected_country)
    banks = []
    bank_load_error = ''
    form = None
    if selected_market and selected_market['currency'] == selected_currency:
        try:
            banks = list_banks(selected_currency, country=selected_market['api_country'], refresh=request.GET.get('refresh_banks') == '1')
        except (ValueError, urllib.error.URLError, TimeoutError) as exc:
            bank_load_error = str(exc)
    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'resolve':
            bound_form = SellerPayoutOnboardingForm(
                request.POST, markets=markets, banks=banks, profile=profile, account=account,
            )
            if not selected_market or selected_market['currency'] != selected_currency:
                bound_form.add_error('country_code', 'That Paystack settlement market is not enabled for this platform.')
            attempts_key = f'payout-resolve:{profile.pk}'
            attempts = cache.get(attempts_key, 0)
            if attempts >= 10:
                bound_form.add_error(None, 'Too many account-resolution attempts. Try again later.')
            if bank_load_error:
                bound_form.add_error(None, f'Could not load banks from Paystack: {bank_load_error}')
            if bound_form.is_valid():
                try:
                    cache.set(attempts_key, attempts + 1, 3600)
                    details = bound_form.cleaned_data
                    account_number = details['account_number']
                    resolved = resolve_bank_account(account_number, details['bank_code'])
                    account_name = (resolved.get('account_name') or '').strip()
                    if not account_name:
                        raise ValueError('Paystack did not return a verified account name.')
                    account, created = SellerPayoutAccount.objects.get_or_create(seller=profile, defaults={'bank_code': details['bank_code']})
                    if account.subaccount_code and account.currency != details['currency']:
                        raise ValueError('An existing Paystack subaccount cannot change settlement currency. Contact Whosestore support to review a supported migration.')
                    descriptive_fields = {
                        'business_name': details['business_name'].strip(),
                        'legal_business_name': details['legal_business_name'].strip(),
                        'business_type': details['business_type'],
                        'country_code': details['country_code'],
                        'currency': details['currency'],
                        'contact_name': details['contact_name'].strip(),
                        'contact_email': details['contact_email'].strip(),
                        'contact_phone': details['contact_phone'].strip(),
                    }
                    if account.subaccount_code:
                        if account.country_code != details['country_code']:
                            raise ValueError('An existing Paystack subaccount cannot change settlement country through seller self-service. Contact Whosestore support.')
                        change = SellerPayoutChangeRequest.objects.create(
                            payout_account=account, requested_by=request.user,
                            bank_code=details['bank_code'], bank_name=resolved.get('bank_name', ''),
                            currency=details['currency'], account_number_encrypted=encrypt_account_number(account_number),
                            account_number_last4=account_number[-4:], resolved_account_name=account_name,
                            status='awaiting_confirmation',
                        )
                        request.session['resolved_payout_change_id'] = change.pk
                        request.session.pop('resolved_payout_account', None)
                    else:
                        old_values = {
                            'bank_code': account.bank_code if not created else '',
                            'bank_name': account.bank_name if not created else '',
                            'account_number_last4': account.account_number_last4 if not created else '',
                            'subaccount_code': account.subaccount_code,
                        }
                        for field, value in descriptive_fields.items():
                            setattr(account, field, value)
                        account.bank_code = details['bank_code']
                        account.bank_name = resolved.get('bank_name', '')
                        account.account_name = account_name
                        account.account_number_encrypted = encrypt_account_number(account_number)
                        account.account_number_last4 = account_number[-4:]
                        account.status = 'unverified'
                        account.onboarding_status = 'bank_verified'
                        account.provider_status = 'unknown'
                        account.subaccount_status = 'pending_confirmation'
                        account.is_active = False
                        account.is_verified = False
                        account.save()
                        record_payout_history(account, request.user, 'bank_account_resolved', old=old_values, new={
                            'bank_code': account.bank_code, 'bank_name': account.bank_name,
                            'account_number_last4': account.account_number_last4,
                        })
                        request.session['resolved_payout_account'] = {
                            'account_id': account.pk, 'bank_code': account.bank_code,
                            'number_last4': account.account_number_last4, 'name': account_name,
                        }
                        request.session.pop('resolved_payout_change_id', None)
                    request.session.set_expiry(900)
                    messages.success(request, 'Paystack resolved the account name. Confirm the details to continue.')
                    return redirect('payout_settings')
                except (ValueError, urllib.error.URLError, TimeoutError) as exc:
                    messages.error(request, f'Could not resolve bank account: {exc}')
            else:
                form = bound_form
                messages.error(request, 'Review the account details and correct the fields highlighted below.')
        if action == 'confirm_change':
            change_id = request.session.get('resolved_payout_change_id')
            change = SellerPayoutChangeRequest.objects.filter(pk=change_id, payout_account__seller=profile, requested_by=request.user, status='awaiting_confirmation').first() if change_id else None
            if not change:
                messages.error(request, 'Resolve and confirm the new bank details again.')
                return redirect('payout_settings')
            change.status = 'pending_review'
            change.save(update_fields=['status'])
            record_payout_history(change.payout_account, request.user, 'bank_change_requested', new={
                'bank_code': change.bank_code, 'bank_name': change.bank_name,
                'account_number_last4': change.account_number_last4,
                'subaccount_code': change.payout_account.subaccount_code,
            }, metadata={'change_request_id': change.pk})
            request.session.pop('resolved_payout_change_id', None)
            messages.success(request, 'Your new account is verified and has been sent for Whosestore administrator review. Your current Paystack account remains in place until the change is approved.')
            return redirect('payout_settings')
        if action == 'confirm':
            pending = request.session.get('resolved_payout_account', {})
            account_id = pending.get('account_id') or (account.pk if account and account.onboarding_status == 'bank_verified' else None)
            account = SellerPayoutAccount.objects.filter(pk=account_id, seller=profile, onboarding_status='bank_verified').first() if account_id else None
            pending_mismatch = pending and account and (
                pending.get('number_last4') != account.account_number_last4
                or pending.get('bank_code') != account.bank_code
                or pending.get('name') != account.account_name
            )
            if not account or pending_mismatch:
                messages.error(request, 'Resolve and confirm the bank account details again.')
                return redirect('payout_settings')
            if account.legal_business_name and _is_obvious_account_name_mismatch(account.legal_business_name, account.account_name):
                account.onboarding_status = 'admin_review'
                account.subaccount_status = 'review_required'
                account.save(update_fields=['onboarding_status', 'subaccount_status', 'updated_at'])
                record_payout_history(account, request.user, 'account_name_mismatch_review', reason='Resolved bank account name differs materially from the seller-provided legal business name.')
                request.session.pop('resolved_payout_account', None)
                messages.info(request, 'The resolved bank name differs from the legal recipient name you entered. Whosestore will review it before creating a Paystack subaccount.')
                return redirect('payout_settings')
            try:
                create_seller_subaccount(account, actor=request.user)
                request.session.pop('resolved_payout_account', None)
                notify_user(request.user, 'Paystack payment account active', 'Your Whosestore receiving account is ready for eligible marketplace split payments.', target_url='/dashboard/settings/payments/', kind='payment_success')
                messages.success(request, 'Paystack created and verified your seller subaccount. Your account is ready for supported split payments.')
            except (ValueError, urllib.error.URLError, TimeoutError, InvalidToken) as exc:
                notify_user(request.user, 'Paystack payment account needs attention', 'We could not complete your receiving account setup. Review the payment settings page for the next step.', target_url='/dashboard/settings/payments/', kind='payment_success')
                messages.error(request, f'Paystack setup needs attention: {exc}')
            return redirect('payout_settings')
        if action == 'cancel_resolution':
            change_id = request.session.pop('resolved_payout_change_id', None)
            if change_id:
                SellerPayoutChangeRequest.objects.filter(pk=change_id, payout_account__seller=profile, status='awaiting_confirmation').update(status='rejected', review_reason='Seller cancelled before confirmation.')
            initial_account_id = request.session.get('resolved_payout_account', {}).get('account_id')
            if initial_account_id:
                SellerPayoutAccount.objects.filter(pk=initial_account_id, seller=profile, onboarding_status='bank_verified').update(onboarding_status='not_configured', subaccount_status='not_created')
            request.session.pop('resolved_payout_account', None)
            messages.info(request, 'The pending bank confirmation was cancelled.')
            return redirect('payout_settings')
    banks = []
    if selected_market and selected_market['currency'] == selected_currency:
        try:
            banks = list_banks(selected_currency, country=selected_market['api_country'], refresh=request.GET.get('refresh_banks') == '1')
        except (ValueError, urllib.error.URLError, TimeoutError) as exc:
            bank_load_error = str(exc)
    form = form or SellerPayoutOnboardingForm(markets=markets, banks=banks, profile=profile, account=account)
    resolved_account = request.session.get('resolved_payout_account')
    if not resolved_account and account and account.onboarding_status == 'bank_verified':
        resolved_account = {
            'account_id': account.pk, 'bank_code': account.bank_code,
            'bank_name': account.bank_name, 'number_last4': account.account_number_last4,
            'name': account.account_name,
        }
    pending_change_id = request.session.get('resolved_payout_change_id')
    pending_change = SellerPayoutChangeRequest.objects.filter(pk=pending_change_id, payout_account__seller=profile, requested_by=request.user, status='awaiting_confirmation').first() if pending_change_id else None
    if not resolved_account and not pending_change and account and account.onboarding_status in {'not_configured', 'bank_verification_pending'}:
        account.onboarding_status = 'not_configured'
    latest_attempt = account.creation_attempts.first() if account else None
    paystack_rows, period = _financial_period(
        PaystackPayment.objects.filter(order__product__profile=profile).select_related('order', 'order__product', 'settlement'), request,
    )
    stripe_rows, _period = _financial_period(
        StripePayment.objects.filter(order__product__profile=profile).select_related('order', 'order__product'), request,
    )
    transactions = sorted([*paystack_rows[:100], *stripe_rows[:100]], key=lambda item: item.created_at, reverse=True)[:100]
    currency_totals = {}
    for queryset in (paystack_rows, stripe_rows):
        grouped = queryset.filter(status__in=['success', 'partially_refunded', 'refunded', 'disputed']).values('currency').annotate(
            gross=Sum('gross_amount'), commission=Sum('platform_commission'), seller_earnings=Sum('seller_amount'),
            processing_fees=Sum('processing_fee'), refunds=Sum('refunded_amount'),
        )
        for values in grouped:
            row = currency_totals.setdefault(values['currency'], {
                'currency': values['currency'], 'gross': Decimal('0'), 'commission': Decimal('0'),
                'seller_earnings': Decimal('0'), 'processing_fees': Decimal('0'), 'refunds': Decimal('0'),
            })
            for key in ('gross', 'commission', 'seller_earnings', 'processing_fees', 'refunds'):
                row[key] += values[key] or Decimal('0')
    earnings_by_currency = [currency_totals[currency] for currency in sorted(currency_totals)]
    completed_payouts = SellerPayout.objects.filter(seller=profile, status='completed').values('currency').annotate(total=Sum('amount'))
    context = {
        'profile': profile, 'account': account, 'form': form, 'markets': markets,
        'commission_config': commission_config,
        'banks': banks, 'bank_load_error': bank_load_error,
        'resolved_account': resolved_account, 'pending_change': pending_change,
        'change_requests': account.change_requests.all()[:10] if account else [],
        'latest_attempt': latest_attempt,
        'banks': banks if isinstance(banks, list) else [], 'payments': transactions,
        'earnings_by_currency': earnings_by_currency,
        'completed_payouts': completed_payouts,
        'period': period,
        'date_from': request.GET.get('from', ''), 'date_to': request.GET.get('to', ''),
        'available_balance': Decimal('0.00'),
        'refund_count': sum(queryset.filter(status__in=['refunded', 'partially_refunded']).count() for queryset in (paystack_rows, stripe_rows)),
        'payouts_suspended': CommissionSettings.current().payouts_suspended,
        'payouts': SellerPayout.objects.filter(seller=profile)[:50],
        'settlements': PaystackSettlement.objects.filter(payout_account=account).order_by('-settlement_date', '-created_at')[:50] if account else [],
    }
    return render(request, 'accounts/payout_settings.html', context)


@seller_required
def export_financial_transactions_view(request):
    profile = request.user.profile
    paystack_rows, _period = _financial_period(PaystackPayment.objects.filter(order__product__profile=profile).select_related('order', 'order__product', 'settlement'), request)
    stripe_rows, _period = _financial_period(StripePayment.objects.filter(order__product__profile=profile).select_related('order', 'order__product'), request)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="whosestore-financial-transactions.csv"'
    writer = csv.writer(response)
    writer.writerow(['Reference', 'Order', 'Product', 'Buyer email', 'Gross amount', 'Currency', 'Commission', 'Processing fee', 'Seller earnings', 'Payment status', 'Settlement status', 'Created at'])
    rows = sorted([*paystack_rows[:10000], *stripe_rows[:10000]], key=lambda item: item.created_at, reverse=True)[:10000]
    for payment in rows:
        settlement_status = 'Not settled'
        if isinstance(payment, PaystackPayment):
            if payment.settlement_id:
                settlement_status = payment.settlement.get_status_display()
            elif payment.status in {'success', 'partially_refunded', 'refunded', 'disputed'}:
                settlement_status = 'Awaiting provider settlement confirmation'
        writer.writerow([payment.reference, payment.order_id, payment.order.product.title, payment.order.buyer_email,
                         payment.gross_amount, payment.currency, payment.platform_commission, payment.processing_fee,
                         payment.seller_amount, payment.status, settlement_status, payment.created_at.isoformat()])
    return response


@seller_required
def seller_payment_detail_view(request, reference):
    payment = PaystackPayment.objects.filter(reference=reference, order__product__profile=request.user.profile).select_related('order', 'order__product').first()
    is_paystack = payment is not None
    if payment is None:
        payment = get_object_or_404(StripePayment.objects.filter(reference=reference, order__product__profile=request.user.profile).select_related('order', 'order__product'), reference=reference)
    entries = FinancialLedgerEntry.objects.filter(payment=payment) if is_paystack else FinancialLedgerEntry.objects.filter(stripe_payment=payment)
    entries = entries.order_by('created_at')
    return render(request, 'payments/seller_payment_detail.html', {'payment': payment, 'entries': entries})


@seller_required
def paystack_bank_list_view(request):
    if not settings.PAYSTACK_SECRET_KEY:
        return HttpResponse(status=503)
    config = CommissionSettings.current()
    markets = enabled_markets(config)
    country = request.GET.get('country', '').upper()
    currency = request.GET.get('currency', '').upper()
    market = markets.get(country)
    if not market or market['currency'] != currency:
        return HttpResponse(status=400)
    try:
        data = list_banks(currency, country=market['api_country'], refresh=request.GET.get('refresh') == '1')
    except (urllib.error.URLError, TimeoutError, ValueError):
        return HttpResponse(status=503)
    from django.http import JsonResponse
    return JsonResponse({'banks': data if isinstance(data, list) else []})

@seller_required
@require_POST
def request_payout_view(request):
    profile = request.user.profile
    config = CommissionSettings.current()
    if config.payouts_suspended:
        messages.error(request, 'Payouts are suspended pending settlement and compliance approval.')
        return redirect('payout_settings')
    messages.error(request, 'Automated transfers are not enabled. Seller payouts must be processed through the approved administrator workflow.')
    return redirect('payout_settings')
