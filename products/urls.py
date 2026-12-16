from django.urls import path
from . import views
from . import feature_views

urlpatterns = [
    # Seller Product Catalog
    path('dashboard/products/', views.manage_products_view, name='manage_products'),
    path('dashboard/products/add/', views.add_product_view, name='add_product'),
    path('dashboard/products/<int:pk>/sponsor/', views.toggle_product_sponsored_view, name='toggle_product_sponsored'),
    path('dashboard/products/<int:pk>/edit/', views.edit_product_view, name='edit_product'),
    path('dashboard/products/<int:pk>/delete/', views.delete_product_view, name='delete_product'),

    # Public Product View & Customer Reviews
    path('explore/products/', views.explore_products_view, name='explore_products'),
    path('products/saved/', views.saved_products_view, name='saved_products'),
    path('products/<int:pk>/bookmark/', views.toggle_product_bookmark_view, name='toggle_product_bookmark'),
    path('product/<int:pk>/', views.product_detail_view, name='product_detail'),
    path('product/<int:pk>/coupon/validate/', feature_views.coupon_validate_view, name='coupon_validate'),
    path('product/<int:pk>/review/', views.add_review_view, name='add_review'),
    path('product/review/<int:pk>/report/', feature_views.report_review_view, name='report_review'),
    path('dashboard/coupons/', feature_views.coupons_view, name='coupons'),
    path('dashboard/coupons/<int:pk>/delete/', feature_views.delete_coupon_view, name='delete_coupon'),
    path('dashboard/testimonials/', feature_views.testimonials_view, name='testimonials'),
    path('dashboard/testimonials/<int:pk>/delete/', feature_views.delete_testimonial_view, name='delete_testimonial'),

    # Seller Dedicated Sales Page
    path('dashboard/sales/', views.sales_dashboard_view, name='sales_dashboard'),
    path('dashboard/orders/<int:pk>/shipping/', views.update_order_shipping_view, name='update_order_shipping'),
    path('dashboard/orders/<int:pk>/status/', views.update_order_status_view, name='update_order_status'),
    path('dashboard/sales/export-csv/', views.export_sales_csv_view, name='export_sales_csv'),

    # Dedicated Buyer Purchases Portal & Tracking
    path('purchases/', views.buyer_purchases_view, name='buyer_purchases'),
    path('order/<uuid:token>/', views.buyer_order_detail_view, name='buyer_order_detail'),
    path('my-orders/', views.my_orders_view, name='my_orders'),
    path('my-orders/<int:pk>/', views.order_detail_view, name='order_detail'),

    # Invoices & Dedicated Invoice Generator
    path('dashboard/invoices/', views.invoices_list_view, name='invoices_list'),
    path('invoices/generator/', views.invoice_generator_view, name='invoice_generator'),
    path('dashboard/invoices/create/', views.create_invoice_view, name='create_invoice'),
    path('invoices/order/<int:pk>/', views.order_invoice_view, name='order_invoice'),
    path('invoices/custom/<int:pk>/', views.custom_invoice_detail_view, name='custom_invoice_detail'),

    # Fulfillment & Download
    path('download/<uuid:token>/', views.download_view, name='download'),
    path('payment/success/', views.purchase_success_view, name='purchase_success'),

    # Buyer Dashboard Portal
    path('buyer/dashboard/', views.buyer_dashboard_view, name='buyer_dashboard'),
    path('buyer/orders/', views.buyer_orders_view, name='buyer_orders'),
    path('buyer/payments/', views.buyer_payments_view, name='buyer_payments'),
    path('buyer/conversations/', views.buyer_conversations_view, name='buyer_conversations'),
    path('buyer/invoices/', views.buyer_invoices_view, name='buyer_invoices'),
    path('buyer/notifications/', views.buyer_notifications_view, name='buyer_notifications'),
]
