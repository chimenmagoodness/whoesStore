from django.db import models
from accounts.models import UserProfile


class Link(models.Model):
    ICON_CHOICES = [
        ('🔗', 'Generic Link'),
        ('🌐', 'Website'),
        ('📧', 'Email'),
        ('📱', 'Phone'),
        ('🐦', 'Twitter / X'),
        ('📸', 'Instagram'),
        ('💼', 'LinkedIn'),
        ('▶️', 'YouTube'),
        ('🎵', 'TikTok'),
        ('💻', 'GitHub'),
        ('🛒', 'Shop'),
        ('📝', 'Blog'),
        ('🎙️', 'Podcast'),
        ('📰', 'Newsletter'),
        ('💬', 'WhatsApp'),
    ]

    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='links')
    title = models.CharField(max_length=100)
    url = models.URLField(max_length=500)
    icon = models.CharField(max_length=10, choices=ICON_CHOICES, default='🔗')
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    click_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['order', 'created_at']
        verbose_name = 'Link'
        verbose_name_plural = 'Links'

    def __str__(self):
        return f"{self.icon} {self.title} → {self.profile}"
