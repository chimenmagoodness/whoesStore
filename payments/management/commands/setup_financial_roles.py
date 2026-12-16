from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.contrib.contenttypes.models import ContentType

from payments.models import AdCampaign, CommissionSettings


class Command(BaseCommand):
    help = 'Create the standard Whosestore financial administration groups.'

    def handle(self, *args, **options):
        commission_type = ContentType.objects.get_for_model(CommissionSettings)
        campaign_type = ContentType.objects.get_for_model(AdCampaign)
        roles = {
            'Finance Administrator': [('payments', 'manage_finance'), ('payments', 'view_financial_reports')],
            'Subscription Manager': [('payments', 'manage_subscriptions')],
            'Advertising Manager': [('payments', 'manage_advertising'), ('payments', 'moderate_adcampaign')],
            'Customer Support Administrator': [('payments', 'manage_support')],
            'Analytics Administrator': [('payments', 'view_financial_reports')],
        }
        for name, permissions in roles.items():
            group, _created = Group.objects.get_or_create(name=name)
            permission_ids = []
            for app_label, codename in permissions:
                content_type = campaign_type if codename == 'moderate_adcampaign' else commission_type
                permission_ids.append(Permission.objects.get(content_type=content_type, codename=codename).pk)
            group.permissions.set(permission_ids)
            self.stdout.write(self.style.SUCCESS(f'Configured {name}'))
