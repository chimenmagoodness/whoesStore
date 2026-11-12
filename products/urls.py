from django.urls import path
from . import views

urlpatterns = [
    path('dashboard/products/', views.manage_products_view, name='manage_products'),
    path('dashboard/products/add/', views.add_product_view, name='add_product'),
    path('dashboard/products/<int:pk>/edit/', views.edit_product_view, name='edit_product'),
    path('dashboard/products/<int:pk>/delete/', views.delete_product_view, name='delete_product'),
    path('product/<int:pk>/', views.product_detail_view, name='product_detail'),
    path('download/<uuid:token>/', views.download_view, name='download'),
    path('payment/success/', views.purchase_success_view, name='purchase_success'),
]
