from django.contrib import admin
from .models import Conversation, ChatMessage


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    extra = 0
    readonly_fields = ['created_at']


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ['id', 'seller', 'buyer_name', 'buyer_email', 'product', 'ai_enabled', 'is_resolved', 'created_at']
    list_filter = ['ai_enabled', 'is_resolved', 'created_at']
    search_fields = ['buyer_name', 'buyer_email', 'subject', 'seller__username_slug']
    inlines = [ChatMessageInline]


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ['id', 'conversation', 'sender_type', 'sender_name', 'created_at']
    list_filter = ['sender_type', 'created_at']
    search_fields = ['content', 'sender_name', 'conversation__buyer_email']
