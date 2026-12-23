from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse
from django.contrib import messages
from django.http import HttpResponseRedirect

class AccessDeniedMiddleware:
    """
    Middleware to handle unauthorized access attempts and redirect to access_denied page.
    """
    
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        
        # Check if this is a redirect to login with next parameter
        if (response.status_code == 302 and 
            response.url and 
            '/accounts/login/?next=' in response.url):
            
            # Extract the attempted URL
            next_url = response.url.split('next=')[1] if 'next=' in response.url else ''
            
            # If user is not authenticated, redirect to access_denied
            if not request.user.is_authenticated:
                messages.error(request, 'You must be logged in to access that page.')
                return redirect('users:access_denied')
        
        return response

    def process_exception(self, request, exception):
        """
        Handle permission denied exceptions.
        """
        from django.core.exceptions import PermissionDenied
        
        if isinstance(exception, PermissionDenied):
            if request.user.is_authenticated:
                messages.error(request, 'You do not have permission to access this page.')
            else:
                messages.error(request, 'You must be logged in to access that page.')
            return redirect('users:access_denied')
        
        return None


class ForcePasswordChangeMiddleware:
    """Force users whose password was reset by an HOD to set a new password once."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and getattr(user, 'must_change_password', False):
            force_url = reverse('users:force_password_update')
            exempt_urls = {
                force_url,
                reverse('users:logout'),
                reverse('users:ping'),
            }
            static_prefix = '/' + settings.STATIC_URL.lstrip('/')
            media_prefix = '/' + settings.MEDIA_URL.lstrip('/')
            path = request.path_info
            if (
                path not in exempt_urls
                and not path.startswith(static_prefix)
                and not path.startswith(media_prefix)
            ):
                return redirect(force_url)

        return self.get_response(request)
