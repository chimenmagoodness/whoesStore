# Whosestore financial system

## Scope and entry points

The financial flows use currency-specific provider checkout, verified fulfillment, financial snapshots, and an append-only internal ledger. The custom administrator interface is available at `/dashboard/admin/` (local Compose URL: `http://localhost:5001/dashboard/admin/`). Its Payments, Subscriptions, Sponsored advertising, Reports, and Audit pages are distinct from Django's built-in administration at `/admin/`.

Seller entry points include `/dashboard/settings/payments/` for payout details and `/dashboard/ads/` for sponsored campaigns. Product checkout displays the currency stored on that product/order; no display-time conversion is applied.

## Payments and currency

- USD marketplace and advertising checkouts use Stripe Checkout.
- NGN, GHS, KES, and ZAR marketplace and advertising checkouts use Paystack, subject to provider support and an eligible seller setup for marketplace sales.
- Currency, amount, seller share, platform commission, fee allocation, selected commission rate, and the seller plan are stored as transaction snapshots. Later changes to pricing, plans, or rules do not rewrite those records.
- Browser return URLs are not treated as payment evidence. Server-side verification checks provider status, reference, amount, currency, and expected order/campaign metadata. Signed webhooks provide asynchronous fulfillment and refund/dispute updates.
- Stripe marketplace records are stored as `StripePayment`; Paystack marketplace records are stored as `PaystackPayment`. Subscription, advertising, and payout models retain their provider references and status histories.

Use the provider's test mode and webhook tooling before enabling live checkout. Stripe's webhook endpoint is `/payment/webhook/`; Paystack marketplace events use `/payment/paystack/webhook/`, and subscription events use `/subscriptions/paystack/webhook/`. Required environment settings are listed in `.env.example`. Keep secret keys server-side. `PAYSTACK_ENCRYPTION_KEY` encrypts seller bank account numbers; back it up securely because replacing it makes existing encrypted values unreadable.

## Commission resolution

At marketplace checkout, Whosestore resolves the commission in this order:

1. The highest-priority active `CommissionRule` matching the transaction. At equal priority, the most specific combination of seller, product category, country, and currency wins.
2. A seller-specific `CommissionException`.
3. The seller's active subscription plan rate.
4. The platform base percentage in `CommissionSettings`.

A matching rule can override the percentage and add a fixed fee. The final commission is capped at the order gross. Rules may have effective start/end timestamps. Configure them on **Platform Admin → Payments & payouts**. Each rule create/edit/enable/disable action is written to the financial audit log. Payments retain the applied percentage, fixed amount, rule ID, and plan name snapshots.

For percentage calculations, the base is the amount actually charged after discounts. Provider transaction fees and final settlements are separate accounting facts; they are not inferred from the platform commission.

## Seller settlement and ledger

Paystack marketplace checkout uses the seller's active Paystack subaccount and sends Whosestore's calculated commission as the documented per-transaction `transaction_charge`; the selected `bearer` controls which side pays Paystack's processing fee. This keeps plan, seller, and effective-dated commission rules dynamic without changing provider defaults for each seller. Paystack documents that `transaction_charge` overrides the subaccount's default percentage for that transaction. See [Paystack split payments](https://paystack.com/docs/payments/split-payments/), [subaccounts](https://paystack.com/docs/api/subaccount/), and [transaction initialization](https://paystack.com/docs/api/transaction/).

The Whosestore ledger records gross revenue, platform commission, seller earnings, refunds, chargebacks, subscriptions, ads, and administrator adjustments. It is an application accounting record, not a bank statement. For Paystack, administrators can sync recent settlements per seller from the Seller Payment Accounts page, or run `docker compose exec web python manage.py sync_paystack_settlements` on a schedule. The service calls Paystack's settlement list filtered by subaccount ID, retrieves settlement transactions, and attaches matching seller payment references. Sellers see provider-returned settlement status and totals in Settings → Payments. The manual payout status editor does not create Paystack transfers. The initial sync covers the provider's first 100 returned settlements and up to the latest 25 per seller per run; rerun regularly to refresh statuses. Stripe fees and settlements are not automatically reconciled.

Corrections should be recorded with an audited adjustment or reversal entry. Do not edit or delete completed payment ledger entries. Manual payout completion requires an administrator-entered transfer reference.

## Subscriptions

Subscription plans and prices are managed from **Platform Admin → Subscriptions**. Paystack processes a one-time payment at signup and for each manual renewal; Paystack recurring plan codes are not required. Whosestore sends renewal reminders seven days and one day before expiry, grants a seven-day grace period after expiry, then expires the subscription if it remains unpaid. The `subscription_scheduler` Compose service runs this maintenance hourly and sends in-app and email notifications. Successful billing writes a subscription payment and a revenue ledger entry. Complimentary access and access suspension/restoration are audited administrator actions.

## Sponsored advertising

Administrators configure placements and fixed-price/duration packages under **Platform Admin → Sponsored advertising**. Placements include homepage, product discovery, store discovery, and storefront inventory. Sellers choose their product or store, placement, package, and optional start date from `/dashboard/ads/`. The server uses the configured package amount and duration rather than trusting submitted prices.

Campaigns are paid using the package currency (USD through Stripe and supported local currencies through Paystack), reviewed when moderation is required, and only rendered in their configured placement while eligible and within their scheduled period. Sponsored results are labeled. Impression and click counts use daily visitor deduplication. Refunds are requested through the provider; the webhook records confirmation and corresponding ledger entries.

Create packages with real prices before opening ads to sellers; the migration seeds placements only and intentionally does not invent package pricing.

## Administrator permissions and audit

Superusers can access all custom admin sections. Staff access can be granted by explicit Django permissions. Run this command after migrations to create/update the supported permission groups:

```bash
python manage.py setup_financial_roles
```

The command creates Finance Administrator, Subscription Manager, Advertising Manager, Customer Support Administrator, and Analytics Administrator groups. Assign users to groups through the Django user administration. Privileged changes in the custom admin are recorded in `FinancialAuditLog`.

The admin can manage platform-wide status, configuration, listings, support moderation, plans, ads, commission rules, payout account verification, and audited financial adjustments. Seller-owned product/order details and buyer-owned account data remain managed by their respective users; administrator controls are platform moderation and support controls, not impersonation or arbitrary editing of buyer/seller records.

## Local setup and operations

For the repository's Compose setup, the app is exposed at `http://localhost:5001/`; the web container connects to the Compose database service. Apply migrations and set up permission groups with:

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py setup_financial_roles
```

Run focused Django tests inside the web container so it can resolve the Compose database service:

```bash
docker compose exec web python manage.py test payments accounts
```

Settlement sync uses Paystack's [Settlement API](https://paystack.com/docs/api/settlement/), including the settlement transactions endpoint. The local record is considered settled only when Paystack returns `success` and the seller payment reference appears among that settlement's transactions. A successful charge without a matching provider settlement remains “awaiting provider record.”

Production launch checklist:

- Configure provider keys, webhook signing secrets, callback origin, and encryption keys in the server environment.
- Register the Paystack and Stripe webhook endpoints with the provider and confirm signatures are validated.
- Create subscription plans, ad packages, and payout eligibility settings with reviewed prices and currencies.
- Confirm Paystack market/subaccount eligibility, Stripe currency and refund behavior, fee allocation, settlement reporting, and dispute procedures.
- Schedule `sync_paystack_settlements` and reconcile application ledger totals against provider settlement reports.
- Confirm subaccount-filtered settlement visibility and bank settlement timing with the approved Paystack integration in test mode and live mode.
