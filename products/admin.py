from django.contrib import admin
from .models import Product, Order, OrderItem, Review, CustomInvoice, Coupon, CouponUsage, Testimonial


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ['title', 'profile', 'product_type', 'price', 'is_active', 'download_count', 'sales_count', 'average_rating', 'created_at']
    list_filter = ['product_type', 'is_active', 'created_at']
    search_fields = ['title', 'profile__username_slug']
    readonly_fields = ['download_count', 'created_at', 'updated_at']

    def sales_count(self, obj):
        return obj.sales_count()
    sales_count.short_description = 'Sales'

    def average_rating(self, obj):
        return f"{obj.average_rating()}★ ({obj.review_count()})"
    average_rating.short_description = 'Rating'


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ['pk', 'product', 'buyer_email', 'buyer_name', 'amount_paid', 'is_paid', 'status', 'fulfillment_status', 'created_at']
    list_filter = ['is_paid', 'status', 'fulfillment_status', 'created_at']
    search_fields = ['buyer_email', 'buyer_name', 'product__title', 'tracking_number', 'carrier']
    readonly_fields = ['download_token', 'created_at', 'paid_at', 'shipped_at', 'delivered_at']


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ['order', 'product', 'color', 'size', 'quantity', 'unit_price']
    search_fields = ['order__buyer_email', 'product__title', 'color', 'size']


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ['product', 'reviewer_name', 'rating', 'title', 'is_verified_purchase', 'is_approved', 'is_reported', 'created_at']
    list_filter = ['rating', 'is_verified_purchase', 'is_approved', 'is_reported', 'created_at']
    search_fields = ['reviewer_name', 'reviewer_email', 'product__title', 'comment']


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ['code', 'profile', 'discount_type', 'discount_value', 'usage_count', 'max_uses', 'is_active']
    list_filter = ['discount_type', 'is_active', 'expires_at']
    search_fields = ['code', 'profile__username_slug']
    readonly_fields = ['usage_count', 'created_at']


@admin.register(CouponUsage)
class CouponUsageAdmin(admin.ModelAdmin):
    list_display = ['coupon', 'order', 'discount_amount', 'used_at']
    search_fields = ['coupon__code', 'order__buyer_email']
    readonly_fields = ['coupon', 'order', 'discount_amount', 'used_at']


@admin.register(Testimonial)
class TestimonialAdmin(admin.ModelAdmin):
    list_display = ['author_name', 'profile', 'is_public', 'display_order', 'created_at']
    list_filter = ['is_public', 'created_at']
    search_fields = ['author_name', 'profile__username_slug', 'quote']


@admin.register(CustomInvoice)
class CustomInvoiceAdmin(admin.ModelAdmin):
    list_display = ['invoice_number', 'seller', 'client_name', 'total_amount', 'currency', 'status', 'issue_date', 'due_date']
    list_filter = ['status', 'currency', 'issue_date']
    search_fields = ['invoice_number', 'client_name', 'client_email', 'seller__username_slug']
