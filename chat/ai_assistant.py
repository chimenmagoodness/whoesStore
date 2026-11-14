import os
import json
import urllib.request
import urllib.error
from django.conf import settings


def generate_ai_reply(conversation, user_question):
    """
    Generate an intelligent AI response tailored to the seller's profile,
    the referenced product, and order status.
    Uses Gemini API if configured, with a rich contextual fallback.
    """
    seller = conversation.seller
    product = conversation.product
    order = conversation.order

    # Build context knowledge base
    context_lines = [
        f"Seller Name: {seller.display_name} (@{seller.username_slug})",
        f"Seller Bio: {seller.bio or 'Creator and seller on Linkhive'}",
    ]
    if seller.website:
        context_lines.append(f"Seller Website: {seller.website}")
    if seller.twitter:
        context_lines.append(f"Seller Twitter/X: @{seller.twitter}")
    if seller.instagram:
        context_lines.append(f"Seller Instagram: @{seller.instagram}")

    if product:
        context_lines.extend([
            f"Product: {product.title}",
            f"Product Type: {'Physical Item (shipped to address)' if product.product_type == 'physical' else 'Digital Download (instant file access)'}",
            f"Price: ${product.price}",
            f"Description: {product.description}",
        ])
        if product.product_type == 'physical':
            context_lines.append(f"Shipping Fee: ${product.shipping_fee}")
        if hasattr(product, 'average_rating') and product.review_count() > 0:
            context_lines.append(f"Customer Rating: {product.average_rating()}/5.0 based on {product.review_count()} reviews")

    if order:
        context_lines.extend([
            f"Customer Order ID: #{order.pk}",
            f"Amount Paid: ${order.amount_paid}",
            f"Payment Status: {'Paid' if order.is_paid else 'Pending Payment'}",
            f"Order Date: {order.created_at.strftime('%B %d, %Y')}",
        ])
        if hasattr(order, 'fulfillment_status'):
            context_lines.append(f"Fulfillment Status: {order.get_fulfillment_status_display()}")
            if order.tracking_number:
                context_lines.append(f"Tracking Number: {order.tracking_number} ({order.tracking_carrier or 'Carrier'})")

    context_prompt = "\n".join(context_lines)

    system_instruction = (
        f"You are the official friendly AI assistant for {seller.display_name} on Linkhive. "
        "Answer the customer's question helpfully, accurately, and concisely based on the seller and product context below. "
        "Be polite, professional, and empathetic. If the customer asks for a refund or customized change beyond your knowledge, "
        "kindly inform them that you have notified the seller directly."
    )

    api_key = os.environ.get('GEMINI_API_KEY') or getattr(settings, 'GEMINI_API_KEY', None)
    if api_key:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
            payload = {
                "system_instruction": {"parts": [{"text": system_instruction}]},
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": f"Context:\n{context_prompt}\n\nCustomer Question: {user_question}"}
                        ]
                    }
                ],
                "generationConfig": {
                    "temperature": 0.5,
                    "maxOutputTokens": 300,
                }
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                method='POST'
            )
            with urllib.request.urlopen(req, timeout=8) as response:
                result = json.loads(response.read().decode('utf-8'))
                candidates = result.get('candidates', [])
                if candidates:
                    parts = candidates[0].get('content', {}).get('parts', [])
                    if parts and 'text' in parts[0]:
                        return parts[0]['text'].strip()
        except Exception:
            pass  # Fall through to context-aware smart fallback

    # Intelligent contextual fallback
    q_lower = user_question.lower()

    if any(k in q_lower for k in ['track', 'where is', 'shipping', 'shipped', 'delivery', 'status']):
        if order and hasattr(order, 'fulfillment_status'):
            status_text = order.get_fulfillment_status_display()
            if order.tracking_number:
                return (
                    f"Hi {conversation.buyer_name}! Your order #{order.pk} status is currently '{status_text}'. "
                    f"Your tracking number is {order.tracking_number} via {order.tracking_carrier or 'Standard Shipping'}. "
                    "You can also monitor the full progress on your Order Tracking page!"
                )
            else:
                return (
                    f"Hi {conversation.buyer_name}! Your order #{order.pk} is currently '{status_text}'. "
                    f"{seller.display_name} will update your tracking details as soon as it ships."
                )
        elif product and product.product_type == 'physical':
            return (
                f"For '{product.title}', physical orders typically process within 1-2 business days with a shipping fee of ${product.shipping_fee}. "
                "Once dispatched, you'll receive active tracking directly in your email!"
            )
        else:
            return (
                f"This product is a digital download! As soon as your payment completes, "
                "your files are available immediately on your confirmation screen and sent directly to your inbox."
            )

    if any(k in q_lower for k in ['download', 'file', 'link', 'access', 'pdf', 'zip']):
        if order:
            return (
                f"Your digital purchase for '{order.product.title}' can be downloaded anytime from your purchase portal: "
                f"/download/{order.download_token}/ . If you need the link re-sent, {seller.display_name} has also received a copy."
            )
        return (
            f"'{product.title if product else 'This digital product'}' comes with instant digital file delivery. "
            "You receive a direct download link immediately upon checkout and by email."
        )

    if any(k in q_lower for k in ['price', 'cost', 'how much', 'discount', 'free']):
        if product:
            if product.is_free():
                return f"'{product.title}' is 100% free! You can claim it instantly with just your email."
            return (
                f"'{product.title}' is currently priced at ${product.price}"
                + (f" (+ ${product.shipping_fee} shipping)" if product.product_type == 'physical' and product.shipping_fee > 0 else "")
                + ". Secure payments are handled directly via Stripe."
            )

    if any(k in q_lower for k in ['physical', 'digital', 'format', 'what is this']):
        if product:
            p_type = "Physical Item that will be safely shipped to your delivery address" if product.product_type == 'physical' else "Digital Download with instant online file delivery"
            return (
                f"'{product.title}' is a {p_type}. "
                f"Here is a summary from the seller: {product.description[:180]}..."
            )

    if any(k in q_lower for k in ['who are you', 'about', 'seller', 'creator']):
        return (
            f"{seller.display_name} (@{seller.username_slug}) is a creator on Linkhive. "
            f"Bio: {seller.bio or 'Specializing in high quality creative products and resources.'}"
            + (f" Check out their website at {seller.website}" if seller.website else "")
        )

    if any(k in q_lower for k in ['refund', 'return', 'cancel']):
        return (
            f"Thanks for reaching out! Refund and return requests are reviewed directly by {seller.display_name}. "
            "I've flagged this in the seller's inbox so they can assist you personally as soon as possible."
        )

    # General tailored reply
    prod_mention = f" regarding '{product.title}'" if product else ""
    return (
        f"Hi {conversation.buyer_name}! Thanks for your message{prod_mention}. "
        f"I'm {seller.display_name}'s AI assistant. I've logged your question for the seller, "
        f"and they will review it shortly. If this is about your order or downloads, feel free to ask me for instant details!"
    )
