from django.urls import path

from . import views

urlpatterns = [
    path('', views.documentation_home, name='docs_home'),
    path('search/', views.documentation_search, name='docs_search'),
    # Community contribution
    path('contribute/', views.community_contribute, name='docs_contribute'),
    path('contribute/<int:pk>/', views.community_contribute, name='docs_contribute_edit'),
    path('my-articles/', views.my_articles, name='docs_my_articles'),
    path('my-articles/<int:pk>/action/', views.my_articles_action, name='docs_my_articles_action'),
    # Moderation (staff/superuser)
    path('moderation/', views.moderation_queue, name='docs_moderation'),
    path('moderation/<int:pk>/action/', views.moderation_action, name='docs_moderation_action'),
    path('moderation/report/<int:pk>/', views.moderation_report, name='docs_moderation_report'),
    path('category/<slug:category_slug>/', views.documentation_category, name='docs_category'),
    # Article feedback / report (4 segments)
    path('article/<slug:category_slug>/<slug:article_slug>/feedback/', views.documentation_feedback, name='docs_feedback'),
    path('article/<slug:category_slug>/<slug:article_slug>/report/', views.documentation_report, name='docs_report'),
    # Admin management
    path('manage/', views.admin_documents, name='docs_admin'),
    path('manage/article/new/', views.admin_article_edit, name='docs_admin_article_new'),
    path('manage/article/<int:pk>/', views.admin_article_edit, name='docs_admin_article_edit'),
    path('manage/article/<int:pk>/action/', views.admin_article_action, name='docs_admin_article_action'),
    path('manage/category/new/', views.admin_category_edit, name='docs_admin_category_new'),
    path('manage/category/<int:pk>/', views.admin_category_edit, name='docs_admin_category_edit'),
    # Public article (2 segments) — keep last so it doesn't shadow the above.
    path('<slug:category_slug>/<slug:article_slug>/', views.documentation_article, name='docs_article'),
]