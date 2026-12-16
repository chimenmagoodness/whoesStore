# Whosestore Discovery & Ranking — Implementation Report

## What was discovered in the existing implementation

The four discovery areas each ran independent, inconsistent ranking logic in views:

- **Homepage products** (`accounts/views.py:82-99`): `Product.filter(is_active=True)` ordered `-is_sponsored → avg_rating → review_total → sales_total → download_count → created_at`, limit 50. The paid `is_sponsored` flag acted as an organic ranking bonus.
- **Explore products** (`products/views.py:986-1061`): ordered `avg_rating → review_count → purchase_count → created_at`, paginate 24; separate legacy `is_sponsored=True` section (8 products) + live `product_discovery`/`product_search` ad campaigns.
- **Homepage stores** (`accounts/views.py:100-117`): `UserProfile.filter(store_visible=True)` ordered `-is_sponsored → orders_total → products_total → updated_at`, limit 50.
- **Explore stores** (`accounts/views.py:841-937`): O(n) Python scoring over up to 100 stores (Bayesian rating + weighted score), no category/location filters, live `store_discovery` store campaigns prepended (max 10).

Shared problems: advertising flags influenced organic ranking; no product view / store visit / store save tracking; no confidence-adjusted product rating; no snapshots/history/badges; no Nigeria/Africa region structure; no dedicated rankings page; calculations ran on every request; no anti-manipulation.

## What changed

**New `discovery` app** (centralized ranking engine):
- `models.py`: `RankingConfiguration`, `RankingSnapshot`, `RankingBadge`, `RankingActivity`, `StoreBookmark`, `RankingCalculationLog`.
- `scoring.py`: Bayesian confidence-adjusted rating, log normalization, blending to 0–100, Africa country set.
- `product_ranking.py` / `store_ranking.py`: separate scoring formulas gathering signals from Review, Order/OrderItem, ProductBookmark, RankingActivity, ProductSearchEvent.
- `eligibility.py`: sponsored/featured eligibility (active, visible, in stock, campaign live) — advertising spend never adds to organic score.
- `discovery_service.py`: `home_products`, `explore_products`, `home_stores`, `explore_stores` returning first-five eligible promoted + organic, no duplicates, filters respected; tracking helpers `record_product_view`, `record_store_visit`, `record_store_search`.
- `snapshots.py`: transactional snapshot build/publish (category/Nigeria/Africa/Global × all/30d/90d/trending), badge recomputation (Top 100, Top Rated, Trending, Rising Stars).
- `leaderboards.py`: read-side leaderboard access + movement indicators.
- `badge_service.py`: current-badge lookup + attach.
- `views.py`: public `/rankings/`.
- `urls.py`, `admin.py` (Django admin for config/snapshots/badges/logs).
- `management/commands/calculate_rankings.py`, `run_rankings_scheduler.py`.

**Integrated into the four discovery areas:**
- `accounts/views.py` `home_view`: uses `home_products`/`home_stores`.
- `products/views.py` `explore_products_view`: uses `explore_products`; removed legacy separate sponsored section.
- `accounts/views.py` `explore_stores_view`: uses `explore_stores`.
- `products/views.py` `product_detail_view`: `record_product_view`.
- `accounts/views.py` `public_profile_view`: `record_store_visit`.
- Templates updated: `home.html`, `products/explore_products.html`, `accounts/explore_stores.html` — promoted items labelled `is_promoted`/Sponsored; badges attached per item.

**New `/rankings/` page** (`discovery/views.py`, `discovery/urls.py`, `templates/discovery/rankings.html` + `_badge.html`): Top Products/Top Stores tabs; Nigeria/Africa/Global scope; All-Time/30d/90d/Trending periods; category selector; Top 100 cards with position, movement indicators, badges, category, country, rating; empty states.

**Admin dashboard**: new `Rankings & discovery` section in `accounts/admin_views.py` (valid_sections, permission, page_title, nav_items, rankings data block, `calculate_rankings` action) + `templates/accounts/admin_pages/rankings.html` + `custom_platform_rankings` route.

**Tracking added**: `ProductView`/`StoreVisit`/`StoreSearch` via `RankingActivity` (idempotent per visitor/day); product views on detail page; store visits on public profile; store search on explore stores.

**Migrations**: `discovery/migrations/0001_initial.py`.

**Docker**: `rankings_scheduler` service mirroring `subscription_scheduler` (runs `calculate_rankings` hourly).

## How the ranking formulas work

**Product score (0–100)**, weights admin-configurable (default sum 100%):
- Rating & review quality 25% — Bayesian `(C/(C+m))*avg + (m/(C+m))*prior`, m=5, prior=global approved mean.
- Verified purchases 25% — `log1p(qualifying_paid_orders)` normalized vs group max.
- Saves 15% — `log1p(unique_bookmarks)`.
- Search interest 15% — `log1p(unique_search_clicks_90d)`.
- Qualified views 10% — `log1p(unique_views_30d)`.
- Recent performance 10% — rolling 30-day blend.
Each signal min-max/log normalized within the comparison group, then weighted blend bounded 0–100.

**Store score (0–100)**: same signals (store rating from product reviews, completed orders, store saves, store search, qualified store visits, recent performance) plus a consistency factor `0.9 + 0.1*consistency` so one hit product can't dominate an inactive store. Suspended/hidden stores excluded.

**Anti-manipulation**: qualified unique activity per user/session/day via `RankingActivity` unique constraints; purchases verified from `Order.is_paid` + status ∉ cancelled; saves/visits/views deduplicated and rate-limited; fraud thresholds not exposed publicly.

## Sponsored placements

First five positions reserved for eligible promoted (sponsored/featured) listings, ranked by product/store performance — not by ad spend, campaign date, or subscription plan. Promoted items exclude organic duplicates; ineligible promoted items are filtered out; relevance to category/search/location preserved; if fewer than five qualify, remaining slots fill organically.

## Top 100 qualification

A product/store earns a Top 100 badge when present in any published Global/Nigeria/Africa/Category Top-100 snapshot. Badges recomputed on each snapshot publish; historical records retained; expired badges marked `is_current=False` (never claim Top 100 from a stale snapshot).

## Top Rated qualification

Independent of Top 100: `approved_review_count >= min_reviews (default 5)` AND `bayesian_rating >= min_rating (default 4.5)` AND no open integrity block. Thresholds configurable.

## Trending & Rising Stars

- **Trending**: strong recent (30d) verified growth vs prior period + min activity + rating quality.
- **Rising Stars**: entity age ≤ rising_age_days (default 90d) + positive recent verified activity.
Separate from Top 100 / Top Rated.

## Recalculation cadence

`calculate_rankings` recomputes all snapshots and badges transactionally; `run_rankings_scheduler` loops hourly (configurable `--interval`). Public pages read the latest published snapshot — never compute on request. Previous valid leaderboard retained on failure.

## New/modified models

New (`discovery/models.py`): RankingConfiguration, RankingSnapshot, RankingBadge, RankingActivity, StoreBookmark, RankingCalculationLog.

## Migrations created

`discovery/migrations/0001_initial.py` (applied).

## New services & views

`discovery/scoring.py`, `product_ranking.py`, `store_ranking.py`, `eligibility.py`, `discovery_service.py`, `snapshots.py`, `leaderboards.py`, `badge_service.py`, `views.py` (`rankings_view`), management commands.

## New templates & URLs

`templates/discovery/rankings.html`, `templates/discovery/_badge.html`; `discovery/urls.py` (`rankings`); route `/rankings/` in `whosestore/urls.py`; admin section `custom_platform_rankings` + `admin_pages/rankings.html`; updated `home.html`, `products/explore_products.html`, `accounts/explore_stores.html`.

## Tests executed & results

- `discovery/tests/` — 14 tests: scoring (bayesian, normalization, blend, geography), discovery integration (cancelled order exclusion, first-five promoted + organic no duplicates, organic ranking, pagination, Top Rated/Top 100 badges, calculate_all publish, rankings page render, store first-five, store top-rated).
- `documentation/tests/` — 41 tests pass.
- `products.test_home_testimonials` — 4 tests pass.
- `products` + `accounts` full suites — only pre-existing unrelated failures (AI/Gemini NoneType, Cloudinary buyer dashboard, notification-toggle dark theme); no new regressions introduced.
- `manage.py check` clean.

## Performance

Rankings read from published snapshots (cached), not computed per request. Snapshots built transactionally in bulk. Database aggregation used for signals; `select_related`/`prefetch_related` preserved.

## Incomplete / optional items

- Trending and Rising Stars badges are implemented and recomputed but not yet surfaced as dedicated UI sections on `/rankings/` (they display via the badge system). This can be added as Phase 2 per Part 13.
- Manual ranking-position overrides are deliberately NOT provided (any exception must be auditable); admin can recalculate and inspect only.

## Deployment steps

1. `docker compose up -d` (applies discovery migration via web entrypoint if configured, else run `docker compose exec web python manage.py migrate`).
2. `docker compose exec web python manage.py calculate_rankings` to seed the first snapshots.
3. Start the `rankings_scheduler` service for hourly recalculation, or run `calculate_rankings` on a cron.
4. Configure weights/thresholds via Django admin at `discovery/rankingconfiguration/` or the `Rankings & discovery` dashboard section.