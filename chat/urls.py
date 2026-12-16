from django.urls import path
from . import views

app_name = 'chat'
urlpatterns = [
    path('chat/start/', views.start_conversation_view, name='start_conversation'),
    path('chat/start/profile/', views.start_profile_ai_chat_view, name='start_profile_ai_chat'),
    path('chat/<uuid:token>/', views.buyer_chat_view, name='buyer_chat'),
    path('chat/<uuid:token>/send/', views.buyer_send_message_view, name='buyer_send_message'),
    path('chat/<uuid:token>/handoff/', views.buyer_handoff_view, name='buyer_handoff'),
    path('dashboard/messages/', views.seller_inbox_view, name='seller_inbox'),
    path('dashboard/messages/<int:pk>/', views.seller_chat_view, name='seller_chat'),
]
