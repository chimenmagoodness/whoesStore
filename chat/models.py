import hashlib
import re
import uuid
from django.db import models
from accounts.models import UserProfile
from products.models import Product, Order


def question_key_for(question):
    normalized = re.sub(r'\s+', ' ', question).strip().casefold()
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()


class AssistantConfiguration(models.Model):
    TONE_CHOICES = [('friendly', 'Friendly'), ('professional', 'Professional'), ('concise', 'Concise')]
    seller = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='assistant_configuration')
    enabled = models.BooleanField(default=True)
    assistant_name = models.CharField(max_length=80, default='Store Assistant')
    welcome_message = models.CharField(max_length=300, blank=True, default='Hi! Ask me about this store or its products.')
    tone = models.CharField(max_length=20, choices=TONE_CHOICES, default='friendly')
    custom_instructions = models.TextField(max_length=2000, blank=True)
    gemini_api_key_encrypted = models.TextField(blank=True)
    recommend_products = models.BooleanField(default=True)
    offer_product_links = models.BooleanField(default=True)
    human_handoff = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.assistant_name} (@{self.seller.username_slug})'


class StoreFAQ(models.Model):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='store_faqs')
    knowledge_source = models.ForeignKey(
        'StoreKnowledgeSource',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='generated_faqs',
    )
    question = models.CharField(max_length=300)
    answer = models.TextField(max_length=3000)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['question']
        indexes = [models.Index(fields=['seller', 'is_active'])]

    def __str__(self):
        return f'{self.question} (@{self.seller.username_slug})'


class StoreKnowledgeSource(models.Model):
    SOURCE_CHOICES = [('text', 'Custom text'), ('pdf', 'PDF document')]
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='assistant_knowledge_sources')
    title = models.CharField(max_length=160)
    source_type = models.CharField(max_length=10, choices=SOURCE_CHOICES, default='text')
    source_filename = models.CharField(max_length=255, blank=True)
    content = models.TextField()
    content_hash = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['title']
        indexes = [models.Index(fields=['seller', 'source_type'])]

    def __str__(self):
        return f'{self.title} (@{self.seller.username_slug})'


class StoreQuestionAnswer(models.Model):
    ANSWER_SOURCE_CHOICES = [('manual', 'Manually written'), ('ai', 'AI generated')]
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='saved_assistant_answers')
    question_key = models.CharField(max_length=64)
    question = models.TextField()
    answer = models.TextField(max_length=4000)
    answer_source = models.CharField(max_length=10, choices=ANSWER_SOURCE_CHOICES, default='manual')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['question']
        constraints = [
            models.UniqueConstraint(fields=['seller', 'question_key'], name='chat_unique_seller_question_answer'),
        ]

    def __str__(self):
        return f'{self.question[:80]} (@{self.seller.username_slug})'


class Conversation(models.Model):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='conversations')
    buyer_name = models.CharField(max_length=150)
    buyer_email = models.EmailField()
    buyer_city = models.CharField(max_length=100, blank=True)
    buyer_state = models.CharField(max_length=100, blank=True)
    buyer_country = models.CharField(max_length=100, blank=True, default='')
    waiting_for_location = models.BooleanField(default=False)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name='conversations')
    order = models.ForeignKey(Order, on_delete=models.SET_NULL, null=True, blank=True, related_name='conversations')
    subject = models.CharField(max_length=255, default='General Inquiry')
    buyer_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    ai_enabled = models.BooleanField(default=True, help_text="Allow AI assistant to answer questions in this chat")
    handoff_requested = models.BooleanField(default=False)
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
    recommended_products = models.ManyToManyField(
        Product,
        blank=True,
        related_name='recommended_in_chat_messages',
    )
    product_reference = models.ForeignKey(
        Product,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='referenced_in_chat_messages',
    )
    recommendations_pending = models.BooleanField(default=False)
    sender_type = models.CharField(max_length=10, choices=SENDER_CHOICES)
    sender_name = models.CharField(max_length=150)
    content = models.TextField()
    is_unanswered = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        verbose_name = 'Chat Message'
        verbose_name_plural = 'Chat Messages'

    def __str__(self):
        return f"[{self.get_sender_type_display()}] {self.sender_name}: {self.content[:40]}"


class DeliveryZone(models.Model):
    """Seller-defined delivery time estimate for a specific location."""
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='delivery_zones')
    location_name = models.CharField(max_length=120, help_text='e.g. Lagos, Abuja, Other Nigerian cities')
    country = models.CharField(max_length=100, blank=True, help_text='Leave blank to match any country')
    state = models.CharField(max_length=100, blank=True, help_text='Leave blank to match any state')
    city = models.CharField(max_length=100, blank=True, help_text='Leave blank to match any city')
    delivery_days_estimate = models.PositiveIntegerField(help_text='Estimated delivery in days')
    delivery_fee = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text='Optional delivery fee for this zone (blank = not configured)')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['location_name']
        indexes = [models.Index(fields=['seller', 'is_active'])]
        unique_together = [['seller', 'location_name', 'country', 'state', 'city']]

    def __str__(self):
        return f'{self.location_name} → {self.delivery_days_estimate} days (@{self.seller.username_slug})'


class StoreKnowledgeInstallation(models.Model):
    STATUS_CHOICES = [
        ('not_installed', 'Not installed'),
        ('preparing', 'Preparing knowledge'),
        ('installing', 'Installing knowledge'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('update_available', 'Update available'),
        ('updating', 'Updating'),
        ('reinstalling', 'Reinstalling'),
    ]
    seller = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='knowledge_installation')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='not_installed')
    version = models.PositiveIntegerField(default=0)
    products_indexed = models.PositiveIntegerField(default=0)
    documents_processed = models.PositiveIntegerField(default=0)
    last_installed_at = models.DateTimeField(null=True, blank=True)
    last_updated_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.seller.username_slug}: {self.status} (v{self.version})'


class StoreKnowledgeDocument(models.Model):
    CATEGORY_CHOICES = [
        ('store_info', 'Store information'),
        ('product', 'Product catalogue'),
        ('shopping', 'Shopping assistance'),
        ('policy', 'Store policies'),
        ('payment', 'Payment instructions'),
        ('order', 'Order support'),
        ('delivery', 'Delivery and logistics'),
        ('returns', 'Returns and refunds'),
        ('support', 'Customer support'),
    ]
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='knowledge_documents')
    installation = models.ForeignKey(StoreKnowledgeInstallation, on_delete=models.CASCADE, related_name='documents')
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    title = models.CharField(max_length=200)
    content = models.TextField()
    source_reference = models.CharField(max_length=200, blank=True)
    content_hash = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['seller', 'category'])]

    def __str__(self):
        return f'{self.title} ({self.category})'


class ProfessionalResume(models.Model):
    """Resume/CV uploaded by a professional account to power their personal AI assistant."""
    profile = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='professional_resume')
    file = models.FileField(upload_to='professional_resumes/')
    extracted_text = models.TextField(blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'Resume for @{self.profile.username_slug}'


class ProfessionalAIConfig(models.Model):
    """AI configuration for a professional account — separate from the store AI (AssistantConfiguration).

    A professional's assistant answers questions from their uploaded resume and can hand
    the conversation over to the professional owner when it cannot answer.
    """
    TONE_CHOICES = [('friendly', 'Friendly'), ('professional', 'Professional'), ('concise', 'Concise')]
    profile = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='professional_ai_config')
    enabled = models.BooleanField(default=True)
    assistant_name = models.CharField(max_length=80, default='Career Assistant')
    welcome_message = models.CharField(max_length=300, blank=True, default="Hi! I'm your AI career assistant. Ask me about my background and experience.")
    tone = models.CharField(max_length=20, choices=TONE_CHOICES, default='professional')
    custom_instructions = models.TextField(max_length=2000, blank=True)
    gemini_api_key_encrypted = models.TextField(blank=True)
    recommend_products = models.BooleanField(default=False)
    offer_product_links = models.BooleanField(default=False)
    human_handoff = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.assistant_name} (@{self.profile.username_slug})'


def ai_configuration_for(seller):
    """Return the active AI configuration for a seller or professional profile.

    Store accounts use AssistantConfiguration (store AI); professional accounts use
    ProfessionalAIConfig (professional/resume AI). The two are separate systems.
    """
    if getattr(seller, 'account_type', '') == 'professional':
        return ProfessionalAIConfig.objects.filter(profile=seller, enabled=True).first()
    return AssistantConfiguration.objects.filter(seller=seller, enabled=True).first()
