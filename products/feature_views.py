from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .feature_forms import CouponForm, TestimonialForm
from .models import Coupon, CouponUsage, Product, Testimonial
from accounts.access import seller_required
from accounts.entitlements import can_use_feature


@require_POST
def coupon_validate_view(request, pk):
    product = get_object_or_404(Product, pk=pk, is_active=True)
    if not can_use_feature(product.profile, 'discount_coupons'):
        return JsonResponse({'valid': False, 'message': 'Coupons are available on a paid creator plan.'}, status=403)
    code = request.POST.get('coupon_code', '').strip().upper()
    coupon = Coupon.objects.filter(profile=product.profile, code=code).first()
    original = product.total_price_with_shipping()
    discount = coupon.calculate_discount(product, original) if coupon else None
    if discount is None:
        return JsonResponse({'valid': False, 'message': 'Coupon is invalid or unavailable.'}, status=400)
    currency = product.currency.upper()
    converted_original = original
    converted_total = original - discount
    return JsonResponse({
        'valid': True,
        'code': coupon.code,
        'currency': currency,
        'original': str(converted_original),
        'discount': str(converted_original - converted_total),
        'total': str(converted_total),
    })


@seller_required
def coupons_view(request):
    profile = request.user.profile
    if not can_use_feature(profile, 'discount_coupons'):
        messages.error(request, 'Discount coupons are available on a paid creator plan.')
        return redirect('subscription_plans')
    instance = None
    edit_id = request.GET.get('edit')
    if edit_id:
        instance = get_object_or_404(Coupon, pk=edit_id, profile=profile)
    if request.method == 'POST':
        pk = request.POST.get('coupon_id')
        if pk:
            instance = get_object_or_404(Coupon, pk=pk, profile=profile)
        form = CouponForm(request.POST, instance=instance, initial={'currency': profile.store_currency.upper()}, profile=profile)
        form.fields['products'].queryset = profile.products.all()
        if form.is_valid():
            coupon = form.save(commit=False)
            coupon.profile = profile
            coupon.save()
            form.save_m2m()
            messages.success(request, 'Coupon saved.')
            return redirect('coupons')
    else:
        form = CouponForm(instance=instance, initial={'currency': profile.store_currency.upper()}, profile=profile)
        form.fields['products'].queryset = profile.products.all()
    coupons = profile.coupons.all().prefetch_related('products').annotate(total_discount=Sum('usages__discount_amount'))
    return render(request, 'products/coupons.html', {'profile': profile, 'form': form, 'coupons': coupons, 'usage_count': CouponUsage.objects.filter(coupon__profile=profile).count(), 'edit_coupon': instance})


@seller_required
@require_POST
def delete_coupon_view(request, pk):
    coupon = get_object_or_404(Coupon, pk=pk, profile=request.user.profile)
    if coupon.usages.exists():
        messages.error(request, 'Coupons with recorded transactions cannot be deleted. Deactivate it instead.')
    else:
        coupon.delete()
        messages.success(request, 'Coupon deleted.')
    return redirect('coupons')


@seller_required
def testimonials_view(request):
    profile = request.user.profile
    instance = None
    edit_id = request.GET.get('edit')
    if edit_id:
        instance = get_object_or_404(Testimonial, pk=edit_id, profile=profile)
    if request.method == 'POST':
        pk = request.POST.get('testimonial_id')
        if pk:
            instance = get_object_or_404(Testimonial, pk=pk, profile=profile)
        form = TestimonialForm(request.POST, instance=instance)
        if form.is_valid():
            item = form.save(commit=False)
            item.profile = profile
            item.save()
            messages.success(request, 'Testimonial saved.')
            return redirect('testimonials')
    else:
        form = TestimonialForm(instance=instance)
    return render(request, 'products/testimonials.html', {'profile': profile, 'form': form, 'testimonials': profile.testimonials.all(), 'edit_testimonial': instance})


@seller_required
@require_POST
def delete_testimonial_view(request, pk):
    get_object_or_404(Testimonial, pk=pk, profile=request.user.profile).delete()
    return redirect('testimonials')


@login_required
@require_POST
def report_review_view(request, pk):
    from .models import Review
    review = get_object_or_404(Review, pk=pk, is_approved=True)
    if not request.user.is_authenticated:
        return redirect('login')
    if review.reviewer_email.lower() == request.user.email.lower() or review.product.profile_id == request.user.profile.pk:
        return redirect('product_detail', pk=review.product_id)
    review.is_reported = True
    review.save(update_fields=['is_reported'])
    messages.success(request, 'Review reported for moderation.')
    return redirect('product_detail', pk=review.product_id)
