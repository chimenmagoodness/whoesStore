from django.urls import path
from . import views

urlpatterns = [
    path('dashboard/links/', views.manage_links_view, name='manage_links'),
    path('dashboard/links/add/', views.add_link_view, name='add_link'),
    path('dashboard/links/<int:pk>/edit/', views.edit_link_view, name='edit_link'),
    path('dashboard/links/<int:pk>/delete/', views.delete_link_view, name='delete_link'),
    path('dashboard/links/<int:pk>/toggle/', views.toggle_link_view, name='toggle_link'),
    path('go/<int:pk>/', views.track_link_click_view, name='track_link'),
]
