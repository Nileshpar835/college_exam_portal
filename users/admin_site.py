from django.conf import settings
from django.contrib import admin, messages
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .utils import (
    clear_login_throttle,
    get_client_ip,
    is_login_throttled,
    log_audit,
    record_failed_login,
    verify_totp,
)


class SecureAdminSite(admin.AdminSite):
    """Hardened Django Admin requiring active superuser, optional IP allowlist, lockout, and optional TOTP."""

    site_header = "College Exam Portal — System Administration"
    site_title = "Portal SysAdmin"
    index_title = "Campus Platform Operations"

    def _ip_allowed(self, request):
        allowed_ips = getattr(settings, 'ADMIN_ALLOWED_IPS', [])
        if not allowed_ips:
            return True
        return get_client_ip(request) in allowed_ips

    def has_permission(self, request):
        if not self._ip_allowed(request):
            return False
        user = getattr(request, 'user', None)
        return bool(user and user.is_active and user.is_superuser)

    def admin_view(self, view, cacheable=False):
        inner = super().admin_view(view, cacheable=cacheable)

        def wrapper(request, *args, **kwargs):
            if not self._ip_allowed(request):
                return HttpResponseForbidden("Admin access restricted from this IP address.")
            return inner(request, *args, **kwargs)

        return wrapper

    def login(self, request, extra_context=None):
        if not self._ip_allowed(request):
            return HttpResponseForbidden("Admin access restricted from this IP address.")

        totp_secret = getattr(settings, 'ADMIN_TOTP_SECRET', '')
        extra = dict(extra_context or {})
        extra['totp_required'] = bool(totp_secret)

        if request.method == 'POST':
            username = (request.POST.get('username') or '').strip()
            if is_login_throttled(request, f"admin:{username}"):
                log_audit(
                    request,
                    action='admin.login_throttled',
                    target_type='AdminSite',
                    summary=f"Throttled admin login attempt for '{username}'.",
                )
                return HttpResponseForbidden("Too many failed admin login attempts. Please wait 5 minutes.")

            if totp_secret:
                totp_code = request.POST.get('totp_code', '')
                if not verify_totp(totp_secret, totp_code):
                    record_failed_login(request, f"admin:{username}")
                    log_audit(
                        request,
                        action='admin.totp_failed',
                        target_type='AdminSite',
                        summary=f"Failed admin TOTP verification for '{username}'.",
                    )
                    messages.error(request, 'Invalid 2FA authenticator code.')
                    return redirect(request.get_full_path())

        response = super().login(request, extra_context=extra)

        if request.method == 'POST':
            username = (request.POST.get('username') or '').strip()
            if request.user.is_authenticated and request.user.is_superuser:
                clear_login_throttle(request, f"admin:{username}")
                log_audit(
                    request,
                    action='admin.login_success',
                    target_type='AdminSite',
                    target_id=request.user.id,
                    summary=f"Superuser '{request.user.username}' signed into Django Admin.",
                )
            else:
                record_failed_login(request, f"admin:{username}")
                log_audit(
                    request,
                    action='admin.login_failed',
                    target_type='AdminSite',
                    summary=f"Failed admin login attempt for '{username}'.",
                )
        return response


def configure_secure_admin():
    admin.site.__class__ = SecureAdminSite
    admin.site.site_header = SecureAdminSite.site_header
    admin.site.site_title = SecureAdminSite.site_title
    admin.site.index_title = SecureAdminSite.index_title
    if getattr(settings, 'ADMIN_TOTP_SECRET', ''):
        admin.site.login_template = 'admin/secure_login.html'
