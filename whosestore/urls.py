"""
URL configuration for Whosestore project.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from accounts.admin_views import dashboard_view as platform_dashboard_view
from documentation.views import documentation_sitemap

urlpatterns = [
    path('admin/', admin.site.urls),
    path('platform-admin/', include('accounts.admin_urls')),
    path('dashboard/admin/', platform_dashboard_view, {'section': 'overview'}, name='custom_platform_admin'),
    path('dashboard/admin/accounts/', platform_dashboard_view, {'section': 'accounts'}, name='custom_platform_accounts'),
    path('dashboard/admin/marketplace/', platform_dashboard_view, {'section': 'marketplace'}, name='custom_platform_marketplace'),
    path('dashboard/admin/orders/', platform_dashboard_view, {'section': 'orders'}, name='custom_platform_orders'),
    path('dashboard/admin/support/', platform_dashboard_view, {'section': 'support'}, name='custom_platform_support'),
    path('dashboard/admin/settings/', platform_dashboard_view, {'section': 'settings'}, name='custom_platform_settings'),
    path('dashboard/admin/payments/', platform_dashboard_view, {'section': 'payments'}, name='custom_platform_payments'),
    path('dashboard/admin/payments/subaccounts/', platform_dashboard_view, {'section': 'subaccounts'}, name='custom_platform_subaccounts'),
    path('dashboard/admin/subscriptions/', platform_dashboard_view, {'section': 'subscriptions'}, name='custom_platform_subscriptions'),
    path('dashboard/admin/ads/', platform_dashboard_view, {'section': 'ads'}, name='custom_platform_ads'),
    path('dashboard/admin/audit/', platform_dashboard_view, {'section': 'audit'}, name='custom_platform_audit'),
    path('dashboard/admin/requests/', platform_dashboard_view, {'section': 'requests'}, name='custom_platform_requests'),
    path('dashboard/admin/domains/', platform_dashboard_view, {'section': 'domains'}, name='custom_platform_domains'),
    path('dashboard/admin/reports/', platform_dashboard_view, {'section': 'reports'}, name='custom_platform_reports'),
    path('dashboard/admin/rankings/', platform_dashboard_view, {'section': 'rankings'}, name='custom_platform_rankings'),
    path('docs/', include('documentation.urls')),
    path('sitemap.xml', documentation_sitemap, name='docs_sitemap'),
    path('rankings/', include('discovery.urls')),
    path('', include('accounts.urls')),
    path('', include('links.urls')),
    path('', include('products.urls')),
    path('', include('payments.urls')),
    path('', include('chat.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
