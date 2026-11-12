from django.db import models
from django.contrib.auth.models import User
from django.utils.text import slugify
import uuid


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    username_slug = models.SlugField(unique=True, max_length=50)
    display_name = models.CharField(max_length=100, blank=True)
    bio = models.TextField(blank=True, max_length=500)
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)
    website = models.URLField(blank=True)
    twitter = models.CharField(max_length=100, blank=True)
    instagram = models.CharField(max_length=100, blank=True)
    is_premium = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'

    def __str__(self):
        return f"@{self.username_slug}"

    def save(self, *args, **kwargs):
        if not self.username_slug:
            base_slug = slugify(self.user.username)
            slug = base_slug
            counter = 1
            while UserProfile.objects.filter(username_slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            self.username_slug = slug
        if not self.display_name:
            self.display_name = self.user.get_full_name() or self.user.username
        super().save(*args, **kwargs)

    def get_public_url(self):
        return f"/@{self.username_slug}/"

    def get_active_links(self):
        return self.links.filter(is_active=True).order_by('order', 'created_at')

    def get_active_products(self):
        return self.products.filter(is_active=True).order_by('-created_at')

    def total_earnings(self):
        from products.models import Order
        from django.db.models import Sum
        result = Order.objects.filter(
            product__profile=self, is_paid=True
        ).aggregate(total=Sum('product__price'))
        return result['total'] or 0

    def total_clicks(self):
        from django.db.models import Sum
        result = self.links.aggregate(total=Sum('click_count'))
        return result['total'] or 0
