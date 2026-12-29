from django.urls import path
from . import views

urlpatterns = [
    path('chat/start/', views.start_conversation_view, name='start_conversation'),
    path('chat/start/profile/', views.start_profile_ai_chat_view, name='start_profile_ai_chat'),
    path('chat/profile/<uuid:token>/messages/', views.chat_profile_messages_view, name='chat_profile_messages'),
    path('chat/profile/<uuid:token>/send/', views.chat_profile_send_view, name='chat_profile_send'),
    path('chat/<uuid:token>/', views.buyer_chat_view, name='buyer_chat'),
    path('chat/<uuid:token>/send/', views.buyer_send_message_view, name='buyer_send_message'),
    path('chat/<uuid:token>/typing/ping/', views.buyer_typing_ping_view, name='buyer_typing_ping'),
    path('chat/<uuid:token>/typing/status/', views.buyer_typing_status_view, name='buyer_typing_status'),
    path('chat/<uuid:token>/handoff/', views.buyer_handoff_view, name='buyer_handoff'),
    path('dashboard/messages/', views.seller_inbox_view, name='seller_inbox'),
    path('dashboard/messages/<int:pk>/', views.seller_chat_view, name='seller_chat'),
    path('dashboard/messages/<int:pk>/typing/ping/', views.seller_typing_ping_view, name='seller_typing_ping'),
    path('dashboard/messages/<int:pk>/typing/status/', views.seller_typing_status_view, name='seller_typing_status'),
]
