from django.urls import path
from .admin_views import dashboard_view

urlpatterns = [
    path('', dashboard_view, name='platform_admin'),
]
