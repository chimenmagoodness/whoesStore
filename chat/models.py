import uuid
from django.db import models
from accounts.models import UserProfile
from products.models import Product, Order


class Conversation(models.Model):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='conversations')
    buyer_name = models.CharField(max_length=150)
    buyer_email = models.EmailField()
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='conversations')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='conversations')
    subject = models.CharField(max_length=255, default='General Inquiry')
    buyer_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    ai_enabled = models.BooleanField(default=True, help_text="Allow AI assistant to answer questions in this chat")
    is_resolved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'Conversation'
        verbose_name_plural = 'Conversations'

    def __str__(self):
        return f"Chat with {self.buyer_name} (@{self.seller.username_slug}) - {self.subject}"

    def latest_message(self):
        return self.messages.order_by('-created_at').first()

    def unread_count_for_seller(self):
        return self.messages.filter(sender_type__in=['buyer', 'ai']).count()


class ChatMessage(models.Model):
    SENDER_CHOICES = [
        ('buyer', 'Buyer'),
        ('seller', 'Seller'),
        ('ai', 'AI Assistant'),
    ]

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
    sender_type = models.CharField(max_length=10, choices=SENDER_CHOICES)
    sender_name = models.CharField(max_length=150)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        verbose_name = 'Chat Message'
        verbose_name_plural = 'Chat Messages'

    def __str__(self):
        return f"[{self.get_sender_type_display()}] {self.sender_name}: {self.content[:40]}"
