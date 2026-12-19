from django.core.cache import cache
from .models import AuditLog

LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 300


def get_client_ip(request):
    """Return the originating client IP address behind Render/Cloudflare proxies."""
    if not request:
        return None
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def is_hod_or_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == 'HOD'))


def is_faculty_or_above(user):
    return bool(
        user and user.is_authenticated and (user.is_superuser or user.role in ('HOD', 'FACULTY'))
    )


def log_audit(request, action, target_type='', target_id='', summary='', metadata=None, actor=None):
    """Persist an audit trail entry for security and academic governance."""
    resolved_actor = actor
    if resolved_actor is None and request is not None and getattr(request, 'user', None):
        if request.user.is_authenticated:
            resolved_actor = request.user
    AuditLog.objects.create(
        actor=resolved_actor,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id != '' else '',
        summary=summary[:255],
        metadata=metadata or {},
        ip_address=get_client_ip(request),
    )


def _throttle_key(ip_address, identifier):
    return f"login_fail:{ip_address or 'unknown'}:{(identifier or '').strip().lower()}"


def is_login_throttled(request, identifier):
    key = _throttle_key(get_client_ip(request), identifier)
    return cache.get(key, 0) >= LOGIN_MAX_ATTEMPTS


def record_failed_login(request, identifier):
    key = _throttle_key(get_client_ip(request), identifier)
    attempts = cache.get(key, 0) + 1
    cache.set(key, attempts, LOGIN_LOCKOUT_SECONDS)
    return attempts


def clear_login_throttle(request, identifier):
    key = _throttle_key(get_client_ip(request), identifier)
    cache.delete(key)
