from django.urls import path
from . import views

urlpatterns = [
    path('', views.home_view, name='home'),
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('dashboard/profile/', views.edit_profile_view, name='edit_profile'),
    path('@<slug:username_slug>/', views.public_profile_view, name='public_profile'),
]
