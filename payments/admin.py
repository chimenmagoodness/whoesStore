from django.contrib import admin
from .models import (
    CommissionSettings,
    CommissionException,
    FinancialAuditLog,
    FinancialLedgerEntry,
    PaystackPayment,
    PaystackWebhookEvent,
    PaystackSettlement,
    SellerPayout,
    SellerPayoutAccount,
    SellerPayoutAccountHistory,
    SellerPayoutChangeRequest,
    SubaccountCreationAttempt,
    SubscriptionBillingEvent,
    AIUsage,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionPayment,
    SubscriptionPlan,
    SellerAdBalanceEntry,
)


def _audit_admin_change(request, obj, previous, fields, action):
    changes = {}
    if previous:
        for field in fields:
            old_value = str(getattr(previous, field))
            new_value = str(getattr(obj, field))
            if old_value != new_value:
                changes[field] = {'from': old_value, 'to': new_value}
    FinancialAuditLog.objects.create(
        actor=request.user,
        object_type=obj._meta.label_lower,
        object_id=str(obj.pk),
        action=action,
        changes=changes,
    )


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'slug', 'monthly_price', 'annual_price', 'currency', 'commission_percent', 'is_active', 'is_visible', 'display_order']
    list_filter = ['is_active', 'is_visible', 'currency', 'custom_domain']
    search_fields = ['name', 'slug']
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['display_order', 'monthly_price']

    def save_model(self, request, obj, form, change):
        previous = SubscriptionPlan.objects.get(pk=obj.pk) if change else None
        super().save_model(request, obj, form, change)
        _audit_admin_change(
            request, obj, previous,
            ('name', 'monthly_price', 'annual_price', 'currency', 'commission_percent',
             'max_products', 'max_links', 'ai_requests_per_month', 'storage_limit_mb',
             'team_member_limit', 'features', 'custom_domain', 'trial_days',
             'monthly_paystack_plan_code', 'annual_paystack_plan_code', 'is_visible', 'is_active'),
            'updated' if change else 'created',
        )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ['seller', 'plan', 'billing_interval', 'status', 'price', 'currency', 'next_billing_at', 'created_at']
    list_filter = ['status', 'billing_interval', 'currency', 'plan']
    search_fields = ['seller__username_slug', 'seller__user__email', 'provider_subscription_reference']
    readonly_fields = [field.name for field in Subscription._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):
    list_display = ['reference', 'seller', 'amount', 'currency', 'status', 'paid_at', 'created_at']
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['reference', 'provider_reference', 'seller__username_slug', 'seller__user__email']
    readonly_fields = [field.name for field in SubscriptionPayment._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):
    list_display = ['invoice_number', 'seller', 'amount', 'currency', 'status', 'issued_at', 'paid_at']
    list_filter = ['status', 'currency', 'issued_at']
    search_fields = ['invoice_number', 'seller__username_slug', 'seller__user__email']
    readonly_fields = [field.name for field in SubscriptionInvoice._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionEvent)
class SubscriptionEventAdmin(admin.ModelAdmin):
    list_display = ['subscription', 'event_type', 'previous_state', 'new_state', 'source', 'created_at']
    list_filter = ['event_type', 'source', 'created_at']
    search_fields = ['subscription__seller__username_slug', 'event_type']
    readonly_fields = [field.name for field in SubscriptionEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AIUsage)
class AIUsageAdmin(admin.ModelAdmin):
    list_display = ['seller', 'period_start', 'request_count', 'failed_request_count', 'input_tokens', 'output_tokens']
    list_filter = ['period_start']
    search_fields = ['seller__username_slug', 'seller__user__email']
    readonly_fields = [field.name for field in AIUsage._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CommissionSettings)
class CommissionSettingsAdmin(admin.ModelAdmin):
    list_display = ['commission_percent', 'supported_currencies', 'payment_fee_allocation', 'payouts_suspended', 'updated_at']

    def save_model(self, request, obj, form, change):
        previous = CommissionSettings.objects.get(pk=obj.pk) if change else None
        super().save_model(request, obj, form, change)
        _audit_admin_change(
            request, obj, previous,
            ('commission_percent', 'supported_currencies', 'payment_fee_allocation', 'payouts_suspended'),
            'updated' if change else 'created',
        )


@admin.register(CommissionException)
class CommissionExceptionAdmin(admin.ModelAdmin):
    list_display = ['seller', 'commission_percent', 'reason', 'updated_at']
    search_fields = ['seller__username_slug', 'reason']

    def save_model(self, request, obj, form, change):
        previous = CommissionException.objects.get(pk=obj.pk) if change else None
        super().save_model(request, obj, form, change)
        _audit_admin_change(
            request, obj, previous, ('seller_id', 'commission_percent', 'reason'),
            'updated' if change else 'created',
        )


@admin.register(SellerPayoutAccount)
class SellerPayoutAccountAdmin(admin.ModelAdmin):
    list_display = ['seller', 'bank_name', 'account_name', 'account_number_last4', 'onboarding_status', 'provider_status', 'updated_at']
    search_fields = ['seller__username_slug', 'account_name', 'account_number_last4']
    readonly_fields = [
        'seller', 'bank_code', 'bank_name', 'account_name',
        'account_number_last4', 'recipient_code', 'subaccount_code', 'subaccount_status',
        'updated_at',
    ]
    exclude = ['account_number_encrypted']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        previous = SellerPayoutAccount.objects.get(pk=obj.pk) if change else None
        super().save_model(request, obj, form, change)
        _audit_admin_change(request, obj, previous, ('status',), 'updated' if change else 'created')


@admin.register(PaystackPayment)
class PaystackPaymentAdmin(admin.ModelAdmin):
    list_display = ['reference', 'order', 'currency', 'gross_amount', 'platform_commission', 'seller_amount', 'status', 'created_at']
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['reference', 'order__buyer_email', 'order__product__title']
    readonly_fields = [
        'order', 'reference', 'currency', 'gross_amount', 'platform_commission',
        'processing_fee', 'seller_amount', 'fee_allocation', 'refunded_amount',
        'refund_reference', 'status', 'gateway_transaction_id', 'failure_reason',
        'paid_at', 'created_at', 'updated_at',
    ]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubaccountCreationAttempt)
class SubaccountCreationAttemptAdmin(admin.ModelAdmin):
    list_display = ['payout_account', 'request_reference', 'status', 'provider_http_status', 'created_at', 'completed_at']
    list_filter = ['status', 'created_at']
    search_fields = ['payout_account__seller__username_slug', 'request_reference', 'safe_error_code']
    readonly_fields = [field.name for field in SubaccountCreationAttempt._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerPayoutChangeRequest)
class SellerPayoutChangeRequestAdmin(admin.ModelAdmin):
    list_display = ['payout_account', 'bank_name', 'account_number_last4', 'currency', 'status', 'created_at']
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['payout_account__seller__username_slug', 'bank_name', 'account_number_last4']
    readonly_fields = [field.name for field in SellerPayoutChangeRequest._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerPayoutAccountHistory)
class SellerPayoutAccountHistoryAdmin(admin.ModelAdmin):
    list_display = ['payout_account', 'action', 'actor', 'created_at']
    list_filter = ['action', 'created_at']
    search_fields = ['payout_account__seller__username_slug', 'reason']
    readonly_fields = [field.name for field in SellerPayoutAccountHistory._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FinancialLedgerEntry)
class FinancialLedgerEntryAdmin(admin.ModelAdmin):
    list_display = ['seller', 'kind', 'amount', 'currency', 'reference', 'created_at']
    list_filter = ['kind', 'currency', 'created_at']
    search_fields = ['seller__username_slug', 'reference']
    readonly_fields = ['seller', 'payment', 'kind', 'amount', 'currency', 'reference', 'description', 'created_at']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerAdBalanceEntry)
class SellerAdBalanceEntryAdmin(admin.ModelAdmin):
    list_display = ['seller', 'entry_type', 'amount', 'currency', 'status', 'reference', 'created_at']
    list_filter = ['entry_type', 'status', 'currency', 'created_at']
    search_fields = ['seller__username_slug', 'reference', 'provider_reference']
    readonly_fields = [field.name for field in SellerAdBalanceEntry._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaystackWebhookEvent)
class PaystackWebhookEventAdmin(admin.ModelAdmin):
    list_display = ['event_id', 'event_type', 'processed', 'received_at', 'processed_at']
    list_filter = ['event_type', 'processed', 'received_at']
    readonly_fields = ['event_id', 'event_type', 'payload', 'processed', 'attempts', 'processing_error', 'received_at', 'processed_at']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaystackSettlement)
class PaystackSettlementAdmin(admin.ModelAdmin):
    list_display = ['payout_account', 'provider_settlement_id', 'currency', 'effective_amount', 'status', 'settlement_date', 'last_synced_at']
    list_filter = ['status', 'currency', 'settlement_date']
    search_fields = ['payout_account__seller__username_slug', 'provider_settlement_id']
    readonly_fields = [field.name for field in PaystackSettlement._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerPayout)
class SellerPayoutAdmin(admin.ModelAdmin):
    list_display = ['seller', 'amount', 'currency', 'status', 'paystack_transfer_code', 'created_at']
    list_filter = ['status', 'currency', 'created_at']
    search_fields = ['seller__username_slug', 'paystack_transfer_code']

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        previous = None
        if change:
            previous = SellerPayout.objects.get(pk=obj.pk)
        super().save_model(request, obj, form, change)
        _audit_admin_change(
            request, obj, previous,
            ('seller_id', 'amount', 'currency', 'status', 'paystack_transfer_code', 'transfer_reference', 'admin_note'),
            'updated' if change else 'created',
        )


@admin.register(SubscriptionBillingEvent)
class SubscriptionBillingEventAdmin(admin.ModelAdmin):
    list_display = ['seller', 'reference', 'amount', 'currency', 'status', 'billing_period', 'billed_at']
    list_filter = ['status', 'currency', 'billing_period']
    search_fields = ['seller__username_slug', 'reference', 'gateway_transaction_id']
    readonly_fields = [field.name for field in SubscriptionBillingEvent._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FinancialAuditLog)
class FinancialAuditLogAdmin(admin.ModelAdmin):
    list_display = ['actor', 'object_type', 'object_id', 'action', 'created_at']
    list_filter = ['object_type', 'action', 'created_at']
    search_fields = ['object_id', 'actor__username']
    readonly_fields = [field.name for field in FinancialAuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
