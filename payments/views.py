import stripe
import json
from django.shortcuts import redirect, get_object_or_404
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from products.models import Product, Order
from products.forms import CheckoutForm

stripe.api_key = settings.STRIPE_SECRET_KEY


def create_checkout_view(request, pk):
    """Initiate a Stripe Checkout session for a product."""
    product = get_object_or_404(Product, pk=pk, is_active=True)

    if product.is_free():
        # For free products, create an order directly
        if request.method == 'POST':
            form = CheckoutForm(request.POST)
            if form.is_valid():
                order = Order.objects.create(
                    product=product,
                    buyer_name=form.cleaned_data['buyer_name'],
                    buyer_email=form.cleaned_data['buyer_email'],
                    amount_paid=0,
                    is_paid=True,
                )
                _send_download_email(order)
                return redirect('purchase_success')
        return redirect('product_detail', pk=pk)

    # Paid product — Stripe Checkout
    if request.method == 'POST':
        form = CheckoutForm(request.POST)
        if form.is_valid():
            buyer_name = form.cleaned_data['buyer_name']
            buyer_email = form.cleaned_data['buyer_email']

            # Create a pending order
            order = Order.objects.create(
                product=product,
                buyer_name=buyer_name,
                buyer_email=buyer_email,
                amount_paid=product.price,
                is_paid=False,
            )

            try:
                session = stripe.checkout.Session.create(
                    payment_method_types=['card'],
                    line_items=[{
                        'price_data': {
                            'currency': 'usd',
                            'unit_amount': product.price_in_cents(),
                            'product_data': {
                                'name': product.title,
                                'description': product.description[:200],
                            },
                        },
                        'quantity': 1,
                    }],
                    mode='payment',
                    customer_email=buyer_email,
                    metadata={
                        'order_id': order.pk,
                        'product_id': product.pk,
                    },
                    success_url=settings.SITE_URL + '/payment/success/?session_id={CHECKOUT_SESSION_ID}',
                    cancel_url=settings.SITE_URL + f'/product/{product.pk}/',
                )

                order.stripe_session_id = session.id
                order.save(update_fields=['stripe_session_id'])

                return redirect(session.url, code=303)

            except stripe.error.StripeError as e:
                order.delete()
                from django.contrib import messages
                messages.error(request, f'Payment error: {str(e)}')
                return redirect('product_detail', pk=pk)

    return redirect('product_detail', pk=pk)


def payment_success_view(request):
    """Handle Stripe redirect after successful payment."""
    session_id = request.GET.get('session_id')
    if session_id:
        try:
            session = stripe.checkout.Session.retrieve(session_id)
            if session.payment_status == 'paid':
                order = Order.objects.filter(stripe_session_id=session_id).first()
                if order and not order.is_paid:
                    order.is_paid = True
                    order.save(update_fields=['is_paid'])
                    _send_download_email(order)
        except stripe.error.StripeError:
            pass

    from django.shortcuts import render
    return render(request, 'products/purchase_success.html')


def payment_cancel_view(request):
    """Handle payment cancellation."""
    from django.contrib import messages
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
                        _send_download_email(order)
                except Order.DoesNotExist:
                    pass

    return HttpResponse(status=200)


def _send_download_email(order):
    """Send the buyer a secure download link via email."""
    download_url = f"{settings.SITE_URL}/download/{order.download_token}/"
    subject = f"Your download is ready — {order.product.title}"

    message = f"""Hi {order.buyer_name},

Thank you for your purchase! 🎉

Your download link for "{order.product.title}" is ready:

{download_url}

This link is unique to your order. Keep it safe — you can use it anytime to re-download your file.

If you have any questions, reply to this email.

— The Linkhive Team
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
        pass  # Don't block the user experience if email fails
