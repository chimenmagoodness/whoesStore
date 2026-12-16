from urllib.parse import urlsplit

from django.conf import settings


class VerifiedCustomDomainMiddleware:
    """Allow only exact custom hosts whose ownership record is verified."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        raw_host = request.META.get('HTTP_HOST', '').strip()
        host = urlsplit('//' + raw_host).hostname
        if host:
            host = host.lower()
            if host not in settings.ALLOWED_HOSTS:
                from accounts.models import CustomDomain
                if CustomDomain.objects.filter(domain=host, is_verified=True).exists():
                    if host not in settings.ALLOWED_HOSTS:
                        settings.ALLOWED_HOSTS.append(host)
        return self.get_response(request)
