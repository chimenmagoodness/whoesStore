from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from documentation.models import (
    ArticleModeration,
    ArticleRelationship,
    ArticleReport,
    DocumentationArticle,
    DocumentationCategory,
    DocumentationFeedback,
)


def make_category(name='Getting Started', slug=None):
    return DocumentationCategory.objects.create(
        name=name, slug=slug or name.lower().replace(' ', '-')
    )


def make_article(category, title='Welcome', slug=None,
                 status=DocumentationArticle.STATUS_PUBLISHED,
                 content='<p>Hello world content here.</p>',
                 author=None, is_official=False, article_type='guide'):
    return DocumentationArticle.objects.create(
        category=category, title=title, slug=slug or title.lower().replace(' ', '-'),
        status=status, content=content, author=author, is_official=is_official,
        article_type=article_type,
        published_at=timezone.now() if status == DocumentationArticle.STATUS_PUBLISHED else None,
    )


class CommunityContributionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = make_category()
        self.author = User.objects.create_user(username='author', password='x')
        self.other = User.objects.create_user(username='other', password='x')
        self.staff = User.objects.create_user(username='staff', password='x', is_staff=True)

    def test_anonymous_cannot_contribute(self):
        r = self.client.get(reverse('docs_contribute'))
        self.assertEqual(r.status_code, 302)
        r = self.client.post(reverse('docs_contribute'), {'title': 'x'})
        self.assertEqual(r.status_code, 302)

    def test_authenticated_can_create_draft(self):
        self.client.force_login(self.author)
        r = self.client.post(reverse('docs_contribute'), {
            'title': 'My Draft', 'article_type': 'guide', 'category': self.cat.pk,
            'short_description': 'sum', 'content': 'A sufficiently long article body.',
            'submit': '0',
        })
        self.assertEqual(r.status_code, 302)
        art = DocumentationArticle.objects.get(title='My Draft')
        self.assertEqual(art.status, DocumentationArticle.STATUS_DRAFT)
        self.assertEqual(art.author, self.author)
        self.assertFalse(art.is_official)

    def test_cannot_edit_others_draft(self):
        draft = make_article(self.cat, title='Other Draft', slug='other-draft',
                             status=DocumentationArticle.STATUS_DRAFT, author=self.author)
        self.client.force_login(self.other)
        r = self.client.get(reverse('docs_contribute_edit', args=[draft.pk]))
        self.assertEqual(r.status_code, 404)

    def test_submit_makes_not_public(self):
        self.client.force_login(self.author)
        self.client.post(reverse('docs_contribute'), {
            'title': 'To Submit', 'article_type': 'problem', 'category': self.cat.pk,
            'short_description': 'sum', 'content': 'A sufficiently long article body.',
            'submit': '1',
        })
        art = DocumentationArticle.objects.get(title='To Submit')
        self.assertEqual(art.status, DocumentationArticle.STATUS_SUBMITTED)
        # Not publicly visible.
        r = self.client.get(f'/docs/{self.cat.slug}/{art.slug}/')
        self.assertEqual(r.status_code, 404)

    def test_my_articles_lists_status(self):
        make_article(self.cat, title='Mine', slug='mine',
                     status=DocumentationArticle.STATUS_DRAFT, author=self.author)
        self.client.force_login(self.author)
        r = self.client.get(reverse('docs_my_articles'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Mine')

    def test_edit_after_changes_requested(self):
        art = make_article(self.cat, title='Changes', slug='changes',
                           status=DocumentationArticle.STATUS_CHANGES_REQUESTED,
                           author=self.author)
        self.client.force_login(self.author)
        r = self.client.get(reverse('docs_contribute_edit', args=[art.pk]))
        self.assertEqual(r.status_code, 200)

    def test_regular_user_cannot_moderate(self):
        self.client.force_login(self.author)
        r = self.client.get(reverse('docs_moderation'))
        self.assertEqual(r.status_code, 403)


class ModerationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = make_category()
        self.author = User.objects.create_user(username='author', password='x')
        self.staff = User.objects.create_user(username='staff', password='x', is_staff=True)
        self.article = make_article(
            self.cat, title='Submitted', slug='submitted',
            status=DocumentationArticle.STATUS_SUBMITTED, author=self.author,
        )

    def test_moderator_can_approve_and_publish(self):
        self.client.force_login(self.staff)
        r = self.client.post(reverse('docs_moderation_action', args=[self.article.pk]), {
            'action': 'publish', 'author_feedback': 'Looks good', 'private_notes': 'secret',
        })
        self.assertEqual(r.status_code, 302)
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, DocumentationArticle.STATUS_PUBLISHED)
        self.assertIsNotNone(self.article.published_at)

    def test_request_changes_sets_status_and_feedback(self):
        self.client.force_login(self.staff)
        self.client.post(reverse('docs_moderation_action', args=[self.article.pk]), {
            'action': 'request_changes', 'author_feedback': 'Please add screenshots',
        })
        self.article.refresh_from_db()
        self.assertEqual(self.article.status, DocumentationArticle.STATUS_CHANGES_REQUESTED)
        note = ArticleModeration.objects.filter(article=self.article).first()
        self.assertEqual(note.author_feedback, 'Please add screenshots')

    def test_private_notes_not_public(self):
        self.client.force_login(self.staff)
        self.client.post(reverse('docs_moderation_action', args=[self.article.pk]), {
            'action': 'approve', 'private_notes': 'INTERNAL_SECRET_NOTE',
        })
        self.client.post(reverse('docs_moderation_action', args=[self.article.pk]), {
            'action': 'publish',
        })
        r = self.client.get(f'/docs/{self.cat.slug}/{self.article.slug}/')
        self.assertNotContains(r, 'INTERNAL_SECRET_NOTE')

    def test_published_only_after_authorization(self):
        # Not published yet.
        self.assertEqual(self.client.get(f'/docs/{self.cat.slug}/{self.article.slug}/').status_code, 404)


class QualityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = make_category()
        self.user = User.objects.create_user(username='u', password='x')
        self.staff = User.objects.create_user(username='s', password='x', is_staff=True)
        self.article = make_article(self.cat, title='Helpful', slug='helpful')

    def test_authenticated_duplicate_vote_prevented(self):
        self.client.force_login(self.user)
        for _ in range(2):
            self.client.post(reverse('docs_feedback', args=[self.cat.slug, self.article.slug]), {'helpful': '1'})
        self.assertEqual(DocumentationFeedback.objects.filter(article=self.article, user=self.user).count(), 1)

    def test_report_creates_report_and_moderator_sees(self):
        self.client.post(reverse('docs_report', args=[self.cat.slug, self.article.slug]), {
            'reason': ArticleReport.REASON_SPAM, 'explanation': 'spammy',
        })
        self.assertEqual(ArticleReport.objects.filter(article=self.article).count(), 1)
        self.client.force_login(self.staff)
        r = self.client.get(reverse('docs_moderation'))
        self.assertContains(r, 'Helpful')

    def test_related_problem_solution_display(self):
        problem = make_article(self.cat, title='Problem A', slug='problem-a', article_type='problem')
        solution = make_article(self.cat, title='Solution A', slug='solution-a', article_type='solution')
        ArticleRelationship.objects.create(
            source=solution, related=problem,
            relation_type=ArticleRelationship.RELATION_RESOLVES,
        )
        r = self.client.get(f'/docs/{self.cat.slug}/{problem.slug}/')
        self.assertContains(r, 'Solutions')
        self.assertContains(r, 'Solution A')
        r2 = self.client.get(f'/docs/{self.cat.slug}/{solution.slug}/')
        self.assertContains(r2, 'Related problems')


class SecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.cat = make_category()

    def test_xss_sanitized(self):
        art = make_article(self.cat, title='XSS', slug='xss',
                           content='<p>ok</p><script>alert(1)</script><img src="javascript:alert(1)">')
        r = self.client.get(f'/docs/{self.cat.slug}/{art.slug}/')
        self.assertNotContains(r, 'alert(1)')
        # The article body renders only the sanitized paragraph.
        self.assertContains(r, '<p>ok</p>')

    def test_draft_not_in_search(self):
        make_article(self.cat, title='Secret Draft', slug='secret-draft',
                     status=DocumentationArticle.STATUS_DRAFT)
        r = self.client.get(reverse('docs_search'), {'q': 'Secret'})
        self.assertNotContains(r, 'Secret Draft')

    def test_draft_not_in_sitemap(self):
        make_article(self.cat, title='Hidden', slug='hidden', status=DocumentationArticle.STATUS_DRAFT)
        r = self.client.get('/sitemap.xml')
        self.assertNotContains(r, 'hidden')