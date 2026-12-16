from django import forms
from django.core.exceptions import ValidationError
from .models import Coupon, Testimonial


class CouponForm(forms.ModelForm):
    currency = forms.ChoiceField(choices=Coupon._meta.get_field('currency').choices, required=False)

    def __init__(self, *args, **kwargs):
        profile = kwargs.pop('profile', None)
        super().__init__(*args, **kwargs)
        if profile:
            allowed = {'USD', profile.store_currency.upper()}
            if self.instance and self.instance.currency:
                allowed.add(self.instance.currency)
            self.fields['currency'].choices = [choice for choice in Coupon._meta.get_field('currency').choices if choice[0] in allowed]

    class Meta:
        model = Coupon
        fields = ['code', 'discount_type', 'discount_value', 'currency', 'products', 'starts_at', 'expires_at', 'max_uses', 'minimum_purchase', 'is_active']
        widgets = {'products': forms.CheckboxSelectMultiple()}

    def clean_code(self):
        return self.cleaned_data['code'].strip().upper()

    def clean_currency(self):
        return self.cleaned_data.get('currency') or self.initial.get('currency') or 'USD'

    def clean(self):
        data = super().clean()
        value, kind = data.get('discount_value'), data.get('discount_type')
        if value is not None and value <= 0:
            self.add_error('discount_value', 'Discount must be greater than zero.')
        if kind == Coupon.DISCOUNT_PERCENT and value and value > 100:
            self.add_error('discount_value', 'Percentage cannot exceed 100.')
        start, end = data.get('starts_at'), data.get('expires_at')
        if start and end and end <= start:
            self.add_error('expires_at', 'Expiration must follow the start date.')
        return data


class TestimonialForm(forms.ModelForm):
    class Meta:
        model = Testimonial
        fields = ['author_name', 'author_title', 'quote', 'is_public', 'display_order']


class CouponCodeForm(forms.Form):
    coupon_code = forms.CharField(max_length=40, required=False)

    def clean_coupon_code(self):
        return self.cleaned_data['coupon_code'].strip().upper()


class SubscriberForm(forms.Form):
    email = forms.EmailField()
    consent = forms.BooleanField(required=True, label='I agree to receive creator updates by email.')
