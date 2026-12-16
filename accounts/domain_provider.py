"""Custom-domain provider integration.

This module isolates all provider-specific (Cloudflare for SaaS) logic behind a
small service class so the rest of the application never talks to a provider
API directly. Credentials come from environment variables only and are never
exposed to the frontend.

If the provider is not configured, ``is_configured()`` returns ``False`` and all
mutating calls degrade safely (no success is ever reported). This keeps the
feature honest: DNS ownership can still be verified locally, but SSL can only be
marked ACTIVE when a real provider confirms an issued certificate.
"""

import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger(__name__)

# Cloudflare for SaaS maps its own SSL states onto our SSL_* constants.
_CF_SSL_MAP = {
    'active': 'active',
    'pending_validation': 'pending',
    'pending_issuance': 'pending',
    'pending_deploy': 'pending',
    'initializing': 'pending',
    'failed': 'failed',
    'expired': 'expired',
    'deactivated': 'failed',
}


class ProviderError(Exception):
    """Raised for provider failures; message is safe to show to a seller."""


class ProviderNotConfigured(ProviderError):
    pass


class CloudflareSaaSProvider:
    """Thin, idempotent wrapper around the Cloudflare for SaaS custom-hostname API."""

    def __init__(self, api_token=None, zone_id=None, fallback_origin=None, timeout=10):
        self.api_token = api_token if api_token is not None else getattr(settings, 'CLOUDFLARE_API_TOKEN', '')
        self.zone_id = zone_id if zone_id is not None else getattr(settings, 'CLOUDFLARE_ZONE_ID', '')
        self.fallback_origin = (
            fallback_origin
            if fallback_origin is not None
            else getattr(settings, 'CLOUDFLARE_SAAS_FALLBACK_ORIGIN', '')
        )
        self.timeout = timeout
        self.name = 'cloudflare'

    def is_configured(self):
        return bool(self.api_token and self.zone_id and self.fallback_origin)

    def dns_target(self):
        """The hostname sellers point their domain at (CNAME/ALIAS target)."""
        return self.fallback_origin

    def _request(self, method, path, body=None):
        if not self.is_configured():
            raise ProviderNotConfigured(
                'Custom-domain provider is not configured on the server.'
            )
        url = f'https://api.cloudflare.com/client/v4{path}'
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                'Authorization': f'Bearer {self.api_token}',
                'Content-Type': 'application/json',
            },
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            detail = ''
            try:
                detail = json.loads(exc.read().decode()).get('errors', [{}])[0].get('message', '')
            except Exception:
                detail = ''
            logger.warning('Cloudflare HTTP %s for %s: %s', exc.code, path, detail)
            raise ProviderError(
                f'Provider returned HTTP {exc.code}. Check provider configuration.'
            ) from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            logger.warning('Cloudflare request failed (%s) for %s', type(exc).__name__, path)
            raise ProviderError(
                'Could not reach the domain provider. Please try again shortly.'
            ) from exc

    def get_custom_hostname(self, domain):
        """Return the provider custom-hostname object for ``domain`` or ``None``."""
        result = self._request(
            'GET', f'/zones/{self.zone_id}/custom_hostnames?hostname={domain}'
        )
        items = (result or {}).get('result') or []
        return items[0] if items else None

    def create_custom_hostname(self, domain):
        """Idempotently create a custom hostname. Returns (host_id, ssl_status)."""
        existing = self.get_custom_hostname(domain)
        if existing:
            return existing.get('id', ''), self.ssl_status(existing)
        result = self._request(
            'POST',
            f'/zones/{self.zone_id}/custom_hostnames',
            body={'hostname': domain, 'ssl': {'method': 'http', 'type': 'dv'}},
        )
        created = (result or {}).get('result') or {}
        if not created.get('id'):
            raise ProviderError('Provider did not return a hostname identifier.')
        return created.get('id', ''), self.ssl_status(created)

    def delete_custom_hostname(self, domain_or_id):
        if not domain_or_id:
            return
        host_id = domain_or_id
        if not str(domain_or_id).startswith('id:'):
            existing = self.get_custom_hostname(domain_or_id)
            if not existing:
                return
            host_id = existing.get('id')
        if host_id:
            self._request('DELETE', f'/zones/{self.zone_id}/custom_hostnames/{host_id}')

    @staticmethod
    def ssl_status(host_obj):
        ssl = (host_obj or {}).get('ssl') or {}
        return _CF_SSL_MAP.get((ssl.get('status') or '').lower(), 'pending')

    @staticmethod
    def ssl_expiry(host_obj):
        ssl = (host_obj or {}).get('ssl') or {}
        cert = ssl.get('certificate_authority') and ssl.get('validation_records')
        # Cloudflare exposes expiry on the certificate bundle in some responses.
        return ssl.get('expires_at') or (cert or {}).get('expires_at') if isinstance(cert, dict) else None


def get_provider():
    """Return the configured provider instance (Cloudflare for SaaS)."""
    return CloudflareSaaSProvider()