def build_store_context(seller):
    """Store facts used to render the Whosestore default AI instructions."""
    return {
        'store_name': seller.display_name or seller.store_name or seller.user.username,
        'store_description': seller.bio or seller.store_description or 'Not configured',
        'store_location': getattr(seller, 'store_location', '') or 'Not configured',
        'store_email': seller.user.email or 'Not configured',
        'store_phone': getattr(seller, 'store_phone', '') or getattr(seller, 'phone', '') or 'Not configured',
        'store_hours': getattr(seller, 'store_hours', '') or 'Not configured',
        'store_currency': seller.store_currency or 'Not configured',
        'delivery_policy': getattr(seller, 'delivery_policy', '') or getattr(seller, 'store_policies', '') or 'Not configured',
        'payment_policy': seller.payment_instructions or 'Not configured',
        'return_policy': getattr(seller, 'return_policy', '') or 'Not configured',
        'refund_policy': getattr(seller, 'refund_policy', '') or 'Not configured',
        'exchange_policy': getattr(seller, 'exchange_policy', '') or 'Not configured',
        'store_ai_instructions': getattr(seller, 'custom_instructions', '') or 'Not configured',
    }
