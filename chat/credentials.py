from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


def _fernet():
    key = getattr(settings, 'GEMINI_ENCRYPTION_KEY', '')
    if not key:
        raise ValueError('GEMINI_ENCRYPTION_KEY is not configured on the server.')
    try:
        return Fernet(key.encode('ascii'))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError('GEMINI_ENCRYPTION_KEY is invalid.') from exc


def encrypt_gemini_api_key(api_key):
    return _fernet().encrypt(api_key.encode('utf-8')).decode('ascii')


def decrypt_gemini_api_key(encrypted_api_key):
    try:
        return _fernet().decrypt(encrypted_api_key.encode('ascii')).decode('utf-8')
    except (InvalidToken, UnicodeDecodeError, UnicodeEncodeError) as exc:
        raise ValueError(
            'The saved Gemini API key cannot be decrypted. Check GEMINI_ENCRYPTION_KEY.'
        ) from exc
