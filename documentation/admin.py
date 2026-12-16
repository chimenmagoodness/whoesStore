from django.contrib import admin

from .models import (
    ArticleModeration,
    ArticleRelationship,
    ArticleReport,
    DocumentationArticle,
    DocumentationCategory,
    DocumentationFeedback,
    DocumentationRevision,
)


@admin.register(DocumentationCategory)
class DocumentationCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active', 'display_order')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(DocumentationArticle)
class DocumentationArticleAdmin(admin.ModelAdmin):
    list_display = (
        'title', 'category', 'article_type', 'status', 'is_official',
        'is_verified_solution', 'is_featured', 'published_at',
    )
    list_filter = ('status', 'article_type', 'is_official', 'is_verified_solution', 'is_featured', 'category')
    search_fields = ('title', 'slug', 'short_description', 'tags')
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ('view_count', 'created_at', 'updated_at')


@admin.register(ArticleRelationship)
class ArticleRelationshipAdmin(admin.ModelAdmin):
    list_display = ('source', 'relation_type', 'related')
    list_filter = ('relation_type',)
    search_fields = ('source__title', 'related__title')


@admin.register(DocumentationFeedback)
class DocumentationFeedbackAdmin(admin.ModelAdmin):
    list_display = ('article', 'helpful', 'user', 'created_at')
    list_filter = ('helpful',)


@admin.register(ArticleReport)
class ArticleReportAdmin(admin.ModelAdmin):
    list_display = ('article', 'reason', 'status', 'reporter', 'created_at')
    list_filter = ('reason', 'status')
    search_fields = ('article__title', 'explanation')


@admin.register(ArticleModeration)
class ArticleModerationAdmin(admin.ModelAdmin):
    list_display = ('article', 'action', 'moderator', 'created_at')
    list_filter = ('action',)
    search_fields = ('article__title', 'private_notes', 'author_feedback')


@admin.register(DocumentationRevision)
class DocumentationRevisionAdmin(admin.ModelAdmin):
    list_display = ('article', 'editor', 'created_at')