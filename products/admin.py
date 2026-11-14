from django.contrib import admin
from .models import Product, Order, Review, CustomInvoice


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
    list_display = ['pk', 'product', 'buyer_email', 'buyer_name', 'amount_paid', 'is_paid', 'fulfillment_status', 'created_at']
    list_filter = ['is_paid', 'fulfillment_status', 'created_at']
    search_fields = ['buyer_email', 'buyer_name', 'product__title', 'tracking_number']
    readonly_fields = ['download_token', 'created_at']


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = ['product', 'reviewer_name', 'rating', 'title', 'is_verified_purchase', 'created_at']
    list_filter = ['rating', 'is_verified_purchase', 'created_at']
    search_fields = ['reviewer_name', 'reviewer_email', 'product__title', 'comment']


@admin.register(CustomInvoice)
class CustomInvoiceAdmin(admin.ModelAdmin):
    list_display = ['invoice_number', 'seller', 'client_name', 'total_amount', 'currency', 'status', 'issue_date', 'due_date']
    list_filter = ['status', 'currency', 'issue_date']
    search_fields = ['invoice_number', 'client_name', 'client_email', 'seller__username_slug']
