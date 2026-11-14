from django.urls import path
from . import views

urlpatterns = [
    # Seller Product Catalog
    path('dashboard/products/', views.manage_products_view, name='manage_products'),
    path('dashboard/products/add/', views.add_product_view, name='add_product'),
    path('dashboard/products/<int:pk>/edit/', views.edit_product_view, name='edit_product'),
    path('dashboard/products/<int:pk>/delete/', views.delete_product_view, name='delete_product'),

    # Public Product View & Customer Reviews
    path('product/<int:pk>/', views.product_detail_view, name='product_detail'),
    path('product/<int:pk>/review/', views.add_review_view, name='add_review'),

    # Seller Dedicated Sales Page
    path('dashboard/sales/', views.sales_dashboard_view, name='sales_dashboard'),
    path('dashboard/orders/<int:pk>/shipping/', views.update_order_shipping_view, name='update_order_shipping'),
    path('dashboard/sales/export-csv/', views.export_sales_csv_view, name='export_sales_csv'),

    # Dedicated Buyer Purchases Portal & Tracking
    path('purchases/', views.buyer_purchases_view, name='buyer_purchases'),
    path('order/<uuid:token>/', views.buyer_order_detail_view, name='buyer_order_detail'),

    # Invoices & Dedicated Invoice Generator
    path('dashboard/invoices/', views.invoices_list_view, name='invoices_list'),
    path('invoices/generator/', views.invoice_generator_view, name='invoice_generator'),
    path('dashboard/invoices/create/', views.invoice_generator_view, name='create_invoice'),
    path('invoices/order/<int:pk>/', views.order_invoice_view, name='order_invoice'),
    path('invoices/custom/<int:pk>/', views.custom_invoice_detail_view, name='custom_invoice_detail'),

    # Fulfillment & Download
    path('download/<uuid:token>/', views.download_view, name='download'),
    path('payment/success/', views.purchase_success_view, name='purchase_success'),
]
