from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(role):
    roles = (role,) if isinstance(role, str) else tuple(role)

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def wrapped_view(request, *args, **kwargs):
            profile = getattr(request.user, 'profile', None)
            if not request.user.is_superuser and (
                profile is None or profile.account_type not in roles
            ):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapped_view

    return decorator


seller_required = role_required('seller')
buyer_required = role_required(('buyer', 'professional'))
professional_required = role_required('professional')


def creator_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapped_view(request, *args, **kwargs):
        profile = getattr(request.user, 'profile', None)
        if not request.user.is_superuser and (
            profile is None or profile.account_type not in {'seller', 'professional'}
        ):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return wrapped_view
