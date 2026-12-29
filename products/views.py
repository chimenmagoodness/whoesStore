import os
import csv
from decimal import Decimal
from datetime import date, timedelta
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.views.decorators.http import require_POST
from django.conf import settings
from django.db.models import Avg, Case, CharField, Count, Exists, F, OuterRef, Q, Sum, When
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from .models import Product, ProductOption, ProductImage, Order, Review, CustomInvoice, ProductBookmark, ProductSearchEvent
from .order_utils import save_product_options
from .forms import ProductForm, CheckoutForm, ReviewForm, CustomInvoiceForm
from chat.models import Conversation
from payments.models import PaystackPayment
from accounts.models import PlatformSettings
from accounts.access import buyer_required, seller_required
import json


# ── Product Management ──────────────────────────────────────────────

@seller_required
def manage_products_view(request):
    try:
        from payments.ad_views import expire_ad_campaigns
        expire_ad_campaigns()
    except Exception:
        pass
    """List all products for the logged-in creator."""
    profile = request.user.profile
    products = profile.products.all().prefetch_related('images').order_by('-created_at')
    form = ProductForm(initial={'currency': profile.store_currency.upper()}, store_currency=profile.store_currency)

    context = {
        'products': products,
        'form': form,
        'profile': profile,
    }
    return render(request, 'products/manage_products.html', context)


@seller_required
def toggle_product_sponsored_view(request, pk):
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)
    if request.method == 'POST':
        messages.info(request, 'Sponsored placements are managed as paid campaigns. Create a campaign from your seller dashboard.')
    return redirect('manage_products')


@seller_required
def add_product_view(request):
    """Add a new product (Digital or Physical)."""
    profile = request.user.profile
    if not profile.can_add_product():
        messages.error(request, 'Free accounts can create three products. Upgrade to add more.')
        return redirect('manage_products')
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, initial={'currency': profile.store_currency.upper()}, store_currency=profile.store_currency)
        if form.is_valid():
            from accounts.entitlements import can_store_uploads
            uploads = list(form.cleaned_data.get('product_images', []))
            if request.FILES.get('file'):
                uploads.append(request.FILES['file'])
            try:
                within_storage_limit = can_store_uploads(profile, uploads)
            except OSError:
                messages.error(request, 'Unable to verify your storage usage. Please try again.')
                return redirect('manage_products')
            if not within_storage_limit:
                messages.error(request, 'This upload would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                return redirect('manage_products')
            product = form.save(commit=False)
            product.profile = profile
            product.save()
            form.save_product_images(product)
            try:
                save_product_options(product, request.POST)
            except ValidationError as exc:
                product.delete()
                messages.error(request, 'Could not create product: ' + ' '.join(exc.messages))
                return redirect('manage_products')
            messages.success(request, f'Product "{product.title}" published successfully!')
        else:
            messages.error(request, 'Could not create product. Please check the form errors.')
            products = profile.products.all().prefetch_related('images').order_by('-created_at')
            return render(request, 'products/manage_products.html', {
                'products': products,
                'form': form,
                'profile': profile,
                'show_add_modal': True,
            })
    return redirect('manage_products')


@seller_required
def edit_product_view(request, pk):
    """Edit an existing product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product, store_currency=request.user.profile.store_currency)
        if form.is_valid():
            from accounts.entitlements import can_store_uploads
            uploads = list(form.cleaned_data.get('product_images', []))
            if request.FILES.get('file'):
                uploads.append(request.FILES['file'])
            try:
                within_storage_limit = can_store_uploads(request.user.profile, uploads)
            except OSError:
                messages.error(request, 'Unable to verify your storage usage. Please try again.')
            else:
                if not within_storage_limit:
                    messages.error(request, 'This upload would exceed your plan storage limit. Remove existing files or upgrade your plan.')
                else:
                    form.save()
                    form.save_product_images(product)
                    try:
                        save_product_options(product, request.POST)
                    except ValidationError as exc:
                        messages.error(request, 'Could not update product: ' + ' '.join(exc.messages))
                    else:
                        messages.success(request, f'Product "{product.title}" updated!')
                        return redirect('manage_products')
        else:
            messages.error(request, 'Could not update product.')
    else:
        form = ProductForm(instance=product, store_currency=request.user.profile.store_currency)

    profile = request.user.profile
    products = profile.products.all().order_by('-created_at')
    return render(request, 'products/manage_products.html', {
        'products': products,
        'form': form,
        'edit_product': product,
        'profile': profile,
    })


@seller_required
def delete_product_view(request, pk):
    """Delete a product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)
    if request.method == 'POST':
        if product.order_items.exists():
            messages.error(request, 'Products with order history cannot be deleted.')
            return redirect('manage_products')
        title = product.title
        if product.file and os.path.isfile(product.file.path):
            try:
                os.remove(product.file.path)
            except OSError:
                pass
        if product.thumbnail:
            try:
                thumbnail_path = product.thumbnail.path
            except (NotImplementedError, OSError):
                thumbnail_path = None
            if thumbnail_path and os.path.isfile(thumbnail_path):
                try:
                    os.remove(thumbnail_path)
                except OSError:
                    pass
        for product_image in product.images.all():
            product_image.delete()
        product.delete()
        messages.success(request, f'Product "{title}" deleted.')
    return redirect('manage_products')


# ── Public Product & Reviews ────────────────────────────────────────

def product_detail_view(request, pk):
    try:
        from payments.ad_views import expire_ad_campaigns
        expire_ad_campaigns()
    except Exception:
        pass
    """Public product detail / purchase page with ratings, reviews, and messaging."""
    product = get_object_or_404(
        Product.objects.prefetch_related('images', 'options'),
        pk=pk,
    )
    # Only active products on visible stores are public; owners can still preview.
    if not (product.is_active and product.profile.store_visible):
        owner = getattr(request.user, 'profile', None) if request.user.is_authenticated else None
        if owner is None or owner.pk != product.profile_id:
            raise Http404
    from discovery.discovery_service import record_product_view
    record_product_view(request, product)
    from discovery.badge_service import attach_badges
    attach_badges('product', [product])
    checkout_initial = {}
    if request.user.is_authenticated:
        checkout_initial['buyer_email'] = request.user.email
        if request.user.get_full_name().strip():
            checkout_initial['buyer_name'] = request.user.get_full_name().strip()
    form = CheckoutForm(initial=checkout_initial, is_physical=product.is_physical())
    from products.models import Coupon
    coupon_preview = None
    currency = product.currency.upper()
    currency_conversion_error = False
    buyer_price = product.price
    buyer_shipping_fee = product.shipping_fee
    buyer_total = product.total_price_with_shipping()
    buyer_original_total = buyer_total
    coupon_code = request.GET.get('coupon', '').strip().upper()
    if coupon_code:
        candidate = Coupon.objects.filter(profile=product.profile, code=coupon_code).first()
        discount = candidate.calculate_discount(product, product.total_price_with_shipping()) if candidate else None
        if discount is not None and not currency_conversion_error:
            coupon_final = product.total_price_with_shipping() - discount
            coupon_preview = {
                'code': candidate.code,
                'discount': buyer_total - coupon_final,
                'final': coupon_final,
            }
            buyer_total = coupon_final
    review_form = ReviewForm()
    reviews = product.reviews.filter(is_approved=True).order_by('-created_at')
    configured_methods = [PlatformSettings.current().preferred_payment_provider]
    product_options = list(product.options.all())

    base_products = (
        Product.objects.filter(
            is_active=True,
            profile__store_visible=True,
            profile__user__is_active=True,
        )
        .exclude(pk=product.pk)
        .select_related('profile')
        .prefetch_related('images')
        .annotate(has_gallery=Exists(ProductImage.objects.filter(product=OuterRef('pk'))))
    )
    media_first = Case(
        When(Q(thumbnail__gt='') | Q(has_gallery=True), then=0),
        default=1,
    )
    recommended_products = list(
        base_products.filter(category=product.category).order_by(media_first, '-created_at')[:4]
    )
    if len(recommended_products) < 4:
        chosen = {item.pk for item in recommended_products}
        recommended_products += list(
            base_products.exclude(pk__in=chosen).order_by(media_first, '-created_at')[: 4 - len(recommended_products)]
        )
    top_rated_products = list(
        base_products.annotate(
            avg_rating=Avg('reviews__rating', filter=Q(reviews__is_approved=True))
        )
        .filter(avg_rating__isnull=False)
        .order_by('-avg_rating', '-created_at')[:4]
    )
    from payments.ad_views import _campaign_live_queryset
    sponsored_recommended_campaigns = list(
        _campaign_live_queryset().filter(
            placement__slug='recommended_products', object_type='product',
            product__category=product.category,
        ).exclude(product=product).order_by('-approved_at', '-created_at')[:2]
    )
    bookmarked_product_ids = set()
    if request.user.is_authenticated:
        shown_ids = {item.pk for item in recommended_products + top_rated_products}
        shown_ids.update(
            campaign.product_id for campaign in sponsored_recommended_campaigns
            if campaign.product_id
        )
        bookmarked_product_ids = set(
            ProductBookmark.objects.filter(
                user=request.user, product_id__in=shown_ids
            ).values_list('product_id', flat=True)
        )

    from django.urls import reverse
    from django.utils.http import url_has_allowed_host_and_scheme
    referer = request.META.get('HTTP_REFERER', '')
    if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
        back_url = referer
    else:
        back_url = reverse('public_profile', kwargs={'username_slug': product.profile.username_slug})

    product_purchase_history = []
    if request.user.is_authenticated:
        history_orders = (
            _buyer_orders(request.user)
            .filter(product=product, is_paid=True)
            .prefetch_related('items')
            .order_by('-created_at')
        )
        for history_order in history_orders:
            product_purchase_history.append({
                'order': history_order,
                'items': list(history_order.items.all()),
                'tracking_steps': build_tracking(history_order, history_order.is_physical()),
            })

    context = {
        'product': product,
        'color_options': [
            option for option in product_options
            if option.kind == ProductOption.Kind.COLOR
        ],
        'size_options': [
            option for option in product_options
            if option.kind == ProductOption.Kind.SIZE
        ],
        'color_options_json': json.dumps([
            option.label for option in product_options
            if option.kind == ProductOption.Kind.COLOR
        ]),
        'size_options_json': json.dumps([
            option.label for option in product_options
            if option.kind == ProductOption.Kind.SIZE
        ]),
        'form': form,
        'coupon_preview': coupon_preview,
        'buyer_currency': currency,
        'buyer_price': buyer_price,
        'buyer_shipping_fee': buyer_shipping_fee,
        'buyer_total': buyer_total,
        'buyer_original_total': buyer_original_total,
        'currency_conversion_error': currency_conversion_error,
        'payment_methods': configured_methods,
        'review_form': review_form,
        'reviews': reviews,
        'rating_breakdown': product.rating_breakdown(),
        'is_bookmarked': (
            request.user.is_authenticated
            and ProductBookmark.objects.filter(user=request.user, product=product).exists()
        ),
        'recommended_products': recommended_products,
        'top_rated_products': top_rated_products,
        'sponsored_recommended_campaigns': sponsored_recommended_campaigns,
        'bookmarked_product_ids': bookmarked_product_ids,
        'product_purchase_history': product_purchase_history,
        'back_url': back_url,
    }
    return render(request, 'products/product_detail.html', context)


def add_review_view(request, pk):
    """Only an authenticated owner of a paid order may submit one pending review."""
    if not request.user.is_authenticated or request.method != 'POST':
        messages.error(request, 'Sign in with the email used for a confirmed purchase to review this product.')
        return redirect('login')
    product = get_object_or_404(Product, pk=pk, is_active=True)
    form = ReviewForm(request.POST)
    if form.is_valid():
        order = _buyer_orders(request.user).filter(product=product, is_paid=True).exclude(reviews__isnull=False).order_by('-created_at').first()
        if not order:
            messages.error(request, 'A confirmed purchase is required, and each purchase can submit one review.')
            return redirect('product_detail', pk=pk)
        review = form.save(commit=False)
        review.product = product
        review.order = order
        review.reviewer_name = order.buyer_name
        review.reviewer_email = order.buyer_email
        review.is_verified_purchase = True
        review.is_approved = False
        review.save()
        messages.success(request, 'Your verified review was submitted for moderation.')
    else:
        messages.error(request, 'Please complete the review fields.')
    return redirect('product_detail', pk=pk)


# ── Seller Dedicated Sales Page ─────────────────────────────────────

@seller_required
def sales_dashboard_view(request):
    """Dedicated sales & fulfillment management page for sellers."""
    profile = request.user.profile
    Order.objects.filter(product__profile=profile, seller_seen=False).update(seller_seen=True)
    orders_query = Order.objects.filter(product__profile=profile).select_related('product').order_by('-created_at')

    # Filtering
    time_filter = request.GET.get('period', 'all')
    now = timezone.now()
    if time_filter == '7d':
        orders_query = orders_query.filter(created_at__gte=now - timedelta(days=7))
    elif time_filter == '30d':
        orders_query = orders_query.filter(created_at__gte=now - timedelta(days=30))
    elif time_filter == 'month':
        orders_query = orders_query.filter(created_at__year=now.year, created_at__month=now.month)

    product_id = request.GET.get('product')
    if product_id:
        orders_query = orders_query.filter(product_id=product_id)

    status_filter = request.GET.get('status')
    if status_filter == 'paid':
        orders_query = orders_query.filter(is_paid=True)
    elif status_filter == 'pending':
        orders_query = orders_query.filter(is_paid=False)

    fulfillment_filter = request.GET.get('fulfillment')
    if fulfillment_filter:
        orders_query = orders_query.filter(fulfillment_status=fulfillment_filter)

    # Free claims are marked paid, but should not dilute average paid order value.
    # Revenue KPIs follow the period/product filters, not table-only status/fulfillment filters.
    paid_orders = Order.objects.filter(product__profile=profile, is_paid=True)
    if time_filter == '7d':
        paid_orders = paid_orders.filter(created_at__gte=now - timedelta(days=7))
    elif time_filter == '30d':
        paid_orders = paid_orders.filter(created_at__gte=now - timedelta(days=30))
    elif time_filter == 'month':
        paid_orders = paid_orders.filter(created_at__year=now.year, created_at__month=now.month)
    if product_id:
        paid_orders = paid_orders.filter(product_id=product_id)

    total_sales_count = paid_orders.count()
    revenue_order_count = paid_orders.filter(amount_paid__gt=0).count()
    revenue_by_currency = paid_orders.annotate(
        currency_code=Case(
            When(currency='', then=F('product__currency')),
            default=F('currency'),
            output_field=CharField(),
        )
    ).values('currency_code').annotate(
        total=Sum('amount_paid'),
        orders=Count('id', filter=Q(amount_paid__gt=0)),
    ).order_by('currency_code')
    revenue_rows = list(revenue_by_currency)
    # A single-currency KPI is safe to summarize. When currencies are mixed,
    # keep the grouped totals below and avoid adding unlike currencies.
    total_revenue = revenue_rows[0]['total'] if len(revenue_rows) == 1 else Decimal('0.00')
    avg_order_value = (
        total_revenue / revenue_rows[0]['orders']
        if len(revenue_rows) == 1 and revenue_rows[0]['orders']
        else Decimal('0.00')
    )

    pending_fulfillment_count = paid_orders.filter(
        product__product_type='physical',
        fulfillment_status__in=['unfulfilled', 'processing']
    ).count()

    from accounts.views import _get_chart_data
    chart_period = request.GET.get('chart_period', '14d')
    if chart_period not in {'14d', '30d', '90d', '1y'}:
        chart_period = '14d'
    chart_data = _get_chart_data(profile, chart_period, timezone.localdate())

    context = {
        'orders': orders_query,
        'profile': profile,
        'products': profile.products.all(),
        'revenue_by_currency': revenue_rows,
        'total_revenue': total_revenue,
        'avg_order_value': avg_order_value,
        'sales_revenue_currency': revenue_rows[0]['currency_code'] if len(revenue_rows) == 1 else '',
        'total_sales_count': total_sales_count,
        'revenue_order_count': revenue_order_count,
        'pending_fulfillment_count': pending_fulfillment_count,
        'current_period': time_filter,
        'selected_product': product_id,
        'selected_status': status_filter,
        'selected_fulfillment': fulfillment_filter,
        'order_status_choices': Order.STATUS_CHOICES,
        'chart_labels_json': json.dumps(chart_data['labels']),
        'chart_sales_json': json.dumps(chart_data['sales']),
        'chart_orders_json': json.dumps(chart_data['orders']),
        'chart_customers_json': json.dumps(chart_data['customers']),
        'chart_clicks_json': json.dumps(chart_data['clicks']),
        'chart_avg_order_value_json': json.dumps(chart_data['avg_order_value']),
        'chart_awaiting_shipping_json': json.dumps(chart_data['awaiting_shipping']),
        'chart_total_orders_json': json.dumps(chart_data['total_orders']),
        'chart_pending_orders_json': json.dumps(chart_data['pending_orders']),
        'chart_delivered_orders_json': json.dumps(chart_data['delivered_orders']),
        'chart_cancelled_orders_json': json.dumps(chart_data['cancelled_orders']),
        'chart_units_sold_json': json.dumps(chart_data['units_sold']),
        'chart_period': chart_period,
        'chart_data_url': '/dashboard/chart-data/',
    }
    return render(request, 'products/sales_dashboard.html', context)


@seller_required
@require_POST
def update_order_shipping_view(request, pk):
    """Seller updates physical product fulfillment and tracking info."""
    order = get_object_or_404(Order, pk=pk, product__profile=request.user.profile)
    if not order.is_physical():
        messages.error(request, 'Shipping details are only available for physical orders.')
        return redirect('sales_dashboard')
    status = request.POST.get('fulfillment_status', '')
    if not order.is_paid:
        messages.error(request, 'Only paid orders can be fulfilled.')
        return redirect('sales_dashboard')
    if status not in dict(Order.FULFILLMENT_CHOICES):
        messages.error(request, 'Choose a valid fulfillment status.')
        return redirect('sales_dashboard')
    carrier = request.POST.get('tracking_carrier', '').strip()
    tracking_number = request.POST.get('tracking_number', '').strip()
    tracking_url = request.POST.get('tracking_url', '').strip()
    if len(carrier) > 60 or len(tracking_number) > 80:
        messages.error(request, 'Carrier names are limited to 60 characters and tracking numbers to 80.')
        return redirect('sales_dashboard')
    if tracking_url:
        from django.core.validators import URLValidator
        from django.core.exceptions import ValidationError
        try:
            URLValidator(schemes=['http', 'https'])(tracking_url)
        except ValidationError:
            messages.error(request, 'Enter a valid http or https tracking link.')
            return redirect('sales_dashboard')

    status_map = {
        'unfulfilled': 'paid',
        'processing': 'processing',
        'shipped': 'shipped',
        'out_for_delivery': 'out_for_delivery',
        'delivered': 'delivered',
    }
    order.fulfillment_status = status
    order.status = status_map[status]
    order.tracking_carrier = carrier
    order.carrier = carrier
    order.tracking_number = tracking_number
    order.tracking_url = tracking_url
    update_fields = [
        'fulfillment_status', 'status', 'tracking_carrier', 'carrier',
        'tracking_number', 'tracking_url',
    ]
    now = timezone.now()
    if status == 'shipped' and not order.shipped_at:
        order.shipped_at = now
        update_fields.append('shipped_at')
    if status == 'delivered' and not order.delivered_at:
        order.delivered_at = now
        update_fields.append('delivered_at')
    order.save(update_fields=update_fields)
    messages.success(request, f"Updated Order #{order.pk} fulfillment to {order.get_status_display()}!")
    return redirect('sales_dashboard')


@seller_required
@require_POST
def update_order_status_view(request, pk):
    """Seller updates an order's status directly (any product type)."""
    order = get_object_or_404(Order, pk=pk, product__profile=request.user.profile)
    new_status = request.POST.get('order_status', '').strip()
    if new_status not in dict(Order.STATUS_CHOICES):
        messages.error(request, 'Choose a valid order status.')
        return redirect('sales_dashboard')
    if order.status == 'cancelled' and new_status != 'cancelled':
        messages.error(request, 'Cancelled orders cannot be moved to another status.')
        return redirect('sales_dashboard')
    if new_status == 'cancelled' and order.status == 'delivered':
        messages.error(request, 'Delivered orders cannot be cancelled.')
        return redirect('sales_dashboard')
    if new_status == 'pending' and order.is_paid:
        messages.error(request, 'Paid orders cannot be moved back to pending.')
        return redirect('sales_dashboard')
    if new_status not in ('pending', 'cancelled') and not order.is_paid:
        messages.error(request, 'Only paid orders can move beyond pending.')
        return redirect('sales_dashboard')

    fulfillment_map = {
        'pending': 'unfulfilled',
        'paid': 'unfulfilled',
        'processing': 'processing',
        'shipped': 'shipped',
        'out_for_delivery': 'out_for_delivery',
        'delivered': 'delivered',
    }
    update_fields = ['status']
    order.status = new_status
    if new_status in fulfillment_map:
        order.fulfillment_status = fulfillment_map[new_status]
        update_fields.append('fulfillment_status')
    now = timezone.now()
    if new_status == 'paid' and not order.paid_at:
        order.paid_at = now
        update_fields.append('paid_at')
    if new_status == 'shipped' and not order.shipped_at:
        order.shipped_at = now
        update_fields.append('shipped_at')
    if new_status == 'delivered' and not order.delivered_at:
        order.delivered_at = now
        update_fields.append('delivered_at')
    order.save(update_fields=update_fields)

    if order.buyer_id:
        from django.urls import reverse
        from accounts.models import notify_user
        try:
            notify_user(
                order.buyer,
                f'Order status updated: {order.get_status_display()}',
                f'Your order #{order.public_id or order.pk} ({order.product.title}) is now {order.get_status_display()}.',
                target_url=reverse('buyer_order_detail', kwargs={'token': order.download_token}),
                kind='order_status',
            )
        except Exception:
            pass
    messages.success(request, f"Order #{order.public_id or order.pk} status updated to {order.get_status_display()}.")
    return redirect('sales_dashboard')


@seller_required
def export_sales_csv_view(request):
    """Export seller's sales data to CSV."""
    profile = request.user.profile
    orders = Order.objects.filter(product__profile=profile).select_related('product').order_by('-created_at')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="whosestore_sales_{date.today()}.csv"'

    writer = csv.writer(response)
    writer.writerow([
        'Order ID', 'Date', 'Product', 'Type', 'Amount Paid', 'Currency',
        'Buyer Name', 'Buyer Email', 'Payment Status', 'Fulfillment',
        'Shipping Address', 'Tracking Carrier', 'Tracking Number'
    ])

    for o in orders:
        full_address = f"{o.shipping_address}, {o.shipping_city}, {o.shipping_state} {o.shipping_zip}, {o.shipping_country}" if o.shipping_address else "N/A (Digital)"
        writer.writerow([
            o.pk,
            o.created_at.strftime('%Y-%m-%d %H:%M'),
            o.product.title,
            o.product.get_product_type_display(),
            o.amount_paid,
            o.display_currency,
            o.buyer_name,
            o.buyer_email,
            'Paid' if o.is_paid else 'Pending',
            o.get_fulfillment_status_display() if o.is_physical() else 'Instant Download',
            full_address,
            o.tracking_carrier,
            o.tracking_number
        ])
    return response


# ── Buyer Purchases & Order Monitoring ──────────────────────────────

def _safe_back_url(request, fallback_name):
    """Use only same-site referrers for back navigation; otherwise use a named fallback."""
    from django.urls import reverse

    referrer = request.META.get('HTTP_REFERER', '')
    if referrer and url_has_allowed_host_and_scheme(
        referrer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        parts = urlsplit(referrer)
        safe_query = urlencode(
            [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key.casefold() != 'email'],
        )
        return urlunsplit((parts.scheme, parts.netloc, parts.path, safe_query, parts.fragment))
    return reverse(fallback_name)


def _buyer_orders(user):
    """Orders belonging to a buyer account.

    New checkouts set Order.buyer, but older orders only recorded
    buyer_email, so also match the account email (case-insensitive).
    """
    if not getattr(user, 'is_authenticated', False):
        return Order.objects.none()
    filters = Q(buyer=user)
    email = (getattr(user, 'email', '') or '').strip()
    if email:
        filters |= Q(buyer_email__iexact=email)
    return Order.objects.filter(filters)


@login_required
def buyer_purchases_view(request):
    """
    Dedicated buyer portal to search, monitor, and view all orders
    associated with their email.
    """
    if request.GET.get('email'):
        return redirect('buyer_purchases')
    email_query = request.user.email.strip()
    orders = _buyer_orders(request.user).filter(
        is_paid=True,
    ).select_related('product', 'product__profile').order_by('-created_at')

    context = {
        'orders': orders,
        'email_query': email_query,
        'back_url': _safe_back_url(request, 'buyer_dashboard'),
    }
    return render(request, 'products/buyer_purchases.html', context)


@login_required
def buyer_order_detail_view(request, token):
    """
    Live order tracking, invoice download, file access, and reviews
    for a specific buyer order.
    """
    order = get_object_or_404(_buyer_orders(request.user), download_token=token)
    product = order.product
    seller = product.profile
    review_form = ReviewForm()
    existing_review = Review.objects.filter(order=order).first()

    context = {
        'order': order,
        'product': product,
        'seller': seller,
        'review_form': review_form,
        'existing_review': existing_review,
        'back_url': _safe_back_url(request, 'buyer_purchases'),
    }
    return render(request, 'products/buyer_order_detail.html', context)


PHYSICAL_STEPS = [
    ('pending', 'Order placed'),
    ('paid', 'Payment confirmed'),
    ('processing', 'Preparing your order'),
    ('shipped', 'Shipped'),
    ('out_for_delivery', 'Out for delivery'),
    ('delivered', 'Delivered'),
]
DIGITAL_STEPS = [
    ('pending', 'Order placed'),
    ('paid', 'Payment confirmed — ready to download'),
]


def build_tracking(order, physical):
    steps = PHYSICAL_STEPS if physical else DIGITAL_STEPS
    keys = [key for key, _label in steps]
    current_status = order.status
    if current_status == 'cancelled':
        return [
            {'label': label, 'done': False, 'current': False, 'date': None}
            for _key, label in steps
        ]
    if physical:
        index = keys.index(current_status) if current_status in keys else 0
    else:
        index = 1 if current_status != 'pending' else 0
    dates = {
        'pending': order.created_at,
        'paid': order.paid_at,
        'shipped': order.shipped_at,
        'delivered': order.delivered_at,
    }
    return [
        {
            'label': label,
            'done': position <= index,
            'current': position == index,
            'date': dates.get(key),
        }
        for position, (key, label) in enumerate(steps)
    ]


@login_required
def my_orders_view(request):
    orders = (
        _buyer_orders(request.user)
        .select_related('product', 'product__profile')
        .prefetch_related('items__product')
        .order_by('-created_at')
    )
    return render(request, 'products/my_orders.html', {'orders': orders})


@login_required
def order_detail_view(request, pk):
    order = get_object_or_404(
        _buyer_orders(request.user).select_related('product', 'product__profile').prefetch_related('items__product'),
        pk=pk,
    )
    items = list(order.items.all())
    has_physical = any(item.product.is_physical() for item in items) if items else order.is_physical()
    return render(request, 'products/order_detail.html', {
        'order': order,
        'has_physical': has_physical,
        'tracking_steps': build_tracking(order, has_physical),
    })


# ── Invoices & Invoice Generator ────────────────────────────────────

@seller_required
def invoices_list_view(request):
    """Dedicated invoice dashboard for the creator."""
    profile = request.user.profile
    orders = Order.objects.filter(product__profile=profile, is_paid=True).select_related('product').order_by('-created_at')
    custom_invoices = profile.custom_invoices.all().order_by('-created_at')

    context = {
        'profile': profile,
        'orders': orders,
        'custom_invoices': custom_invoices,
    }
    return render(request, 'products/invoices_list.html', context)


def invoice_generator_view(request):
    """Dedicated interactive invoice generator page."""
    profile = getattr(request.user, 'profile', None) if request.user.is_authenticated else None

    if request.method == 'POST' and profile and profile.account_type != 'seller' and not request.user.is_superuser:
        raise PermissionDenied

    if request.method == 'POST' and profile:
        form = CustomInvoiceForm(request.POST)
        items_raw = request.POST.get('items_json', '[]')
        try:
            items_list = json.loads(items_raw)
        except Exception:
            items_list = []

        subtotal = sum(Decimal(str(item.get('price', 0))) * Decimal(str(item.get('qty', 1))) for item in items_list)
        tax_rate = Decimal(request.POST.get('tax_rate', '0') or '0')
        tax_amt = subtotal * (tax_rate / Decimal('100'))
        discount = Decimal(request.POST.get('discount_amount', '0') or '0')
        total = max(Decimal('0.00'), subtotal + tax_amt - discount)

        if form.is_valid():
            inv = form.save(commit=False)
            inv.seller = profile
            inv.items_json = items_raw
            inv.subtotal = subtotal
            inv.tax_amount = tax_amt
            inv.discount_amount = discount
            inv.total_amount = total
            inv.save()
            messages.success(request, f"Invoice {inv.invoice_number} saved!")
            return redirect('custom_invoice_detail', pk=inv.pk)
    else:
        initial = {
            'issue_date': date.today(),
            'due_date': date.today() + timedelta(days=14),
            'invoice_number': f"INV-{timezone.now().strftime('%Y%m')}-{int(timezone.now().timestamp()) % 10000:04d}",
            'status': 'draft',
        }
        if profile:
            initial['seller_name'] = profile.display_name
            initial['seller_email'] = profile.user.email
            initial['seller_address'] = profile.website or ''
        form = CustomInvoiceForm(initial=initial)

    context = {
        'form': form,
        'profile': profile,
    }
    return render(request, 'products/invoice_generator.html', context)


@seller_required
def create_invoice_view(request):
    """Authenticated creator endpoint for creating a saved invoice."""
    return invoice_generator_view(request)


@login_required
def custom_invoice_detail_view(request, pk):
    """Printable / PDF-ready view of a custom invoice."""
    invoice = get_object_or_404(CustomInvoice, pk=pk)
    if not request.user.is_superuser:
        profile = getattr(request.user, 'profile', None)
        seller_owns_invoice = (
            profile
            and profile.account_type == 'seller'
            and invoice.seller_id == profile.pk
        )
        buyer_is_client = (
            profile
            and profile.account_type == 'buyer'
            and request.user.email
            and invoice.client_email.casefold() == request.user.email.casefold()
        )
        if not (seller_owns_invoice or buyer_is_client):
            raise Http404
    context = {
        'invoice': invoice,
        'items': invoice.parsed_items(),
    }
    return render(request, 'products/custom_invoice_detail.html', context)


@login_required
def order_invoice_view(request, pk):
    """Printable official invoice view for a completed order."""
    order = get_object_or_404(Order, pk=pk, is_paid=True)
    if not request.user.is_superuser:
        profile = getattr(request.user, 'profile', None)
        seller_owns_order = (
            profile
            and profile.account_type == 'seller'
            and order.product.profile_id == profile.pk
        )
        buyer_owns_order = (
            order.buyer_id == request.user.pk
        )
        if not (seller_owns_order or buyer_owns_order):
            raise Http404
    payment_details = None
    paystack_payment = getattr(order, 'paystack_payment', None)
    stripe_payment = getattr(order, 'stripe_payment', None)
    if paystack_payment:
        payment_details = {
            'provider': 'Paystack',
            'reference': paystack_payment.reference,
            'transaction_id': paystack_payment.gateway_transaction_id,
            'paid_at': paystack_payment.paid_at or order.paid_at,
        }
    elif stripe_payment:
        payment_details = {
            'provider': 'Stripe',
            'reference': stripe_payment.reference,
            'transaction_id': stripe_payment.payment_intent_id or stripe_payment.checkout_session_id,
            'paid_at': stripe_payment.paid_at or order.paid_at,
        }
    elif order.amount_paid == 0:
        payment_details = {'provider': 'No charge', 'reference': '', 'transaction_id': '', 'paid_at': order.paid_at}
    context = {
        'order': order,
        'product': order.product,
        'seller': order.product.profile,
        'payment_details': payment_details,
    }
    return render(request, 'products/order_invoice.html', context)


# ── File Download & Success ─────────────────────────────────────────

@login_required
def download_view(request, token):
    """Secure file download via unique order token."""
    order = get_object_or_404(_buyer_orders(request.user), download_token=token, is_paid=True)
    product = order.product

    if not product.file or not os.path.isfile(product.file.path):
        raise Http404("File not found.")

    order.download_count += 1
    order.save(update_fields=['download_count'])
    product.download_count += 1
    product.save(update_fields=['download_count'])

    response = FileResponse(
        open(product.file.path, 'rb'),
        as_attachment=True,
        filename=os.path.basename(product.file.name),
    )
    return response


def purchase_success_view(request):
    """Order confirmed page — only for orders whose payment is confirmed."""
    session_id = request.GET.get('session_id')
    order = Order.objects.filter(stripe_session_id=session_id).first() if session_id else None
    if order and order.is_paid:
        return render(request, 'products/purchase_success.html', {'order': order})
    if order:
        messages.info(request, 'Your payment is still pending confirmation. Your download and invoice will appear here once it is confirmed.')
        return redirect('buyer_order_detail', token=order.download_token)
    messages.error(request, 'No completed purchase was found for this visit. Please complete payment from the product page.')
    return redirect('home')


# ── Buyer Dashboard Portal ──────────────────────────────────────────────

def _get_buyer_email(request):
    """Return only the authenticated buyer account email."""
    return request.user.email.strip().lower()


def _buyer_hub_template(request, professional_template, buyer_template):
    """Professionals get their own templates/professional/ pages; buyers keep buyer/."""
    profile = getattr(request.user, 'profile', None)
    if profile is not None and profile.account_type == 'professional':
        return professional_template
    return buyer_template


@buyer_required
def buyer_dashboard_view(request):
    """Buyer dashboard overview for the signed-in buyer."""
    email = _get_buyer_email(request)
    context = {'email': email, 'current': 'buyer_dashboard'}
    if email:
        orders = _buyer_orders(request.user).filter(is_paid=True).select_related('product', 'product__profile')
        payments = PaystackPayment.objects.filter(order__in=_buyer_orders(request.user)).select_related('order', 'order__product').order_by('-created_at')
        conversations = Conversation.objects.filter(buyer_email__iexact=email).select_related('seller', 'product').order_by('-updated_at')
        invoices = _buyer_orders(request.user).filter(is_paid=True).select_related('product', 'product__profile')
        # Stats
        total_spent = orders.aggregate(total=Sum('amount_paid'))['total'] or 0
        context.update({
            'orders': orders.order_by('-created_at'),
            'payments': payments,
            'conversations': conversations,
            'invoices': invoices,
            'total_spent': total_spent,
            'order_count': orders.count(),
            'conversation_count': conversations.count(),
        })
    return render(request, _buyer_hub_template(request, 'professional/purchases.html', 'buyer/dashboard.html'), context)


@buyer_required
def buyer_orders_view(request):
    """Buyer order history page."""
    email = _get_buyer_email(request)
    orders = []
    if email:
        orders = _buyer_orders(request.user).filter(is_paid=True).select_related('product', 'product__profile').order_by('-created_at')
    return render(request, _buyer_hub_template(request, 'professional/orders.html', 'buyer/orders.html'), {'email': email, 'orders': orders, 'current': 'buyer_orders'})


@buyer_required
def buyer_payments_view(request):
    """Buyer payment history page."""
    email = _get_buyer_email(request)
    payments = []
    if email:
        payments = PaystackPayment.objects.filter(order__in=_buyer_orders(request.user)).select_related('order', 'order__product', 'order__product__profile').order_by('-created_at')
    return render(request, _buyer_hub_template(request, 'professional/payments.html', 'buyer/payments.html'), {'email': email, 'payments': payments, 'current': 'buyer_payments'})


@buyer_required
def buyer_conversations_view(request):
    """Buyer messages page, including visitor chats for professional owners."""
    email = _get_buyer_email(request)
    conversations = []
    if request.user.profile.account_type == 'professional':
        conversations = Conversation.objects.filter(
            Q(buyer_email__iexact=email) | Q(seller=request.user.profile),
        ).select_related('seller', 'product').order_by('-updated_at')
    elif email:
        conversations = Conversation.objects.filter(
            buyer_email__iexact=email,
        ).select_related('seller', 'product').order_by('-updated_at')
    context = {
        'email': email,
        'conversations': conversations,
        'current': 'buyer_conversations',
    }
    if request.user.profile.account_type == 'professional':
        context.update({'professional_messages': True, 'profile': request.user.profile})
    return render(request, _buyer_hub_template(request, 'professional/conversations.html', 'buyer/conversations.html'), context)


@buyer_required
def buyer_invoices_view(request):
    """Buyer invoices & receipts page."""
    email = _get_buyer_email(request)
    orders = []
    custom_invoices = []
    if email:
        orders = _buyer_orders(request.user).filter(is_paid=True).select_related('product', 'product__profile').order_by('-created_at')
        from products.models import CustomInvoice
        custom_invoices = CustomInvoice.objects.filter(client_email__iexact=email).order_by('-created_at')
    return render(request, _buyer_hub_template(request, 'professional/invoices.html', 'buyer/invoices.html'), {'email': email, 'orders': orders, 'custom_invoices': custom_invoices, 'current': 'buyer_invoices'})


@buyer_required
def buyer_notifications_view(request):
    """Buyer notifications synthesised from their orders & conversations."""
    email = _get_buyer_email(request)
    notifications = []
    if email:
        orders = _buyer_orders(request.user).filter(is_paid=True).select_related('product').order_by('-created_at')
        for order in orders:
            notifications.append({
                'icon': 'check-circle',
                'color': 'green',
                'title': f'Order confirmed: {order.product.title}',
                'body': f'Your order #{order.pk} was successfully placed on {order.created_at.strftime("%b %d, %Y")}.',
                'date': order.created_at,
                'url': None,
            })
            if order.is_physical() and order.tracking_number:
                notifications.append({
                    'icon': 'truck',
                    'color': 'blue',
                    'title': f'Shipment update: {order.product.title}',
                    'body': f'Your order has been shipped via {order.tracking_carrier}. Tracking: {order.tracking_number}',
                    'date': order.created_at,
                    'url': None,
                })
        conversations = Conversation.objects.filter(buyer_email__iexact=email).select_related('seller').order_by('-updated_at')
        for conv in conversations:
            latest = conv.latest_message()
            if latest and latest.sender_type in ('seller', 'ai'):
                notifications.append({
                    'icon': 'message-square',
                    'color': 'yellow',
                    'title': f'Reply from @{conv.seller.username_slug}',
                    'body': latest.content[:160],
                    'date': latest.created_at,
                    'url': f'/chat/conversation/{conv.buyer_token}/',
                })
        notifications.sort(key=lambda n: n['date'], reverse=True)
    return render(request, _buyer_hub_template(request, 'professional/notifications.html', 'buyer/notifications.html'), {'email': email, 'notifications': notifications, 'current': 'buyer_notifications'})


def _record_product_search(request, query):
    if not query:
        return
    if request.user.is_authenticated:
        event_scope = ProductSearchEvent.objects.filter(user=request.user)
        event_owner = {'user': request.user, 'session_key': ''}
    else:
        if not request.session.session_key:
            request.session.create()
        session_key = request.session.session_key
        event_scope = ProductSearchEvent.objects.filter(user__isnull=True, session_key=session_key)
        event_owner = {'user': None, 'session_key': session_key}

    cutoff = timezone.now() - timedelta(days=90)
    event_scope.filter(created_at__lt=cutoff).delete()
    ProductSearchEvent.objects.create(query=query[:120], **event_owner)
    retained_ids = event_scope.order_by('-created_at').values_list('pk', flat=True)[:50]
    event_scope.exclude(pk__in=retained_ids).delete()


@login_required
@require_POST
def toggle_product_bookmark_view(request, pk):
    from django.urls import reverse
    from django.utils.http import url_has_allowed_host_and_scheme

    product = get_object_or_404(
        Product,
        pk=pk,
        is_active=True,
        profile__store_visible=True,
        profile__user__is_active=True,
    )
    bookmark, created = ProductBookmark.objects.get_or_create(user=request.user, product=product)
    if not created:
        bookmark.delete()

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({
            'product_id': product.pk,
            'saved': created,
        })

    if created:
        messages.success(request, 'Product saved to your bookmarks.')
    else:
        messages.info(request, 'Product removed from your bookmarks.')

    redirect_to = request.POST.get('next', '') or request.META.get('HTTP_REFERER', '')
    if not url_has_allowed_host_and_scheme(redirect_to, allowed_hosts={request.get_host()}):
        redirect_to = reverse('saved_products')
    return redirect(redirect_to)


@login_required
def saved_products_view(request):
    bookmarks = ProductBookmark.objects.filter(
        user=request.user,
        product__is_active=True,
        product__profile__store_visible=True,
        product__profile__user__is_active=True,
    ).select_related('product', 'product__profile').prefetch_related('product__images')
    return render(request, 'products/saved_products.html', {'bookmarks': bookmarks})


def explore_products_view(request):
    """Public discovery page for all products."""
    query = request.GET.get('q', '').strip()
    _record_product_search(request, query)
    category = request.GET.get('category', '').strip()
    from payments.ad_views import _campaign_live_queryset, search_campaigns_for_query
    live_campaigns = _campaign_live_queryset()
    requested_page = request.GET.get('page', '1')
    first_page = requested_page in {'', '0', '1'}
    search_ad_campaigns = search_campaigns_for_query(
        query,
        campaign_queryset=live_campaigns,
        category=category,
    ) if query and first_page else []
    from discovery.discovery_service import explore_products
    page_obj = explore_products(
        query=query,
        category=category,
        page=requested_page,
        excluded_product_ids=[campaign.product_id for campaign in search_ad_campaigns],
    )
    for product in page_obj.object_list:
        product.avg_rating = product.rating_avg

    sponsored_campaigns = list(
        live_campaigns.filter(
            placement__slug='product_discovery',
            object_type='product',
        ).order_by('-approved_at')[:6]
    )
    bookmarked_product_ids = set()
    if request.user.is_authenticated:
        visible_product_ids = {product.pk for product in page_obj.object_list}
        visible_product_ids.update(
            campaign.product_id
            for campaign in sponsored_campaigns + search_ad_campaigns
            if campaign.product_id
        )
        bookmarked_product_ids = set(
            ProductBookmark.objects.filter(
                user=request.user,
                product_id__in=visible_product_ids,
            ).values_list('product_id', flat=True)
        )

    return render(request, 'products/explore_products.html', {
        'page_obj': page_obj,
        'query': query,
        'category': category,
        'categories': Product.CATEGORY_CHOICES,
        'bookmarked_product_ids': bookmarked_product_ids,
        'search_ad_campaigns': search_ad_campaigns,
        'sponsored_campaigns': sponsored_campaigns,
    })
