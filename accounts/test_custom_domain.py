import uuid
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.domain_provider import ProviderError
from accounts.entitlements import can_use_custom_domain
from accounts.feature_views import resolve_custom_domain
from accounts.models import CustomDomain
from products.models import Product


class FakeAnswer:
    def __init__(self, strings):
        self.strings = strings


class FakeProvider:
    name = 'fake'

    def __init__(self, configured=True, ssl='active', error=None):
        self._configured = configured
        self._ssl = ssl
        self._error = error

    def is_configured(self):
        return self._configured

    def dns_target(self):
        return 'fallback.whosestore.com'

    def create_custom_hostname(self, domain):
        if self._error:
            raise ProviderError(self._error)
        return 'host123', self._ssl

    def delete_custom_hostname(self, identifier):
        return None


def make_seller(username, pro=True):
    user = User.objects.create_user(username=username, email=f'{username}@example.com', password='pw')
    profile = user.profile
    profile.account_type = 'seller'
    profile.store_visible = True
    if pro:
        profile.is_premium = True
        profile.subscription_status = 'active'
    else:
        profile.is_premium = False
        profile.subscription_status = 'free'
    profile.save()
    return user, profile


class CustomDomainBase(TestCase):
    def setUp(self):
        cache.clear()

    def _login(self, user):
        self.client.force_login(user)


class EligibilityTests(CustomDomainBase):
    def test_pro_seller_is_eligible(self):
        _user, profile = make_seller('pro-seller', pro=True)
        self.assertTrue(can_use_custom_domain(profile))

    def test_free_seller_is_not_eligible(self):
        _user, profile = make_seller('free-seller', pro=False)
        self.assertFalse(can_use_custom_domain(profile))


class DomainValidationTests(CustomDomainBase):
    def test_normalize_strips_scheme_path_and_case(self):
        self.assertEqual(
            CustomDomain.normalize_domain('https://WWW.Example.com/store?x=1'),
            'www.example.com',
        )

    def test_free_seller_cannot_save(self):
        user, _profile = make_seller('free-save', pro=False)
        self._login(user)
        response = self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'shop.example.com'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(CustomDomain.objects.filter(domain='shop.example.com').exists())

    def test_pro_seller_can_save_valid_domain(self):
        user, _profile = make_seller('pro-save', pro=True)
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'WWW.Shop.Example.com/'})
        domain = CustomDomain.objects.get(profile__user=user)
        self.assertEqual(domain.domain, 'www.shop.example.com')
        self.assertEqual(domain.status, CustomDomain.STATUS_PENDING_DNS)

    def test_invalid_hostname_rejected(self):
        user, _profile = make_seller('pro-bad', pro=True)
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'not a domain'})
        self.assertFalse(CustomDomain.objects.filter(profile__user=user).exists())

    def test_duplicate_domain_rejected(self):
        user_a, _a = make_seller('dup-a', pro=True)
        user_b, _b = make_seller('dup-b', pro=True)
        CustomDomain.objects.create(profile=_a, domain='shared.example.com', is_verified=True)
        self._login(user_b)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'shared.example.com'})
        self.assertFalse(CustomDomain.objects.filter(profile__user=user_b).exists())


class DnsVerificationTests(CustomDomainBase):
    def _saved_domain(self, user):
        return CustomDomain.objects.get(profile__user=user)

    def test_correct_txt_marks_dns_verified(self):
        user, _profile = make_seller('dns-ok', pro=True)
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'dns.example.com'})
        domain = self._saved_domain(user)
        expected = f'whosestore-verification={domain.verification_token}'
        with mock.patch('accounts.feature_views.dns.resolver.resolve', return_value=[FakeAnswer([expected.encode()])]):
            self.client.post(reverse('custom_domain'), {'action': 'verify'})
        domain.refresh_from_db()
        self.assertTrue(domain.is_verified)
        self.assertEqual(domain.status, CustomDomain.STATUS_SSL_PENDING)
        self.assertEqual(domain.ssl_status, CustomDomain.SSL_NOT_STARTED)

    def test_missing_txt_stays_pending(self):
        user, _profile = make_seller('dns-missing', pro=True)
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'missing.example.com'})
        with mock.patch('accounts.feature_views.dns.resolver.resolve', return_value=[FakeAnswer([b'other=1'])]):
            self.client.post(reverse('custom_domain'), {'action': 'verify'})
        domain = self._saved_domain(user)
        self.assertFalse(domain.is_verified)
        self.assertEqual(domain.status, CustomDomain.STATUS_PENDING_DNS)

    def test_dns_lookup_failure_is_handled(self):
        user, _profile = make_seller('dns-fail', pro=True)
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': 'fail.example.com'})
        with mock.patch('accounts.feature_views.dns.resolver.resolve', side_effect=Exception('boom')):
            self.client.post(reverse('custom_domain'), {'action': 'verify'})
        domain = self._saved_domain(user)
        self.assertFalse(domain.is_verified)


class ProviderIntegrationTests(CustomDomainBase):
    def _save(self, user, domain_name):
        self._login(user)
        self.client.post(reverse('custom_domain'), {'action': 'save', 'domain': domain_name})
        return CustomDomain.objects.get(profile__user=user)

    def _verify_with_provider(self, user, provider):
        domain = CustomDomain.objects.get(profile__user=user)
        expected = f'whosestore-verification={domain.verification_token}'
        with mock.patch('accounts.feature_views.get_provider', return_value=provider), \
             mock.patch('accounts.feature_views.dns.resolver.resolve', return_value=[FakeAnswer([expected.encode()])]):
            self.client.post(reverse('custom_domain'), {'action': 'verify'})
        domain.refresh_from_db()
        return domain

    def test_active_ssl_activates_domain(self):
        user, _profile = make_seller('prov-active', pro=True)
        self._save(user, 'prov.example.com')
        domain = self._verify_with_provider(user, FakeProvider(ssl='active'))
        self.assertEqual(domain.status, CustomDomain.STATUS_ACTIVE)
        self.assertEqual(domain.ssl_status, CustomDomain.SSL_ACTIVE)
        self.assertIsNotNone(domain.activated_at)

    def test_pending_ssl_does_not_activate(self):
        user, _profile = make_seller('prov-pending', pro=True)
        self._save(user, 'provp.example.com')
        domain = self._verify_with_provider(user, FakeProvider(ssl='pending'))
        self.assertEqual(domain.status, CustomDomain.STATUS_SSL_PENDING)
        self.assertNotEqual(domain.ssl_status, CustomDomain.SSL_ACTIVE)

    def test_provider_failure_is_safe(self):
        user, _profile = make_seller('prov-fail', pro=True)
        self._save(user, 'provf.example.com')
        domain = self._verify_with_provider(user, FakeProvider(error='Provider unavailable'))
        self.assertEqual(domain.status, CustomDomain.STATUS_SSL_PENDING)
        self.assertEqual(domain.ssl_status, CustomDomain.SSL_FAILED)
        self.assertIn('Provider unavailable', domain.last_error)


class HostRoutingTests(CustomDomainBase):
    def test_verified_active_domain_serves_correct_seller(self):
        user, profile = make_seller('route-a', pro=True)
        CustomDomain.objects.create(profile=profile, domain='a.example.com', is_verified=True, status=CustomDomain.STATUS_ACTIVE)
        response = self.client.get('/', HTTP_HOST='a.example.com')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, profile.display_name)

    def test_domain_does_not_leak_other_seller(self):
        user_a, profile_a = make_seller('route-a2', pro=True)
        user_b, profile_b = make_seller('route-b2', pro=True)
        profile_b.display_name = 'Secret Brand B'
        profile_b.save()
        CustomDomain.objects.create(profile=profile_a, domain='leak.example.com', is_verified=True, status=CustomDomain.STATUS_ACTIVE)
        response = self.client.get('/', HTTP_HOST='leak.example.com')
        self.assertContains(response, profile_a.display_name)
        self.assertNotContains(response, 'Secret Brand B')

    def test_suspended_domain_not_served(self):
        _user, profile = make_seller('route-susp', pro=True)
        CustomDomain.objects.create(profile=profile, domain='susp.example.com', is_verified=True, status=CustomDomain.STATUS_SUSPENDED)
        request = type('R', (), {'get_host': lambda self: 'susp.example.com'})()
        self.assertIsNone(resolve_custom_domain(request))

    def test_ineligible_domain_not_served(self):
        _user, profile = make_seller('route-free', pro=False)
        CustomDomain.objects.create(profile=profile, domain='free.example.com', is_verified=True, status=CustomDomain.STATUS_ACTIVE)
        request = type('R', (), {'get_host': lambda self: 'free.example.com'})()
        self.assertIsNone(resolve_custom_domain(request))

    def test_unknown_host_not_resolved(self):
        request = type('R', (), {'get_host': lambda self: 'unknown.example.org'})()
        self.assertIsNone(resolve_custom_domain(request))

    def test_existing_profile_url_still_works(self):
        _user, profile = make_seller('route-url', pro=True)
        response = self.client.get(reverse('public_profile', args=[profile.username_slug]))
        self.assertEqual(response.status_code, 200)

    def test_product_detail_works_under_custom_domain(self):
        user, profile = make_seller('route-prod', pro=True)
        product = Product.objects.create(
            profile=profile, title='Domain Product', description='x', price='10.00',
            currency='USD', product_type='digital', category='other', is_active=True,
        )
        CustomDomain.objects.create(profile=profile, domain='shop.example.com', is_verified=True, status=CustomDomain.STATUS_ACTIVE)
        response = self.client.get(f'/product/{product.pk}/', HTTP_HOST='shop.example.com')
        self.assertEqual(response.status_code, 200)


class SecurityTests(CustomDomainBase):
    def test_seller_cannot_touch_another_sellers_domain(self):
        user_a, profile_a = make_seller('sec-a', pro=True)
        _user_b, profile_b = make_seller('sec-b', pro=True)
        domain_b = CustomDomain.objects.create(profile=profile_b, domain='b.example.com', is_verified=True)
        self._login(user_a)
        self.client.post(reverse('custom_domain'), {'action': 'remove'})
        self.assertTrue(CustomDomain.objects.filter(pk=domain_b.pk).exists())

    def test_admin_domains_requires_staff(self):
        user, _profile = make_seller('sec-nonstaff', pro=True)
        self._login(user)
        response = self.client.get(reverse('custom_platform_domains'))
        self.assertIn(response.status_code, (302, 403))


@override_settings(
    CLOUDFLARE_API_TOKEN='token', CLOUDFLARE_ZONE_ID='zone', CLOUDFLARE_SAAS_FALLBACK_ORIGIN='fallback.whosestore.com'
)
class ProviderConfigTests(TestCase):
    def test_provider_reports_configured(self):
        from accounts.domain_provider import get_provider
        self.assertTrue(get_provider().is_configured())

    def test_provider_dns_target(self):
        from accounts.domain_provider import get_provider
        self.assertEqual(get_provider().dns_target(), 'fallback.whosestore.com')