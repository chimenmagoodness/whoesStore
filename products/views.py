import os
import csv
import json
from decimal import Decimal
from datetime import date, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.conf import settings
from django.utils import timezone
from django.db.models import Sum, Count, Avg, Q
from .models import Product, Order, Review, CustomInvoice
from .forms import ProductForm, CheckoutForm, ReviewForm, CustomInvoiceForm


# ── Product Management ──────────────────────────────────────────────

@login_required
def manage_products_view(request):
    """List all products for the logged-in creator."""
    profile = request.user.profile
    products = profile.products.all().order_by('-created_at')
    form = ProductForm()

    context = {
        'products': products,
        'form': form,
        'profile': profile,
    }
    return render(request, 'products/manage_products.html', context)


@login_required
def add_product_view(request):
    """Add a new product (Digital or Physical)."""
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save(commit=False)
            product.profile = request.user.profile
            product.save()
            messages.success(request, f'Product "{product.title}" published successfully!')
        else:
            messages.error(request, 'Could not create product. Please check the form errors.')
            profile = request.user.profile
            products = profile.products.all().order_by('-created_at')
            return render(request, 'products/manage_products.html', {
                'products': products,
                'form': form,
                'profile': profile,
                'show_add_modal': True,
            })
    return redirect('manage_products')


@login_required
def edit_product_view(request, pk):
    """Edit an existing product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)

    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, f'Product "{product.title}" updated!')
            return redirect('manage_products')
        else:
            messages.error(request, 'Could not update product.')
    else:
        form = ProductForm(instance=product)

    profile = request.user.profile
    products = profile.products.all().order_by('-created_at')
    return render(request, 'products/manage_products.html', {
        'products': products,
        'form': form,
        'edit_product': product,
        'profile': profile,
    })


@login_required
def delete_product_view(request, pk):
    """Delete a product."""
    product = get_object_or_404(Product, pk=pk, profile=request.user.profile)
    if request.method == 'POST':
        title = product.title
        if product.file and os.path.isfile(product.file.path):
            try:
                os.remove(product.file.path)
            except OSError:
                pass
        if product.thumbnail and os.path.isfile(product.thumbnail.path):
            try:
                os.remove(product.thumbnail.path)
            except OSError:
                pass
        product.delete()
        messages.success(request, f'Product "{title}" deleted.')
    return redirect('manage_products')


# ── Public Product & Reviews ────────────────────────────────────────

def product_detail_view(request, pk):
    """Public product detail / purchase page with ratings, reviews, and messaging."""
    product = get_object_or_404(Product, pk=pk, is_active=True)
    form = CheckoutForm(is_physical=product.is_physical())
    review_form = ReviewForm()
    reviews = product.reviews.all().order_by('-created_at')

    context = {
        'product': product,
        'form': form,
        'review_form': review_form,
        'reviews': reviews,
        'rating_breakdown': product.rating_breakdown(),
    }
    return render(request, 'products/product_detail.html', context)


def add_review_view(request, pk):
    """Submit a customer review and rating for a product."""
    product = get_object_or_404(Product, pk=pk, is_active=True)
    if request.method == 'POST':
        form = ReviewForm(request.POST)
        if form.is_valid():
            review = form.save(commit=False)
            review.product = product

            # Check if this buyer has a paid order for this product
            has_order = Order.objects.filter(
                product=product,
                buyer_email__iexact=review.reviewer_email,
                is_paid=True
            ).first()

            if has_order:
                review.order = has_order
                review.is_verified_purchase = True

            review.save()
            messages.success(request, 'Thank you! Your review and rating have been posted.')
        else:
            messages.error(request, 'Please complete all required fields for your review.')
    return redirect('product_detail', pk=pk)


# ── Seller Dedicated Sales Page ─────────────────────────────────────

@login_required
def sales_dashboard_view(request):
    """Dedicated sales & fulfillment management page for sellers."""
    profile = request.user.profile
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

    # Metrics
    paid_orders = Order.objects.filter(product__profile=profile, is_paid=True)
    total_revenue = paid_orders.aggregate(total=Sum('amount_paid'))['total'] or Decimal('0.00')
    total_sales_count = paid_orders.count()
    avg_order_val = total_revenue / total_sales_count if total_sales_count > 0 else Decimal('0.00')

    pending_fulfillment_count = paid_orders.filter(
        product__product_type='physical',
        fulfillment_status__in=['unfulfilled', 'processing']
    ).count()

    context = {
        'orders': orders_query,
        'profile': profile,
        'products': profile.products.all(),
        'total_revenue': total_revenue,
        'total_sales_count': total_sales_count,
        'avg_order_value': avg_order_val,
        'pending_fulfillment_count': pending_fulfillment_count,
        'current_period': time_filter,
        'selected_product': product_id,
        'selected_status': status_filter,
        'selected_fulfillment': fulfillment_filter,
    }
    return render(request, 'products/sales_dashboard.html', context)


@login_required
def update_order_shipping_view(request, pk):
    """Seller updates physical product fulfillment and tracking info."""
    order = get_object_or_404(Order, pk=pk, product__profile=request.user.profile)
    if request.method == 'POST':
        order.fulfillment_status = request.POST.get('fulfillment_status', order.fulfillment_status)
        order.tracking_carrier = request.POST.get('tracking_carrier', '').strip()
        order.tracking_number = request.POST.get('tracking_number', '').strip()
        order.save(update_fields=['fulfillment_status', 'tracking_carrier', 'tracking_number'])
        messages.success(request, f"Updated Order #{order.pk} fulfillment to {order.get_fulfillment_status_display()}!")
    return redirect('sales_dashboard')


@login_required
def export_sales_csv_view(request):
    """Export seller's sales data to CSV."""
    profile = request.user.profile
    orders = Order.objects.filter(product__profile=profile).select_related('product').order_by('-created_at')

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="linkhive_sales_{date.today()}.csv"'

    writer = csv.writer(response)
    writer.writerow([
        'Order ID', 'Date', 'Product', 'Type', 'Amount Paid',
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

def buyer_purchases_view(request):
    """
    Dedicated buyer portal to search, monitor, and view all orders
    associated with their email.
    """
    email_query = request.GET.get('email', '').strip()
    orders = []

    if email_query:
        orders = Order.objects.filter(
            buyer_email__iexact=email_query,
            is_paid=True
        ).select_related('product', 'product__profile').order_by('-created_at')

    context = {
        'orders': orders,
        'email_query': email_query,
    }
    return render(request, 'products/buyer_purchases.html', context)


def buyer_order_detail_view(request, token):
    """
    Live order tracking, invoice download, file access, and reviews
    for a specific buyer order.
    """
    order = get_object_or_404(Order, download_token=token)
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
    }
    return render(request, 'products/buyer_order_detail.html', context)


# ── Invoices & Invoice Generator ────────────────────────────────────

@login_required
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


def custom_invoice_detail_view(request, pk):
    """Printable / PDF-ready view of a custom invoice."""
    invoice = get_object_or_404(CustomInvoice, pk=pk)
    context = {
        'invoice': invoice,
        'items': invoice.parsed_items(),
    }
    return render(request, 'products/custom_invoice_detail.html', context)


def order_invoice_view(request, pk):
    """Printable official invoice view for a completed order."""
    order = get_object_or_404(Order, pk=pk, is_paid=True)
    context = {
        'order': order,
        'product': order.product,
        'seller': order.product.profile,
    }
    return render(request, 'products/order_invoice.html', context)


# ── File Download & Success ─────────────────────────────────────────

def download_view(request, token):
    """Secure file download via unique order token."""
    order = get_object_or_404(Order, download_token=token, is_paid=True)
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
    """Order confirmed page."""
    session_id = request.GET.get('session_id')
    order = None
    if session_id:
        order = Order.objects.filter(stripe_session_id=session_id).first()
    return render(request, 'products/purchase_success.html', {'order': order})
