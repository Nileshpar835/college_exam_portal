from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from users.admin_site import configure_secure_admin

configure_secure_admin()

urlpatterns = [
    path('', include('users.urls')),
    path('exams/', include('exams.urls')),
    path('materials/', include('materials.urls')),
]

if getattr(settings, 'ENABLE_DJANGO_ADMIN', True):
    urlpatterns.insert(0, path(settings.ADMIN_URL, admin.site.urls))

# Serve media files during development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
