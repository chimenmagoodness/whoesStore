from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from uuid import uuid4
from accounts.models import UserProfile
from products.models import Order


class SubscriptionPlan(models.Model):
    name = models.CharField(max_length=80)
    slug = models.SlugField(unique=True, max_length=40)
    description = models.TextField(blank=True)
    monthly_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    annual_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='NGN')
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, default=5, validators=[MinValueValidator(0), MaxValueValidator(100)])
    max_products = models.PositiveIntegerField(null=True, blank=True)
    max_links = models.PositiveIntegerField(null=True, blank=True)
    ai_requests_per_month = models.PositiveIntegerField(default=0)
    storage_limit_mb = models.PositiveIntegerField(default=0)
    team_member_limit = models.PositiveIntegerField(default=0)
    features = models.JSONField(default=dict, blank=True)
    custom_domain = models.BooleanField(default=False)
    trial_days = models.PositiveSmallIntegerField(default=0)
    monthly_paystack_plan_code = models.CharField(max_length=100, blank=True)
    annual_paystack_plan_code = models.CharField(max_length=100, blank=True)
    is_visible = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'monthly_price']

    def __str__(self):
        return self.name

    def price_for(self, billing_interval):
        return self.annual_price if billing_interval == Subscription.BILLING_ANNUAL else self.monthly_price

    def paystack_plan_for(self, billing_interval):
        return self.annual_paystack_plan_code if billing_interval == Subscription.BILLING_ANNUAL else self.monthly_paystack_plan_code


class Subscription(models.Model):
    BILLING_MONTHLY = 'monthly'
    BILLING_ANNUAL = 'annual'
    BILLING_CHOICES = [(BILLING_MONTHLY, 'Monthly'), (BILLING_ANNUAL, 'Annual')]
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('trialing', 'Trialing'), ('active', 'Active'),
        ('past_due', 'Past due'), ('grace_period', 'Grace period'),
        ('cancel_at_period_end', 'Cancel at period end'), ('canceled', 'Canceled'),
        ('expired', 'Expired'), ('suspended', 'Suspended'), ('incomplete', 'Incomplete'),
    ]
    LIVE_STATUSES = ('trialing', 'active', 'past_due', 'grace_period', 'cancel_at_period_end')

    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='subscriptions')
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name='subscriptions')
    billing_interval = models.CharField(max_length=10, choices=BILLING_CHOICES, default=BILLING_MONTHLY)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='pending')
    price = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3)
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2)
    starts_at = models.DateTimeField(null=True, blank=True)
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    grace_period_ends_at = models.DateTimeField(null=True, blank=True)
    next_billing_at = models.DateTimeField(null=True, blank=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    payment_provider = models.CharField(max_length=20, default='paystack')
    automatic_renewal = models.BooleanField(default=False)
    provider_subscription_reference = models.CharField(max_length=120, blank=True)
    provider_customer_reference = models.CharField(max_length=120, blank=True)
    last_successful_payment_at = models.DateTimeField(null=True, blank=True)
    last_failed_payment_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['seller', 'status', '-created_at'])]

    def __str__(self):
        return f'{self.seller.username_slug}: {self.plan.name} ({self.status})'


class SubscriptionPayment(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'), ('success', 'Success'), ('failed', 'Failed'),
        ('refunded', 'Refunded'), ('disputed', 'Disputed'),
    ]
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name='payments')
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='subscription_payments')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    plan_name_snapshot = models.CharField(max_length=80, blank=True)
    billing_interval_snapshot = models.CharField(max_length=10, blank=True)
    commission_percent_snapshot = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    reference = models.CharField(max_length=120, unique=True)
    provider_reference = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='pending')
    billing_period_start = models.DateTimeField(null=True, blank=True)
    billing_period_end = models.DateTimeField(null=True, blank=True)
    payment_method = models.CharField(max_length=40, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.CharField(max_length=300, blank=True)
    refund_status = models.CharField(max_length=24, blank=True)
    provider_metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['seller', 'status', '-created_at'])]


class SubscriptionInvoice(models.Model):
    STATUS_CHOICES = [('draft', 'Draft'), ('open', 'Open'), ('paid', 'Paid'), ('void', 'Void'), ('uncollectible', 'Uncollectible')]
    invoice_number = models.CharField(max_length=40, unique=True)
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='subscription_invoices')
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name='invoices')
    payment = models.OneToOneField(SubscriptionPayment, on_delete=models.PROTECT, null=True, blank=True, related_name='invoice')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    billing_period_start = models.DateTimeField(null=True, blank=True)
    billing_period_end = models.DateTimeField(null=True, blank=True)
    issued_at = models.DateTimeField(auto_now_add=True)
    due_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    line_items = models.JSONField(default=list, blank=True)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    class Meta:
        ordering = ['-issued_at']


class SubscriptionEvent(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name='events')
    event_type = models.CharField(max_length=50)
    previous_state = models.CharField(max_length=24, blank=True)
    new_state = models.CharField(max_length=24, blank=True)
    source = models.CharField(max_length=40, default='system')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['subscription', '-created_at'])]


class AIUsage(models.Model):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, related_name='ai_usage')
    period_start = models.DateField()
    request_count = models.PositiveIntegerField(default=0)
    failed_request_count = models.PositiveIntegerField(default=0)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['seller', 'period_start'], name='unique_seller_ai_usage_period')]
        indexes = [models.Index(fields=['seller', '-period_start'])]


class CommissionSettings(models.Model):
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, default=5, validators=[MinValueValidator(0), MaxValueValidator(100)])
    supported_currencies = models.CharField(max_length=100, default='NGN')
    supported_countries = models.CharField(max_length=100, default='NG', help_text='Comma-separated Paystack settlement country codes enabled for seller subaccounts.')
    payment_fee_allocation = models.CharField(max_length=12, choices=[('platform', 'Platform'), ('seller', 'Seller')], default='platform')
    payouts_suspended = models.BooleanField(default=True, help_text='Keep seller payouts disabled until settlement and account verification are operational.')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        permissions = [
            ('manage_finance', 'Can manage platform financial operations'),
            ('manage_subscriptions', 'Can manage seller subscriptions'),
            ('manage_advertising', 'Can manage sponsored advertising'),
            ('manage_support', 'Can manage platform support'),
            ('view_financial_reports', 'Can view financial reports and audit logs'),
        ]

    def __str__(self):
        return 'Platform commission settings'

    @classmethod
    def current(cls):
        from decimal import Decimal
        from django.conf import settings
        default_percent = Decimal(str(getattr(settings, 'PAYSTACK_PLATFORM_COMMISSION_PERCENT', '5.00')))
        obj, _ = cls.objects.get_or_create(pk=1, defaults={'commission_percent': default_percent})
        return obj


class CommissionException(models.Model):
    seller = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='commission_exception')
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)])
    reason = models.CharField(max_length=240, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.seller.username_slug}: {self.commission_percent}%'


class CommissionRule(models.Model):
    seller = models.ForeignKey(UserProfile, on_delete=models.CASCADE, null=True, blank=True, related_name='commission_rules')
    product_category = models.CharField(max_length=20, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(100)])
    fixed_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    priority = models.PositiveSmallIntegerField(default=0)
    effective_from = models.DateTimeField(null=True, blank=True)
    effective_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    reason = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-priority', '-updated_at']
        indexes = [models.Index(fields=['is_active', 'priority', 'effective_from', 'effective_until'])]

    def __str__(self):
        conditions = '/'.join(value for value in (self.country_code, self.currency, self.product_category) if value) or 'all transactions'
        return f'{conditions} commission rule'


class SellerPayoutAccount(models.Model):
    STATUS_CHOICES = [('unverified', 'Unverified'), ('verified', 'Verified'), ('suspended', 'Suspended')]
    ONBOARDING_STATUS_CHOICES = [
        ('not_configured', 'Not configured'), ('bank_verification_pending', 'Bank verification pending'),
        ('bank_verified', 'Bank verified'), ('subaccount_creation_pending', 'Subaccount creation pending'),
        ('admin_review', 'Administrator review'), ('active', 'Active'), ('rejected', 'Rejected'),
        ('suspended', 'Suspended'), ('failed', 'Failed'), ('update_required', 'Update required'),
    ]
    seller = models.OneToOneField(UserProfile, on_delete=models.CASCADE, related_name='payout_account')
    business_name = models.CharField(max_length=120, blank=True)
    legal_business_name = models.CharField(max_length=160, blank=True)
    business_type = models.CharField(max_length=24, blank=True)
    country_code = models.CharField(max_length=2, default='NG')
    currency = models.CharField(max_length=3, default='NGN')
    contact_name = models.CharField(max_length=120, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    bank_code = models.CharField(max_length=30)
    bank_name = models.CharField(max_length=120, blank=True)
    account_number_encrypted = models.TextField(blank=True, help_text='Encrypted at application layer before persistence.')
    account_number_last4 = models.CharField(max_length=4, blank=True)
    account_name = models.CharField(max_length=200, blank=True)
    recipient_code = models.CharField(max_length=120, blank=True)
    subaccount_code = models.CharField(max_length=120, blank=True)
    paystack_subaccount_id = models.PositiveBigIntegerField(null=True, blank=True)
    percentage_charge = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0), MaxValueValidator(100)])
    subaccount_status = models.CharField(max_length=40, default='not_created')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='unverified')
    onboarding_status = models.CharField(max_length=32, choices=ONBOARDING_STATUS_CHOICES, default='not_configured')
    provider_status = models.CharField(max_length=24, default='unknown')
    is_active = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    subaccount_created_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def payment_ready(self):
        return bool(
            self.is_active and self.is_verified and self.onboarding_status == 'active'
            and self.provider_status == 'active' and self.subaccount_status == 'active'
            and self.subaccount_code
        )

    def __str__(self):
        return f'{self.seller.username_slug} payout ••••{self.account_number_last4}'


class SubaccountCreationAttempt(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('uncertain', 'Needs reconciliation'), ('reconciled', 'Reconciled')]
    payout_account = models.ForeignKey(SellerPayoutAccount, on_delete=models.PROTECT, related_name='creation_attempts')
    request_reference = models.UUIDField(default=uuid4, unique=True, editable=False)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='pending')
    provider_http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    safe_error_code = models.CharField(max_length=60, blank=True)
    safe_error_message = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'created_at'])]


class SellerPayoutChangeRequest(models.Model):
    STATUS_CHOICES = [('awaiting_confirmation', 'Awaiting seller confirmation'), ('pending_review', 'Pending administrator review'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('applied', 'Applied'), ('failed', 'Provider update failed')]
    payout_account = models.ForeignKey(SellerPayoutAccount, on_delete=models.PROTECT, related_name='change_requests')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='payout_change_requests')
    bank_code = models.CharField(max_length=30)
    bank_name = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=3)
    account_number_encrypted = models.TextField()
    account_number_last4 = models.CharField(max_length=4)
    resolved_account_name = models.CharField(max_length=200)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='pending_review')
    review_reason = models.CharField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_payout_changes')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'created_at'])]


class SellerPayoutAccountHistory(models.Model):
    payout_account = models.ForeignKey(SellerPayoutAccount, on_delete=models.PROTECT, related_name='history')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='payout_account_history')
    action = models.CharField(max_length=40)
    reason = models.CharField(max_length=500, blank=True)
    old_bank_code = models.CharField(max_length=30, blank=True)
    old_bank_name = models.CharField(max_length=120, blank=True)
    old_account_last4 = models.CharField(max_length=4, blank=True)
    old_subaccount_code = models.CharField(max_length=120, blank=True)
    new_bank_code = models.CharField(max_length=30, blank=True)
    new_bank_name = models.CharField(max_length=120, blank=True)
    new_account_last4 = models.CharField(max_length=4, blank=True)
    new_subaccount_code = models.CharField(max_length=120, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['payout_account', '-created_at'])]


class PaystackSettlement(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('processing', 'Processing'), ('success', 'Settled'), ('failed', 'Failed')]
    payout_account = models.ForeignKey(SellerPayoutAccount, on_delete=models.PROTECT, related_name='settlements')
    provider_settlement_id = models.CharField(max_length=80)
    currency = models.CharField(max_length=10)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    effective_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_fees = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_processed = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    settlement_date = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-settlement_date', '-created_at']
        constraints = [models.UniqueConstraint(fields=['payout_account', 'provider_settlement_id'], name='unique_seller_provider_settlement')]
        indexes = [models.Index(fields=['payout_account', 'status', 'settlement_date'])]

    def __str__(self):
        return f'{self.payout_account} settlement {self.provider_settlement_id}'


class PaystackPayment(models.Model):
    STATUS_CHOICES = [('initialized', 'Initialized'), ('success', 'Success'), ('failed', 'Failed'), ('abandoned', 'Abandoned'), ('partially_refunded', 'Partially refunded'), ('refunded', 'Refunded'), ('disputed', 'Disputed')]
    FEE_ALLOCATION_CHOICES = [('platform', 'Platform'), ('seller', 'Seller')]
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name='paystack_payment')
    settlement = models.ForeignKey(PaystackSettlement, on_delete=models.SET_NULL, null=True, blank=True, related_name='payments')
    reference = models.CharField(max_length=100, unique=True)
    currency = models.CharField(max_length=10)
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_percent_snapshot = models.DecimalField(max_digits=5, decimal_places=2, default=5)
    commission_fixed_snapshot = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    commission_rule_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    seller_plan_snapshot = models.CharField(max_length=80, blank=True)
    platform_commission = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    processing_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    seller_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    fee_allocation = models.CharField(max_length=12, choices=FEE_ALLOCATION_CHOICES, default='platform')
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refund_reference = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='initialized')
    gateway_transaction_id = models.CharField(max_length=100, blank=True)
    failure_reason = models.CharField(max_length=300, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['status', 'created_at']), models.Index(fields=['currency', 'created_at'])]

    def __str__(self):
        return self.reference


class StripePayment(models.Model):
    STATUS_CHOICES = [('initialized', 'Initialized'), ('success', 'Success'), ('failed', 'Failed'), ('partially_refunded', 'Partially refunded'), ('refunded', 'Refunded'), ('disputed', 'Disputed')]
    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name='stripe_payment')
    reference = models.CharField(max_length=120, unique=True)
    checkout_session_id = models.CharField(max_length=255, blank=True, null=True, unique=True)
    payment_intent_id = models.CharField(max_length=255, blank=True)
    currency = models.CharField(max_length=3)
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_percent_snapshot = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    commission_fixed_snapshot = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    commission_rule_snapshot = models.PositiveBigIntegerField(null=True, blank=True)
    seller_plan_snapshot = models.CharField(max_length=80, blank=True)
    platform_commission = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    processing_fee = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refund_reference = models.CharField(max_length=120, blank=True)
    seller_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    fee_allocation = models.CharField(max_length=12, choices=[('platform', 'Platform'), ('seller', 'Seller')], default='platform')
    fee_reconciled = models.BooleanField(default=False)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='initialized')
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['status', 'created_at']), models.Index(fields=['currency', 'created_at'])]

    def __str__(self):
        return self.reference


class FinancialLedgerEntry(models.Model):
    KIND_CHOICES = [
        ('gross_sale', 'Gross sale'), ('sale', 'Seller earnings'),
        ('commission', 'Commission'), ('fee', 'Processing fee'),
        ('refund', 'Refund'), ('chargeback', 'Chargeback'),
        ('payout', 'Payout'), ('subscription', 'Subscription revenue'),
        ('advertising', 'Advertising revenue'), ('adjustment', 'Administrative adjustment'),
        ('reversal', 'Reversal'),
    ]
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='financial_entries')
    payment = models.ForeignKey(PaystackPayment, on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    stripe_payment = models.ForeignKey(StripePayment, on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    subscription_payment = models.ForeignKey('SubscriptionPayment', on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    advertising_payment = models.ForeignKey('AdvertisingPayment', on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    payout = models.ForeignKey('SellerPayout', on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=10)
    reference = models.CharField(max_length=120, unique=True)
    description = models.CharField(max_length=240, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['seller', 'kind', 'created_at'])]

    def save(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError('Financial ledger entries are append-only. Record a reversal or adjustment instead.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from django.core.exceptions import ValidationError
        raise ValidationError('Financial ledger entries cannot be deleted. Record a reversal or adjustment instead.')


class PaystackWebhookEvent(models.Model):
    event_id = models.CharField(max_length=180, unique=True)
    event_type = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    processed = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)
    processing_error = models.CharField(max_length=500, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-received_at']


class SellerPayout(models.Model):
    STATUS_CHOICES = [('pending', 'Pending'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled')]
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='payouts')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=10)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    paystack_transfer_code = models.CharField(max_length=120, blank=True)
    transfer_reference = models.CharField(max_length=120, blank=True)
    admin_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class SubscriptionBillingEvent(models.Model):
    STATUS_CHOICES = [('success', 'Success'), ('failed', 'Failed'), ('refunded', 'Refunded')]
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='subscription_billing_events')
    reference = models.CharField(max_length=120, unique=True)
    amount = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=10)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    billing_period = models.CharField(max_length=10, blank=True)
    gateway_transaction_id = models.CharField(max_length=100, blank=True)
    billed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['seller', 'status', '-created_at'])]

    def __str__(self):
        return self.reference


class FinancialAuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='financial_audit_events',
    )
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80)
    action = models.CharField(max_length=40)
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['object_type', 'object_id', '-created_at'])]

    def __str__(self):
        return f'{self.object_type} {self.object_id}: {self.action}'


class AdvertisingPlacement(models.Model):
    slug = models.SlugField(max_length=50, unique=True, help_text='Display locations: homepage, product_discovery, product_search, store_search, recommended_products, store_discovery, storefront.')
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True)
    requires_moderation = models.BooleanField(default=True)
    max_active_campaigns = models.PositiveSmallIntegerField(default=0, help_text='Zero means no placement-level cap.')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class AdvertisingPackage(models.Model):
    PRICING_CHOICES = [('fixed', 'Fixed duration'), ('daily', 'Daily')]
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=240, blank=True)
    duration_days = models.PositiveSmallIntegerField(default=7)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='NGN')
    pricing_model = models.CharField(max_length=12, choices=PRICING_CHOICES, default='fixed')
    is_active = models.BooleanField(default=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['display_order', 'duration_days', 'price']

    def __str__(self):
        return f'{self.name} · {self.price} {self.currency}'


class AdCampaign(models.Model):
    OBJECT_PRODUCT = 'product'
    OBJECT_STORE = 'store'
    OBJECT_CHOICES = [(OBJECT_PRODUCT, 'Product'), (OBJECT_STORE, 'Store')]
    MATCH_TYPE_CHOICES = [
        ('exact', 'Exact'),
        ('phrase', 'Phrase'),
        ('broad', 'Broad'),
    ]
    PRICING_FIXED = 'fixed'
    PRICING_CPC = 'cpc'
    PRICING_CHOICES = [(PRICING_FIXED, 'Fixed package'), (PRICING_CPC, 'Cost per click')]
    STATUS_CHOICES = [
        ('draft', 'Draft'), ('pending_payment', 'Awaiting payment'),
        ('pending_review', 'Pending review'), ('approved', 'Approved'),
        ('rejected', 'Rejected'), ('paused', 'Paused'), ('suspended', 'Suspended'),
        ('completed', 'Completed'), ('refunded', 'Refunded'),
    ]
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='ad_campaigns')
    placement = models.ForeignKey(AdvertisingPlacement, on_delete=models.PROTECT, related_name='campaigns')
    package = models.ForeignKey(AdvertisingPackage, on_delete=models.PROTECT, related_name='campaigns')
    product = models.ForeignKey('products.Product', on_delete=models.PROTECT, null=True, blank=True, related_name='ad_campaigns')
    object_type = models.CharField(max_length=12, choices=OBJECT_CHOICES)
    pricing_model = models.CharField(max_length=8, choices=PRICING_CHOICES, default=PRICING_FIXED)
    name = models.CharField(max_length=120)
    objective = models.CharField(max_length=120, blank=True)
    target_keywords = models.JSONField(default=list, blank=True)
    negative_keywords = models.JSONField(default=list, blank=True)
    keyword_match_type = models.CharField(max_length=8, choices=MATCH_TYPE_CHOICES, default='broad')
    negative_match_type = models.CharField(max_length=8, choices=MATCH_TYPE_CHOICES, default='phrase')
    max_cpc = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    campaign_budget = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending_payment')
    price_snapshot = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    scheduled_start = models.DateTimeField(null=True, blank=True)
    scheduled_end = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_ad_campaigns')
    moderation_reason = models.CharField(max_length=500, blank=True)
    impressions = models.PositiveBigIntegerField(default=0)
    clicks = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['status', 'scheduled_start', 'scheduled_end'])]
        permissions = [('moderate_adcampaign', 'Can review and moderate advertising campaigns')]

    def __str__(self):
        return self.name

    @property
    def amount_spent(self):
        if self.pricing_model == self.PRICING_CPC:
            return self.max_cpc * self.clicks
        return self.price_snapshot if self.payments.filter(status='success').exists() else 0

    @property
    def remaining_budget(self):
        if self.pricing_model != self.PRICING_CPC:
            return 0
        remaining = self.campaign_budget - self.amount_spent
        return remaining if remaining > 0 else self.campaign_budget * 0


class AdvertisingPayment(models.Model):
    STATUS_CHOICES = [('initialized', 'Initialized'), ('success', 'Success'), ('failed', 'Failed'), ('refund_requested', 'Refund requested'), ('partially_refunded', 'Partially refunded'), ('refunded', 'Refunded')]
    campaign = models.ForeignKey(AdCampaign, on_delete=models.PROTECT, related_name='payments')
    reference = models.CharField(max_length=120, unique=True)
    provider = models.CharField(max_length=20, default='paystack')
    provider_reference = models.CharField(max_length=120, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refund_reference = models.CharField(max_length=120, blank=True)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default='initialized')
    paid_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class SellerAdBalanceEntry(models.Model):
    ENTRY_CHOICES = [('deposit', 'Deposit'), ('campaign_charge', 'Campaign charge'), ('refund', 'Campaign refund')]
    STATUS_CHOICES = [('pending', 'Pending'), ('success', 'Success'), ('failed', 'Failed')]
    seller = models.ForeignKey(UserProfile, on_delete=models.PROTECT, related_name='ad_balance_entries')
    campaign = models.ForeignKey(AdCampaign, on_delete=models.PROTECT, null=True, blank=True, related_name='balance_entries')
    reference = models.CharField(max_length=120, unique=True)
    provider_reference = models.CharField(max_length=120, blank=True)
    provider = models.CharField(max_length=20, default='paystack')
    entry_type = models.CharField(max_length=20, choices=ENTRY_CHOICES)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default='pending')
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['seller', 'currency', 'status'])]


class AdCampaignEvent(models.Model):
    campaign = models.ForeignKey(AdCampaign, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    event_type = models.CharField(max_length=40)
    previous_status = models.CharField(max_length=20, blank=True)
    new_status = models.CharField(max_length=20, blank=True)
    reason = models.CharField(max_length=500, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AdInteraction(models.Model):
    campaign = models.ForeignKey(AdCampaign, on_delete=models.PROTECT, related_name='interactions')
    kind = models.CharField(max_length=12, choices=[('impression', 'Impression'), ('click', 'Click')])
    visitor_key = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['campaign', 'kind', 'visitor_key'], name='unique_ad_visitor_interaction')]
        indexes = [models.Index(fields=['campaign', 'kind', 'created_at'])]
