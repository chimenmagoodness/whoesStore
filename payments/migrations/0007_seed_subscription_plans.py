from django.db import migrations


def create_default_plans(apps, schema_editor):
    SubscriptionPlan = apps.get_model('payments', 'SubscriptionPlan')
    plans = [
        {
            'name': 'Free',
            'slug': 'free',
            'description': 'The essentials to launch a creator store.',
            'monthly_price': '0.00',
            'annual_price': '0.00',
            'commission_percent': '5.00',
            'max_products': 3,
            'ai_requests_per_month': 50,
            'storage_limit_mb': 100,
            'team_member_limit': 0,
            'custom_domain': False,
            'display_order': 0,
            'features': {
                'basic_analytics': True,
                'advanced_analytics': False,
                'discount_coupons': False,
                'email_collection': False,
                'team_management': False,
                'messages_per_30_days': 50,
            },
        },
        {
            'name': 'Pro',
            'slug': 'pro',
            'description': 'Advanced storefront and marketing tools for growing creators.',
            'monthly_price': '5000.00',
            'annual_price': '50000.00',
            'commission_percent': '2.00',
            'max_products': None,
            'ai_requests_per_month': 500,
            'storage_limit_mb': 1024,
            'team_member_limit': 0,
            'custom_domain': False,
            'display_order': 1,
            'features': {
                'basic_analytics': True,
                'advanced_analytics': True,
                'discount_coupons': True,
                'email_collection': True,
                'team_management': False,
                'messages_per_30_days': None,
            },
        },
        {
            'name': 'Business',
            'slug': 'business',
            'description': 'Advanced management and custom-domain tools for established businesses.',
            'monthly_price': '15000.00',
            'annual_price': '150000.00',
            'commission_percent': '5.00',
            'max_products': None,
            'ai_requests_per_month': 2000,
            'storage_limit_mb': 5120,
            'team_member_limit': 5,
            'custom_domain': True,
            'display_order': 2,
            'features': {
                'basic_analytics': True,
                'advanced_analytics': True,
                'discount_coupons': True,
                'email_collection': True,
                'team_management': True,
                'messages_per_30_days': None,
            },
        },
    ]
    for plan in plans:
        SubscriptionPlan.objects.get_or_create(slug=plan['slug'], defaults=plan)


class Migration(migrations.Migration):
    dependencies = [('payments', '0006_subscription_billing_plans')]

    operations = [migrations.RunPython(create_default_plans, migrations.RunPython.noop)]
