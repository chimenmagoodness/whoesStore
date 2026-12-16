from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from documentation.models import (
    DocumentationArticle,
    DocumentationCategory,
    DocumentationFeedback,
    DocumentationRevision,
)


def make_category(name='Getting Started', slug=None):
    return DocumentationCategory.objects.create(name=name, slug=slug or name.lower().replace(' ', '-'))


def make_article(category, title='Welcome', slug=None, status=DocumentationArticle.STATUS_PUBLISHED, content='<p>Hello</p>'):
    return DocumentationArticle.objects.create(
        category=category,
        title=title,
        slug=slug or title.lower().replace(' ', '-'),
        status=status,
        content=content,
        published_at=timezone.now() if status == DocumentationArticle.STATUS_PUBLISHED else None,
    )


class ModelTests(TestCase):
    def test_category_hierarchy_and_slug(self):
        parent = make_category('Parent')
        child = DocumentationCategory.objects.create(name='Child', slug='child', parent=parent)
        self.assertEqual(child.parent, parent)

    def test_article_publish_sets_published_at(self):
        cat = make_category()
        art = DocumentationArticle.objects.create(category=cat, title='A', slug='a', status=DocumentationArticle.STATUS_PUBLISHED)
        self.assertIsNotNone(art.published_at)

    def test_revision_tracking(self):
        cat = make_category()
        art = make_article(cat)
        DocumentationRevision.objects.create(article=art, previous_content='old', updated_content='new')
        self.assertEqual(art.revisions.count(), 1)


class PublicAccessTests(TestCase):
    def setUp(self):
        self.cat = make_category()
        self.art = make_article(self.cat, title='Published One', slug='published-one')
        self.draft = make_article(self.cat, title='Draft One', slug='draft-one', status=DocumentationArticle.STATUS_DRAFT)
        self.archived = make_article(self.cat, title='Archived One', slug='archived-one', status=DocumentationArticle.STATUS_ARCHIVED)

    def test_home_loads(self):
        self.assertEqual(self.client.get('/docs/').status_code, 200)

    def test_category_loads(self):
        self.assertEqual(self.client.get(f'/docs/category/{self.cat.slug}/').status_code, 200)

    def test_published_article_loads(self):
        r = self.client.get(f'/docs/{self.cat.slug}/{self.art.slug}/')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Published One')

    def test_draft_article_404(self):
        self.assertEqual(self.client.get(f'/docs/{self.cat.slug}/{self.draft.slug}/').status_code, 404)

    def test_archived_article_404(self):
        self.assertEqual(self.client.get(f'/docs/{self.cat.slug}/{self.archived.slug}/').status_code, 404)

    def test_unknown_article_404(self):
        self.assertEqual(self.client.get(f'/docs/{self.cat.slug}/nope/').status_code, 404)


class SearchTests(TestCase):
    def setUp(self):
        self.cat = make_category()
        self.a = make_article(self.cat, title='Alpha Domain', slug='alpha', content='<p>custom domain setup</p>')
        make_article(self.cat, title='Beta', slug='beta', content='<p>unrelated</p>')
        make_article(self.cat, title='Gamma', slug='gamma', status=DocumentationArticle.STATUS_DRAFT, content='<p>domain draft</p>')

    def test_search_by_title(self):
        r = self.client.get('/docs/search/', {'q': 'alpha'})
        self.assertContains(r, 'Alpha Domain')

    def test_search_by_content(self):
        r = self.client.get('/docs/search/', {'q': 'custom domain'})
        self.assertContains(r, 'Alpha Domain')

    def test_search_case_insensitive(self):
        r = self.client.get('/docs/search/', {'q': 'ALPHA'})
        self.assertContains(r, 'Alpha Domain')

    def test_search_excludes_drafts(self):
        r = self.client.get('/docs/search/', {'q': 'domain'})
        self.assertNotContains(r, 'Gamma')

    def test_empty_search(self):
        self.assertEqual(self.client.get('/docs/search/').status_code, 200)

    def test_no_results(self):
        r = self.client.get('/docs/search/', {'q': 'zzzznomatch'})
        self.assertContains(r, 'No results found')


class AdminPermissionTests(TestCase):
    def setUp(self):
        self.seller = User.objects.create_user(username='seller', password='x')
        self.staff = User.objects.create_user(username='staff', password='x', is_staff=True)

    def test_seller_cannot_access_admin(self):
        self.client.force_login(self.seller)
        self.assertIn(self.client.get('/docs/manage/').status_code, (302, 403))

    def test_staff_can_access_admin(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/docs/manage/').status_code, 200)


class FeedbackTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = make_category()
        self.art = make_article(self.cat)

    def _url(self):
        return reverse('docs_feedback', args=[self.cat.slug, self.art.slug])

    def test_helpful_feedback_accepted(self):
        r = self.client.post(self._url(), {'helpful': '1'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(DocumentationFeedback.objects.filter(article=self.art, helpful=True).exists())

    def test_unhelpful_feedback_accepted(self):
        self.client.post(self._url(), {'helpful': ''})
        self.assertTrue(DocumentationFeedback.objects.filter(article=self.art, helpful=False).exists())

    def test_rate_limit(self):
        for _ in range(5):
            self.client.post(self._url(), {'helpful': '1'})
        r = self.client.post(self._url(), {'helpful': '1'})
        self.assertIn('rate', r.url)
        self.assertEqual(DocumentationFeedback.objects.count(), 5)


class SecurityTests(TestCase):
    def test_script_is_sanitized(self):
        cat = make_category()
        art = make_article(cat, content='<p>Hi</p><script>alert(1)</script><img src="javascript:alert(2)">')
        r = self.client.get(f'/docs/{cat.slug}/{art.slug}/')
        body = r.content.decode()
        self.assertNotIn('alert(1)', body)
        self.assertNotIn('javascript:', body)
        self.assertIn('Hi', body)

    def test_draft_not_in_sitemap(self):
        cat = make_category()
        make_article(cat, title='Hidden', slug='hidden', status=DocumentationArticle.STATUS_DRAFT)
        r = self.client.get('/sitemap.xml')
        self.assertNotContains(r, 'hidden')


class SeoTests(TestCase):
    def test_article_has_title_and_description(self):
        cat = make_category()
        art = make_article(cat, title='SEO Article', slug='seo', content='<p>x</p>')
        art.seo_description = 'A description'
        art.save()
        r = self.client.get(f'/docs/{cat.slug}/{art.slug}/')
        self.assertContains(r, 'SEO Article')
        self.assertContains(r, 'A description')

    def test_sitemap_lists_published_only(self):
        cat = make_category()
        make_article(cat, title='Visible', slug='visible', status=DocumentationArticle.STATUS_PUBLISHED)
        make_article(cat, title='Invisible', slug='invisible', status=DocumentationArticle.STATUS_DRAFT)
        r = self.client.get('/sitemap.xml')
        self.assertContains(r, 'visible')
        self.assertNotContains(r, 'invisible')