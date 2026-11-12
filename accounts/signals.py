from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User
from .models import UserProfile
from django.utils.text import slugify


@receiver(post_save, sender=User)
def create_user_profile(sender, instance, created, **kwargs):
    """Auto-create a UserProfile when a new User is registered."""
    if created:
        base_slug = slugify(instance.username)
        slug = base_slug
        counter = 1
        while UserProfile.objects.filter(username_slug=slug).exists():
            slug = f"{base_slug}-{counter}"
            counter += 1
        UserProfile.objects.create(
            user=instance,
            username_slug=slug,
            display_name=instance.get_full_name() or instance.username,
        )


@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    """Save profile whenever user is saved."""
    if hasattr(instance, 'profile'):
        instance.profile.save()
