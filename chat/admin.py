from django.contrib import admin
from .models import Conversation, ChatMessage, AssistantConfiguration, StoreFAQ, StoreKnowledgeSource, StoreQuestionAnswer


@admin.register(AssistantConfiguration)
class AssistantConfigurationAdmin(admin.ModelAdmin):
    list_display = ['seller', 'assistant_name', 'enabled', 'tone', 'updated_at']
    list_filter = ['enabled', 'tone']
    search_fields = ['seller__username_slug', 'assistant_name']
    exclude = ['gemini_api_key_encrypted']


@admin.register(StoreFAQ)
class StoreFAQAdmin(admin.ModelAdmin):
    list_display = ['seller', 'question', 'is_active', 'updated_at']
    list_filter = ['is_active']
    search_fields = ['seller__username_slug', 'question', 'answer']


@admin.register(StoreKnowledgeSource)
class StoreKnowledgeSourceAdmin(admin.ModelAdmin):
    list_display = ['seller', 'title', 'source_type', 'updated_at']
    list_filter = ['source_type', 'created_at']
    search_fields = ['seller__username_slug', 'title', 'source_filename']
    readonly_fields = [field.name for field in StoreKnowledgeSource._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(StoreQuestionAnswer)
class StoreQuestionAnswerAdmin(admin.ModelAdmin):
    list_display = ['seller', 'question', 'answer_source', 'updated_at']
    list_filter = ['answer_source', 'updated_at']
    search_fields = ['seller__username_slug', 'question', 'answer']
    readonly_fields = [field.name for field in StoreQuestionAnswer._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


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
