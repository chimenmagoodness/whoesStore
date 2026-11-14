from django.urls import path
from . import views

urlpatterns = [
    path('chat/start/', views.start_conversation_view, name='start_conversation'),
    path('chat/<uuid:token>/', views.buyer_chat_view, name='buyer_chat'),
    path('chat/<uuid:token>/send/', views.buyer_send_message_view, name='buyer_send_message'),
    path('dashboard/messages/', views.seller_inbox_view, name='seller_inbox'),
    path('dashboard/messages/<int:pk>/', views.seller_chat_view, name='seller_chat'),
]
