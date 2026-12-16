from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def is_docs_moderator(user):
    """A moderator can review community submissions (staff or superuser)."""
    return bool(user and user.is_authenticated and (user.is_superuser or user.is_staff))


def is_docs_admin(user):
    """A docs admin can manage official docs and categories (staff or superuser)."""
    return is_docs_moderator(user)


def docs_admin_required(view_func):
    """Allow only staff/superuser (platform administrators) to manage docs."""

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not is_docs_admin(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return _wrapped


def docs_moderator_required(view_func):
    """Allow only moderators (staff/superuser) to review submissions."""

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not is_docs_moderator(request.user):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)

    return _wrapped