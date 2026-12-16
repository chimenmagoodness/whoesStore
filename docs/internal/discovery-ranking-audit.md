# Whosestore Discovery & Ranking — Audit and Implementation Plan

Stage 1 deliverable. Evidence-based map of the four existing discovery algorithms,
their data sources, sponsored/featured logic, tracking, and infrastructure, plus the
gaps that must be closed and the recommended architecture.

> No secrets or private configuration values are included.

## 1. How the four discovery areas work today

### A. Homepage products — `accounts/views.py:82-99` (`home_view`)
- `featured_products = Product.objects.filter(is_active=True)` annotated with
  `avg_rating` (approved reviews), `review_total`, `sales_total` (paid orders),
  ordered `-is_sponsored → avg_rating desc (nulls last) → review_total → sales_total →
  download_count → created_at`, limit **50**.
- Paid `is_sponsored` products are floated first (an advertising flag acts as a
  ranking bonus — explicitly disallowed by the new rules).
- `sponsored_campaigns` = live `homepage` placement campaigns (`:119`), limit 8.
- Context aliases `sponsored_products`/`sponsored_stores` = featured lists (legacy).

### B. Explore products — `products/views.py:986-1061` (`explore_products_view`)
- Base `Product.objects.filter(is_active=True)`, `select_related('profile')`,
  `prefetch_related('images')`.
- `q` filter: `title/description/profile.display_name icontains`.
- `category` filter when `category not in ('', 'all')`.
- Annotations `avg_rating`, `review_count`, `purchase_count` (order_items), ordered
  `avg_rating desc (nulls last) → review_count → purchase_count → created_at`.
- Pagination **24**.
- `sponsored_campaigns` = live `product_discovery` product campaigns, `-approved_at`, 6.
- `search_ad_campaigns` = CPC `product_search` campaigns matching `q` (keyword + balance).
- `sponsored_products` = `is_sponsored=True` products, `-created_at`, 8 (legacy flag).
- `_record_product_search` (`:921-938`) writes `ProductSearchEvent` per user/session,
  90-day retention, max 50 per scope.

### C. Homepage stores — `accounts/views.py:100-117` (`home_view`)
- `featured_stores = UserProfile.filter(store_visible=True).exclude(user inactive)`
  annotated `products_total`, `orders_total` (paid), ordered
  `-is_sponsored → orders_total → products_total → updated_at`, limit **50**.
- `is_sponsored` (UserProfile bool) floats paid stores first (advertising bonus).

### D. Explore stores — `accounts/views.py:841-937` (`explore_stores_view`)
- Base `UserProfile.filter(store_visible=True).exclude(user inactive)`.
- `q` filter across display_name/username_slug/bio/store_name/store_description.
- **No category filter, no location/country filter.**
- `active_product_count` DB annotation; order stats (90-day paid/unique buyers/
  cancelled/physical/delivered) and rating stats (approved reviews) computed in Python.
- Bayesian `adjusted_rating = (rating*count + global*5)/(count+5)`.
- Weighted `score = min(orders,50)*1.0 + min(buyers,50)*0.4 + adjusted_rating*3 +
  max(0,10-cancel*2) + fulfillment*5 + min(products,10)*0.2 + max(0,5-activity_days/30)`.
- Sponsored: live `store_discovery` store campaigns (max 10) prepended; sets dynamic
  `store.is_paid_store_sponsored`. Final `(sponsored[:10] + organic)[:100]`, paginate 24.

## 2. Sponsored & featured logic
- `payments/ad_views.py:32-48` `_campaign_live_queryset()`: approved, within window,
  placement active, product active + store visible (product) / store visible (store),
  fixed requires successful `AdvertisingPayment`, CPC only on `product_search`,
  seller user active.
- Placements (`payments/models.py:537-550`): `homepage`, `product_discovery`,
  `product_search`, `store_discovery`, `storefront`, `recommended_products`.
- Legacy flags: `Product.is_sponsored`, `UserProfile.is_sponsored` (bypass quality).
- `is_paid_store_sponsored` is a dynamic attribute, not a field.

## 3. Tracking that exists
- `ProductSearchEvent` (per user/session, 90-day, max 50).
- `ProductBookmark` (unique user+product).
- Ad-level `AdInteraction` (impression/click, visitor_key, unique per visitor/day).
- `Product.download_count` (downloads only).
- **No product view tracking, no store bookmark, no store visit tracking.**

## 4. Review / rating / order data
- `products.Review`: product FK, order FK (nullable), rating 1-5, `is_verified_purchase`,
  `is_approved`, `is_reported`, unique per order.
- `products.Order`: `is_paid`, `status` (pending/paid/processing/shipped/out_for_delivery/
  delivered/cancelled), `fulfillment_status`, `shipping_country` (free text).
- `products.OrderItem`: product FK `related_name='order_items'`, quantity.
- **No store-level review model** — store rating is derived from product reviews.
- No partial-refund model (refunds handled via status/cancellation).

## 5. Location & category structure
- `UserProfile.store_location` is **free text** (no ISO country). `store_name`,
  `store_description`, `bio`. **No `store_category` field.**
- Product `category` is a fixed `CATEGORY_CHOICES` list (22 values).
- Country ISO only on `SellerPayoutAccount.country_code`, `CommissionRule.country_code`,
  `CommissionSettings.supported_countries`. `payments/payout_services.py:24-29`
  `PAYSTACK_MARKETS = {NG, GH, KE, ZA}`.
- **No country→region (Africa) mapping exists.**

## 6. Background / infrastructure
- **No Celery / django-q / cron.** Background work = long-running management commands
  (e.g. `subscription_scheduler` service in `docker-compose.yml:57-75`).
- Cache: Redis (`REDIS_URL`, prefix `whosestore`) or LocMem; `CACHE_TIMEOUT` default 300.
- DB: PostgreSQL (SQLite fallback). `BigAutoField`.
- Admin: `accounts/admin_views.py:214-942` `dashboard_view(section=...)` with
  `valid_sections`, `section_permission`, `page_title`, `nav_items`, and
  `platform_admin.html` `{% include 'accounts/admin_pages/<name>.html' %}`.
- No product/store view middleware; only `VerifiedCustomDomainMiddleware`.
- Signals: only `User` profile creation.

## 7. Problems / weaknesses
1. Advertising flags (`is_sponsored`) act as organic ranking bonuses (home products/stores).
2. Store ranking is O(n) Python over up to 100 stores with per-store queries; not cached.
3. No product view / store visit / store save tracking → engagement signals missing.
4. No confidence-adjusted product rating (explore uses raw avg; home uses raw avg).
5. No country/region structure → Nigeria/Africa leaderboards impossible without new data.
6. No snapshots/history → no movement, no auditable badges.
7. No anti-manipulation (raw counts, no unique/qualified gating beyond bookmarks).
8. Sponsored relevance not enforced to category/search context on home.
9. No dedicated rankings destination or badges.
10. `Product` lacks indexes on `category/is_active/is_sponsored` used by ranking.

## 8. Data gaps to close
- Product qualified views (unique per user/session/day).
- Store saves (new `StoreBookmark`) and store qualified visits.
- Store country ISO + region (derive from payout account country, else store_location
  text match; maintain an Africa country set).
- Store category (derive from the store's product categories).
- Ranking config, snapshots, badges, activity, calculation logs.

## 9. Recommended architecture
New `discovery` Django app (no new external services):
- `models.py`: `RankingConfiguration`, `RankingSnapshot`, `RankingBadge`,
  `RankingActivity`, `RankingCalculationLog`, `StoreBookmark`, `ProductView`,
  `StoreVisit`.
- `scoring.py`: Bayesian confidence rating, log/percentile normalization, time decay,
  weighted blend, bounded 0–100.
- `product_ranking.py` / `store_ranking.py`: gather signals → normalized components →
  score; separate formulas.
- `eligibility.py`: sponsored/featured eligibility (active, visible, in stock, campaign
  live, category/search relevance).
- `leaderboards.py`: category / Nigeria / Africa / Global / period leaderboards from
  snapshots.
- `badge_service.py`: Top 100, Top Rated, Trending, Rising Stars (objective rules).
- `discovery_service.py`: `home_products`, `explore_products`, `home_stores`,
  `explore_stores` returning first-five eligible promoted + organic, no duplicates.
- `snapshots.py`: transactional snapshot build/publish, config versioning, cache invalidation.
- `views.py`: public `/rankings/`.
- `management/commands/calculate_rankings.py` + `run_rankings_scheduler.py`.
- Admin: `rankings` section in the custom dashboard.
- Tests: `discovery/tests/`.

## 10. Ranking formulas (documented, configurable)

### Product score (0–100)
Components (weights default, admin-configurable, must total 100):
- Rating & review quality **25%** — Bayesian `bayes = (C/(C+m))*avg + (m/(C+m))*prior`,
  `m=5`, `prior`=global approved mean; `C`=approved review count.
- Verified purchases **25%** — `log1p(qualifying_paid_orders)` normalized.
- Saves **15%** — `log1p(unique_bookmarks)` normalized.
- Search interest **15%** — `log1p(unique_search_clicks_90d)` normalized.
- Qualified views **10%** — `log1p(unique_views_30d)` normalized.
- Recent performance **10%** — `log1p(purchases_30d + saves_30d + views_30d)` normalized.
Each component min-max/percentile normalized within the comparison group, blended by
weight, scaled to 0–100.

### Store score (0–100)
- Store rating & review quality **25%** — Bayesian over approved product reviews.
- Verified completed orders **25%** — `log1p(qualifying_paid_orders)`.
- Store saves **15%** — `log1p(unique_store_saves)`.
- Search interest **15%** — `log1p(unique_store_search_90d)`.
- Qualified visits **10%** — `log1p(unique_store_visits_30d)`.
- Recent performance **10%** — rolling 30-day blend.
Consistency factor: multiply by `0.9 + 0.1*consistency` where consistency = share of
active products with ≥1 qualifying order (avoids one-hit wonders). Suspended/hidden
stores excluded.

### Badges
- **Top 100**: present in any published Global/Nigeria/Africa/Category Top-100 snapshot.
- **Top Rated**: `approved_review_count >= min_reviews (default 5)` AND
  `bayesian_rating >= min_rating (default 4.5)` AND no open integrity block.
- **Trending**: recent 30d growth ratio vs prior 30d above threshold + min activity.
- **Rising Stars**: entity age ≤ window (default 90d) + positive recent verified activity.
Badges are recomputed on each snapshot publish; historical records retained.

## 11. Anti-manipulation
- Qualified unique activity (user/session/day) via `RankingActivity` unique constraints.
- Purchases verified from `Order.is_paid` + status ∉ {cancelled}; refunds/cancellations
  excluded; idempotent recording.
- Saves/visits/views deduplicated per user/session/day; rate-limited.
- No public exposure of fraud thresholds; admin investigation views only.

## 12. Calculation cadence
- `calculate_rankings` recomputes snapshots (global/category/region/period) and badges.
- `run_rankings_scheduler` loops on an interval (default 3600s), mirroring the existing
  subscription scheduler. Public pages read the latest published snapshot (cached),
  never compute on request.