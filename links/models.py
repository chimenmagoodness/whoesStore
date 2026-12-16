from django.db import models
from accounts.models import UserProfile


class Link(models.Model):
    ICON_CHOICES = [
        ('link', 'Generic Link'),
        ('globe', 'Website / Portfolio'),
        ('mail', 'Email'),
        ('phone', 'Phone / Contact'),
        ('twitter', 'Twitter / X'),
        ('instagram', 'Instagram'),
        ('linkedin', 'LinkedIn'),
        ('youtube', 'YouTube'),
        ('music', 'TikTok / Music'),
        ('github', 'GitHub / Code'),
        ('shopping-bag', 'Store / Merch'),
        ('file-text', 'Blog / Article'),
        ('mic', 'Podcast / Audio'),
        ('newspaper', 'Newsletter'),
        ('message-circle', 'Community / WhatsApp'),
        ('credit-card', 'Payment Link'),
    ]

    EMOJI_TO_LUCIDE = {
        '🔗': 'link',
        '🌐': 'globe',
        '📧': 'mail',
        '📱': 'phone',
        '🐦': 'twitter',
        '📸': 'instagram',
        '💼': 'linkedin',
        '▶️': 'youtube',
        '🎵': 'music',
        '💻': 'github',
        '🛒': 'shopping-bag',
        '📝': 'file-text',
        '🎙️': 'mic',
        '📰': 'newspaper',
        '💬': 'message-circle',
    }

    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='links')
    title = models.CharField(max_length=100)
    url = models.URLField(max_length=500)
    icon = models.CharField(max_length=30, choices=ICON_CHOICES, default='link')
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    click_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'created_at']
        verbose_name = 'Link'
        verbose_name_plural = 'Links'

    def get_absolute_url(self):
        return f"{self.url}"

    def clean(self):
        if self.icon == 'credit-card' and not self.url.startswith(('https://', 'http://')):
            from django.core.exceptions import ValidationError
            raise ValidationError({'url': 'Payment links must use a valid secure URL.'})

    def __str__(self):
        return f"{self.title} ({self.icon}) → @{self.profile.username_slug}"

    def lucide_icon(self):
        if self.icon in self.EMOJI_TO_LUCIDE:
            return self.EMOJI_TO_LUCIDE[self.icon]
        return self.icon or 'link'


class LinkClick(models.Model):
    link = models.ForeignKey('links.Link', on_delete=models.CASCADE, related_name='click_events')
    clicked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-clicked_at']
