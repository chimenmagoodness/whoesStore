# 🐝 Linkhive

**Your link-in-bio page + digital products store — in one place.**

Linkhive lets creators share all their links and sell digital products (PDFs, templates, presets, e-books) directly from a beautiful profile page.

---

## ✨ Features

- 🔗 **Link-in-Bio** — Add unlimited links with icons and ordering
- 🛒 **Digital Store** — Upload and sell files via Stripe Checkout
- 📧 **Auto Email Delivery** — Buyers get secure download links instantly
- 📊 **Analytics** — Track link clicks and product earnings
- 🎨 **Light Yellow Theme** — Clean, beautiful UI with Tailwind CSS
- 🔒 **Secure Downloads** — UUID-based one-time download tokens
- ⚡ **Django + PostgreSQL** — Fast, production-ready stack

---

## 🚀 Quick Start

### 1. Prerequisites

- Python 3.10+
- PostgreSQL running locally
- A Stripe account (free) → [stripe.com](https://stripe.com)

### 2. Clone & Install

```bash
cd /Users/mac/Documents/GeeCreate/linkhive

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
| `DATABASE_URL` | `postgresql://user:password@localhost:5433/linkhive_db` |
| `STRIPE_PUBLIC_KEY` | From Stripe Dashboard → Developers → API Keys |
| `STRIPE_SECRET_KEY` | From Stripe Dashboard → Developers → API Keys |
| `STRIPE_WEBHOOK_SECRET` | From Stripe Dashboard → Webhooks (see below) |
| `EMAIL_HOST_USER` | Your Gmail address |
| `EMAIL_HOST_PASSWORD` | Gmail App Password (not regular password) |
| `SITE_URL` | `http://localhost:5000` in development |

Host-run Django commands use the `DATABASE_URL` from `.env` when present. For PostgreSQL started with Compose, that URL uses `localhost:5433`; the web container connects to `db:5432`.

### 4. Set Up PostgreSQL

```bash
# Create the database
psql -U postgres -c "CREATE DATABASE linkhive_db;"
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

The Compose setup runs PostgreSQL and Django in containers. It publishes PostgreSQL on host port `5433` and the app on port `5000`.

```bash
docker compose up --build
```

Open [http://localhost:5000](http://localhost:5000). The web container applies migrations on startup. To create an admin user:

```bash
docker compose exec web python manage.py createsuperuser
```

To stop the containers while keeping database data:

```bash
docker compose down
```

## 💳 Stripe Setup

### Test Mode (Development)

1. Go to [dashboard.stripe.com](https://dashboard.stripe.com)
2. Enable **Test Mode** (toggle top-right)
3. Copy `Publishable key` → `STRIPE_PUBLIC_KEY`
4. Copy `Secret key` → `STRIPE_SECRET_KEY`

### Webhook (Local Testing)

Install Stripe CLI and forward events:

```bash
# Install Stripe CLI: https://stripe.com/docs/stripe-cli
stripe login
stripe listen --forward-to localhost:5000/payment/webhook/
```

Copy the webhook signing secret → `STRIPE_WEBHOOK_SECRET`

**Test card:** `4242 4242 4242 4242` | Any future date | Any CVC

---

## 📧 Email Setup (Gmail)

1. Go to Google Account → Security → 2-Step Verification → App Passwords
2. Generate an App Password for "Mail"
3. Use that password as `EMAIL_HOST_PASSWORD`

For production, consider [Brevo](https://brevo.com) (free tier: 300 emails/day).

---

## 📁 Project Structure

```
linkhive/
├── linkhive/           # Django project config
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

## 💰 Monetization

| Tier | Price | Transaction Fee |
|---|---|---|
| Free | $0/mo | 5% on sales |
| Pro *(coming soon)* | $10/mo | 0% |

**Path to $1k/month:** 100 users on the Pro plan, or processing $20k in creator sales on Free tier.

---

## 🌐 Deployment (Render.com — Free Tier)

1. Push code to GitHub
2. Create a new **Web Service** on [render.com](https://render.com)
3. Set **Build Command:** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
4. Set **Start Command:** `gunicorn linkhive.wsgi`
5. Add a **PostgreSQL** database (free on Render)
6. Set all environment variables in Render's dashboard

---

## 🛠 Admin Panel

Visit `/admin/` after creating a superuser:

```bash
python manage.py createsuperuser
```

---

## 📄 License

MIT — build on it, sell it, make money. 🚀
