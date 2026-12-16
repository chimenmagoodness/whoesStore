# Whosestore Documentation Centre

A public knowledge base at `/docs/`, managed from the existing platform admin
dashboard. Built as a dedicated Django app (`documentation`) that reuses the
existing authentication, permissions, design system and admin shell.

## Public URLs

| URL | Purpose |
|---|---|
| `/docs/` | Home: hero search, popular + featured articles, category grid |
| `/docs/search/?q=` | Search (title, description, content, category) |
| `/docs/category/<slug>/` | Category listing |
| `/docs/<category_slug>/<article_slug>/` | Article (3-col: sidebar, content, “On this page”) |
| `/docs/article/<cat>/<article>/feedback/` | Feedback POST (rate-limited) |
| `/sitemap.xml` | XML sitemap (published articles + categories only) |

## Admin (staff/superuser only)

- Platform dashboard → **Documentation** (nav) or `/docs/manage/`.
- Create/edit categories and articles, preview, publish/archive, view feedback.
- Article content is sanitized on render (whitelist of tags; scripts, event
  handlers, `javascript:`/`data:` URLs stripped).

## Models

- `DocumentationCategory` (name, slug, description, icon, parent, order, active)
- `DocumentationArticle` (category, title, slug, short_description, content,
  status draft/in_review/published/archived, featured, SEO, published_at, …)
- `DocumentationFeedback` (article, helpful, comment)
- `DocumentationRevision` (article, previous/updated content, editor, notes)

Published articles are served via a `PublishedArticleManager`; drafts/archived
never appear publicly, in search, or in the sitemap.

## Search

Database-backed `icontains` across title/description/content/category, published
only, paginated. No external search service required.

## SEO

Per-page title + meta description, article `seo_*` fields, canonical-friendly
slugs, and an XML sitemap listing published content only. `SITE_URL` drives
absolute URLs (no hardcoded host).

## Security

Staff-only admin (`docs_admin_required`), CSRF via Django, output sanitization,
feedback rate limiting (5/hour/IP), no draft leakage, no secrets exposed.

## Content status

Seeded via `python manage.py seed_docs`:
- **Published** (verified features): Welcome to Whosestore, Connecting a Custom
  Domain, AI Store Assistant, Adding a Physical Product, Payments & Settlement,
  Developer Introduction (no public API).
- **Drafts** (unverified): Understanding Refunds, API Endpoints.

## How an admin manages content

1. Go to **Platform dashboard → Documentation** (or `/docs/manage/`).
2. **New category** / **New article**.
3. Write content (HTML subset), **Preview**, then **Publish** (or leave draft).
4. Use the article list to publish/archive/restore; feedback appears at the
   bottom of the overview.

## Tests

`documentation/tests/test_all.py` — 24 tests: models, public access (draft/archived
404), search (incl. draft exclusion), admin permissions, feedback + rate limit,
HTML sanitization, and SEO/sitemap. All pass; `manage.py check` clean.

## Notes / limitations

- No public REST API exists; the Developer section states this and keeps endpoint
  docs as drafts.
- Per-feature deep links from every dashboard page are not all wired yet (a Help
  Centre link is in the seller drawer); recommended follow-up.
- View tracking is intentionally omitted (no reliable analytics); “popular” is
  ordered by recency.