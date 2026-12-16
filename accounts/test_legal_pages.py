from django.test import TestCase
from django.urls import reverse


class LegalPagesTests(TestCase):
    def test_policy_pages_are_public_and_linked_from_the_footer(self):
        pages = (
            ('terms', 'Terms of Service'),
            ('privacy', 'Privacy Policy'),
            ('cookies', 'Cookie Policy'),
        )
        for route_name, heading in pages:
            with self.subTest(page=route_name):
                response = self.client.get(reverse(route_name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, heading)
                self.assertContains(response, reverse('terms'))
                self.assertContains(response, reverse('privacy'))
                self.assertContains(response, reverse('cookies'))

    def test_cookie_consent_controls_are_shown_until_a_choice_is_stored(self):
        response = self.client.get(reverse('cookies'))
        self.assertContains(response, 'cookie-consent-banner')
        self.assertContains(response, 'Reject optional')
        self.assertContains(response, 'Accept optional')
        self.assertContains(response, 'whosestore_cookie_consent')
