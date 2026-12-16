import json
import re
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import UserNotification
from whosestore.email_backend import ResendEmailError


class ResendAuthenticationEmailTests(TestCase):
    @override_settings(RESEND_API_KEY='re_test_key', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    @patch('accounts.models.notify_user')
    def test_registration_sends_verification_email_and_creates_inbox_notification(self, notify_user):
        response = self.client.post(reverse('register'), {
            'username': 'emailcreator',
            'email': 'emailcreator@example.com',
            'password1': 'S0meLong-Test-Password!',
            'password2': 'S0meLong-Test-Password!',
        })
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='emailcreator')
        notification_call = notify_user.call_args
        self.assertEqual(notification_call.args[0], user)
        self.assertEqual(notification_call.args[1], 'Verify your email')
        self.assertTrue(notification_call.kwargs['email'])
        self.assertEqual(notification_call.kwargs['kind'], 'account')
        self.assertFalse(notification_call.kwargs['fail_silently'])
        self.assertIn('/register/verify/', notification_call.args[2])

    @override_settings(
        RESEND_API_KEY='re_test_key',
        EMAIL_BACKEND='whosestore.email_backend.ResendEmailBackend',
        DEFAULT_FROM_EMAIL='Whosestore <hello@example.test>',
    )
    @patch('whosestore.email_backend.urllib.request.urlopen')
    def test_registration_sends_resend_email_and_verification_link_activates_account(self, urlopen):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"id":"email_test"}'

        urlopen.return_value = Response()
        response = self.client.post(reverse('register'), {
            'username': 'resendcreator',
            'email': 'resendcreator@example.com',
            'password1': 'S0meLong-Test-Password!',
            'password2': 'S0meLong-Test-Password!',
        })

        self.assertRedirects(response, reverse('login'))
        user = User.objects.get(username='resendcreator')
        self.assertFalse(user.is_active)
        resend_request = urlopen.call_args.args[0]
        self.assertEqual(resend_request.get_header('Authorization'), 'Bearer re_test_key')
        payload = json.loads(resend_request.data)
        self.assertEqual(payload['to'], ['resendcreator@example.com'])
        verification_path = re.search(
            r'/register/verify/[^"]+',
            payload['html'],
        ).group(0)
        verification_response = self.client.get(verification_path)
        self.assertRedirects(verification_response, reverse('login'))
        user.refresh_from_db()
        self.assertTrue(user.is_active)

    @override_settings(EMAIL_BACKEND='whosestore.email_backend.ResendEmailBackend')
    @patch(
        'accounts.views.send_verification_email',
        side_effect=ResendEmailError(
            'Resend rejected the email with HTTP status 403: The sender domain is not verified.'
        ),
    )
    def test_registration_reports_verification_email_failure(self, send_email):
        response = self.client.post(reverse('register'), {
            'username': 'pendingcreator',
            'email': 'pendingcreator@example.com',
            'password1': 'S0meLong-Test-Password!',
            'password2': 'S0meLong-Test-Password!',
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.get(username='pendingcreator').is_active)
        self.assertContains(response, 'unable to send the verification email')
        self.assertContains(response, 'The sender domain is not verified.')
        send_email.assert_called_once()

    @override_settings(RESEND_API_KEY='re_test_key', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_resend_verification_page_renders_cleanly(self):
        resp = self.client.get(reverse('resend_verification'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Resend Verification Email')

    @override_settings(RESEND_API_KEY='re_test_key', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    @patch('accounts.models.notify_user')
    def test_resend_verification_triggers_email_for_unverified_user(self, notify_user):
        user = User.objects.create_user(username='pending_user', email='pending@example.com', password='password123')
        user.is_active = False
        user.save()

        resp = self.client.post(reverse('resend_verification'), {'email': 'pending@example.com'})
        self.assertEqual(resp.status_code, 302)
        notification_call = notify_user.call_args
        self.assertEqual(notification_call.args[0], user)
        self.assertEqual(notification_call.args[1], 'Verify your email')
        self.assertTrue(notification_call.kwargs['email'])

    @override_settings(EMAIL_BACKEND='whosestore.email_backend.ResendEmailBackend')
    @patch('accounts.views.send_verification_email', side_effect=ResendEmailError('Resend unavailable'))
    def test_resend_verification_reports_delivery_failure(self, send_email):
        User.objects.create_user(
            username='pending_resend_user',
            email='pending-resend@example.com',
            password='password123',
            is_active=False,
        )

        response = self.client.post(
            reverse('resend_verification'),
            {'email': 'pending-resend@example.com'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'unable to send the verification email')
        send_email.assert_called_once()

    @override_settings(RESEND_API_KEY='re_test_key', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    @patch('accounts.models.notify_user')
    def test_resend_verification_informs_already_verified_user(self, notify_user):
        user = User.objects.create_user(username='active_user', email='active@example.com', password='password123')
        resp = self.client.post(reverse('resend_verification'), {'email': 'active@example.com'})
        self.assertEqual(resp.status_code, 302)
        notify_user.assert_not_called()

    @override_settings(RESEND_API_KEY='re_test_key', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_login_with_unverified_credentials_shows_resend_link(self):
        user = User.objects.create_user(username='unverified_joe', email='joe@example.com', password='secret-password')
        user.is_active = False
        user.save()

        resp = self.client.post(reverse('login'), {
            'username': 'unverified_joe',
            'password': 'secret-password',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Your email has not been verified yet')
        self.assertContains(resp, 'resend-verification')


class NotificationCreateTests(TestCase):
    def test_notify_user_creates_persistent_record(self):
        from accounts.models import notify_user
        user = User.objects.create_user(username='notice', password='test-password')
        notification = notify_user(user, 'Order update', 'Your order shipped', target_url='/orders/', kind='order')
        self.assertEqual(UserNotification.objects.get(pk=notification.pk).user, user)
