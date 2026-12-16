from django.contrib import admin
from django.contrib.auth.models import User
from .models import UserProfile, EmailSubscriber, CustomDomain, UserNotification


@admin.register(UserNotification)
class UserNotificationAdmin(admin.ModelAdmin):
    list_display = ['user', 'title', 'kind', 'is_read', 'created_at']
    list_filter = ['kind', 'is_read', 'created_at']
    search_fields = ['user__username', 'title', 'body']
    readonly_fields = ['created_at']
@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ['username_slug', 'display_name', 'user', 'is_premium', 'created_at']
    list_filter = ['is_premium', 'created_at']
    search_fields = ['username_slug', 'display_name', 'user__email']


@admin.register(EmailSubscriber)
class EmailSubscriberAdmin(admin.ModelAdmin):
    list_display = ['email', 'profile', 'status', 'email_verified', 'subscribed_at']
    list_filter = ['status', 'email_verified', 'subscribed_at']
    search_fields = ['email', 'profile__username_slug']
    readonly_fields = ['subscribed_at', 'unsubscribed_at']
    exclude = ['token']


@admin.register(CustomDomain)
class CustomDomainAdmin(admin.ModelAdmin):
    list_display = ['domain', 'profile', 'is_verified', 'ssl_status', 'verified_at']
    list_filter = ['is_verified', 'ssl_status']
    search_fields = ['domain', 'profile__username_slug']
    readonly_fields = ['verification_token', 'created_at', 'verified_at']
