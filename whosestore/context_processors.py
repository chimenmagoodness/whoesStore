from django.core.cache import cache
from django.conf import settings
from accounts.models import PlatformSettings
from products.models import Order


def site_settings(request):
    """Inject cached global site settings and the current user's unread count."""
    global_context = cache.get('whosestore:global-template-context')
    if global_context is None:
        platform = PlatformSettings.current()
        global_context = {
            'SITE_NAME': settings.SITE_NAME,
            'SITE_TAGLINE': settings.SITE_TAGLINE,
            'STRIPE_PUBLIC_KEY': settings.STRIPE_PUBLIC_KEY,
            'PLATFORM_ANNOUNCEMENT': platform.announcement if platform.announcement_active else '',
            'PLATFORM_ANNOUNCEMENT_BG': platform.announcement_bg_color,
            'PLATFORM_ANNOUNCEMENT_TEXT': platform.announcement_text_color,
            'PLATFORM_ANNOUNCEMENT_BORDER': platform.announcement_border_color,
            'PLATFORM_ANNOUNCEMENT_IMAGE': platform.announcement_image,
            'PLATFORM_ANNOUNCEMENT_HEIGHT': platform.announcement_height,
        }
        cache.set('whosestore:global-template-context', global_context, 30)
    context = dict(global_context)
    context['unread_notification_count'] = request.user.notifications.filter(is_read=False).count() if request.user.is_authenticated else 0
    context['achievement_notification_count'] = request.user.notifications.filter(is_read=False, kind='achievement').count() if request.user.is_authenticated else 0
    # New orders count for sellers (paid but not yet fulfilled)
    new_order_count = 0
    if request.user.is_authenticated and getattr(request.user, 'profile', None) and request.user.profile.account_type == 'seller':
        new_order_count = Order.objects.filter(
            product__profile=request.user.profile,
            is_paid=True,
            fulfillment_status='unfulfilled',
            seller_seen=False,
        ).count()
    context['new_order_count'] = new_order_count
    return context
