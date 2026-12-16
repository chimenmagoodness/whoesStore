# Whosestore Advertising System Audit

Status: implementation baseline review, 2026-12-04. This describes the current
repository state, not the desired platform. The audit was traced through the
advertising models and services, seller and administrator views, product/store
discovery, templates, financial integrations, tests, project documentation, and
Docker services.

## 1. Existing architecture

Advertising is owned by the existing `payments` Django app; a second campaign
application would duplicate its models, views, moderation and financial ledger.
Core records are `AdCampaign`, `AdvertisingPlacement`, `AdvertisingPackage`,
`AdvertisingPayment`, `SellerAdBalanceEntry`, `AdCampaignEvent`, and
`AdInteraction` in `payments/models.py`. Campaigns belong to a seller profile,
placement and package; a product campaign points at a product, while a store
campaign uses the seller profile as the store identity.

`payments/ad_views.py` owns seller campaign creation, editing, payment from
balance, activation, moderation-independent delivery eligibility, click and
impression endpoints, expiry, and refund requests. `accounts/admin_views.py`
provides the custom administrator review and configuration screens. Discovery
eligibility routes fixed campaigns into home, product/store discovery and
storefront surfaces. Product keyword campaigns are selected from
`products/views.py`; store search currently has no paid campaign selection.

## 2. Campaign lifecycle

Seller-created campaigns start as `pending_payment`. Product search campaigns
require target keywords, a positive maximum CPC and total campaign budget;
other campaigns use a configured fixed-duration package. Once the seller pays
or activates from the ad balance, campaigns requiring moderation move to
`pending_review`; otherwise they are approved. Administrator actions support
approve, reject, pause, suspend and resume, with campaign events and financial
audit records. Approved campaigns are eligible only within their scheduled
window and when their placement, seller and promoted listing are active. Expiry
is performed by `expire_ad_campaigns()` when campaign delivery/listing views
call it, rather than by a dedicated advertising scheduler.

Seller controls include create, edit only before payment, stop/pause, delete an
unpaid campaign, and view details. A seller-facing resume workflow and campaign
duplication are not present. Existing moderation is functional; an earlier
internal discovery document incorrectly described it as missing.

## 3. Placements and search delivery

Configured placement slugs include `homepage`, `product_discovery`,
`product_search`, `recommended_products`, `store_discovery`, and `storefront`.
Homepage fixed campaigns are shown in a separate sponsored section. Other fixed
campaigns can enter discovery ranking as promoted listings; the discovery
service keeps promoted eligibility separate from its organic score and removes
promoted IDs from its organic portion.

Product keyword campaigns are CPC and appear in a distinct Sponsored search
results section on Explore Products. Matching is conservative token inclusion:
all words from at least one target keyword must occur in the query, and
negative phrases exclude when their token sequence occurs. This is effectively
a broad-like behavior, not selectable exact/phrase/broad match types. Ads are
ranked by normalized maximum CPC bid, then campaign ID; there is no independent
quality score or minimum relevance threshold.

The product search auction is not passed the selected category, so a matching
ad can ignore the category filter. Search ads are also rendered separately from
organic cards without excluding matching product IDs, so the same product can
appear twice. No paid store-search auction or store-search placement flow is
implemented. Explore Stores currently returns organic/fixed discovery results
only and has no location/category filters to apply to ads.

Sponsored and editorially featured items are not consistently distinguished:
fixed campaign cards have paid labels, but legacy `is_sponsored` flags are also
combined into promoted eligibility and some homepage paths. The newer discovery
ranking avoids spending bonuses, but the existing homepage view has legacy
`is_sponsored` ordering paths that must be audited before consolidation.

## 4. Billing and financial records

The system reuses `SellerAdBalanceEntry` and `FinancialLedgerEntry`; it does not
have a separate advertising wallet service. Balance deposits are initialized
through Paystack for NGN, GHS, KES and ZAR, then verified server-side for status,
reference, amount, currency and seller metadata before credit. Deposit
confirmation is row-locked and idempotent for an already successful reference.
Fixed campaign charges from balance are transactional and produce an
`AdvertisingPayment` plus ledger revenue entry. CPC charges deduct the maximum
bid per accepted unique click from the balance and append ledger entries.

`confirm_ad_payment()` validates provider-reported amount, currency, reference
and campaign metadata; Paystack and Stripe webhook handlers can call it. The
seller campaign workflow inspected here activates CPC campaigns from the
existing balance and charges fixed campaigns from that balance. Balance top-up
is Paystack-only. A campaign-specific Paystack/Stripe checkout initializer was
not found, despite callback/confirmation code and documentation describing
provider campaign checkout. That path should not be represented as operational
until a payment record and provider session/transaction are created and tested.

CPC uses a first-price model: the advertiser pays their maximum CPC bid, never
more than that bid. The campaign budget is guarded against the bid-times-click
count and wallet balance; campaign and seller rows are locked during click
charging. CPM, impression billing, daily budget, second-price auctions, campaign
budget top-ups, and configurable billing rules are absent. Fixed-duration
packages are the only fixed-price delivery mode.

## 5. Analytics and event tracking

`AdInteraction` records impression/click kind and a SHA-256 visitor key derived
from remote address, user-agent and local date, with uniqueness per campaign,
kind and key. Campaigns keep aggregate impression and click counters. CPC
campaign spend is derived from maximum CPC multiplied by click interactions;
fixed spend is derived from successful payment. Seller/admin pages expose basic
counts and spend, and admin reports include ledger revenue.

There are no per-keyword or per-placement event records, date-filtered reports,
CTR/CPC/CPM aggregation, unique-user semantics, conversion attribution, or
refund/reversal analytics. The impression endpoint is requested through a
1-pixel image and counts a successful resource request, not viewport
visibility. Clicks are GET redirects; CPC self-clicks are not billed, but the
visitor key is not a robust fraud signal and no rate-limit or suspicious-traffic
review workflow was found. Fixed campaign clicks are counted without billing.

## 6. Administrator and policy controls

The custom admin has a `manage_advertising` permission, placement/package
configuration, a campaign queue, moderation actions and `FinancialAuditLog`
records. The admin view exposes aggregate campaign revenue and active/pending
counts. Campaign review reasons and reviewer are stored. No keyword review
queue, protected trademark/restricted-keyword configuration, creative review
model, policy rule configuration, ad auction settings, fraud dashboard, or
advertising-specific revenue/spend reconciliation report exists.

Creative currently derives from the product or seller profile, which avoids a
free-form advertiser-supplied identity, but destination, identity authorization
and competitor-targeting policy have no dedicated data model or review workflow.

## 7. Existing tests

`payments/tests.py` covers verified campaign payment idempotency, amount/currency
mismatch, seller ownership isolation, basic keyword matching and negative
phrases, balance-funded activation, and CPC click charging/budget exhaustion.
Account tests cover admin access/moderation and sponsored listings. Discovery
tests cover organic/promoted separation. There are no tests for match types,
store search ads, search-ad category filtering or deduplication, CPM, daily
budgets, conversion tracking, impression validity, fraud controls, or provider
campaign checkout initialization.

## 8. Feature inventory

| Capability | Current state |
|---|---|
| Product/store fixed placements | Partial; configured placements and fixed packages exist |
| Product keyword CPC search | Partial; product search only, broad-like token matching |
| Store keyword CPC search | Missing |
| Exact/phrase/broad selection | Missing |
| Negative keywords | Partial; phrase-sequence exclusion only |
| Competitor keyword targeting/review | Missing |
| Campaign approval and admin audit | Implemented |
| CPC budget and wallet deduction | Partial; first-price max bid, no daily budget |
| CPM bidding/billing | Missing |
| Fixed-duration purchase | Implemented through ad-balance charge |
| Verified top-up | Partial; Paystack-supported local currencies only |
| Direct campaign provider checkout | Not verified; initializer not found |
| Impression/click totals | Partial; daily visitor deduplication, weak impression/fraud semantics |
| Conversion attribution | Missing |
| Seller performance reports | Partial; aggregate counters only |
| Admin ad controls | Partial; campaign review and packages/placements, no auction/policy controls |
| Organic ranking separation | Implemented in discovery ranking; legacy homepage sponsored flags need reconciliation |

## 9. Missing features and known problems

1. Product search ads ignore category filters and may duplicate organic products.
2. No paid store-search campaigns or store-search rendering/auction.
3. Target terms are JSON string lists, with no per-keyword match type, bid,
   review status, performance or indexes.
4. No competitor keyword review, policy configuration, creative review history,
   or destination authorization model.
5. No CPM/daily-budget/frequency-cap auction, independent quality score, or
   configurable placement limits for search ads.
6. No conversion attribution or event-level reporting; current aggregate
   counters cannot support requested campaign/keyword/date analytics.
7. Impression measurement does not establish that an ad was visible to a
   customer; IP/user-agent/day deduplication is not sufficient fraud prevention.
8. There is no dedicated advertising scheduler; expiry is opportunistic.
9. Provider top-up support and campaign checkout documentation do not align with
   the inspected seller workflow. This must be resolved before claiming payment
   methods or direct checkout support.
10. Some legacy `is_sponsored` flags coexist with paid campaigns and editorial
    featuring, so labels and homepage ordering need a deliberate separation.
11. The local Python environment currently cannot run Django checks because
    `cloudinary_storage` is unavailable; repository tests must be run in the
    configured Docker environment or after dependencies are restored.

## 10. Recommended architecture and required database changes

Keep `payments` as the owner of the campaign engine, provider integration,
wallet entries and financial ledger. Add dedicated normalized keyword,
negative-keyword, review, conversion and event records rather than growing the
JSON arrays into an unqueryable reporting store. Preserve existing campaigns by
backfilling each `target_keywords` and `negative_keywords` string as a keyword
record with an explicitly chosen compatibility match type. Add indexes for
campaign type/status/window, placement/status, keyword normalization, event
kind/time, campaign/date and idempotency references.

Centralize eligibility, query/category/filter relevance, keyword matching,
quality scoring, ranking and billing behind services. Keep organic discovery
ranking unchanged and exclude sponsored IDs from organic result pages. Build
separate product and store search auctions over the same campaign records, with
strong listing/account eligibility and configurable ad limits. Use explicit
paid-vs-editorial labels.

For financial changes, use immutable ledger entries, unique provider and event
references, database transactions/row locks for spend, provider verification
and signed webhook idempotency. Do not introduce CPM or conversion charges
until valid impression standards, refunds/reversals and reporting are defined.
Add audit history for keyword/creative decisions and settings. Roll migrations
out additively, backfill, validate, then switch reads; preserve old JSON fields
until rollback is no longer needed.

## 11. Security and financial risks

- A paid placement must never bypass organic category, availability or search
  filters, and must not be duplicated as an organic result.
- Client-supplied price, bid, spend, destination or approval state cannot be
  trusted. Current CPC charges use server values and internal destinations;
  preserve those boundaries.
- Keep payment secrets server-side; only verified provider responses/webhooks
  can credit balances or mark payments successful.
- Lock campaign and seller balance during concurrent CPC spend; add database
  idempotency constraints for every future billing event.
- Never expose private bids, budgets or advertiser analytics across sellers.
- Competitor targeting must not alter advertiser identity or creative and must
  allow policy review rather than blanket rejection.
- Advertising must not affect Top 100 scores, ratings, order counts or organic
  recommendation quality.
- Do not claim valid impressions, conversions or fraud detection until the
  event definitions and controls exist and are tested.

## 12. Implementation sequence

1. Fix existing product-search filter compliance and duplicate exclusion.
2. Normalize keywords with per-term match type and negative-term semantics;
   retain compatibility with existing campaigns.
3. Add a separate store-search campaign path using the same lifecycle and
   ledger, then cover both search surfaces with tests.
4. Add quality/relevance scoring and configurable placement caps without
   changing organic ranking.
5. Add event-level analytics and verified conversion attribution.
6. Introduce CPM/daily budgets and fraud controls only with transactional,
   auditable accounting and concurrency tests.
7. Add competitor-term policy/review and admin configuration.
8. Reconcile payment docs and enable only provider flows with tested,
   idempotent initialization and webhook verification.

## Sources inspected

`payments/models.py`, `payments/ad_views.py`, `payments/ad_targeting.py`,
`payments/forms.py`, `payments/urls.py`, `payments/views.py`,
`payments/tests.py`, `payments/admin.py`, `accounts/admin_views.py`,
`products/views.py`, `accounts/views.py`, `discovery/discovery_service.py`,
`discovery/eligibility.py`, the product/store sponsored templates,
`docs/FINANCIAL_SYSTEM.md`, `docs/internal/project-audit.md`,
`docs/internal/discovery-ranking-audit.md`, `docker-compose.yml`, and the
existing advertising migrations.

## Implementation update after baseline audit

This pass adds the following, without replacing the existing campaign or
financial models:

- Product search CPC campaigns now honor the selected product category, appear
  only on the first search-results page, are capped at three campaigns, and are
  excluded from the organic result set on that page.
- Campaigns now have explicit exact, phrase and broad target match types, plus
  selectable negative match types. Existing campaigns default to broad targets
  and phrase negatives, preserving their previous behavior.
- A `store_search` placement is seeded by migration. Seller store campaigns can
  target store searches with the same campaign lifecycle, wallet checks,
  first-price CPC billing and click tracking as product search ads.
- Explore Stores renders store search ads separately and excludes those stores
  from organic results on the same page. Product and store search ads are
  isolated by placement and promoted object type.
- The additive schema changes are in payments migrations 0028-0030.

Verification: all 51 tests in `payments` and `discovery` passed on an isolated
SQLite test database; Django reported no pending model migrations. The combined
`payments discovery products` run found 14 failures and 9 errors in the broader
test set, including buyer purchase lookup and order-scoping failures outside
this advertising slice; those unrelated failures were not modified.

Still incomplete: match type is campaign-wide rather than per keyword; store
category/location targeting, competitor keyword workflows and policy review,
quality scoring, CPM, daily budgets, conversion attribution, durable event-level
analytics, impression visibility standards, robust fraud controls, campaign
resume for sellers, and verified direct campaign checkout remain unimplemented
or require further investigation. The present search auction remains
maximum-bid-first among eligible keyword matches; it is not a quality-weighted
auction.