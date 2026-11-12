from django.contrib import admin
from .models import Product, Order


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ['title', 'profile', 'price', 'is_active', 'download_count', 'sales_count', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['title', 'profile__username_slug']
    readonly_fields = ['download_count', 'created_at', 'updated_at']

    def sales_count(self, obj):
        return obj.sales_count()
    sales_count.short_description = 'Sales'


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ['pk', 'product', 'buyer_email', 'buyer_name', 'amount_paid', 'is_paid', 'created_at']
    list_filter = ['is_paid', 'created_at']
    search_fields = ['buyer_email', 'buyer_name', 'product__title', 'stripe_session_id']
    readonly_fields = ['download_token', 'created_at']
