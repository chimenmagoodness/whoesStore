import stripe
import json
from decimal import Decimal
from django.shortcuts import redirect, get_object_or_404, render
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.conf import settings
from django.core.mail import send_mail
from django.contrib import messages
from products.models import Product, Order
from products.forms import CheckoutForm

stripe.api_key = settings.STRIPE_SECRET_KEY


def create_checkout_view(request, pk):
    """Initiate checkout (Stripe or Direct Free Claim) with shipping support."""
    product = get_object_or_404(Product, pk=pk, is_active=True)
    is_physical = product.is_physical()

    if request.method == 'POST':
        form = CheckoutForm(request.POST, is_physical=is_physical)
        if form.is_valid():
            buyer_name = form.cleaned_data['buyer_name']
            buyer_email = form.cleaned_data['buyer_email']
            shipping_address = form.cleaned_data.get('shipping_address', '')
            shipping_city = form.cleaned_data.get('shipping_city', '')
            shipping_state = form.cleaned_data.get('shipping_state', '')
            shipping_zip = form.cleaned_data.get('shipping_zip', '')
            shipping_country = form.cleaned_data.get('shipping_country', 'US')

            total_amount = product.total_price_with_shipping()

            if product.is_free():
                order = Order.objects.create(
                    product=product,
                    buyer_name=buyer_name,
                    buyer_email=buyer_email,
                    amount_paid=Decimal('0.00'),
                    is_paid=True,
                    shipping_address=shipping_address,
                    shipping_city=shipping_city,
                    shipping_state=shipping_state,
                    shipping_zip=shipping_zip,
                    shipping_country=shipping_country,
                    fulfillment_status='unfulfilled' if is_physical else 'delivered'
                )
                _send_order_confirmation_email(order)
                return redirect('buyer_order_detail', token=order.download_token)

            # Paid item -> Stripe Checkout
            order = Order.objects.create(
                product=product,
                buyer_name=buyer_name,
                buyer_email=buyer_email,
                amount_paid=total_amount,
                is_paid=False,
                shipping_address=shipping_address,
                shipping_city=shipping_city,
                shipping_state=shipping_state,
                shipping_zip=shipping_zip,
                shipping_country=shipping_country,
                fulfillment_status='unfulfilled' if is_physical else 'processing'
            )

            # Check if stripe keys are configured; if in test/demo mode without valid stripe key, support simulated instant purchase
            if not settings.STRIPE_SECRET_KEY or settings.STRIPE_SECRET_KEY.startswith('sk_test_your'):
                # Demo mode fallback: simulate paid checkout
                order.is_paid = True
                order.save(update_fields=['is_paid'])
                _send_order_confirmation_email(order)
                messages.success(request, "Demo order placed successfully! (Stripe Test Mode)")
                return redirect('buyer_order_detail', token=order.download_token)

            try:
                line_items = [{
                    'price_data': {
                        'currency': 'usd',
                        'unit_amount': int(product.price * 100),
                        'product_data': {
                            'name': product.title,
                            'description': f"{product.get_product_type_display()} by @{product.profile.username_slug}",
                        },
                    },
                    'quantity': 1,
                }]

                if is_physical and product.shipping_fee > 0:
                    line_items.append({
                        'price_data': {
                            'currency': 'usd',
                            'unit_amount': int(product.shipping_fee * 100),
                            'product_data': {
                                'name': 'Standard Shipping',
                                'description': f"Delivery to {shipping_city}, {shipping_country}",
                            },
                        },
                        'quantity': 1,
                    })

                session = stripe.checkout.Session.create(
                    payment_method_types=['card'],
                    line_items=line_items,
                    mode='payment',
                    customer_email=buyer_email,
                    metadata={
                        'order_id': order.pk,
                        'product_id': product.pk,
                        'order_token': str(order.download_token),
                    },
                    success_url=settings.SITE_URL + f'/order/{order.download_token}/?payment=success',
                    cancel_url=settings.SITE_URL + f'/product/{product.pk}/',
                )

                order.stripe_session_id = session.id
                order.save(update_fields=['stripe_session_id'])

                return redirect(session.url, code=303)

            except stripe.error.StripeError as e:
                order.delete()
                messages.error(request, f'Payment gateway error: {str(e)}')
                return redirect('product_detail', pk=pk)
        else:
            messages.error(request, 'Please complete all required fields including shipping address.')

    return redirect('product_detail', pk=pk)


def payment_success_view(request):
    """Handle Stripe redirect after successful payment."""
    session_id = request.GET.get('session_id')
    order = None
    if session_id:
        try:
            if settings.STRIPE_SECRET_KEY and not settings.STRIPE_SECRET_KEY.startswith('sk_test_your'):
                session = stripe.checkout.Session.retrieve(session_id)
                if session.payment_status == 'paid':
                    order = Order.objects.filter(stripe_session_id=session_id).first()
                    if order and not order.is_paid:
                        order.is_paid = True
                        order.save(update_fields=['is_paid'])
                        _send_order_confirmation_email(order)
            else:
                order = Order.objects.filter(stripe_session_id=session_id).first()
        except Exception:
            pass

    if order:
        return redirect('buyer_order_detail', token=order.download_token)
    return render(request, 'products/purchase_success.html')


def payment_cancel_view(request):
    """Handle payment cancellation."""
    messages.info(request, 'Payment was cancelled.')
    return redirect('home')


@csrf_exempt
@require_POST
def stripe_webhook_view(request):
    """Handle Stripe webhook events for reliable payment confirmation."""
    payload = request.body
    sig_header = request.META.get('HTTP_STRIPE_SIGNATURE')
    endpoint_secret = settings.STRIPE_WEBHOOK_SECRET

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)
    except (ValueError, stripe.error.SignatureVerificationError):
        return HttpResponse(status=400)

    if event['type'] == 'checkout.session.completed':
        session = event['data']['object']
        if session.get('payment_status') == 'paid':
            order_id = session.get('metadata', {}).get('order_id')
            if order_id:
                try:
                    order = Order.objects.get(pk=order_id)
                    if not order.is_paid:
                        order.is_paid = True
                        order.save(update_fields=['is_paid'])
                        _send_order_confirmation_email(order)
                except Order.DoesNotExist:
                    pass

    return HttpResponse(status=200)


def _send_order_confirmation_email(order):
    """Send buyer an official order confirmation & tracking/download link."""
    order_url = f"{settings.SITE_URL}/order/{order.download_token}/"
    subject = f"Order #{order.pk} Confirmed: {order.product.title}"

    item_type = "Physical Product" if order.is_physical() else "Digital Download"
    shipping_info = f"\nShipping To:\n{order.shipping_address}\n{order.shipping_city}, {order.shipping_zip} {order.shipping_country}\n" if order.is_physical() else ""

    message = f"""Hi {order.buyer_name},

Thank you for your order! 🎉

Product: {order.product.title} ({item_type})
Seller: {order.product.profile.display_name} (@{order.product.profile.username_slug})
Total Amount: ${order.amount_paid}
Order Date: {order.created_at.strftime('%B %d, %Y')}
{shipping_info}
You can track your order status, download your files, view your official invoice, and message the seller directly here:

{order_url}

Thank you for shopping on Linkhive!
"""
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[order.buyer_email],
            fail_silently=True,
        )
    except Exception:
        pass
