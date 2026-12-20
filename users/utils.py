import base64
import hashlib
import hmac
import struct
import time

from django.conf import settings
from django.core.cache import cache

from .models import AuditLog

LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCKOUT_SECONDS = 300
SIGNUP_MAX_PER_IP = 10
SIGNUP_WINDOW_SECONDS = 3600


def get_client_ip(request):
    """
    Resolve client IP safely behind Cloudflare / Render without trusting spoofable leftmost headers.
    """
    if not request:
        return None
    cf_ip = (request.META.get('HTTP_CF_CONNECTING_IP') or '').strip()
    if cf_ip:
        return cf_ip
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded and getattr(settings, 'IS_RENDER', False):
        # Rightmost proxy hop added by Render edge cannot be forged by client
        hops = [h.strip() for h in forwarded.split(',') if h.strip()]
        if hops:
            return hops[-1]
    return request.META.get('REMOTE_ADDR')


def is_hod_or_admin(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role == 'HOD'))


def is_faculty_or_above(user):
    return bool(
        user and user.is_authenticated and (user.is_superuser or user.role in ('HOD', 'FACULTY'))
    )


def same_department(user_a, user_b):
    """Return True when two users belong to the same academic department."""
    if getattr(user_a, 'department_ref_id', None) and getattr(user_b, 'department_ref_id', None):
        return user_a.department_ref_id == user_b.department_ref_id
    dept_a = (getattr(user_a, 'department', '') or '').strip().lower()
    dept_b = (getattr(user_b, 'department', '') or '').strip().lower()
    if dept_a and dept_b:
        return dept_a == dept_b
    return not dept_a and not dept_b


def can_manage_user(actor, target):
    """
    Enforce strict hierarchy and department boundaries for user administration:
    - Superuser can manage any user except themselves.
    - HOD can manage Faculty and Students only within their own department.
    """
    if not actor or not actor.is_authenticated or actor.pk == target.pk:
        return False
    if actor.is_superuser:
        return True
    if actor.role != 'HOD':
        return False
    if target.is_superuser or target.role == 'HOD':
        return False
    return same_department(actor, target)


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


def _acct_throttle_key(identifier):
    return f"login_fail:acct:{(identifier or '').strip().lower()}"


def _ip_throttle_key(ip_address):
    return f"login_fail:ip:{ip_address or 'unknown'}"


def is_login_throttled(request, identifier):
    ip_address = get_client_ip(request)
    if cache.get(_acct_throttle_key(identifier), 0) >= LOGIN_MAX_ATTEMPTS:
        return True
    if cache.get(_ip_throttle_key(ip_address), 0) >= LOGIN_MAX_ATTEMPTS * 3:
        return True
    return False


def record_failed_login(request, identifier):
    ip_address = get_client_ip(request)
    acct_key = _acct_throttle_key(identifier)
    ip_key = _ip_throttle_key(ip_address)
    acct_attempts = cache.get(acct_key, 0) + 1
    ip_attempts = cache.get(ip_key, 0) + 1
    cache.set(acct_key, acct_attempts, LOGIN_LOCKOUT_SECONDS)
    cache.set(ip_key, ip_attempts, LOGIN_LOCKOUT_SECONDS)
    return acct_attempts


def clear_login_throttle(request, identifier):
    cache.delete(_acct_throttle_key(identifier))


def is_signup_throttled(request):
    key = f"signup_rate:{get_client_ip(request) or 'unknown'}"
    return cache.get(key, 0) >= SIGNUP_MAX_PER_IP


def record_signup(request):
    key = f"signup_rate:{get_client_ip(request) or 'unknown'}"
    count = cache.get(key, 0) + 1
    cache.set(key, count, SIGNUP_WINDOW_SECONDS)


def verify_totp(secret, code, window=1):
    """Verify an RFC 6238 6-digit base32 TOTP code using stdlib crypto."""
    clean_secret = (secret or '').strip().replace(' ', '').upper()
    clean_code = (code or '').strip()
    if not clean_secret or not clean_code.isdigit() or len(clean_code) != 6:
        return False

    padding = '=' * ((8 - len(clean_secret) % 8) % 8)
    try:
        key = base64.b32decode(clean_secret + padding, casefold=True)
    except Exception:
        return False

    current_step = int(time.time() // 30)
    for offset in range(-window, window + 1):
        counter = current_step + offset
        msg = struct.pack('>Q', counter)
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        pos = digest[-1] & 0x0F
        truncated = struct.unpack('>I', digest[pos:pos + 4])[0] & 0x7FFFFFFF
        otp = f"{truncated % 1000000:06d}"
        if hmac.compare_digest(otp, clean_code):
            return True
    return False
