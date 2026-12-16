import json
import logging
import smtplib
import urllib.error
import urllib.request

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends.smtp import EmailBackend as SMTPEmailBackend


logger = logging.getLogger(__name__)


class ResendEmailError(Exception):
    """Raised when Resend cannot accept an email for delivery."""


def _resend_error_detail(error):
    try:
        response = json.loads(error.read().decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ''
    if isinstance(response, dict) and isinstance(response.get('message'), str):
        return response['message'][:500]
    return ''


class ResendEmailBackend(BaseEmailBackend):
    """Minimal Django email backend for the Resend HTTP API."""

    api_url = 'https://api.resend.com/emails'

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently)
        self.api_key = settings.RESEND_API_KEY
        self.timeout = settings.RESEND_TIMEOUT

    def send_messages(self, email_messages):
        sent = 0
        smtp_fallback = []
        resend_failures = []
        for email in email_messages:
            if not self.api_key:
                smtp_fallback.append(email)
                resend_failures.append('RESEND_API_KEY is not configured')
                continue

            payload = {
                'from': email.from_email or settings.DEFAULT_FROM_EMAIL,
                'to': list(email.to),
                'subject': email.subject,
                'text': email.body,
            }
            html_content = None
            if getattr(email, 'alternatives', None):
                for content, mimetype in email.alternatives:
                    if mimetype == 'text/html':
                        html_content = content
                        break
            elif getattr(email, 'content_subtype', None) == 'html':
                html_content = email.body
            if html_content:
                payload['html'] = html_content
            if email.cc:
                payload['cc'] = list(email.cc)
            if email.bcc:
                payload['bcc'] = list(email.bcc)
            if email.reply_to:
                payload['reply_to'] = list(email.reply_to)
            if email.attachments:
                smtp_fallback.append(email)
                resend_failures.append('Resend does not support email attachments')
                continue

            request = urllib.request.Request(
                self.api_url,
                data=json.dumps(payload).encode('utf-8'),
                headers={
                    'Authorization': f'Bearer {self.api_key}',
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                },
                method='POST',
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    if not 200 <= response.status < 300:
                        smtp_fallback.append(email)
                        resend_failures.append(
                            f'Resend rejected the email with HTTP status {response.status}'
                        )
                    else:
                        sent += 1
            except urllib.error.HTTPError as error:
                detail = _resend_error_detail(error)
                reason = f': {detail}' if detail else ''
                smtp_fallback.append(email)
                resend_failures.append(
                    f'Resend rejected the email with HTTP status {error.code}{reason}'
                )
            except (urllib.error.URLError, TimeoutError) as error:
                smtp_fallback.append(email)
                resend_failures.append(f'Could not connect to Resend: {error}')

        if smtp_fallback:
            try:
                smtp_backend = SMTPEmailBackend(fail_silently=False)
                smtp_sent = smtp_backend.send_messages(smtp_fallback)
                if smtp_sent != len(smtp_fallback):
                    raise ResendEmailError('SMTP did not accept all fallback emails.')
                sent += smtp_sent
                logger.warning(
                    'Resend failed; delivered %d email(s) using SMTP fallback.',
                    smtp_sent,
                )
            except (ResendEmailError, OSError, smtplib.SMTPException, TimeoutError, ValueError) as error:
                if not self.fail_silently:
                    resend_reason = '; '.join(resend_failures)
                    raise ResendEmailError(
                        f'{resend_reason}; SMTP fallback failed: {error}'
                    ) from error
        return sent
