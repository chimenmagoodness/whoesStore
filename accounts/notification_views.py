from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .models import UserNotification


@login_required
def notifications_list_view(request):
    notifications = request.user.notifications.all()[:100]
    return render(request, 'accounts/notifications.html', {
        'notifications': notifications,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
    })


@login_required
@require_POST
def notification_read_view(request, pk):
    notification = get_object_or_404(UserNotification, pk=pk, user=request.user)
    notification.is_read = True
    notification.save(update_fields=['is_read'])
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': True, 'unread_count': request.user.notifications.filter(is_read=False).count()})
    return redirect(notification.target_url or 'notifications')


@login_required
@require_POST
def notifications_read_all_view(request):
    request.user.notifications.filter(is_read=False).update(is_read=True)
    return redirect('notifications')


@login_required
def notifications_unread_json_view(request):
    rows = request.user.notifications.filter(is_read=False).order_by('-created_at')[:10]
    achievement_count = request.user.notifications.filter(is_read=False, kind='achievement').count()
    new_order_count = 0
    profile = getattr(request.user, 'profile', None)
    if profile and getattr(profile, 'account_type', '') == 'seller':
        from products.models import Order
        new_order_count = Order.objects.filter(
            product__profile=profile, is_paid=True, fulfillment_status='unfulfilled', seller_seen=False,
        ).count()
    return JsonResponse({
        'count': request.user.notifications.filter(is_read=False).count(),
        'achievement_count': achievement_count,
        'new_order_count': new_order_count,
        'results': [{
            'id': row.pk, 'title': row.title, 'body': row.body,
            'url': row.target_url, 'kind': row.kind,
            'created_at': row.created_at.isoformat(),
        } for row in rows],
    })
