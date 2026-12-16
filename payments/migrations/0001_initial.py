from django.db import migrations, models
import django.core.validators
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [('accounts', '0012_userprofile_store_settings'), ('products', '0005_review_is_reported')]
    operations = [
        migrations.CreateModel(name='CommissionSettings', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('commission_percent', models.DecimalField(decimal_places=2, default=5, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
            ('supported_currencies', models.CharField(default='NGN', max_length=100)),
            ('payment_fee_allocation', models.CharField(choices=[('platform', 'Platform'), ('seller', 'Seller')], default='platform', max_length=12)),
            ('payouts_suspended', models.BooleanField(default=True, help_text='Keep seller payouts disabled until settlement and account verification are operational.')),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ]),
        migrations.CreateModel(name='CommissionException', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('commission_percent', models.DecimalField(decimal_places=2, max_digits=5, validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
            ('reason', models.CharField(blank=True, max_length=240)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('seller', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='commission_exception', to='accounts.userprofile')),
        ]),
        migrations.CreateModel(name='SellerPayoutAccount', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('bank_code', models.CharField(max_length=30)), ('bank_name', models.CharField(blank=True, max_length=120)),
            ('account_number_encrypted', models.TextField(blank=True, help_text='Encrypted at application layer before persistence.')),
            ('account_number_last4', models.CharField(blank=True, max_length=4)), ('account_name', models.CharField(blank=True, max_length=200)),
            ('recipient_code', models.CharField(blank=True, max_length=120)), ('subaccount_code', models.CharField(blank=True, max_length=120)),
            ('status', models.CharField(choices=[('unverified', 'Unverified'), ('verified', 'Verified'), ('suspended', 'Suspended')], default='unverified', max_length=20)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('seller', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='payout_account', to='accounts.userprofile')),
        ]),
        migrations.CreateModel(name='PaystackWebhookEvent', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('event_id', models.CharField(max_length=180, unique=True)), ('event_type', models.CharField(max_length=80)),
            ('payload', models.JSONField(default=dict)), ('processed', models.BooleanField(default=False)),
            ('received_at', models.DateTimeField(auto_now_add=True)), ('processed_at', models.DateTimeField(blank=True, null=True)),
        ], options={'ordering': ['-received_at']}),
        migrations.CreateModel(name='PaystackPayment', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('reference', models.CharField(max_length=100, unique=True)), ('currency', models.CharField(max_length=10)),
            ('gross_amount', models.DecimalField(decimal_places=2, max_digits=12)), ('platform_commission', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
            ('processing_fee', models.DecimalField(decimal_places=2, default=0, max_digits=12)), ('seller_amount', models.DecimalField(decimal_places=2, default=0, max_digits=12)),
            ('status', models.CharField(choices=[('initialized', 'Initialized'), ('success', 'Success'), ('failed', 'Failed'), ('abandoned', 'Abandoned'), ('refunded', 'Refunded'), ('disputed', 'Disputed')], default='initialized', max_length=20)),
            ('gateway_transaction_id', models.CharField(blank=True, max_length=100)), ('paid_at', models.DateTimeField(blank=True, null=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)), ('updated_at', models.DateTimeField(auto_now=True)),
            ('order', models.OneToOneField(on_delete=django.db.models.deletion.PROTECT, related_name='paystack_payment', to='products.order')),
        ], options={'indexes': [models.Index(fields=['status', 'created_at'], name='payments_pa_status_9d8838_idx'), models.Index(fields=['currency', 'created_at'], name='payments_pa_currenc_ed0a13_idx')]}),
        migrations.CreateModel(name='FinancialLedgerEntry', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('kind', models.CharField(choices=[('sale', 'Sale'), ('commission', 'Commission'), ('fee', 'Processing fee'), ('refund', 'Refund'), ('chargeback', 'Chargeback'), ('payout', 'Payout')], max_length=20)),
            ('amount', models.DecimalField(decimal_places=2, max_digits=12)), ('currency', models.CharField(max_length=10)),
            ('reference', models.CharField(max_length=120, unique=True)), ('description', models.CharField(blank=True, max_length=240)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('payment', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='ledger_entries', to='payments.paystackpayment')),
            ('seller', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='financial_entries', to='accounts.userprofile')),
        ], options={'ordering': ['-created_at'], 'indexes': [models.Index(fields=['seller', 'kind', 'created_at'], name=        'payments_fi_seller__921c9e_idx')]}),
        migrations.CreateModel(name='SellerPayout', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('amount', models.DecimalField(decimal_places=2, max_digits=12)), ('currency', models.CharField(max_length=10)),
            ('status', models.CharField(choices=[('pending', 'Pending'), ('processing', 'Processing'), ('completed', 'Completed'), ('failed', 'Failed'), ('cancelled', 'Cancelled')], default='pending', max_length=20)),
            ('paystack_transfer_code', models.CharField(blank=True, max_length=120)), ('created_at', models.DateTimeField(auto_now_add=True)),
            ('completed_at', models.DateTimeField(blank=True, null=True)),
            ('seller', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payouts', to='accounts.userprofile')),
        ], options={'ordering': ['-created_at']}),
    ]
