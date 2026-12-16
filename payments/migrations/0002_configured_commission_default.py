from decimal import Decimal
from django.conf import settings
from django.db import migrations


def set_commission_default(apps, schema_editor):
    CommissionSettings = apps.get_model('payments', 'CommissionSettings')
    CommissionSettings.objects.filter(pk=1, commission_percent=Decimal('5.00')).update(
        commission_percent=Decimal(str(getattr(settings, 'PAYSTACK_PLATFORM_COMMISSION_PERCENT', '5.00')))
    )


class Migration(migrations.Migration):
    dependencies = [('payments', '0001_initial')]
    operations = [migrations.RunPython(set_commission_default, migrations.RunPython.noop)]
