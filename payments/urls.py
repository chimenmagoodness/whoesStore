from django.urls import path
from . import views

urlpatterns = [
    path('checkout/<int:pk>/', views.create_checkout_view, name='checkout'),
    path('payment/done/', views.payment_success_view, name='payment_success'),
    path('payment/cancel/', views.payment_cancel_view, name='payment_cancel'),
    path('payment/webhook/', views.stripe_webhook_view, name='stripe_webhook'),
]
