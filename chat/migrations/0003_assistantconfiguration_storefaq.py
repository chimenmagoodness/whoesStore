from django.db import migrations, models
import django.core.validators


class Migration(migrations.Migration):
    initial = True
    dependencies = [('accounts', '0012_userprofile_store_settings'), ('products', '0005_review_is_reported'), ('chat', '0002_conversation_handoff_requested')]
    operations = [
        migrations.CreateModel(name='AssistantConfiguration', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('enabled', models.BooleanField(default=True)),
            ('assistant_name', models.CharField(default='Store Assistant', max_length=80)),
            ('welcome_message', models.CharField(blank=True, default='Hi! Ask me about this store or its products.', max_length=300)),
            ('tone', models.CharField(choices=[('friendly', 'Friendly'), ('professional', 'Professional'), ('concise', 'Concise')], default='friendly', max_length=20)),
            ('custom_instructions', models.TextField(blank=True, max_length=2000)),
            ('recommend_products', models.BooleanField(default=True)),
            ('offer_product_links', models.BooleanField(default=True)),
            ('human_handoff', models.BooleanField(default=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('seller', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='assistant_configuration', to='accounts.userprofile')),
        ]),
        migrations.CreateModel(name='StoreFAQ', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('question', models.CharField(max_length=300)),
            ('answer', models.TextField(max_length=3000)),
            ('is_active', models.BooleanField(default=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('seller', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='store_faqs', to='accounts.userprofile')),
        ], options={'ordering': ['question'], 'indexes': [models.Index(fields=['seller', 'is_active'], name='chat_storef_seller__1db8d2_idx')]}),
    ]
