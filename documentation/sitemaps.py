from django.contrib.sitemaps import Sitemap

from .models import DocumentationArticle, DocumentationCategory


class DocumentationCategorySitemap(Sitemap):
    changefreq = 'weekly'
    priority = 0.6

    def items(self):
        return DocumentationCategory.objects.filter(is_active=True)

    def location(self, obj):
        return f'/docs/category/{obj.slug}/'


class DocumentationArticleSitemap(Sitemap):
    changefreq = 'monthly'
    priority = 0.7

    def items(self):
        return DocumentationArticle.published.select_related('category')

    def lastmod(self, obj):
        return obj.updated_at

    def location(self, obj):
        return f'/docs/{obj.category.slug}/{obj.slug}/'