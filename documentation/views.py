import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import notify_user

from .forms import (
    ArticleReportForm,
    CommunityArticleForm,
    DocumentationArticleForm,
    DocumentationCategoryForm,
    DocumentationFeedbackForm,
)
from .models import (
    ArticleModeration,
    ArticleRelationship,
    ArticleReport,
    DocumentationArticle,
    DocumentationCategory,
    DocumentationFeedback,
)
from .permissions import docs_admin_required, docs_moderator_required
from .selectors import (
    active_categories_with_articles,
    adjacent_articles,
    articles_in_category,
    featured_articles,
    most_helpful_articles,
    pinned_articles,
    popular_articles,
    published_categories,
    recent_articles,
    recent_community_articles,
)
from .services import (
    build_toc,
    get_related_articles,
    increment_view,
    plain_text,
    record_revision,
    sanitize_html,
    search_articles,
)


def _base_context(**extra):
    ctx = {'categories': published_categories()}
    ctx.update(extra)
    return ctx


def documentation_home(request):
    return render(request, 'documentation/home.html', _base_context(
        categories=active_categories_with_articles(),
        featured=featured_articles(),
        popular=popular_articles(),
        recent=recent_articles(),
        helpful=most_helpful_articles(),
        community=recent_community_articles(),
        pinned=pinned_articles(),
    ))


def documentation_category(request, category_slug):
    category = get_object_or_404(
        DocumentationCategory, slug=category_slug, is_active=True
    )
    articles = articles_in_category(category)
    return render(request, 'documentation/category.html', _base_context(
        category=category,
        articles=articles,
        active_category=category,
        active_articles=articles,
    ))


def documentation_article(request, category_slug, article_slug):
    article = get_object_or_404(
        DocumentationArticle.published.select_related('category', 'author'),
        category__slug=category_slug,
        slug=article_slug,
    )
    increment_view(article)
    content = sanitize_html(article.content)
    content, toc = build_toc(content)
    prev_article, next_article = adjacent_articles(article)
    related_groups = get_related_articles(article)
    # Fallback related list for articles without explicit relationships.
    related = list(
        DocumentationArticle.published.filter(category=article.category)
        .exclude(pk=article.pk)
        .select_related('category')[:3]
    )
    user_feedback = None
    if request.user.is_authenticated:
        user_feedback = DocumentationFeedback.objects.filter(
            article=article, user=request.user
        ).first()
    return render(request, 'documentation/article.html', _base_context(
        article=article,
        content=content,
        toc=toc,
        prev_article=prev_article,
        next_article=next_article,
        related=related,
        related_groups=related_groups,
        feedback_form=DocumentationFeedbackForm(),
        report_form=ArticleReportForm(),
        user_feedback=user_feedback,
        active_category=article.category,
        active_articles=articles_in_category(article.category),
    ))


def documentation_search(request):
    query = (request.GET.get('q') or '').strip()
    article_type = (request.GET.get('type') or '').strip()
    category_slug = (request.GET.get('category') or '').strip()
    official = request.GET.get('official')
    official_filter = None
    if official == 'official':
        official_filter = True
    elif official == 'community':
        official_filter = False
    sort = (request.GET.get('sort') or 'relevance').strip()
    results = search_articles(
        query, article_type=article_type, category_slug=category_slug,
        official=official_filter, sort=sort,
    ) if (query or article_type or category_slug or official) else []
    paginator = Paginator(results, 10)
    page = paginator.get_page(request.GET.get('page'))
    return render(request, 'documentation/search_results.html', _base_context(
        query=query,
        article_type=article_type,
        category_slug=category_slug,
        official=official,
        sort=sort,
        results=page,
        paginator=paginator,
    ))


@require_POST
def documentation_feedback(request, category_slug, article_slug):
    article = get_object_or_404(
        DocumentationArticle.published, category__slug=category_slug, slug=article_slug
    )
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    cache_key = f'docs:feedback:{ip}'
    if cache.get(cache_key, 0) >= 5:
        return redirect(f'/docs/{category_slug}/{article_slug}/?feedback=rate')
    form = DocumentationFeedbackForm(request.POST)
    if form.is_valid():
        user = request.user if request.user.is_authenticated else None
        if user is None:
            DocumentationFeedback.objects.create(
                article=article, user=None,
                helpful=form.cleaned_data['helpful'],
                comment=form.cleaned_data['comment'][:1000],
            )
        else:
            feedback, created = DocumentationFeedback.objects.get_or_create(
                article=article, user=user,
                defaults={'helpful': form.cleaned_data['helpful'],
                          'comment': form.cleaned_data['comment'][:1000]},
            )
            if not created:
                feedback.helpful = form.cleaned_data['helpful']
                feedback.comment = form.cleaned_data['comment'][:1000]
                feedback.save()
        cache.set(cache_key, cache.get(cache_key, 0) + 1, 3600)
        return redirect(f'/docs/{category_slug}/{article_slug}/?feedback=thanks')
    return redirect(f'/docs/{category_slug}/{article_slug}/?feedback=invalid')


@require_POST
def documentation_report(request, category_slug, article_slug):
    article = get_object_or_404(
        DocumentationArticle.published, category__slug=category_slug, slug=article_slug
    )
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    cache_key = f'docs:report:{ip}'
    if cache.get(cache_key, 0) >= 5:
        return redirect(f'/docs/{category_slug}/{article_slug}/?report=rate')
    form = ArticleReportForm(request.POST)
    if form.is_valid():
        reporter = request.user if request.user.is_authenticated else None
        ArticleReport.objects.create(
            article=article, reporter=reporter,
            reason=form.cleaned_data['reason'],
            explanation=form.cleaned_data['explanation'][:1000],
        )
        cache.set(cache_key, cache.get(cache_key, 0) + 1, 3600)
        return redirect(f'/docs/{category_slug}/{article_slug}/?report=thanks')
    return redirect(f'/docs/{category_slug}/{article_slug}/?report=invalid')


def documentation_sitemap(request):
    base = getattr(settings, 'SITE_URL', '').rstrip('/')
    urls = []
    for category in DocumentationCategory.objects.filter(is_active=True):
        urls.append(f'{base}/docs/category/{category.slug}/')
    for article in DocumentationArticle.published.select_related('category'):
        urls.append(f'{base}/docs/{article.category.slug}/{article.slug}/')
    body = '<?xml version="1.0" encoding="UTF-8"?>\n'
    body += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    for url in urls:
        body += f'  <url><loc>{url}</loc></url>\n'
    body += '</urlset>\n'
    return HttpResponse(body, content_type='application/xml')


# ───────────────────── Community contribution ─────────────────────

def _resolve_related_slugs(raw, relation_type, article, user):
    """Create ArticleRelationship rows from a comma-separated slug string."""
    created = []
    for slug in [s.strip() for s in (raw or '').split(',') if s.strip()]:
        target = DocumentationArticle.published.filter(slug=slug).exclude(pk=article.pk).first()
        if not target:
            continue
        rel, _ = ArticleRelationship.objects.get_or_create(
            source=article, related=target, relation_type=relation_type,
            defaults={'created_by': user},
        )
        created.append(rel)
    return created


@login_required
def community_contribute(request, pk=None):
    """Create or edit a community article (author-owned)."""
    article = None
    if pk:
        article = get_object_or_404(DocumentationArticle, pk=pk, author=request.user)
        if article.status not in DocumentationArticle.AUTHOR_EDITABLE_STATUSES:
            return redirect('docs_my_articles')
    if request.method == 'POST':
        form = CommunityArticleForm(request.POST, request.FILES, instance=article)
        if form.is_valid():
            article = form.save(commit=False)
            article.author = request.user
            article.is_official = False
            if not article.slug:
                from django.utils.text import slugify
                article.slug = slugify(article.title)[:220]
            submit = request.POST.get('submit') == '1'
            article.status = (
                DocumentationArticle.STATUS_SUBMITTED if submit
                else DocumentationArticle.STATUS_DRAFT
            )
            if submit:
                article.submitted_at = timezone.now()
            article.save()
            form.save_m2m()
            _resolve_related_slugs(
                form.cleaned_data.get('related_problems'),
                ArticleRelationship.RELATION_RELATED_PROBLEM, article, request.user,
            )
            _resolve_related_slugs(
                form.cleaned_data.get('related_solutions'),
                ArticleRelationship.RELATION_RELATED_SOLUTION, article, request.user,
            )
            ArticleModeration.objects.create(
                article=article, moderator=request.user,
                action=(ArticleModeration.ACTION_SUBMITTED if submit
                        else ArticleModeration.ACTION_NOTE),
                author_feedback=('Your article was submitted for review.' if submit else ''),
            )
            notify_user(
                request.user,
                title='Article submitted' if submit else 'Draft saved',
                body=(f'"{article.title}" is now in the review queue.' if submit
                      else f'"{article.title}" was saved as a draft.'),
                target_url='/docs/my-articles/',
                kind='info',
            )
            return redirect('docs_my_articles')
    else:
        form = CommunityArticleForm(instance=article)
    return render(request, 'documentation/contribute.html', _base_context(
        form=form, article=article,
    ))


@login_required
def my_articles(request):
    status = (request.GET.get('status') or '').strip()
    qs = DocumentationArticle.objects.filter(author=request.user).select_related('category')
    if status:
        qs = qs.filter(status=status)
    articles = qs.order_by('-updated_at')
    counts = {
        'all': DocumentationArticle.objects.filter(author=request.user).count(),
        'draft': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_DRAFT).count(),
        'submitted': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_SUBMITTED).count(),
        'under_review': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_UNDER_REVIEW).count(),
        'published': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_PUBLISHED).count(),
        'changes_requested': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_CHANGES_REQUESTED).count(),
        'rejected': DocumentationArticle.objects.filter(author=request.user, status=DocumentationArticle.STATUS_REJECTED).count(),
    }
    latest_feedback = {}
    for a in articles:
        note = (
            ArticleModeration.objects.filter(article=a)
            .exclude(author_feedback='')
            .order_by('-created_at')
            .first()
        )
        a.latest_note = note.author_feedback if note else ''
    return render(request, 'documentation/my_articles.html', _base_context(
        articles=articles, counts=counts, status=status,
        status_labels=dict(DocumentationArticle.STATUS_CHOICES),
    ))


@login_required
@require_POST
def my_articles_action(request, pk):
    article = get_object_or_404(DocumentationArticle, pk=pk, author=request.user)
    action = request.POST.get('action')
    if action == 'submit' and article.status in DocumentationArticle.AUTHOR_EDITABLE_STATUSES:
        article.status = DocumentationArticle.STATUS_SUBMITTED
        article.submitted_at = timezone.now()
        ArticleModeration.objects.create(
            article=article, moderator=request.user,
            action=ArticleModeration.ACTION_SUBMITTED,
            author_feedback='Your article was submitted for review.',
        )
        notify_user(
            request.user, title='Article submitted',
            body=f'"{article.title}" is now in the review queue.',
            target_url='/docs/my-articles/', kind='info',
        )
        article.save()
    elif action == 'delete' and article.status == DocumentationArticle.STATUS_DRAFT:
        article.delete()
        return redirect('docs_my_articles')
    return redirect('docs_my_articles')


# ───────────────────────── Moderation ─────────────────────────

def _moderation_context(**extra):
    ctx = {
        'queue': DocumentationArticle.objects.filter(
            status__in=[
                DocumentationArticle.STATUS_SUBMITTED,
                DocumentationArticle.STATUS_UNDER_REVIEW,
            ]
        ).select_related('category', 'author').order_by('submitted_at'),
        'changes': DocumentationArticle.objects.filter(
            status=DocumentationArticle.STATUS_CHANGES_REQUESTED
        ).select_related('category', 'author').order_by('-updated_at'),
        'reports': ArticleReport.objects.filter(status=ArticleReport.STATUS_OPEN)
        .select_related('article').order_by('-created_at'),
        'status_labels': dict(DocumentationArticle.STATUS_CHOICES),
    }
    ctx.update(extra)
    return ctx


@docs_moderator_required
def moderation_queue(request):
    return render(request, 'documentation/moderation.html', _moderation_context())


@docs_moderator_required
@require_POST
def moderation_action(request, pk):
    article = get_object_or_404(DocumentationArticle, pk=pk)
    action = request.POST.get('action')
    private_notes = (request.POST.get('private_notes') or '')[:2000]
    author_feedback = (request.POST.get('author_feedback') or '')[:2000]

    if action == 'start_review':
        article.status = DocumentationArticle.STATUS_UNDER_REVIEW
        mod_action = ArticleModeration.ACTION_STARTED_REVIEW
    elif action == 'approve':
        article.status = DocumentationArticle.STATUS_APPROVED
        article.reviewed_at = timezone.now()
        mod_action = ArticleModeration.ACTION_APPROVED
    elif action == 'request_changes':
        article.status = DocumentationArticle.STATUS_CHANGES_REQUESTED
        article.reviewed_at = timezone.now()
        mod_action = ArticleModeration.ACTION_CHANGES_REQUESTED
    elif action == 'reject':
        article.status = DocumentationArticle.STATUS_REJECTED
        article.reviewed_at = timezone.now()
        mod_action = ArticleModeration.ACTION_REJECTED
    elif action == 'publish':
        article.status = DocumentationArticle.STATUS_PUBLISHED
        article.published_at = article.published_at or timezone.now()
        article.reviewed_at = timezone.now()
        mod_action = ArticleModeration.ACTION_PUBLISHED
    elif action == 'unpublish':
        article.status = DocumentationArticle.STATUS_ARCHIVED
        mod_action = ArticleModeration.ACTION_UNPUBLISHED
    else:
        return redirect('docs_moderation')

    article.save()
    ArticleModeration.objects.create(
        article=article, moderator=request.user, action=mod_action,
        private_notes=private_notes, author_feedback=author_feedback,
    )
    if article.author_id:
        notify_user(
            article.author,
            title=f'Article {mod_action.replace("_", " ")}',
            body=author_feedback or f'"{article.title}" status changed to {article.status_label}.',
            target_url='/docs/my-articles/',
            kind='info',
        )
    return redirect('docs_moderation')


@docs_moderator_required
@require_POST
def moderation_report(request, pk):
    report = get_object_or_404(ArticleReport, pk=pk)
    action = request.POST.get('action')
    report.reviewed_by = request.user
    report.review_notes = (request.POST.get('review_notes') or '')[:1000]
    report.status = (
        ArticleReport.STATUS_REVIEWED if action == 'review'
        else ArticleReport.STATUS_DISMISSED
    )
    report.save()
    return redirect('docs_moderation')


# ───────────────────────── Admin management ─────────────────────────

def _doc_admin_context(**extra):
    ctx = {
        'articles': DocumentationArticle.objects.select_related('category', 'author').order_by('-updated_at')[:200],
        'categories': DocumentationCategory.objects.order_by('display_order', 'name'),
        'draft_count': DocumentationArticle.objects.filter(status=DocumentationArticle.STATUS_DRAFT).count(),
        'review_count': DocumentationArticle.objects.filter(
            status__in=[DocumentationArticle.STATUS_SUBMITTED, DocumentationArticle.STATUS_UNDER_REVIEW]
        ).count(),
        'published_count': DocumentationArticle.published.count(),
        'archived_count': DocumentationArticle.objects.filter(status=DocumentationArticle.STATUS_ARCHIVED).count(),
        'feedback': DocumentationFeedback.objects.select_related('article').order_by('-created_at')[:50],
        'status_labels': dict(DocumentationArticle.STATUS_CHOICES),
    }
    ctx.update(extra)
    return ctx


@docs_admin_required
def admin_documents(request):
    return render(request, 'documentation/admin.html', _doc_admin_context())


@docs_admin_required
def admin_article_edit(request, pk=None):
    article = get_object_or_404(DocumentationArticle, pk=pk) if pk else None
    preview = None
    if request.method == 'POST':
        form = DocumentationArticleForm(request.POST, request.FILES, instance=article)
        if form.is_valid():
            previous = article.content if article else ''
            article = form.save(commit=False)
            if article.status == DocumentationArticle.STATUS_PUBLISHED and not article.published_at:
                article.published_at = timezone.now()
            article.save()
            form.save_m2m()
            if previous != article.content:
                record_revision(article, getattr(request.user, 'profile', None), previous_content=previous)
            return redirect('docs_admin')
    else:
        form = DocumentationArticleForm(instance=article)
    if request.GET.get('preview') == '1' and article:
        preview = sanitize_html(article.content)
    return render(request, 'documentation/admin_article.html', {
        'form': form,
        'article': article,
        'preview': preview,
    })


@docs_admin_required
def admin_category_edit(request, pk=None):
    category = get_object_or_404(DocumentationCategory, pk=pk) if pk else None
    if request.method == 'POST':
        form = DocumentationCategoryForm(request.POST, instance=category)
        if form.is_valid():
            form.save()
            return redirect('docs_admin')
    else:
        form = DocumentationCategoryForm(instance=category)
    return render(request, 'documentation/admin_category.html', {'form': form, 'category': category})


@docs_admin_required
@require_POST
def admin_article_action(request, pk):
    article = get_object_or_404(DocumentationArticle, pk=pk)
    action = request.POST.get('action')
    if action == 'publish':
        article.status = DocumentationArticle.STATUS_PUBLISHED
        article.published_at = article.published_at or timezone.now()
    elif action == 'archive':
        article.status = DocumentationArticle.STATUS_ARCHIVED
    elif action == 'draft':
        article.status = DocumentationArticle.STATUS_DRAFT
    article.save()
    return redirect('docs_admin')