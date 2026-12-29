from django.shortcuts import get_object_or_404, render, redirect
from django.views.decorators.clickjacking import xframe_options_exempt
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.sessions.models import Session
from django.http import JsonResponse, Http404
from django.utils import timezone
from datetime import timedelta
from django.db.models import Sum, Count, Q, Avg, F
from django.db.models.functions import TruncDate
import logging
import json
import smtplib
from decimal import Decimal, ROUND_HALF_UP
from .forms import (
    AccountDeletionRequestForm,
    AccountSettingsForm,
    NotificationPreferencesForm,
    RegisterForm,
    ProfileEditForm,
    StyledPasswordChangeForm,
)
from .models import PlatformSettings, UserProfile
from whosestore.email_backend import ResendEmailError
from links.models import Link, LinkClick
from products.models import OrderItem, Product, ProductBookmark, Order, Review, Testimonial


logger = logging.getLogger(__name__)


def get_portal_url(user):
    """Determine the right portal URL based on authenticated user's account type."""
    from django.urls import reverse
    if not user.is_authenticated:
        return reverse('home')
    if user.is_superuser:
        return reverse('platform_admin')
    profile = getattr(user, 'profile', None)
    if profile and profile.account_type == 'buyer':
        return reverse('buyer_dashboard')
    return reverse('dashboard')


def _youtube_embed_url(url):
    """Normalize a YouTube watch/short/share URL into an embeddable URL."""
    if not url:
        return url
    from urllib.parse import urlparse, parse_qs
    try:
        parsed = urlparse(url)
    except Exception:
        return url
    host = (parsed.netloc or '').lower()
    if host.endswith('youtu.be'):
        video_id = parsed.path.lstrip('/').split('/')[0]
        return f'https://www.youtube.com/embed/{video_id}' if video_id else url
    if 'youtube.com' in host or host.endswith('youtube-nocookie.com'):
        video_id = parse_qs(parsed.query).get('v', [None])[0]
        if video_id:
            return f'https://www.youtube.com/embed/{video_id}'
        parts = [p for p in parsed.path.split('/') if p]
        if len(parts) >= 2 and parts[0] in {'embed', 'shorts', 'live'}:
            return f'https://www.youtube.com/embed/{parts[1]}'
    return url


def home_view(request):
    try:
        from payments.ad_views import expire_ad_campaigns
        expire_ad_campaigns()
    except Exception:
        pass
    """Landing page."""
    platform = PlatformSettings.current()
    from .feature_views import resolve_custom_domain
    if resolve_custom_domain(request):
        return public_profile_view(request, '')
    if platform.maintenance_mode and not (request.user.is_authenticated and request.user.is_superuser):
        return render(request, 'accounts/maintenance.html', status=503)
    # Centralized discovery ranking: first five eligible promoted (sponsored/
    # featured) listings ranked by performance, then organic performance ranking.
    from discovery.discovery_service import home_products, home_stores
    featured_products = home_products(limit=50)
    featured_stores = home_stores(limit=50)
    from payments.ad_views import _campaign_live_queryset
    sponsored_campaigns = list(_campaign_live_queryset().filter(placement__slug='homepage').order_by('-approved_at', '-created_at')[:8])
    bookmarked_product_ids = set()
    if request.user.is_authenticated:
        product_ids = {product.pk for product in featured_products}
        product_ids.update(
            campaign.product_id
            for campaign in sponsored_campaigns
            if campaign.product_id
        )
        bookmarked_product_ids = set(
            ProductBookmark.objects.filter(
                user=request.user,
                product_id__in=product_ids,
            ).values_list('product_id', flat=True)
        )
    testimonials = Testimonial.objects.filter(
        is_public=True,
        profile__store_visible=True,
        profile__user__is_active=True,
    ).select_related('profile').order_by('display_order', '-created_at')[:6]
    from products.testimonials import get_home_testimonials
    seller_testimonials, buyer_reviews = get_home_testimonials()
    from payments.models import SubscriptionPlan
    creator_plan = SubscriptionPlan.objects.filter(slug='pro', is_active=True).first()
    currency = creator_plan.currency.upper() if creator_plan else settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
    monthly_amount = int(
        creator_plan.monthly_price * (Decimal('1') if currency in {'JPY', 'KRW'} else Decimal('100'))
    ) if creator_plan else 0
    yearly_amount = int(
        creator_plan.annual_price * (Decimal('1') if currency in {'JPY', 'KRW'} else Decimal('100'))
    ) if creator_plan else 0
    billing_configured = bool(
        creator_plan
        and settings.PAYSTACK_SECRET_KEY
        and currency == settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
    )
    from discovery.badge_service import attach_badges

    featured_products = list(home_products(limit=50))
    featured_stores = list(home_stores(limit=50))
    attach_badges('product', featured_products)
    attach_badges('store', featured_stores)
    
    return render(request, 'home.html', {
        'featured_products': featured_products,
        'bookmarked_product_ids': bookmarked_product_ids,
        'featured_stores': featured_stores,
        'sponsored_campaigns': sponsored_campaigns,
        'public_testimonials': testimonials,
        'seller_testimonials': seller_testimonials,
        'buyer_reviews': buyer_reviews,
        'monthly_intro_price': _subscription_price(monthly_amount, currency),
        'yearly_intro_price': _subscription_price(yearly_amount, currency),
        'monthly_plan_configured': bool(billing_configured and monthly_amount > 0),
        'yearly_plan_configured': bool(billing_configured and yearly_amount > 0),
        'sponsored_products': featured_products,  # backward compatibility alias
        'sponsored_stores': featured_stores,      # backward compatibility alias
        'platform': platform,
        'home_video_url': _youtube_embed_url(platform.home_video_url),
    })


def send_verification_email(request, user):
    """Generate verification token and send verification email using Resend / Django email backend."""
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from django.urls import reverse
    from .models import notify_user

    verification_path = reverse('verify_email', kwargs={
        'uidb64': urlsafe_base64_encode(force_bytes(user.pk)),
        'token': default_token_generator.make_token(user),
    })
    verify_url = request.build_absolute_uri(verification_path)
    html_body = f"""<!DOCTYPE html>
<html>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background-color: #fefce8; margin: 0; padding: 24px; color: #1f2937;">
  <div style="max-width: 520px; margin: 0 auto; background: #ffffff; border-radius: 16px; border: 1px solid #fef08a; padding: 32px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);">
    <div style="font-size: 20px; font-weight: 800; color: #111827; margin-bottom: 20px;">🛍️ Whosestore</div>
    <h2 style="margin-top: 0; font-size: 20px; font-weight: 800; color: #111827;">Verify your email address</h2>
    <p>Hi <strong>{user.username}</strong>,</p>
    <p>Thank you for creating an account on Whosestore! Please confirm your email address to activate your store and bio link.</p>
    <div style="text-align: center; margin: 28px 0;">
      <a href="{verify_url}" style="background-color: #facc15; color: #000000; font-weight: 700; font-size: 14px; text-decoration: none; padding: 12px 28px; border-radius: 12px; display: inline-block;">Verify Email Address &rarr;</a>
    </div>
    <p style="font-size: 12px; color: #6b7280;">If the button doesn't work, copy and paste this link into your browser:<br><a href="{verify_url}" style="color: #b45309; word-break: break-all;">{verify_url}</a></p>
    <div style="margin-top: 24px; border-top: 1px solid #f3f4f6; padding-top: 16px; font-size: 11px; color: #9ca3af;">
      If you did not sign up for Whosestore, you can safely disregard this message.
    </div>
  </div>
</body>
</html>"""
    notify_user(
        user,
        'Verify your email',
        f'Use this link to verify your Whosestore account: {verify_url}',
        target_url=verification_path,
        kind='account',
        email=True,
        html_body=html_body,
        fail_silently=False,
    )
    return verify_url


def _try_send_verification_email(request, user):
    try:
        send_verification_email(request, user)
    except ResendEmailError as error:
        logger.warning('Could not send verification email: %s', error)
        return str(error)
    except (OSError, smtplib.SMTPException):
        logger.exception('Could not send verification email.')
        return 'The email service could not be reached. Please try again later.'
    return ''


def register_view(request):
    """User registration."""
    if not PlatformSettings.current().registrations_enabled:
        messages.error(request, 'New account registrations are temporarily disabled.')
        return redirect('home')
    if request.user.is_authenticated:
        return redirect(get_portal_url(request.user))

    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.is_active = False
            user.save()
            account_type = form.cleaned_data.get('account_type') or 'seller'
            if hasattr(user, 'profile'):
                user.profile.account_type = account_type
                if account_type == 'professional':
                    user.profile.profile_type = 'portfolio'
                    user.profile.save(update_fields=['account_type', 'profile_type'])
                else:
                    user.profile.save(update_fields=['account_type'])
            delivery_error = _try_send_verification_email(request, user)
            if delivery_error:
                return render(
                    request,
                    'accounts/resend_verification.html',
                    {
                        'email': user.email,
                        'delivery_error': (
                            'Your account was created, but we were unable to send the verification email. '
                            f'{delivery_error}'
                        ),
                    },
                )
            messages.success(request, 'Check your email to verify your account before logging in.')
            return redirect('login')
        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = RegisterForm()

    return render(request, 'accounts/register.html', {'form': form})


def resend_verification_view(request):
    """Allow users to request a fresh email verification link."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        identifier = request.POST.get('email', '').strip().lower()
        if not identifier:
            messages.error(request, 'Please enter your email or username.')
            return render(request, 'accounts/resend_verification.html', {'email': identifier})

        from django.db.models import Q
        user = User.objects.filter(Q(email__iexact=identifier) | Q(username__iexact=identifier)).first()
        if user:
            if user.is_active:
                messages.info(request, 'This account is already verified! You can log in directly.')
                return redirect('login')
            delivery_error = _try_send_verification_email(request, user)
            if delivery_error:
                return render(
                    request,
                    'accounts/resend_verification.html',
                    {
                        'email': identifier,
                        'delivery_error': f'We were unable to send the verification email. {delivery_error}',
                    },
                )
            messages.success(request, f'A fresh verification link has been sent to {user.email}. Please check your inbox.')
            return redirect('login')
        else:
            # Privacy safe message to avoid email enumeration
            messages.success(request, 'If an unverified account exists with that email, a new verification link has been sent.')
            return redirect('login')

    return render(request, 'accounts/resend_verification.html', {'email': ''})


def login_view(request):
    """User login with account-type aware routing."""
    if request.user.is_authenticated:
        return redirect(get_portal_url(request.user))

    unverified_email = None
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            next_url = request.GET.get('next')
            if not next_url or next_url in ('dashboard', '/dashboard/', 'home', '/', ''):
                next_url = get_portal_url(user)
            messages.success(request, f"Welcome back, @{user.profile.username_slug}!")
            return redirect(next_url)
        else:
            username = request.POST.get('username', '').strip()
            from django.db.models import Q
            inactive_user = User.objects.filter(
                Q(username__iexact=username) | Q(email__iexact=username),
                is_active=False,
            ).first()
            if inactive_user and inactive_user.check_password(request.POST.get('password', '')):
                unverified_email = inactive_user.email
                from django.utils.safestring import mark_safe
                from django.urls import reverse
                resend_url = reverse('resend_verification')
                messages.error(
                    request,
                    mark_safe(f"Your email has not been verified yet. <a href='{resend_url}' class='underline font-bold text-yellow-950'>Click here to resend verification link &rarr;</a>"),
                )
            else:
                messages.error(request, 'Invalid username or password.')
    else:
        form = AuthenticationForm()

    return render(request, 'accounts/login.html', {'form': form, 'unverified_email': unverified_email})


def verify_email_view(request, uidb64, token):
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.http import urlsafe_base64_decode
    try:
        user_id = urlsafe_base64_decode(uidb64).decode()
        user = User.objects.get(pk=user_id)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None
    if user and default_token_generator.check_token(user, token):
        user.is_active = True
        user.save(update_fields=['is_active'])
        messages.success(request, 'Email verified. You can now log in.')
        from .models import notify_user
        notify_user(user, 'Email verified', 'Your Whosestore email address is verified.', kind='account')
        return redirect('login')
    messages.error(request, 'That verification link is invalid or expired.')
    return redirect('register')


def logout_view(request):
    """User logout."""
    logout(request)
    messages.info(request, 'You have been logged out.')
    return redirect('home')


@login_required
def dashboard_view(request):
    """Creator dashboard — overview."""
    profile = request.user.profile
    if profile.account_type == 'buyer':
        return redirect('buyer_dashboard')
    if profile.account_type == 'professional':
        return render(request, 'professional/dashboard.html', {
            'profile': profile,
            'links': profile.get_active_links(),
            'project_count': sum(
                bool(line.strip()) for line in profile.portfolio_projects.splitlines()
            ),
            'current': 'dashboard',
        })
    links = profile.get_active_links()
    products = profile.get_active_products()
    recent_orders = Order.objects.filter(
        product__profile=profile, is_paid=True
    ).select_related('product').order_by('-created_at')[:5]

    chart_period = request.GET.get('chart_period', '14d')
    chart_data = _get_chart_data(profile, chart_period, timezone.localdate())

    context = {
        'chart_labels_json': json.dumps(chart_data['labels']),
        'chart_sales_json': json.dumps(chart_data['sales']),
        'chart_orders_json': json.dumps(chart_data['orders']),
        'chart_customers_json': json.dumps(chart_data['customers']),
        'chart_clicks_json': json.dumps(chart_data['clicks']),
        'chart_period': chart_period if chart_period in {'14d', '30d', '90d', '1y'} else '14d',
        'chart_data_url': '/dashboard/chart-data/',
        'profile': profile,
        'link_count': links.count(),
        'product_count': products.count(),
        'total_clicks': profile.total_clicks(),
        'total_earnings': profile.total_earnings(),
        'recent_orders': recent_orders,
    }
    return render(request, 'accounts/dashboard.html', context)


def _get_chart_data(profile, chart_period, today):
    periods = {'14d': 14, '30d': 30, '90d': 90, '1y': 365}
    period_days = periods.get(chart_period, 14)
    bucket = 'month' if period_days == 365 else 'day'
    if bucket == 'month':
        dates = []
        for offset in range(11, -1, -1):
            month = today.month - offset
            year = today.year
            while month <= 0:
                month += 12
                year -= 1
            dates.append(today.replace(year=year, month=month, day=1))
    else:
        dates = [today - timedelta(days=offset) for offset in range(period_days - 1, -1, -1)]
    start_date = dates[0]
    from django.db.models.functions import TruncMonth
    trunc = TruncMonth if bucket == 'month' else TruncDate
    def grouped(queryset, date_field, aggregate):
        rows = queryset.filter(**{f'{date_field}__date__gte': start_date}).annotate(day=trunc(date_field)).values('day').annotate(total=aggregate)
        result = {}
        for row in rows:
            key = row['day'].date() if hasattr(row['day'], 'date') else row['day']
            if bucket == 'month':
                key = key.replace(day=1)
            result[key] = row['total'] or 0
        return result
    sales = grouped(Order.objects.filter(product__profile=profile, is_paid=True), 'created_at', Sum('amount_paid'))
    customers = grouped(Order.objects.filter(product__profile=profile, is_paid=True), 'created_at', Count('buyer_email', distinct=True))
    clicks = grouped(LinkClick.objects.filter(link__profile=profile), 'clicked_at', Count('id'))
    chart_data = {
        'labels': [date.strftime('%b %Y' if bucket == 'month' else '%b %d') for date in dates],
        'sales': [float(sales.get(date, 0)) for date in dates],
        'customers': [customers.get(date, 0) for date in dates],
        'clicks': [clicks.get(date, 0) for date in dates],
    }
    orders = grouped(
        Order.objects.filter(product__profile=profile, is_paid=True),
        'created_at',
        Count('id'),
    )
    chart_data['orders'] = [orders.get(date, 0) for date in dates]

    paid_orders_qs = Order.objects.filter(product__profile=profile, is_paid=True)
    revenue_orders = grouped(paid_orders_qs.filter(amount_paid__gt=0), 'created_at', Count('id'))
    chart_data['avg_order_value'] = [
        round(float(sales.get(date, 0)) / revenue_orders[date], 2) if revenue_orders.get(date) else 0
        for date in dates
    ]
    awaiting_shipping = grouped(
        paid_orders_qs.filter(product__product_type='physical', fulfillment_status__in=['unfulfilled', 'processing']),
        'created_at', Count('id'),
    )
    chart_data['awaiting_shipping'] = [awaiting_shipping.get(date, 0) for date in dates]
    all_orders_qs = Order.objects.filter(product__profile=profile)
    for key, queryset in [
        ('total_orders', all_orders_qs),
        ('pending_orders', all_orders_qs.filter(is_paid=False)),
        ('delivered_orders', all_orders_qs.filter(status='delivered')),
        ('cancelled_orders', all_orders_qs.filter(status='cancelled')),
    ]:
        grouped_orders = grouped(queryset, 'created_at', Count('id'))
        chart_data[key] = [grouped_orders.get(date, 0) for date in dates]
    units_sold = grouped(
        OrderItem.objects.filter(order__product__profile=profile, order__is_paid=True),
        'order__created_at', Sum('quantity'),
    )
    chart_data['units_sold'] = [units_sold.get(date, 0) for date in dates]
    return chart_data


def chart_data_view(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    if not request.user.is_superuser and request.user.profile.account_type != 'seller':
        return JsonResponse({'error': 'Seller account required'}, status=403)
    period = request.GET.get('period', '14d')
    if period not in {'14d', '30d', '90d', '1y'}:
        return JsonResponse({'error': 'Invalid date range'}, status=400)
    return JsonResponse(_get_chart_data(request.user.profile, period, timezone.localdate()))


def _subscription_price(amount_minor, currency):
    divisor = Decimal('100') if currency not in {'JPY', 'KRW'} else Decimal('1')
    value = (Decimal(amount_minor) / divisor).quantize(Decimal('0.01'))
    return f'{currency} {value:,.2f}' if divisor == 100 else f'{currency} {value:,.0f}'


def _discounted_amount(amount_minor, percent):
    percent = max(0, min(100, int(percent or 0)))
    return int(Decimal(amount_minor) * (Decimal(100 - percent) / Decimal(100)))


def subscription_plans_view(request):
    from .entitlements import current_subscription
    from payments.models import Subscription, SubscriptionPlan

    profile = request.user.profile if request.user.is_authenticated else None
    subscription = current_subscription(profile) if profile and profile.account_type in {'seller', 'professional'} else None
    current_plan = subscription.plan.slug if subscription else (
        'pro' if profile and profile.account_type in {'seller', 'professional'} and profile.has_paid_plan() else
        'buyer' if profile and profile.account_type == 'buyer' else 'free'
    )
    plans = []
    for plan in SubscriptionPlan.objects.filter(is_active=True, is_visible=True):
        monthly_amount = int(plan.monthly_price * (Decimal('1') if plan.currency in {'JPY', 'KRW'} else Decimal('100')))
        annual_amount = int(plan.annual_price * (Decimal('1') if plan.currency in {'JPY', 'KRW'} else Decimal('100')))
        monthly_configured = bool(
            plan.slug != 'free' and settings.PAYSTACK_SECRET_KEY and plan.monthly_price > 0
            and plan.currency.upper() == settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
        )
        annual_configured = bool(
            plan.slug != 'free' and settings.PAYSTACK_SECRET_KEY and plan.annual_price > 0
            and plan.currency.upper() == settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper()
        )
        plans.append({
            'plan': plan,
            'monthly_price': _subscription_price(monthly_amount, plan.currency),
            'annual_price': _subscription_price(annual_amount, plan.currency),
            'annual_full_price': _subscription_price(monthly_amount * 12, plan.currency),
            'annual_savings': _subscription_price(max(0, monthly_amount * 12 - annual_amount), plan.currency),
            'annual_discount_percent': int((Decimal(max(0, monthly_amount * 12 - annual_amount)) * 100 / Decimal(monthly_amount * 12)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)) if monthly_amount > 0 and annual_amount > 0 and annual_amount < monthly_amount * 12 else 0,
            'annual_monthly_equivalent': _subscription_price(int((Decimal(annual_amount) / 12).quantize(Decimal('1'), rounding=ROUND_HALF_UP)), plan.currency),
            'monthly_configured': monthly_configured,
            'annual_configured': annual_configured,
        })
    currency = settings.PAYSTACK_SUBSCRIPTION_CURRENCY
    return render(request, 'accounts/subscription_plans.html', {
        'profile': profile,
        'current_plan': current_plan,
        'currency': currency,
        'plans': plans,
        'current_subscription': subscription,
    })


@login_required
def subscription_dashboard_view(request):
    from .entitlements import (
        current_subscription,
        get_ai_usage_limit,
        plan_for_profile,
        storage_limit_mb,
        storage_usage_bytes,
        StorageUsageUnavailable,
    )
    from payments.models import AIUsage, Subscription, SubscriptionInvoice
    from payments.subscriptions import create_subscription_invoice

    profile = request.user.profile
    if profile.account_type != 'seller' and profile.account_type != 'professional':
        return redirect('buyer_dashboard')
    subscription = current_subscription(profile)
    if (
        subscription
        and subscription.status == 'active'
        and not subscription.automatic_renewal
        and not SubscriptionInvoice.objects.filter(
            subscription=subscription,
            payment__isnull=True,
            status='open',
        ).exists()
    ):
        invoice = create_subscription_invoice(subscription)
        invoice.due_at = subscription.current_period_end
        invoice.save(update_fields=['due_at'])
    plan = plan_for_profile(profile)
    today = timezone.localdate()
    usage = AIUsage.objects.filter(seller=profile, period_start=today.replace(day=1)).first()
    try:
        storage_used_mb = round(storage_usage_bytes(profile) / (1024 * 1024), 1)
    except StorageUsageUnavailable:
        storage_used_mb = None
        messages.warning(request, 'Storage usage cannot be verified right now; uploads are paused until it can be checked.')
    subscriptions = Subscription.objects.filter(seller=profile).select_related('plan')
    invoices = SubscriptionInvoice.objects.filter(seller=profile).select_related(
        'subscription', 'payment',
    )[:100]
    return render(request, 'accounts/subscription_dashboard.html', {
        'profile': profile,
        'subscription': subscription,
        'plan': plan,
        'subscriptions': subscriptions,
        'invoices': invoices,
        'product_count': profile.products.count(),
        'product_limit': plan.max_products if plan else profile.FREE_PRODUCT_LIMIT,
        'link_count': profile.links.count(),
        'link_limit': plan.max_links if plan else profile.FREE_LINK_LIMIT,
        'ai_usage': usage,
        'ai_usage_limit': get_ai_usage_limit(profile),
        'storage_usage_mb': storage_used_mb,
        'storage_limit_mb': storage_limit_mb(profile),
    })


@login_required
def account_settings_view(request):
    profile = request.user.profile
    theme_choices = UserProfile.THEME_CHOICES
    action = request.POST.get('action') if request.method == 'POST' else ''
    if request.method == 'POST':
        settings_data = request.POST if action == 'settings' else None
        settings_files = request.FILES if action == 'settings' else None
        settings_form = AccountSettingsForm(settings_data, settings_files, user=request.user)
        password_form = StyledPasswordChangeForm(request.user, request.POST if action == 'password' else None)
        notification_form = NotificationPreferencesForm(
            request.POST if action == 'notifications' else None,
            profile=profile,
        )
        deletion_form = AccountDeletionRequestForm(
            request.POST if action == 'request_deletion' else None,
            user=request.user,
        )
        if action == 'settings' and settings_form.is_valid():
            from .entitlements import can_store_uploads
            try:
                within_storage_limit = can_store_uploads(profile, request.FILES.values())
            except OSError:
                messages.error(request, 'Unable to verify your storage usage. Please try again.')
                settings_form.add_error(None, 'Unable to verify your storage usage. Please try again.')
            else:
                if not within_storage_limit:
                    messages.error(request, 'These uploads would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                    settings_form.add_error(None, 'These uploads would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                else:
                    settings_form.save()
                    messages.success(request, 'Account settings updated.')
                    return redirect('account_settings')
        if action == 'portfolio_theme':
            theme = request.POST.get('portfolio_theme', 'default')
            valid_themes = [choice[0] for choice in UserProfile.PORTFOLIO_THEME_CHOICES]
            if theme in valid_themes:
                profile.portfolio_theme = theme
                profile.save(update_fields=['portfolio_theme', 'updated_at'])
                messages.success(request, 'Portfolio theme updated.')
            else:
                messages.error(request, 'Invalid portfolio theme selected.')
            return redirect('account_settings')
        if action == 'password' and password_form.is_valid():
            user = password_form.save()
            update_session_auth_hash(request, user)
            messages.success(request, 'Password changed.')
            from .models import notify_user
            notify_user(request.user, 'Password changed', 'Your Whosestore password was updated.', kind='security')
            return redirect('account_settings')
        if action == 'notifications' and notification_form.is_valid():
            notification_form.save()
            messages.success(request, 'Notification preferences updated.')
            return redirect('account_settings')
        if action == 'end_other_sessions':
            session_keys = []
            for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
                if session.session_key == request.session.session_key:
                    continue
                if session.get_decoded().get('_auth_user_id') == str(request.user.pk):
                    session_keys.append(session.session_key)
            if session_keys:
                Session.objects.filter(session_key__in=session_keys).delete()
            messages.success(request, f'Signed out of {len(session_keys)} other active session(s).')
            return redirect('account_settings')
        if action == 'request_deletion' and deletion_form.is_valid():
            profile.account_deletion_requested_at = timezone.now()
            profile.save(update_fields=['account_deletion_requested_at', 'updated_at'])
            messages.success(request, 'Your account deletion request was recorded for administrator review.')
            from .models import notify_user
            notify_user(request.user, 'Account deletion request received', 'Your request has been recorded for review.', kind='security')
            return redirect('account_settings')
    else:
        settings_form = AccountSettingsForm(user=request.user)
        password_form = StyledPasswordChangeForm(request.user)
        notification_form = NotificationPreferencesForm(profile=profile)
        deletion_form = AccountDeletionRequestForm(user=request.user)

    from payments.models import (
        AIUsage,
        SubscriptionBillingEvent,
        SubscriptionInvoice,
        SubscriptionPlan,
    )
    from .entitlements import (
        StorageUsageUnavailable,
        plan_for_profile,
        storage_limit_mb,
        storage_usage_bytes,
    )
    active_sessions = 0
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        if session.get_decoded().get('_auth_user_id') == str(request.user.pk):
            active_sessions += 1

    plan = plan_for_profile(profile)
    message_limit = profile.FREE_MESSAGE_LIMIT if plan is None else plan.features.get('messages_per_30_days')
    today = timezone.localdate()
    ai_usage = AIUsage.objects.filter(seller=profile, period_start=today.replace(day=1)).first()
    try:
        storage_used_mb = round(storage_usage_bytes(profile) / (1024 * 1024), 1)
    except StorageUsageUnavailable:
        storage_used_mb = None
        messages.warning(request, 'Storage usage cannot be verified right now; uploads are paused until it can be checked.')
    has_database_plan = SubscriptionPlan.objects.filter(
        is_active=True,
        currency=settings.PAYSTACK_SUBSCRIPTION_CURRENCY.upper(),
    ).exclude(slug='free').filter(
        Q(monthly_price__gt=0) | Q(annual_price__gt=0),
    ).exists()

    return render(request, 'accounts/settings.html', {
        'profile': profile,
        'settings_form': settings_form,
        'store_form': settings_form,
        'password_form': password_form,
        'notification_form': notification_form,
        'deletion_form': deletion_form,
        'subscription_price': settings.PAYSTACK_MONTHLY_DISPLAY_PRICE,
        'subscription_configured': bool(
            settings.PAYSTACK_SECRET_KEY and has_database_plan
        ),
        'theme_choices': theme_choices,
        'plan': plan,
        'product_count': profile.products.count(),
        'product_limit': plan.max_products if plan else profile.FREE_PRODUCT_LIMIT,
        'link_count': profile.links.count(),
        'link_limit': plan.max_links if plan else profile.FREE_LINK_LIMIT,
        'message_count': profile.message_count_in_current_window(),
        'message_limit': message_limit,
        'ai_usage': ai_usage,
        'ai_usage_limit': plan.ai_requests_per_month if plan else profile.FREE_MESSAGE_LIMIT,
        'storage_usage_mb': storage_used_mb,
        'storage_limit_mb': storage_limit_mb(profile),
        'active_sessions': active_sessions,
        'billing_events': SubscriptionBillingEvent.objects.filter(seller=profile)[:25],
        'subscription_invoices': SubscriptionInvoice.objects.filter(
            seller=profile,
        ).select_related('subscription__plan', 'payment')[:25],
        'settings_action': action,
    })


@login_required
def edit_profile_view(request):
    """Edit creator profile."""
    profile = request.user.profile
    resume = getattr(profile, 'professional_resume', None) if profile.account_type == 'professional' else None

    if request.method == 'POST' and request.POST.get('action') == 'import_resume':
        if profile.account_type != 'professional':
            messages.error(request, 'Resume import is available for Professional accounts.')
            return redirect('edit_profile')
        from chat.models import ProfessionalResume
        from .resume_import import extract_resume_text, parse_resume_fields
        uploaded_file = request.FILES.get('resume')
        content, error = extract_resume_text(uploaded_file)
        if error:
            messages.error(request, error)
            return redirect('edit_profile')
        if resume:
            resume.file = uploaded_file
            resume.extracted_text = content
            resume.save()
        else:
            resume = ProfessionalResume.objects.create(profile=profile, file=uploaded_file, extracted_text=content)
        request.session['resume_import_fields'] = parse_resume_fields(content, profile)
        messages.success(
            request,
            'Resume imported. The fields below are filled in from your resume — review them and click Save; nothing is saved until you do.',
        )
        return redirect('edit_profile')

    if request.method == 'POST':
        form = ProfileEditForm(request.POST, request.FILES, instance=profile, user=request.user)
        if form.is_valid():
            from .entitlements import can_store_uploads
            try:
                within_storage_limit = can_store_uploads(profile, request.FILES.values())
            except OSError:
                messages.error(request, 'Unable to verify your storage usage. Please try again.')
                form.add_error(None, 'Unable to verify your storage usage. Please try again.')
            else:
                if not within_storage_limit:
                    messages.error(request, 'These uploads would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                    form.add_error(None, 'These uploads would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                else:
                    form.save()
                    request.session.pop('resume_import_fields', None)
                    messages.success(request, 'Profile updated successfully!')
                    from .models import notify_user
                    notify_user(request.user, 'Profile updated', 'Your creator profile changes were saved.', target_url='/dashboard/profile/', kind='account')
                    return redirect('dashboard')
        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        parsed = request.session.get('resume_import_fields')
        if parsed and profile.account_type == 'professional':
            if parsed.get('display_name'):
                profile.display_name = parsed['display_name']
            if parsed.get('bio'):
                profile.bio = parsed['bio']
            if parsed.get('skills'):
                profile.skills = '\n'.join(parsed['skills'])
            if parsed.get('experience'):
                profile.experience = '\n'.join(parsed['experience'])
            if parsed.get('portfolio_projects'):
                profile.portfolio_projects = '\n'.join(
                    '|'.join((item.get('title', ''), item.get('url', ''), item.get('description', '')))
                    for item in parsed['portfolio_projects']
                )
            if parsed.get('website'):
                profile.website = parsed['website']
            if parsed.get('twitter'):
                profile.twitter = parsed['twitter']
            if parsed.get('instagram'):
                profile.instagram = parsed['instagram']
            if parsed.get('first_name'):
                request.user.first_name = parsed['first_name']
            if parsed.get('last_name'):
                request.user.last_name = parsed['last_name']
        form = ProfileEditForm(instance=profile, user=request.user)

    return render(request, 'accounts/edit_profile.html', {'form': form, 'profile': profile, 'resume': resume})


@xframe_options_exempt
def public_profile_view(request, username_slug=''):
    """Public profile route, including verified Pro custom-domain root hosts."""
    from django.urls import reverse
    from django.utils.http import url_has_allowed_host_and_scheme

    from .feature_views import resolve_custom_domain
    custom_profile = resolve_custom_domain(request)
    if custom_profile:
        profile = custom_profile
    elif username_slug:
        profile = get_object_or_404(UserProfile, username_slug=username_slug)
    else:
        raise Http404
    if not profile.store_visible and not (
        request.user.is_authenticated and request.user.pk == profile.user_id
    ):
        raise Http404
    from discovery.discovery_service import record_store_visit
    record_store_visit(request, profile)
    if profile.account_type == 'professional':
        projects = []
        for line in profile.portfolio_projects.splitlines():
            parts = [part.strip() for part in line.split('|', 2)]
            if len(parts) >= 2 and parts[0] and parts[1].startswith(('https://', 'http://')):
                projects.append({
                    'title': parts[0],
                    'url': parts[1],
                    'description': parts[2] if len(parts) == 3 else '',
                })
        services = []
        for line in profile.services.splitlines():
            parts = [part.strip() for part in line.split('|', 2)]
            if parts and parts[0]:
                services.append({
                    'title': parts[0],
                    'description': parts[1] if len(parts) > 1 else '',
                    'price': parts[2] if len(parts) > 2 else '',
                })
        education_items = []
        for line in profile.education.splitlines():
            parts = [part.strip() for part in line.split('|', 2)]
            if parts and parts[0]:
                education_items.append({
                    'degree': parts[0],
                    'institution': parts[1] if len(parts) > 1 else '',
                    'period': parts[2] if len(parts) > 2 else '',
                })
        preview_theme = request.GET.get('preview_theme') if (request.user.is_authenticated and request.user.pk == profile.user_id) else None
        effective_theme = preview_theme or profile.portfolio_theme
        if effective_theme == 'dark_modern':
            template_name = 'portfolios/themes/dark_modern/home.html'
        elif effective_theme == 'elegant_profile':
            template_name = 'portfolios/themes/elegant_profile/home.html'
        elif effective_theme == 'bold_editorial':
            template_name = 'portfolios/themes/bold_editorial/home.html'
        elif effective_theme == 'minimalist_modern':
            template_name = 'portfolios/themes/minimalist_modern/home.html'
        elif effective_theme == 'olivia_designer':
            template_name = 'portfolios/themes/olivia_designer/base.html'
        elif effective_theme == 'codecraft':
            template_name = 'portfolios/themes/codecraft/base.html'
        elif effective_theme == 'maya_web_studio':
            template_name = 'portfolios/themes/maya_web_studio/base.html'
        elif effective_theme == 'volume_one':
            template_name = 'portfolios/themes/volume_one/base.html'
        elif effective_theme == 'pixelcraft':
            template_name = 'portfolios/themes/pixelcraft/base.html'
        else:
            template_name = 'professional/portfolio_website.html'
        return render(request, template_name, {
            'profile': profile,
            'public_profile_page': True,
            'links': profile.get_active_links(),
            'products': profile.get_active_products(),
            'projects': projects,
            'featured_project': projects[-1] if projects else None,
            'experience_items': [
                line.strip()
                for line in profile.experience.splitlines()
                if line.strip()
            ],
            'skills': [
                skill.strip()
                for skill in profile.skills.replace('\n', ',').split(',')
                if skill.strip()
            ],
            'services': services,
            'education_items': education_items,
            'testimonials': profile.testimonials.filter(is_public=True),
            'testimonial_count': profile.testimonials.filter(is_public=True).count(),
            'featured_testimonial': profile.testimonials.filter(is_public=True).first(),
            'professional_ai_config': getattr(profile, 'professional_ai_config', None),
            'current_year': timezone.now().year,
        })
    message_count = profile.message_count_in_current_window()
    links = profile.get_active_links()
    products = profile.get_active_products()
    from discovery.badge_service import attach_badges
    from payments.ad_views import _campaign_live_queryset
    from products.recommendations import public_profile_discovery

    attach_badges('store', [profile])
    discovery_context = public_profile_discovery(request, profile, products)
    referrer = request.META.get('HTTP_REFERER', '')
    back_url = (
        referrer
        if referrer != request.build_absolute_uri()
        and url_has_allowed_host_and_scheme(
            referrer,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        )
        else ''
    )
    context = {
        'profile': profile,
        'public_profile_page': True,
        'links': links,
        'products': products,
        'message_count': message_count,
        'back_url': back_url or reverse('explore_stores'),
        'featured_product_campaigns': _campaign_live_queryset().filter(object_type='product').order_by('-approved_at'),
        'featured_store_campaigns': _campaign_live_queryset().filter(placement__slug='storefront', object_type='store').exclude(seller=profile).order_by('-approved_at')[:3],
        'testimonials': profile.testimonials.filter(is_public=True),
        'testimonial_count': profile.testimonials.filter(is_public=True).count(),
        'featured_testimonial': profile.testimonials.filter(is_public=True).first(),
        **discovery_context,
    }
    if request.user.is_authenticated:
        sponsored_product_ids = context['featured_product_campaigns'].values_list('product_id', flat=True)
        context['bookmarked_product_ids'].update(
            ProductBookmark.objects.filter(
                user=request.user,
                product_id__in=sponsored_product_ids,
            ).values_list('product_id', flat=True)
        )
    return render(request, 'public/profile.html', context)


def explore_stores_view(request):
    """Public discovery page for stores/creators."""
    query = request.GET.get('q', '').strip()
    from discovery.discovery_service import explore_stores, record_store_search
    record_store_search(request, query)
    from payments.ad_views import _campaign_live_queryset, search_campaigns_for_query
    live_campaigns = _campaign_live_queryset()
    requested_page = request.GET.get('page', '1')
    first_page = requested_page in {'', '0', '1'}
    search_ad_campaigns = search_campaigns_for_query(
        query,
        campaign_queryset=live_campaigns,
        object_type='store',
    ) if query and first_page else []
    page_obj = explore_stores(
        query=query,
        page=requested_page,
        excluded_store_ids=[campaign.seller_id for campaign in search_ad_campaigns],
    )
    return render(request, 'accounts/explore_stores.html', {
        'page_obj': page_obj,
        'query': query,
        'store_directory_total': page_obj.paginator.count,
        'search_ad_campaigns': search_ad_campaigns,
    })
