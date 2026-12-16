# Whosestore — Internal Project Audit

> Internal engineering document. Describes the system **as actually implemented**.
> No secrets, keys, or private environment values are included. Environment
> variables are referenced by name only.

## 1. Architecture at a glance

Whosestore is a multi-tenant creator-commerce platform built on Django + PostgreSQL,
served behind nginx via Docker Compose, with Cloudinary for media, Redis for cache,
Resend (with SMTP fallback) for email, Paystack/Stripe for payments, and Google
Gemini for the AI Store Assistant.

- **Backend:** Django (no DRF, no Celery). Business logic lives in per-app `views.py`
  plus small service modules. Background work is done by long-running management
  commands (e.g. `run_subscription_maintenance`) executed as Docker services.
- **Frontend:** Server-rendered Django templates + Tailwind (CDN) + `static/js/main.js`
  + Lucide icons. No SPA.
- **Tenancy:** A "store" is a `UserProfile` (seller). Public storefronts are served at
  `/<username_slug>/` and, for eligible plans, via verified custom domains resolved by
  `VerifiedCustomDomainMiddleware`.

## 2. Django applications

| App | Responsibility |
|---|---|
| `whosestore` | Project config: settings, root URLs, custom-domain middleware, context processors, signal registration. |
| `accounts` | Auth, `UserProfile`, entitlements/plan gating, notifications, custom domains, the **custom admin dashboard**. |
| `links` | `Link`, `LinkClick`, public profile link rendering. |
| `products` | `Product`, `Order`, `Review`, `Testimonial`, bookmarks, search events, checkout + digital delivery. |
| `payments` | Subscriptions, seller payout onboarding (Paystack subaccounts), commissions, ledger, settlements, **sponsored ads**. |
| `chat` | Conversations/messages, AI Store Assistant (Gemini), training/FAQ/knowledge. |
| `documentation` | Public docs centre at `/docs/` + sitemap. |

## 3. Important models & relationships

- **accounts.UserProfile** (1:1 `User`) — store/seller/buyer profile. Store branding,
  contact, policies, hours, `is_sponsored`, `is_premium`, `subscription_status`, legacy
  `paystack_*` fields, `notification_preferences` (JSON). Free limits:
  `FREE_PRODUCT_LIMIT=3`, `FREE_LINK_LIMIT=1`, `FREE_MESSAGE_LIMIT=50`.
- **accounts.CustomDomain** (1:1 profile) — `domain`, `status`, `ssl_status`, verification
  token, provider ids, `is_primary`. Serving/blocked status sets.
- **accounts.UserNotification** — in-app notifications (`kind`, `is_read`, `target_url`).
- **links.Link / LinkClick** — profile links and click tracking.
- **products.Product** — `profile` FK, type (digital/physical/course), price/currency,
  `thumbnail`, `is_sponsored`, `is_active`, `download_count`; `ProductImage` gallery.
- **products.Order** — `product`, buyer, `amount_paid`, `is_paid`, `status`,
  `download_token` (unique), fulfillment/tracking.
- **products.Review / Testimonial / ProductBookmark / ProductSearchEvent**.
- **payments.SubscriptionPlan / Subscription / SubscriptionPayment / SubscriptionInvoice**.
- **payments.SellerPayoutAccount** (+ change requests, history, creation attempts).
- **payments.PaystackPayment / StripePayment / FinancialLedgerEntry** (append-only).
- **payments.AdCampaign / AdvertisingPlacement / AdvertisingPackage / AdvertisingPayment /
  SellerAdBalanceEntry / AdInteraction / AdCampaignEvent**.
- **chat.AssistantConfiguration / StoreFAQ / StoreKnowledgeSource / StoreQuestionAnswer /
  Conversation / ChatMessage**.
- **documentation.DocumentationCategory / DocumentationArticle / DocumentationFeedback /
  DocumentationRevision** (see §13).

## 4. URL map (high level)

- `/` home · `/<username_slug>/` public profile · `/explore/products/` · `/explore/stores/`
- `/dashboard/...` seller dashboard (links, products, sales, ads, invoices, messages, settings, custom-domain, subscription)
- `/buyer/...` buyer portal · `/chat/...` chat · `/subscriptions/` plans
- `/docs/` documentation centre · `/sitemap.xml`
- `/platform-admin/` + `/dashboard/admin/<section>/` custom admin dashboard
- `/paystack/...`, `/stripe/...` webhooks/callbacks

## 5. Roles & permissions

- **Anonymous** — browse home, stores, products, docs; must log in to buy/contribute.
- **Buyer** — buyer portal, orders, downloads, chat.
- **Seller/Professional** — dashboard, products, links, ads, AI config, billing.
- **Staff / Superuser** — custom admin dashboard (`@staff_member_required` + per-section
  permission maps). `setup_financial_roles` creates Finance/Subscription/Advertising/
  Support/Analytics admin groups.
- **Docs admin/moderator** — `docs_admin_required` (superuser or staff) for `/docs/manage/*`.

## 6. Seller workflows

Registration → profile auto-created (signal) → dashboard → store configuration →
add links/products (plan-gated) → optional Paystack subaccount onboarding → optional
subscription upgrade → optional custom domain → optional ads → optional AI training.

## 7. Customer workflows

Browse home/stores/products → product detail → checkout (Paystack/Stripe) → webhook/callback
verification → order paid → digital download via `download_token` / physical fulfillment →
optional chat with seller/AI → reviews.

## 8. Administrator workflows

Custom dashboard sections: overview, accounts, marketplace, orders, support, settings,
payments, subaccounts, subscriptions, ads, audit, requests, reports, domains, **docs**.
Actions are permission-gated and recorded via `_record_admin_action` →
`FinancialAuditLog`.

## 9. Payment & subscription architecture

- **Commission:** `resolve_commission()` (per-seller exception > plan > global settings,
  then rule overlay). `calculate_marketplace_shares()` splits gross into platform
  commission + seller share; snapshotted on `PaystackPayment`.
- **Product checkout:** initialize with `subaccount` + `transaction_charge` (platform cut)
  + `bearer` (fee allocation). Webhook (`charge.success`) verifies and writes ledger
  (gross_sale / sale / commission / fee), confirms order, notifies seller.
- **Payout onboarding:** bank resolve → encrypted account → `create_seller_subaccount`
  (`/subaccount`) → `onboarding_status=active`. Bank changes require admin review.
- **Settlement:** `sync_seller_settlements` pulls `/settlement` and attaches payments.
- **Subscriptions:** create → pay → `activate_subscription_payment` (cancels prior live
  subs, sets period, auto-renew flag, premium flag, ledger). Maintenance command handles
  reminders (7d/1d), grace, expiry. Cancel/reactivate via Paystack disable/enable.
- **Payout transfer to bank is NOT implemented** — `payouts_suspended=True` by default;
  `request_payout_view` explains payouts run through the approved admin workflow.

## 10. Sponsored advertising

Placements: `homepage`, `product_discovery`, `product_search`, `recommended_products`,
`store_discovery`, `storefront`. Campaigns: `pending_payment` → pay (balance or gateway) →
`pending_review`/`approved` → served by `_campaign_live_queryset` → impressions/clicks
tracked (deduped per visitor/day) → `expire_ad_campaigns` at `scheduled_end`.
**Gap:** no admin approve/reject view yet (fields + `moderate_adcampaign` perm exist).

## 11. AI integration

`chat/ai_assistant.py` calls Gemini via `urllib` (`generateContent`), key stored
Fernet-encrypted per seller, monthly quota via `reserve_ai_request`. Reply pipeline:
recommendation follow-up → availability/category match → saved Q&A/FAQ (no API call) →
knowledge retrieval (token overlap) → Gemini → deterministic fallback. Human handoff
notifies the seller. **Gaps:** default model id is a placeholder; `ask_ai` POST param is
dead; no retry/backoff; no chat tests.

## 12. External services & background processes

- **Services:** Cloudinary (media), Redis (cache), Resend + SMTP (email), Paystack +
  Stripe (payments), Gemini (AI), Cloudflare for SaaS (custom domains).
- **Background:** `run_subscription_maintenance` (hourly Docker service),
  `process_subscriptions`, `sync_paystack_settlements`, `setup_financial_roles`. No Celery.

## 13. Existing documentation structure

`documentation` app at `/docs/` with categories, articles (draft/in_review/published/
archived), feedback (helpful + comment, IP rate-limited), revisions (model + helper, not
auto-wired), a custom HTML sanitizer, TOC builder, `icontains` search, and a staff-only
management area (`/docs/manage/`). Seeded via `seed_docs` (14 categories, ~10 articles).
24 tests pass.

## 14. Missing / incomplete documentation & platform gaps

- Docs: no community contribution, no article **types** (problem/solution/guide/Q&A/tip/
  announcement), no problem↔solution **relationships**, no submission→review→publish
  workflow, no contributor dashboard, no reports/moderation/verification, no helpfulness
  aggregation, no rich editor, revisions not automated.
- Platform: payout transfer not implemented; ad moderation admin action missing; no Celery;
  placeholder Gemini model id; dead `ask_ai`; no chat tests.

## 15. Security considerations

- Secrets via env only; account numbers Fernet-encrypted; webhook HMAC verification +
  idempotent event dedup; append-only ledger; per-user object scoping; plan gating.
- Docs: server-side HTML sanitization (allow-list), safe URL schemes, staff-only admin,
  IP rate limiting. Community contribution must add: object-level ownership checks,
  role-based moderation, server-side validation, CSRF, safe uploads, rate limiting,
  spam/duplicate protection, and audit logging.

## 16. Recommended documentation structure

Keep the existing `documentation` app and extend it (no duplicate app):

1. **Official docs** — 16 categories (A–P from the brief), detailed articles grounded in
   this audit, cross-linked, with troubleshooting.
2. **Community knowledge base** — authenticated users submit typed articles
   (problem/solution/guide/Q&A/tip) through draft → submitted → under review →
   changes requested → approved → published, with moderator notes kept private.
3. **Discovery** — PostgreSQL `icontains` search with type/category/official filters,
   related problem/solution links, helpfulness voting, and reporting.
4. **Moderation** — a `Content` section in the existing custom admin dashboard
   (reusing `_record_admin_action`), with author-facing feedback separate from private notes.
5. **SEO** — published-only sitemap entries, per-article meta, canonical/OG, structured data.