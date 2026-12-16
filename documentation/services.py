"""Documentation services: safe HTML sanitization, search, and revisions."""

import re
from html.parser import HTMLParser

from django.db.models import F, Q
from django.utils.safestring import mark_safe

from .models import ArticleRelationship, DocumentationArticle, DocumentationRevision

_ALLOWED_TAGS = {
    'p', 'br', 'strong', 'b', 'em', 'i', 'u', 'h2', 'h3', 'h4',
    'ul', 'ol', 'li', 'a', 'code', 'pre', 'blockquote', 'img',
    'table', 'thead', 'tbody', 'tr', 'th', 'td', 'hr', 'span', 'div',
}
# Tags whose text content is dropped entirely.
_DROP_CONTENT_TAGS = {'script', 'style', 'iframe', 'object', 'embed', 'form', 'input', 'button'}
_ALLOWED_ATTRS = {'a': {'href', 'title'}, 'img': {'src', 'alt', 'title'}}
_SAFE_SCHEMES = ('http://', 'https://', 'mailto:', '/', '#', 'tel:')


def _safe_url(value):
    value = (value or '').strip()
    if not value:
        return ''
    lowered = value.lower()
    if lowered.startswith(('javascript:', 'data:', 'vbscript:')):
        return ''
    if lowered.startswith(_SAFE_SCHEMES):
        return value
    return ''


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth or tag not in _ALLOWED_TAGS:
            return
        if tag == 'img':
            src = _safe_url(dict(attrs).get('src', ''))
            if not src:
                return
            alt = dict(attrs).get('alt', '')
            self.parts.append(f'<img src="{src}" alt="{alt}" />')
            return
        if tag == 'br' or tag == 'hr':
            self.parts.append(f'<{tag} />')
            return
        allowed = _ALLOWED_ATTRS.get(tag, set())
        attr_map = dict(attrs)
        rendered = ''
        if 'href' in allowed and attr_map.get('href'):
            safe = _safe_url(attr_map.get('href'))
            if safe:
                rendered = f' href="{safe}"'
        self.parts.append(f'<{tag}{rendered}>')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth or tag not in _ALLOWED_TAGS:
            return
        if tag in {'img', 'br', 'hr'}:
            return
        self.parts.append(f'</{tag}>')

    def handle_data(self, data):
        if self.skip_depth:
            return
        self.parts.append(data)

    def get_html(self):
        return ''.join(self.parts)


def sanitize_html(raw):
    """Return a sanitized HTML string safe to render with mark_safe."""
    if not raw:
        return ''
    parser = _Sanitizer()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:
        return ''
    return mark_safe(parser.get_html())


def plain_text(raw, limit=180):
    text = re.sub(r'<[^>]+>', ' ', raw or '')
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:limit]


def search_articles(query, limit=50, article_type='', category_slug='',
                    official=None, sort='relevance'):
    """Return published articles matching the query with optional filters.

    Filters: article_type, category_slug, official (True/False/None).
    Sort: relevance | helpful | viewed | recent | updated.
    """
    query = (query or '').strip()
    qs = DocumentationArticle.published.select_related('category')
    if query:
        qs = qs.filter(
            Q(title__icontains=query)
            | Q(short_description__icontains=query)
            | Q(content__icontains=query)
            | Q(tags__icontains=query)
            | Q(category__name__icontains=query)
        )
    if article_type:
        qs = qs.filter(article_type=article_type)
    if category_slug:
        qs = qs.filter(category__slug=category_slug)
    if official is True:
        qs = qs.filter(is_official=True)
    elif official is False:
        qs = qs.filter(is_official=False)

    if sort == 'helpful':
        qs = qs.order_by('-is_verified_solution', '-is_featured', '-view_count', '-published_at')
    elif sort == 'viewed':
        qs = qs.order_by('-view_count', '-published_at')
    elif sort == 'recent':
        qs = qs.order_by('-published_at')
    elif sort == 'updated':
        qs = qs.order_by('-updated_at')
    else:  # relevance
        qs = qs.order_by('-is_verified_solution', '-is_featured', '-published_at')

    return qs.distinct()[:limit]


def record_revision(article, editor, notes='', previous_content=None):
    """Create a revision snapshot capturing the content before an edit."""
    return DocumentationRevision.objects.create(
        article=article,
        previous_content=(previous_content if previous_content is not None else article.content)[:8000] or '',
        updated_content=(article.content or '')[:8000],
        editor=editor,
        notes=notes[:300],
    )


def increment_view(article):
    """Atomically increment an article's view counter."""
    DocumentationArticle.objects.filter(pk=article.pk).update(view_count=F('view_count') + 1)


def get_related_articles(article):
    """Return related articles grouped by relationship type for an article page."""
    outgoing = (
        ArticleRelationship.objects.filter(source=article)
        .select_related('related', 'related__category')
    )
    incoming = (
        ArticleRelationship.objects.filter(related=article)
        .select_related('source', 'source__category')
    )
    groups = {
        'solutions': [],
        'problems': [],
        'guides': [],
        'questions': [],
        'related': [],
    }
    for rel in outgoing:
        target = rel.related
        if not target.is_public:
            continue
        if rel.relation_type == ArticleRelationship.RELATION_RESOLVES:
            # This article resolves the target → target is a problem.
            groups['problems'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_PROBLEM:
            groups['problems'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_SOLUTION:
            groups['solutions'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_GUIDE:
            groups['guides'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_QUESTION:
            groups['questions'].append(target)
        else:
            groups['related'].append(target)
    for rel in incoming:
        target = rel.source
        if not target.is_public:
            continue
        if rel.relation_type == ArticleRelationship.RELATION_RESOLVES:
            # The source resolves this article → source is a solution.
            groups['solutions'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_SOLUTION:
            groups['solutions'].append(target)
        elif rel.relation_type == ArticleRelationship.RELATION_RELATED_PROBLEM:
            groups['problems'].append(target)
        else:
            groups['related'].append(target)
    # De-duplicate while preserving order.
    for key, items in groups.items():
        seen = set()
        unique = []
        for item in items:
            if item.pk in seen:
                continue
            seen.add(item.pk)
            unique.append(item)
        groups[key] = unique
    return groups


_HEADING_RE = re.compile(r'<(h2|h3)(?:\s[^>]*)?>(.*?)</\1>', re.S | re.I)
_TAG_RE = re.compile(r'<[^>]+>')


def build_toc(html, slugify_fn=None):
    """Add ids to h2/h3 headings and return a table-of-contents list."""
    if not html:
        return html, []
    toc = []
    counter = {}

    def _slug(text):
        base = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-') or 'section'
        counter[base] = counter.get(base, 0) + 1
        return base if counter[base] == 1 else f'{base}-{counter[base]}'

    def _replace(match):
        tag = match.group(1).lower()
        inner = match.group(2)
        text = _TAG_RE.sub('', inner).strip()
        anchor = _slug(text)
        toc.append({'id': anchor, 'text': text, 'level': int(tag[1])})
        return f'<{tag} id="{anchor}">{inner}</{tag}>'

    new_html = _HEADING_RE.sub(_replace, html)
    return mark_safe(new_html), toc