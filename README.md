# 🛍️ Whosestore

**Your link-in-bio page + digital, course, and physical product store — in one place.**

Whosestore lets creators share all their links and sell digital downloads, downloadable course materials, and physical products directly from a beautiful profile page.

---

## ✨ Features

- 🔗 **Link-in-Bio** — Add unlimited links with icons and ordering
- 🛒 **Digital Store** — Sell downloads, courses, and physical products with Paystack checkout
- 📧 **Auto Email Delivery** — Buyers get secure download links instantly
- 📊 **Analytics** — Track link clicks, product earnings, payouts, and assistant questions
- 🤖 **AI Store Assistant** — Seller-scoped answers grounded in products, policies, FAQs, and uploaded knowledge
- 🎨 **Light Yellow Theme** — Clean, beautiful UI with Tailwind CSS
- 🔒 **Secure Downloads** — UUID-based one-time download tokens
- ⚡ **Django + PostgreSQL** — Fast, production-ready stack

---

## 🚀 Quick Start

### 1. Prerequisites

- Python 3.10+
- PostgreSQL running locally
- A Paystack account approved for the countries, currencies, and products you plan to use
- A Stripe account for USD marketplace and advertising checkout

### 2. Clone & Install

```bash
git clone https://github.com/<your-username>/whosestore.git
cd whosestore

# Create virtual environment
python3 -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 3. Configure Environment

```bash
cp .env.example .env
```

Edit `.env` with your values:

| Variable | Description |
|---|---|
| `SECRET_KEY` | A long random string (use `python -c "import secrets; print(secrets.token_hex(50))"`) |
| `DATABASE_URL` | `postgresql://user:password@localhost:5433/whosestore_db` |
| `PAYSTACK_PUBLIC_KEY` | Paystack public key |
| `PAYSTACK_SECRET_KEY` | Paystack secret key (backend only) |
| `PAYSTACK_WEBHOOK_SECRET` | Paystack webhook signing secret |
| `PAYSTACK_ENCRYPTION_KEY` | Fernet key for encrypted seller bank-account numbers |
| `GEMINI_ENCRYPTION_KEY` | Unique Fernet key used to encrypt each seller's Gemini API key at rest |
| `GEMINI_MODEL` | Gemini text model used with each seller's own API key |
| `STRIPE_PUBLIC_KEY`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Stripe checkout and signed webhook verification for USD marketplace and advertising payments |
| `RESEND_API_KEY` | Resend API key used to send verification and notification emails |
| `EMAIL_HOST`, `EMAIL_PORT` | SMTP server used if Resend fails |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | SMTP account credentials (use an app password where required) |
| `EMAIL_USE_TLS` | Enable STARTTLS for SMTP, typically `True` on port `587` |
| `DEFAULT_FROM_EMAIL` | Sender address accepted by Resend or the authenticated SMTP account |
| `EMAIL_BACKEND` | `whosestore.email_backend.ResendEmailBackend` |
| `SITE_URL` | Public app origin used in provider callbacks (Compose development defaults to `http://localhost:5001`) |
| `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | Optional Cloudinary storage credentials for product photos; without all three, product photos use local media storage |

Host-run Django commands use the `DATABASE_URL` from `.env` when present. For PostgreSQL started with Compose, that URL uses `localhost:5433`; the web container connects to `db:5432`.

Product photos accept JPG, PNG, and WebP files up to 10 MB each. Uploads are orientation-corrected, resized to at most 1600 × 1600 pixels, converted to compressed WebP, and limited to four images per product. Set all Cloudinary variables to store the optimized images remotely; database records store only image references.

### 4. Set Up PostgreSQL

```bash
# Create the database
psql -U postgres -c "CREATE DATABASE whosestore_db;"
```

### 5. Run Migrations

```bash
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser   # optional: for admin panel
```

### 6. Collect Static Files

```bash
python manage.py collectstatic --noinput
```

### 7. Start the Server

```bash
python manage.py runserver 0.0.0.0:5000
```

Open [http://localhost:5000](http://localhost:5000) 🎉

---

### Run with Docker Compose

The Compose setup runs PostgreSQL and Django in containers. It publishes PostgreSQL on host port `5433` and the app on host port `5001` (container port `5000`).

```bash
docker compose up --build
```

Open [http://localhost:5001](http://localhost:5001). The web container applies migrations on startup. To create an admin user:

```bash
docker compose exec web python manage.py createsuperuser
```

To stop the containers while keeping database data:

```bash
docker compose down
```

The development container requires Resend configuration and exits with an explicit error if email is misconfigured. After changing email settings, recreate it with `docker compose up -d --build --force-recreate web`. Set `DEFAULT_FROM_EMAIL` to an address on your verified Resend domain; a personal Gmail address is not a substitute for a verified sending domain.

## 💳 Stripe Setup

### Test Mode (Development)

1. Go to [dashboard.stripe.com](https://dashboard.stripe.com)
2. Enable **Test Mode** (toggle top-right)
3. Copy `Publishable key` → `STRIPE_PUBLIC_KEY`
4. Copy `Secret key` → `STRIPE_SECRET_KEY`

### Stripe Webhook

Install Stripe CLI and forward events:

```bash
# Install Stripe CLI: https://stripe.com/docs/stripe-cli
stripe login
stripe listen --forward-to localhost:5001/payment/webhook/
```

Copy the webhook signing secret → `STRIPE_WEBHOOK_SECRET`

**Test card:** `4242 4242 4242 4242` | Any future date | Any CVC

---

## 📧 Email Setup (Resend with SMTP fallback)

1. Configure Resend with `RESEND_API_KEY` and verify the sender domain if you want Resend delivery.
2. Configure SMTP fallback with `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, and `EMAIL_HOST_PASSWORD`. For Gmail, use `smtp.gmail.com`, port `587`, TLS enabled, and a Google App Password.
3. Set `DEFAULT_FROM_EMAIL` to a sender accepted by Resend or the authenticated SMTP account.
4. Set `EMAIL_BACKEND=whosestore.email_backend.ResendEmailBackend`, then restart the app.

Emails try Resend first and automatically fall back to SMTP on a Resend rejection or connection error. If both providers fail, verification remains pending and the resend page reports the failure. In development, the configured backend must be used; Django's console backend only prints email and does not deliver it.

---

## 📁 Project Structure

```
whosestore/
├── whosestore/           # Django project config
│   ├── settings.py
│   ├── urls.py
│   └── context_processors.py
├── accounts/           # Auth + user profiles
├── links/              # Link management
├── products/           # Digital products + orders
├── payments/           # Stripe checkout + webhooks
├── templates/          # HTML templates (Tailwind CSS)
│   ├── base.html
│   ├── home.html
│   ├── accounts/
│   ├── links/
│   ├── products/
│   └── public/
├── static/
│   ├── css/custom.css
│   └── js/main.js
└── media/              # Uploaded files (gitignored)
```

---

---

### Creator-configured checkout payment details

Sellers connect their Paystack receiving bank from **Settings → Payments & Payouts**. Checkout methods are controlled by Whosestore and the connected provider, rather than seller-entered method labels or payment links. USD orders currently use platform Stripe checkout; seller payouts for that path are not automated.


- **Email subscribers:** creators can enable a public opt-in form from Edit Profile, set its heading/description, search/filter subscribers, export CSV, and unsubscribe entries. Signup requires explicit consent and double opt-in; product purchases never subscribe buyers.
- **Coupons:** creators manage percentage/fixed codes, product restrictions, dates, and usage limits at `/dashboard/coupons/`. Checkout recalculates server-side. Coupon usage is counted after confirmed payment.
- **Reviews and testimonials:** a logged-in buyer whose account email matches a paid order can submit one review per order. Reviews are pending moderation; administrators approve them. Creators manage testimonial visibility and order.
- **Custom domains:** active Pro subscribers can verify a domain with DNS TXT. Django does not configure DNS or provision SSL certificates.

### Migrations and production configuration

Install dependencies and apply schema updates with `pip install -r requirements.txt` and `python manage.py migrate`. Subscriber confirmation emails use the configured Django email backend and `DEFAULT_FROM_EMAIL`.

To set up a custom domain, publish `_whosestore-verification.<domain>` as a TXT record with value `whosestore-verification=<dashboard token>`. Point the domain to your reverse proxy, forward the original `Host` header and HTTPS scheme, and provision TLS at the proxy or hosting provider. Keep the platform hostnames in `ALLOWED_HOSTS`; verified custom domains are allowed by exact database match. Django does not edit DNS or issue certificates.

Product prices and checkout totals retain the seller's selected currency. USD marketplace and advertising checkouts use Stripe; NGN, GHS, KES, and ZAR use Paystack where the seller account and provider support that currency. The backend verifies provider transactions and signed webhooks before fulfillment. Never treat a browser redirect or ledger entry as proof of final bank settlement.



Subscription plans, prices, and commission rates are configured in the platform admin. The dashboard reports collected subscription revenue separately from projected recurring revenue. See [the financial system guide](docs/FINANCIAL_SYSTEM.md) for commission rules, payments, and settlement limits.

---

## 🌐 Deployment (Render.com — Free Tier)

1. Push code to GitHub
2. Create a new **Web Service** on [render.com](https://render.com)
3. Set **Build Command:** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
4. Set **Start Command:** `gunicorn whosestore.wsgi`
5. Add a **PostgreSQL** database (free on Render)
6. Set all environment variables in Render's dashboard

---

## 🛠 Admin Panel

Visit the custom platform dashboard at `http://localhost:5001/dashboard/admin/` after creating a superuser. It has separate pages for accounts, marketplace, orders, support, settings, payments, subscriptions, advertising, reports, account requests, and the audit log. `/admin/` is the separate Django model administration site.

```bash
python manage.py createsuperuser
```

---

## 📄 License

MIT — build on it, sell it, make money. 🚀
## Paystack product payments and AI Store Assistant

Configure `PAYSTACK_PUBLIC_KEY`, `PAYSTACK_SECRET_KEY`, `PAYSTACK_WEBHOOK_SECRET`, `PAYSTACK_BASE_URL`, and `PAYSTACK_ENCRYPTION_KEY` on the Django backend. Keep secrets out of templates and JavaScript. Configure the Paystack webhook URL as `https://<your-domain>/payment/paystack/webhook/` for the relevant charge, refund, and dispute events. A browser callback alone does not confirm payment: Whosestore verifies the transaction reference, amount, and currency before fulfilling an order.

Sellers register bank details from **Settings → Payments & Payouts**. Account resolution, seller confirmation, and subaccount registration require Paystack business approval and support for the chosen currency and bank. The account number is encrypted at rest; changing `PAYSTACK_ENCRYPTION_KEY` makes previously stored values unreadable. `CommissionSettings` controls supported currencies, the base commission, fee allocation, and payout suspension. The custom platform admin includes audited commission rules and seller-specific exceptions.

Paystack subaccount splits route eligible transaction shares and Whosestore's dynamic commission through the centrally managed integration. The custom administrator section at `/dashboard/admin/payments/subaccounts/` manages onboarding, bank-change requests, provider status, and settlement sync. Run `docker compose exec web python manage.py sync_paystack_settlements` on a schedule to refresh provider settlement records. Settlement visibility depends on Paystack returning settlements for the configured subaccount. Whosestore does not create manual Paystack transfers. Confirm market, currency, fees, refunds, disputes, and settlement availability with Paystack before production. See [docs/FINANCIAL_SYSTEM.md](docs/FINANCIAL_SYSTEM.md) for setup and limitations.

The seller-controlled **AI Store Assistant** is configured under **Settings → AI Store Assistant**. Each seller supplies their own Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey); the platform does not use a shared/default Gemini API key. Configure a separate, persistent `GEMINI_ENCRYPTION_KEY` on the server (generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`). Seller keys are encrypted at rest and sent to Google only for that seller's assistant requests. Back up this encryption key securely: replacing it makes previously stored seller keys unreadable, and each seller will need to enter their key again.

Assistant retrieval is scoped to the seller's visible catalog information, FAQs, private text/PDF knowledge sources, and seller-approved saved question answers. Saved answers are matched to normalized exact buyer questions and take precedence over generated responses; owners can write answers or generate and save individual/bulk AI suggestions from the question history. PDF uploads are text-extracted; the original file is not retained. Up to 20,000 characters of extracted text are stored as private knowledge and relevant portions may be sent with prompts to Google using that seller's API key. This supplies reference context for responses; it does not train or fine-tune a Gemini model. Use selectable-text PDFs, verify AI-drafted FAQs before uploading, and do not include credentials or private customer data. The assistant uses a safe fallback when it cannot find relevant information. Monitor Gemini usage, quotas, and rate limits in the Google account that owns each key.
