from io import BytesIO
import json
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from django.contrib.auth.models import User
from django.core.mail import EmailMessage
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import UserNotification
from whosestore.email_backend import ResendEmailBackend, ResendEmailError


class ResendBackendTests(TestCase):
    @override_settings(RESEND_API_KEY='re_test_key', RESEND_TIMEOUT=4, DEFAULT_FROM_EMAIL='Whosestore <hello@example.test>')
    @patch('whosestore.email_backend.urllib.request.urlopen')
    def test_resend_backend_sends_json_payload(self, urlopen):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self): return b'{"id":"email_test"}'

        urlopen.return_value = Response()
        message = EmailMessage('Verify', 'Click the verification link', to=['creator@example.test'])
        self.assertEqual(ResendEmailBackend().send_messages([message]), 1)
        request = urlopen.call_args.args[0]
        self.assertIsInstance(request, Request)
        self.assertEqual(request.get_header('Authorization'), 'Bearer re_test_key')
        self.assertEqual(request.full_url, 'https://api.resend.com/emails')
        self.assertEqual(request.get_header('Authorization'), 'Bearer re_test_key')
        self.assertEqual(json.loads(request.data), {
            'from': 'Whosestore <hello@example.test>',
            'to': ['creator@example.test'],
            'subject': 'Verify',
            'text': 'Click the verification link',
        })

    @override_settings(RESEND_API_KEY='')
    @patch('whosestore.email_backend.SMTPEmailBackend')
    def test_resend_backend_uses_smtp_when_api_key_is_missing(self, smtp_backend):
        message = EmailMessage('Hello', 'Body', to=['creator@example.test'])
        smtp_backend.return_value.send_messages.return_value = 1
        self.assertEqual(ResendEmailBackend().send_messages([message]), 1)
        smtp_backend.return_value.send_messages.assert_called_once_with([message])

    @override_settings(RESEND_API_KEY='')
    @patch('whosestore.email_backend.SMTPEmailBackend')
    def test_resend_backend_silently_returns_zero_if_both_providers_fail(self, smtp_backend):
        message = EmailMessage('Hello', 'Body', to=['creator@example.test'])
        smtp_backend.return_value.send_messages.side_effect = OSError('SMTP unavailable')
        self.assertEqual(ResendEmailBackend(fail_silently=True).send_messages([message]), 0)

    @override_settings(RESEND_API_KEY='re_test_key')
    @patch('whosestore.email_backend.urllib.request.urlopen', side_effect=URLError('network unavailable'))
    @patch('whosestore.email_backend.SMTPEmailBackend')
    def test_resend_network_failure_falls_back_to_smtp(self, smtp_backend, urlopen):
        message = EmailMessage('Hello', 'Body', to=['creator@example.test'])
        smtp_backend.return_value.send_messages.return_value = 1
        self.assertEqual(ResendEmailBackend().send_messages([message]), 1)
        smtp_backend.return_value.send_messages.assert_called_once_with([message])

    @override_settings(RESEND_API_KEY='re_test_key')
    @patch(
        'whosestore.email_backend.urllib.request.urlopen',
        side_effect=HTTPError(
            'https://api.resend.com/emails',
            403,
            'Forbidden',
            {},
            BytesIO(b'{"message":"The sender domain is not verified."}'),
        ),
    )
    @patch('whosestore.email_backend.SMTPEmailBackend')
    def test_resend_backend_includes_provider_reason_if_smtp_fallback_fails(self, smtp_backend, urlopen):
        message = EmailMessage('Verify', 'Body', to=['creator@example.test'])
        smtp_backend.return_value.send_messages.side_effect = OSError('SMTP unavailable')
        with self.assertRaisesMessage(
            ResendEmailError,
            'HTTP status 403: The sender domain is not verified.; SMTP fallback failed: SMTP unavailable',
        ):
            ResendEmailBackend().send_messages([message])
        smtp_backend.return_value.send_messages.assert_called_once_with([message])

    @override_settings(RESEND_API_KEY='re_test_key')
    @patch(
        'whosestore.email_backend.urllib.request.urlopen',
        side_effect=HTTPError('https://api.resend.com/emails', 403, 'Forbidden', {}, BytesIO(b'{}')),
    )
    @patch('whosestore.email_backend.SMTPEmailBackend')
    def test_resend_403_falls_back_to_smtp(self, smtp_backend, urlopen):
        message = EmailMessage('Verify', 'Body', to=['creator@example.test'])
        smtp_backend.return_value.send_messages.return_value = 1
        self.assertEqual(ResendEmailBackend().send_messages([message]), 1)
        smtp_backend.return_value.send_messages.assert_called_once_with([message])


class InAppNotificationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='notify-user', password='test-password')
        self.other_user = User.objects.create_user(username='other-user', password='test-password')
        self.client.force_login(self.user)

    def test_notification_list_and_unread_api_only_expose_owners_notifications(self):
        notification = UserNotification.objects.create(user=self.user, title='Welcome', body='Hello', kind='account')
        UserNotification.objects.create(user=self.other_user, title='Private')

        page = self.client.get(reverse('notifications'))
        api = self.client.get(reverse('notifications_unread_json'))

        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Welcome')
        self.assertNotContains(page, 'Private')
        self.assertContains(page, 'data-share-profile')
        self.assertContains(page, 'Share public profile')
        self.assertContains(page, 'data-notification-popover')
        self.assertContains(page, 'See all notifications')
        self.assertContains(page, 'Log out')
        self.assertEqual(api.json()['count'], 1)
        self.assertEqual(api.json()['results'][0]['id'], notification.pk)

    def test_read_endpoint_marks_notification(self):
        notification = UserNotification.objects.create(user=self.user, title='Read me')
        response = self.client.post(reverse('notification_read', args=[notification.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 200)
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)

    def test_user_cannot_mark_another_users_notification_read(self):
        notification = UserNotification.objects.create(user=self.other_user, title='Not yours')
        response = self.client.post(reverse('notification_read', args=[notification.pk]))
        self.assertEqual(response.status_code, 404)
