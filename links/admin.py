from django.contrib import admin
from .models import Link


@admin.register(Link)
class LinkAdmin(admin.ModelAdmin):
    list_display = ['title', 'profile', 'is_active', 'click_count', 'order', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['title', 'url', 'profile__username_slug']
    list_editable = ['is_active', 'order']
