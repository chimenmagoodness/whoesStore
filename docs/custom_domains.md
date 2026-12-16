# Whosestore Custom Domains

This document describes the custom-domain feature for Pro sellers: how it works,
how sellers connect a domain, the DNS/SSL flow, the provider integration, the
required environment variables, deployment requirements, admin management,
troubleshooting, removal/recovery, and a deployment checklist.

> Status legend used throughout:
> - **Implemented (code)** — works in the codebase and is covered by tests.
> - **Config required** — must be set in the environment.
> - **External setup required** — must be done at the DNS provider / hosting.
> - **Needs production verification** — cannot be verified from code alone.

---

## 1. How it works (architecture)

Host-based multi-tenant resolution. The same Django app serves every storefront;
the incoming hostname selects the seller.

1. A Pro seller saves a hostname in **Dashboard → Custom Domain**.
2. Whosestore normalizes and validates it (hostname only, no scheme/path).
3. Whosestore shows a DNS TXT ownership record (and, when the provider is
   configured, a CNAME/ALIAS target).
4. The seller adds the records at their DNS provider and clicks **Check DNS
   record**. Whosestore performs a real DNS TXT lookup and only marks ownership
   verified on a match.
5. Whosestore creates/looks up the provider custom hostname (Cloudflare for SaaS)
   and reconciles SSL status. The domain becomes **active** only when the
   provider reports an active certificate.
6. A visitor on the custom domain is resolved to the seller
   (`resolve_custom_domain`) and the existing public storefront is rendered with
   the custom hostname preserved in the browser.
7. Admins can monitor/suspend/reactivate/remove domains in the custom admin
   dashboard (**Platform Management → Custom domains**).

Key files:

- Model: `accounts/models.py` → `CustomDomain`
- Seller view: `accounts/feature_views.py` → `custom_domain_view`,
  `resolve_custom_domain`
- Provider: `accounts/domain_provider.py` → `CloudflareSaaSProvider`
- Host allow-listing: `whosestore/middleware.py` → `VerifiedCustomDomainMiddleware`
- Storefront serving: `accounts/views.py` → `home_view`, `public_profile_view`
- Admin: `accounts/admin_views.py` (`section == 'domains'`) +
  `templates/accounts/admin_pages/domains.html`
- Seller template: `templates/accounts/custom_domain.html`

---

## 2. Seller steps

1. Open **Dashboard → Custom Domain** (Pro only).
2. Enter a hostname, e.g. `www.adafashion.com` (no `https://`, no path).
3. Add the displayed DNS TXT record at your DNS provider.
4. (If shown) add the CNAME/ALIAS record pointing at the displayed target.
5. Click **Check DNS record**. Repeat after DNS propagates (a few minutes).
6. Once DNS is verified, SSL is provisioned automatically by the provider and
   the status becomes **Active**.

Status progression shown in the UI:
`Pending → Pending DNS → Verifying → DNS verified → SSL pending → Active`
(with `Failed` / `Suspended` states).

---

## 3. DNS configuration

- **Ownership (TXT):**
  - Type: `TXT`
  - Name: `_whosestore-verification.<your-domain>`
  - Value: `whosestore-verification=<token>`
- **Routing (CNAME/ALIAS)** — only shown when the provider is configured:
  - Type: `CNAME` (root domains: `ALIAS`/`ANAME` if your provider supports it)
  - Name: `@` or `www`
  - Target: the configured `CLOUDFLARE_SAAS_FALLBACK_ORIGIN`

The target is **never hardcoded**; it comes from verified deployment config.

---

## 4. Root domain vs www

- `www.adafashion.com` → CNAME `www` to the fallback origin.
- `adafashion.com` (root) → ALIAS/ANAME at providers that support it, or A
  records to the provider's anycast IPs. Cloudflare for SaaS handles root
  domains when the zone is on Cloudflare.

---

## 5. DNS verification behaviour

- Real backend TXT lookup (`dnspython`) with a short lifetime.
- Missing/incorrect record → stays **Pending DNS** with a clear message.
- Lookup failure → handled, never marks verified.
- Rate limited (10 checks/hour per seller) to avoid abuse.
- Only a successful match sets `is_verified` and advances the status.

---

## 6. SSL provisioning

- SSL is only **Active** when the provider confirms an issued certificate.
- Statuses: `not_started → pending → active` (`failed` / `expired`).
- `activated_at` is set when the domain first becomes active.
- If the provider is not configured, SSL stays `not_started` and the domain
  remains `SSL pending` — the app never fakes success.

---

## 7. Provider setup (Cloudflare for SaaS)

1. A Cloudflare account with a zone for the platform (e.g. `whosestore.com`).
2. Enable **Cloudflare for SaaS** on that zone and configure a fallback origin
   (e.g. `customers.whosestore.com`) that points to the Whosestore origin.
3. Create an API token with permission to manage custom hostnames on the zone.
4. Set the environment variables below and restart the app.

The provider layer is idempotent (safe retries) and isolates all provider calls
in `accounts/domain_provider.py`.

---

## 8. Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` | For SSL | API token (zone custom-hostname scope) |
| `CLOUDFLARE_ZONE_ID` | For SSL | SaaS zone id |
| `CLOUDFLARE_SAAS_FALLBACK_ORIGIN` | For SSL | Hostname sellers CNAME/ALIAS to |
| `CUSTOM_DOMAIN_PROVIDER` | No | Defaults to `cloudflare` |
| `ALLOWED_HOSTS` | Yes | Platform hosts (custom hosts are allow-listed at runtime only after DNS verification) |
| `CSRF_TRUSTED_ORIGINS` | Yes (prod) | Platform origins |
| `SECURE_PROXY_SSL_HEADER` | Yes (prod) | `HTTP_X_FORWARDED_PROTO=https` behind proxy |

Secrets are read from the environment only and never exposed to the frontend.

---

## 9. Deployment requirements

- Reverse proxy (nginx/traefik/Cloudflare) in front of the app that:
  - terminates TLS,
  - forwards the real `Host` header,
  - sets `X-Forwarded-Proto`.
- DNS access for sellers (their own providers).
- Redis for cache (used by rate limiting).
- `ALLOWED_HOSTS` must include the platform hostname(s); custom hosts are
  appended at runtime **only** for DNS-verified domains.

---

## 10. Hostname routing

- `VerifiedCustomDomainMiddleware` allow-lists a host only if a verified
  `CustomDomain` row exists (guarded against duplicates).
- `resolve_custom_domain` maps the host to a seller only when the domain is
  verified, not suspended/removed/failed, and the seller is currently eligible
  (`can_use_custom_domain`).
- Unknown hosts never resolve to a seller.
- Existing `/`, `/@<slug>/`, `/product/<pk>/` URLs are unchanged.
- Static/media URLs are path-relative and work on custom hosts.

---

## 11. Subscription eligibility

- Eligibility is checked server-side via `can_use_custom_domain(profile)`
  (active subscription / legacy Pro), never from the frontend.
- Free sellers cannot save/verify/activate.
- If Pro lapses: the record is preserved, routing stops (not served), and the
  seller sees a renewal message. Re-subscribing restores service automatically
  (subject to DNS/SSL health).

---

## 12. Admin management

**Platform Management → Custom domains** lists all domains with status, SSL,
DNS verification, last error, and actions: **Suspend**, **Reactivate**,
**Remove**. Sensitive actions require the `payments.manage_subscriptions`
permission (or superuser) and are written to the admin audit log.

---

## 13. Troubleshooting

- **Domain stays Pending DNS** — TXT record missing/incorrect or not propagated;
  re-check after a few minutes.
- **SSL pending forever** — provider not configured, or certificate validation
  failing; check `last_error` and provider config.
- **Domain not served** — seller not eligible (plan lapsed) or domain suspended;
  check status and subscription.
- **400 Bad Request / DisallowedHost** — host not allow-listed; ensure the domain
  is DNS-verified (the middleware only allow-lists verified hosts).
- **Provider errors** — shown (sanitized) in `last_error`; verify token/zone.

---

## 14. Removal

- Seller **Remove domain** deletes the local record and (if configured) removes
  the provider custom hostname (best-effort, idempotent). Routing stops
  immediately because the row is gone.
- Admin **Remove** does the same and records an audit entry.

---

## 15. Recovery / reconciliation

- Re-saving the same domain resets verification and rotates the token.
- Provider calls are idempotent: re-running verification reuses the existing
  custom hostname instead of creating duplicates.
- To reconcile, re-run **Check DNS record**; the provider state is re-read and
  SSL status updated.

---

## Deployment checklist

- [ ] Set `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ZONE_ID`,
      `CLOUDFLARE_SAAS_FALLBACK_ORIGIN` (config).
- [ ] Enable Cloudflare for SaaS + fallback origin (external).
- [ ] Configure reverse proxy TLS + `X-Forwarded-Proto` (external/infra).
- [ ] Ensure `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS` include platform hosts (config).
- [ ] Run migrations (done: `accounts.0019…`, `payments.0027…`).
- [ ] Verify with a real Pro seller + real domain (needs production verification).

---

## What is verified by automated tests

`accounts/test_custom_domain.py` (24 tests) covers: eligibility, domain
normalization/validation, duplicate rejection, DNS verification (correct/missing/
failure), provider success/pending/failure (mocked), host routing (correct seller,
no cross-tenant leak, suspended/unknown/ineligible not served, existing URLs and
product pages still work), and security (cross-seller isolation, admin requires
staff). Provider calls are mocked — no real Cloudflare account is required.

## Still requiring production verification

- Real Cloudflare for SaaS certificate issuance/renewal.
- Real DNS propagation timing.
- Reverse-proxy/TLS behaviour on the live hosts.