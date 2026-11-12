from django.contrib import admin
from .models import UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ['username_slug', 'display_name', 'user', 'is_premium', 'created_at']
    list_filter = ['is_premium', 'created_at']
    search_fields = ['username_slug', 'display_name', 'user__email']
    readonly_fields = ['created_at', 'updated_at']
