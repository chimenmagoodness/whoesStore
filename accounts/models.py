from django.conf import settings
from django.db import models
import random
import string
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.text import slugify
from datetime import timedelta
import uuid


class UserNotification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True)
    target_url = models.CharField(max_length=500, blank=True)
    kind = models.CharField(max_length=30, default='info')
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'is_read', '-created_at'])]

    def __str__(self):
        return f'{self.title} ({self.user.username})'


def notify_user(
    user,
    title,
    body='',
    *,
    target_url='',
    kind='info',
    email=False,
    html_body='',
    fail_silently=True,
):
    preference_by_kind = {
        'new_order': 'new_orders',
        'payment_success': 'successful_payments',
        'subscriber': 'new_subscribers',
        'chat': 'customer_messages',
        'ai_handoff': 'ai_escalations',
        'payout': 'payout_updates',
    }
    preference = preference_by_kind.get(kind)
    if preference and hasattr(user, 'profile'):
        preferences = user.profile.notification_preferences or {}
        if not preferences.get(preference, True):
            return None
    notification = UserNotification.objects.create(user=user, title=title, body=body, target_url=target_url, kind=kind)
    if email and user.email:
        from django.core.mail import send_mail
        send_mail(
            title,
            body or title,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
            fail_silently=fail_silently,
            html_message=html_body or None,
        )
    return notification


def _generate_public_id():
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=7))


ANNOUNCEMENT_DURATIONS = [
    ('', 'No expiry — show until cleared'),
    ('1h', '1 hour'),
    ('6h', '6 hours'),
    ('12h', '12 hours'),
    ('1d', '1 day'),
    ('3d', '3 days'),
    ('7d', '7 days'),
    ('14d', '14 days'),
    ('30d', '30 days'),
]
ANNOUNCEMENT_DURATION_DELTAS = {
    '1h': timedelta(hours=1),
    '6h': timedelta(hours=6),
    '12h': timedelta(hours=12),
    '1d': timedelta(days=1),
    '3d': timedelta(days=3),
    '7d': timedelta(days=7),
    '14d': timedelta(days=14),
    '30d': timedelta(days=30),
}


def announcement_expires_at(announcement_text, duration, current_expires_at):
    """End date for an announcement from a submitted duration value."""
    if not (announcement_text or '').strip():
        return None
    if duration == 'keep':
        return current_expires_at
    delta = ANNOUNCEMENT_DURATION_DELTAS.get(duration or '')
    return timezone.now() + delta if delta else None


def announcement_duration_choices(current_expires_at):
    choices = list(ANNOUNCEMENT_DURATIONS)
    if current_expires_at and current_expires_at > timezone.now():
        label = timezone.localtime(current_expires_at).strftime('Keep current end date (%b %d, %Y %H:%M)')
        choices.insert(1, ('keep', label))
    return choices


def announcement_duration_initial(current_expires_at):
    return 'keep' if current_expires_at and current_expires_at > timezone.now() else ''


class PlatformSettings(models.Model):
    registrations_enabled = models.BooleanField(default=True)
    maintenance_mode = models.BooleanField(default=False)
    announcement = models.CharField(max_length=240, blank=True)
    announcement_expires_at = models.DateTimeField(null=True, blank=True)
    announcement_bg_color = models.CharField(max_length=20, default='#0f172a', help_text='Background color (hex)')
    announcement_text_color = models.CharField(max_length=20, default='#ffffff', help_text='Text color (hex)')
    announcement_border_color = models.CharField(max_length=20, default='transparent', help_text='Border color (hex)')
    announcement_image = models.URLField(max_length=500, blank=True, help_text='Optional image URL shown inside the banner')
    announcement_height = models.CharField(max_length=20, default='auto', help_text='Container height, e.g. auto, 60px, 100px')
    home_video_url = models.URLField(blank=True, default='https://www.youtube.com/embed/dQw4w9WgXcQ')
    preferred_payment_provider = models.CharField(max_length=20, choices=[('paystack', 'Paystack'), ('stripe', 'Stripe')], default='paystack')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Platform Settings'
        verbose_name_plural = 'Platform Settings'

    def __str__(self):
        return 'Whosestore platform settings'

    @classmethod
    def current(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def announcement_active(self):
        if not self.announcement:
            return False
        return not self.announcement_expires_at or self.announcement_expires_at > timezone.now()


class UserProfile(models.Model):
    public_id = models.CharField(max_length=7, unique=True, blank=True, editable=False)
    PROFILE_TYPE_CHOICES = [('business', 'Business / Store'), ('personal', 'Personal Brand'), ('bookstore', 'Bookstore & Courses'), ('portfolio', 'Portfolio / Hire Me')]
    ACCOUNT_TYPE_CHOICES = [
        ('seller', 'Creator / Seller'),
        ('professional', 'Professional Portfolio'),
        ('buyer', 'Buyer'),
    ]
    PAYMENT_METHOD_CHOICES = [('paystack', 'Paystack Checkout'), ('stripe', 'Stripe Checkout')]
    THEME_CHOICES = [('honey', 'Honey'), ('ocean', 'Ocean'), ('midnight', 'Midnight'), ('forest', 'Forest'), ('rose', 'Rose'), ('lavender', 'Lavender'), ('charcoal', 'Charcoal')]
    THEME_PALETTES = {'honey': {'dark': False}, 'ocean': {'dark': False}, 'midnight': {'dark': True}, 'forest': {'dark': True}, 'rose': {'dark': False}, 'lavender': {'dark': False}, 'charcoal': {'dark': True}}
    FREE_PRODUCT_LIMIT = 3
    FREE_LINK_LIMIT = 1
    FREE_MESSAGE_LIMIT = 50
    MESSAGE_WINDOW_DAYS = 30
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    username_slug = models.SlugField(unique=True, max_length=50)
    display_name = models.CharField(max_length=100, blank=True)
    account_type = models.CharField(max_length=20, choices=ACCOUNT_TYPE_CHOICES, default='seller')
    profile_type = models.CharField(max_length=20, choices=PROFILE_TYPE_CHOICES, default='business')
    bio = models.TextField(blank=True, max_length=500)
    skills = models.TextField(blank=True, help_text='Skills separated by commas or lines')
    experience = models.TextField(blank=True, help_text='Experience, work history, or portfolio highlights')
    portfolio_projects = models.TextField(blank=True, help_text='One project per line: Project title | URL | Short description')
    services = models.TextField(blank=True, help_text='One service per line: Service title | Description | Price (optional)')
    education = models.TextField(blank=True, help_text='One education entry per line: Degree | Institution | Period (optional)')
    is_hiring = models.BooleanField(default=False, help_text='Show that you are available for work')
    subscriber_form_enabled = models.BooleanField(default=False)
    subscriber_heading = models.CharField(max_length=120, default='Stay in the loop')
    subscriber_description = models.CharField(max_length=300, blank=True, default='Subscribe for updates, new products, exclusive offers, and announcements.')
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)
    cover_image = models.ImageField(upload_to='store_covers/', blank=True, null=True)
    is_sponsored = models.BooleanField(default=False, help_text='Feature this store in sponsored placements')
    website = models.URLField(blank=True)
    twitter = models.CharField(max_length=100, blank=True)
    instagram = models.CharField(max_length=100, blank=True)
    accepted_payment_methods = models.CharField(max_length=250, default='paystack', help_text='Comma-separated configured checkout options')
    payment_instructions = models.TextField(max_length=1200, blank=True)
    payment_links = models.TextField(max_length=2000, blank=True, help_text='One customer-facing payment link per line as Label | https://...')
    is_premium = models.BooleanField(default=False)
    subscription_status = models.CharField(max_length=30, default='free')
    stripe_customer_id = models.CharField(max_length=255, blank=True)
    stripe_subscription_id = models.CharField(max_length=255, blank=True)
    theme = models.CharField(max_length=20, choices=THEME_CHOICES, default='honey')
    PORTFOLIO_THEME_CHOICES = [('default', 'Default'), ('dark_modern', 'Dark Modern Professional'), ('elegant_profile', 'Elegant Profile Card'), ('bold_editorial', 'Bold Editorial'), ('minimalist_modern', 'Minimalist Modern'), ('olivia_designer', 'Olivia Designer'), ('codecraft', 'CodeCraft Developer'), ('maya_web_studio', 'Maya Web Studio'), ('volume_one', 'Volume One Studios'), ('pixelcraft', 'PixelCraft')]
    portfolio_theme = models.CharField(max_length=30, choices=PORTFOLIO_THEME_CHOICES, default='default')
    paystack_customer_code = models.CharField(max_length=100, blank=True)
    paystack_subscription_code = models.CharField(max_length=100, blank=True)
    paystack_renewal_at = models.DateTimeField(null=True, blank=True)
    paystack_email_token = models.CharField(max_length=255, blank=True)
    paystack_reference = models.CharField(max_length=100, blank=True)
    paystack_plan_code = models.CharField(max_length=100, blank=True)
    paystack_billing_period = models.CharField(max_length=10, blank=True)
    paystack_expected_amount = models.PositiveBigIntegerField(default=0)
    store_currency = models.CharField(max_length=3, default='NGN')
    store_name = models.CharField(max_length=120, blank=True)
    store_description = models.CharField(max_length=1000, blank=True)
    store_policies = models.TextField(max_length=3000, blank=True)
    store_contact_email = models.EmailField(blank=True)
    store_phone = models.CharField(max_length=40, blank=True)
    store_location = models.CharField(max_length=160, blank=True)
    store_hours = models.CharField(max_length=500, blank=True)
    STORE_WEEKDAY_CHOICES = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]
    store_open_day = models.CharField(max_length=10, choices=STORE_WEEKDAY_CHOICES, blank=True)
    store_close_day = models.CharField(max_length=10, choices=STORE_WEEKDAY_CHOICES, blank=True)
    store_announcement = models.CharField(max_length=300, blank=True)
    store_announcement_expires_at = models.DateTimeField(null=True, blank=True)
    store_announcement_bg_color = models.CharField(max_length=20, default='#fefce8', help_text='Background color (hex)')
    store_announcement_text_color = models.CharField(max_length=20, default='#854d0e', help_text='Text color (hex)')
    store_announcement_border_color = models.CharField(max_length=20, default='#fef3c7', help_text='Border color (hex)')
    store_announcement_image = models.URLField(max_length=500, blank=True, help_text='Optional image URL shown inside the banner')
    store_announcement_height = models.CharField(max_length=20, default='auto', help_text='Container height, e.g. auto, 60px, 100px')
    store_logo = models.ImageField(upload_to='store_logos/', blank=True, null=True)
    store_visible = models.BooleanField(default=True)
    notification_preferences = models.JSONField(default=dict, blank=True)
    account_deletion_requested_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Profile'
        verbose_name_plural = 'User Profiles'

    def __str__(self):
        return f'@{self.username_slug}'

    @property
    def store_announcement_active(self):
        if not self.store_announcement:
            return False
        return not self.store_announcement_expires_at or self.store_announcement_expires_at > timezone.now()

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = 'str' + _generate_public_id()[3:]
        if not self.username_slug:
            base = slugify(self.user.username)
            slug = base
            counter = 1
            while UserProfile.objects.filter(username_slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base}-{counter}'
                counter += 1
            self.username_slug = slug
        if not self.display_name:
            self.display_name = self.user.get_full_name() or self.user.username
        super().save(*args, **kwargs)

    def has_paid_plan(self):
        from .entitlements import has_paid_entitlement
        return has_paid_entitlement(self)

    def message_count_in_current_window(self):
        from chat.models import ChatMessage
        return ChatMessage.objects.filter(conversation__seller=self, created_at__gte=timezone.now() - timedelta(days=self.MESSAGE_WINDOW_DAYS)).count()

    @property
    def twitter_url(self):
        value = self.twitter.strip()
        return value if value.startswith(('https://', 'http://')) else f'https://x.com/{value.lstrip("@").rstrip()}'

    @property
    def instagram_url(self):
        value = self.instagram.strip()
        return value if value.startswith(('https://', 'http://')) else f'https://instagram.com/{value.lstrip("@").rstrip()}'

    def can_add_product(self):
        from .entitlements import can_add_product
        return can_add_product(self)

    def can_add_link(self):
        from .entitlements import can_add_link
        return can_add_link(self)

    def can_receive_message(self, additional=1):
        from .entitlements import plan_for_profile
        plan = plan_for_profile(self)
        limit = self.FREE_MESSAGE_LIMIT if plan is None else plan.features.get('messages_per_30_days')
        return limit is None or self.message_count_in_current_window() + additional <= limit

    def get_public_url(self):
        return f'/@{self.username_slug}/'

    def get_active_links(self):
        return self.links.filter(is_active=True).order_by('order', 'created_at')

    def get_active_products(self):
        return self.products.filter(is_active=True).prefetch_related('images').order_by('-created_at')

    def total_earnings(self):
        from products.models import Order
        from django.db.models import Sum
        return Order.objects.filter(product__profile=self, is_paid=True).aggregate(total=Sum('product__price'))['total'] or 0

    def total_clicks(self):
        from django.db.models import Sum
        return self.links.aggregate(total=Sum('click_count'))['total'] or 0


class EmailSubscriber(models.Model):
    STATUS_CHOICES = [('pending', 'Pending verification'), ('active', 'Active'), ('unsubscribed', 'Unsubscribed')]
    profile = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='subscribers')
    email = models.EmailField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='pending')
    subscribed_at = models.DateTimeField(auto_now_add=True)
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    email_verified = models.BooleanField(default=False)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['profile', 'email'], name='unique_email_subscriber_per_profile')]
        indexes = [models.Index(fields=['profile', 'status', 'subscribed_at'])]

    def __str__(self):
        return f'{self.email} ({self.profile.username_slug})'


class CustomDomain(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_PENDING_DNS = 'pending_dns'
    STATUS_VERIFYING = 'verifying'
    STATUS_DNS_VERIFIED = 'dns_verified'
    STATUS_SSL_PENDING = 'ssl_pending'
    STATUS_ACTIVE = 'active'
    STATUS_FAILED = 'failed'
    STATUS_SUSPENDED = 'suspended'
    STATUS_REMOVED = 'removed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_PENDING_DNS, 'Pending DNS'),
        (STATUS_VERIFYING, 'Verifying'),
        (STATUS_DNS_VERIFIED, 'DNS verified'),
        (STATUS_SSL_PENDING, 'SSL pending'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_SUSPENDED, 'Suspended'),
        (STATUS_REMOVED, 'Removed'),
    ]
    SSL_NOT_STARTED = 'not_started'
    SSL_PENDING = 'pending'
    SSL_ACTIVE = 'active'
    SSL_FAILED = 'failed'
    SSL_EXPIRED = 'expired'
    SSL_CHOICES = [
        (SSL_NOT_STARTED, 'Not started'),
        (SSL_PENDING, 'Pending'),
        (SSL_ACTIVE, 'Active'),
        (SSL_FAILED, 'Failed'),
        (SSL_EXPIRED, 'Expired'),
    ]
    # Statuses during which the domain may serve the storefront.
    SERVING_STATUSES = {STATUS_DNS_VERIFIED, STATUS_SSL_PENDING, STATUS_ACTIVE}
    # Statuses that must never route to a seller.
    BLOCKED_STATUSES = {STATUS_SUSPENDED, STATUS_REMOVED, STATUS_FAILED}

    profile = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='custom_domain')
    domain = models.CharField(max_length=253, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    ssl_status = models.CharField(max_length=20, choices=SSL_CHOICES, default=SSL_NOT_STARTED)
    verification_token = models.UUIDField(default=uuid.uuid4, editable=False)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    ssl_verified_at = models.DateTimeField(null=True, blank=True)
    ssl_expires_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)
    last_verification_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    provider = models.CharField(max_length=40, blank=True, default='')
    provider_host_id = models.CharField(max_length=120, blank=True, default='')
    is_primary = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['domain', 'status'])]

    def __str__(self):
        return self.domain

    @staticmethod
    def normalize_domain(raw):
        """Return a normalized lowercase hostname, or '' if invalid."""
        if not raw:
            return ''
        value = raw.strip().lower().rstrip('.')
        if '://' in value:
            value = value.split('://', 1)[1]
        value = value.split('/', 1)[0]
        value = value.split('@', 1)[-1]
        value = value.split(':', 1)[0]
        return value

    def save(self, *args, **kwargs):
        normalized = self.normalize_domain(self.domain)
        if normalized:
            self.domain = normalized
        super().save(*args, **kwargs)

    @property
    def is_serving(self):
        return (
            self.is_verified
            and self.status not in self.BLOCKED_STATUSES
            and self.status in self.SERVING_STATUSES
        )

    @property
    def dns_record_name(self):
        return f'_whosestore-verification.{self.domain}'

    @property
    def dns_record_value(self):
        return f'whosestore-verification={self.verification_token}'
