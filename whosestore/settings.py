"""
Django settings for Whosestore project.
Link-in-Bio + Digital Products Platform
"""

import os
from pathlib import Path
from urllib.parse import urlparse
import dj_database_url
from dotenv import dotenv_values, load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / '.env'

load_dotenv(ENV_FILE, override=True)

if os.environ.get('WHOSESTORE_IN_CONTAINER') != '1':
    env_file_database_url = dotenv_values(ENV_FILE).get('DATABASE_URL')
    if env_file_database_url:
        os.environ['DATABASE_URL'] = env_file_database_url

SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')

DEBUG = os.environ.get('DEBUG', 'True') == 'True'

raw_allowed_hosts = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1')
if raw_allowed_hosts.strip().startswith('[') and raw_allowed_hosts.strip().endswith(']'):
    raw_allowed_hosts = raw_allowed_hosts.strip()[1:-1]

ALLOWED_HOSTS = [
    host.strip().strip("'\"")
    for host in raw_allowed_hosts.split(',')
    if host.strip().strip("'\"")
]

if DEBUG:
    # Ensure localhost, testserver, and devtunnels/ngrok domains are always permitted during development
    for default_host in [
        'localhost',
        '127.0.0.1',
        '0.0.0.0',
        'testserver',
        '.devtunnels.ms',
        'h0mbgx6s-5001.uks1.devtunnels.ms',
    ]:
        if default_host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(default_host)

raw_csrf_trusted = os.environ.get('CSRF_TRUSTED_ORIGINS', '')
if raw_csrf_trusted.strip().startswith('[') and raw_csrf_trusted.strip().endswith(']'):
    raw_csrf_trusted = raw_csrf_trusted.strip()[1:-1]

CSRF_TRUSTED_ORIGINS = [
    origin.strip().strip("'\"")
    for origin in raw_csrf_trusted.split(',')
    if origin.strip().strip("'\"")
]

if DEBUG:
    for default_origin in [
        'http://localhost:5000',
        'http://localhost:5001',
        'http://127.0.0.1:5000',
        'http://127.0.0.1:5001',
        'https://*.devtunnels.ms',
        'https://h0mbgx6s-5001.uks1.devtunnels.ms',
    ]:
        if default_origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(default_origin)

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'cloudinary_storage',
    'cloudinary',
    # Local apps
    'accounts.apps.AccountsConfig',
    'links.apps.LinksConfig',
    'products.apps.ProductsConfig',
    'payments.apps.PaymentsConfig',
    'chat.apps.ChatConfig',
    'documentation.apps.DocumentationConfig',
    'discovery.apps.DiscoveryConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whosestore.middleware.VerifiedCustomDomainMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'whosestore.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'whosestore.context_processors.site_settings',
            ],
        },
    },
]

WSGI_APPLICATION = 'whosestore.wsgi.application'

# Database
DATABASE_URL = os.environ.get('DATABASE_URL')
if DATABASE_URL:
    DATABASES = {
        'default': dj_database_url.parse(DATABASE_URL, conn_max_age=600)
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

REDIS_URL = os.environ.get('REDIS_URL', '')
CACHE_TIMEOUT = int(os.environ.get('CACHE_TIMEOUT', '300'))

# Custom-domain provider (Cloudflare for SaaS). All credentials are read from
# the environment only and are never exposed to the frontend.
CLOUDFLARE_API_TOKEN = os.environ.get('CLOUDFLARE_API_TOKEN', '')
CLOUDFLARE_ZONE_ID = os.environ.get('CLOUDFLARE_ZONE_ID', '')
CLOUDFLARE_SAAS_FALLBACK_ORIGIN = os.environ.get('CLOUDFLARE_SAAS_FALLBACK_ORIGIN', '')
CUSTOM_DOMAIN_PROVIDER = os.environ.get('CUSTOM_DOMAIN_PROVIDER', 'cloudflare')
if REDIS_URL:
    parsed_redis = urlparse(REDIS_URL)
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL,
            'TIMEOUT': CACHE_TIMEOUT,
            'KEY_PREFIX': 'whosestore',
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'whosestore-local-cache',
            'TIMEOUT': CACHE_TIMEOUT,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

GUNICORN_WORKERS = int(os.environ.get('GUNICORN_WORKERS', '3'))
GUNICORN_THREADS = int(os.environ.get('GUNICORN_THREADS', '2'))
GUNICORN_TIMEOUT = int(os.environ.get('GUNICORN_TIMEOUT', '60'))
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Auth redirects
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/dashboard/'
LOGOUT_REDIRECT_URL = '/'

# Email settings
EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'whosestore.email_backend.ResendEmailBackend')
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
RESEND_TIMEOUT = float(os.environ.get('RESEND_TIMEOUT', '10'))
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in {'1', 'true', 'yes', 'on'}
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Whosestore <noreply@whosestore.com>')

PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '')
PAYSTACK_PUBLIC_KEY = os.environ.get('PAYSTACK_PUBLIC_KEY', '')
PAYSTACK_SUBSCRIPTION_AMOUNT = os.environ.get('PAYSTACK_SUBSCRIPTION_AMOUNT', '')
PAYSTACK_SUBSCRIPTION_CURRENCY = os.environ.get('PAYSTACK_SUBSCRIPTION_CURRENCY', 'NGN')
PAYSTACK_SUBSCRIPTION_DISPLAY_PRICE = os.environ.get('PAYSTACK_SUBSCRIPTION_DISPLAY_PRICE', 'Monthly plan')
PAYSTACK_MONTHLY_PLAN_CODE = os.environ.get('PAYSTACK_MONTHLY_PLAN_CODE', os.environ.get('PAYSTACK_PLAN_CODE', ''))
PAYSTACK_YEARLY_PLAN_CODE = os.environ.get('PAYSTACK_YEARLY_PLAN_CODE', '')
PAYSTACK_MONTHLY_AMOUNT = int(os.environ.get('PAYSTACK_MONTHLY_AMOUNT', os.environ.get('PAYSTACK_SUBSCRIPTION_AMOUNT', '0')) or 0)
PAYSTACK_YEARLY_AMOUNT = int(os.environ.get('PAYSTACK_YEARLY_AMOUNT', '0') or 0)
PAYSTACK_MONTHLY_DISCOUNT_PERCENT = int(os.environ.get('PAYSTACK_MONTHLY_DISCOUNT_PERCENT', '0') or 0)
PAYSTACK_YEARLY_DISCOUNT_PERCENT = int(os.environ.get('PAYSTACK_YEARLY_DISCOUNT_PERCENT', '0') or 0)
PAYSTACK_MONTHLY_DISPLAY_PRICE = os.environ.get('PAYSTACK_MONTHLY_DISPLAY_PRICE', PAYSTACK_SUBSCRIPTION_DISPLAY_PRICE)
PAYSTACK_YEARLY_DISPLAY_PRICE = os.environ.get('PAYSTACK_YEARLY_DISPLAY_PRICE', 'Annual plan')
PAYSTACK_CALLBACK_URL = os.environ.get('PAYSTACK_CALLBACK_URL', '')
PAYSTACK_WEBHOOK_SECRET = os.environ.get('PAYSTACK_WEBHOOK_SECRET', '')
PAYSTACK_BASE_URL = os.environ.get('PAYSTACK_BASE_URL', 'https://api.paystack.co').rstrip('/')
PAYSTACK_COMMERCE_CURRENCY = os.environ.get('PAYSTACK_COMMERCE_CURRENCY', 'NGN').upper()
PAYSTACK_PLATFORM_COMMISSION_PERCENT = os.environ.get('PAYSTACK_PLATFORM_COMMISSION_PERCENT', '5.00')
PAYSTACK_ENCRYPTION_KEY = os.environ.get('PAYSTACK_ENCRYPTION_KEY', '')
SUBSCRIPTION_DEFAULT_GRACE_DAYS = int(os.environ.get('SUBSCRIPTION_DEFAULT_GRACE_DAYS', '7'))
USD_TO_NGN_RATE = os.environ.get('USD_TO_NGN_RATE', '')
USD_TO_GHS_RATE = os.environ.get('USD_TO_GHS_RATE', '')
USD_TO_KES_RATE = os.environ.get('USD_TO_KES_RATE', '')
USD_TO_ZAR_RATE = os.environ.get('USD_TO_ZAR_RATE', '')

# Existing Stripe product checkout remains separate from platform subscriptions.
STRIPE_PUBLIC_KEY = os.environ.get('STRIPE_PUBLIC_KEY', '')
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

# Gemini AI Assistant
GEMINI_ENCRYPTION_KEY = os.environ.get('GEMINI_ENCRYPTION_KEY', '')
GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite').strip()

# Site settings
SITE_URL = os.environ.get('SITE_URL', 'http://localhost:5000')
SITE_NAME = 'Whosestore'
SITE_TAGLINE = 'Your link, your store, your brand.'

# File upload limits (10MB)
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

CLOUDINARY_STORAGE = {
    'CLOUD_NAME': os.environ.get('CLOUDINARY_CLOUD_NAME', ''),
    'API_KEY': os.environ.get('CLOUDINARY_API_KEY', ''),
    'API_SECRET': os.environ.get('CLOUDINARY_API_SECRET', ''),
}
