"""Read-only selectors for public documentation queries."""

from django.db.models import Count, Q

from .models import DocumentationArticle, DocumentationCategory


def published_categories():
    return (
        DocumentationCategory.objects.filter(is_active=True)
        .annotate(article_count=Count('articles', filter=Q(articles__status=DocumentationArticle.STATUS_PUBLISHED)))
        .order_by('display_order', 'name')
    )


def active_categories_with_articles():
    return published_categories().filter(article_count__gt=0)


def featured_articles(limit=6):
    return (
        DocumentationArticle.published.filter(is_featured=True)
        .select_related('category')
        .order_by('display_order', '-published_at')[:limit]
    )


def popular_articles(limit=6):
    return (
        DocumentationArticle.published.select_related('category')
        .order_by('-published_at')[:limit]
    )


def recent_articles(limit=6):
    return (
        DocumentationArticle.published.select_related('category', 'author')
        .order_by('-published_at')[:limit]
    )


def most_helpful_articles(limit=6):
    return (
        DocumentationArticle.published.select_related('category')
        .annotate(helpful_total=Count('feedback', filter=Q(feedback__helpful=True)))
        .order_by('-helpful_total', '-view_count', '-published_at')[:limit]
    )


def recent_community_articles(limit=6):
    return (
        DocumentationArticle.published.filter(is_official=False)
        .select_related('category', 'author')
        .order_by('-published_at')[:limit]
    )


def pinned_articles(limit=6):
    return (
        DocumentationArticle.published.filter(is_pinned=True)
        .select_related('category')
        .order_by('-published_at')[:limit]
    )


def articles_in_category(category):
    return (
        DocumentationArticle.published.filter(category=category)
        .select_related('category')
        .order_by('display_order', 'title')
    )


def adjacent_articles(article):
    siblings = list(
        DocumentationArticle.published.filter(category=article.category)
        .order_by('display_order', 'title')
        .values_list('pk', flat=True)
    )
    try:
        index = siblings.index(article.pk)
    except ValueError:
        return None, None
    prev_pk = siblings[index - 1] if index > 0 else None
    next_pk = siblings[index + 1] if index + 1 < len(siblings) else None
    prev_article = DocumentationArticle.published.filter(pk=prev_pk).first() if prev_pk else None
    next_article = DocumentationArticle.published.filter(pk=next_pk).first() if next_pk else None
    return prev_article, next_article