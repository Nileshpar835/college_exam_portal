from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import AuditLog, CustomUser, Department


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'is_active', 'created_at')
    list_filter = ('is_active',)
    search_fields = ('code', 'name')


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    list_display = (
        'username',
        'email',
        'role',
        'department_ref',
        'enrollment_number',
        'is_email_verified',
        'is_active',
    )
    list_filter = ('role', 'is_email_verified', 'department_ref', 'is_active')
    search_fields = ('username', 'email', 'enrollment_number', 'department')
    actions = ['verify_email_action']

    fieldsets = UserAdmin.fieldsets + (
        (
            'University Info',
            {
                'fields': (
                    'role',
                    'department_ref',
                    'department',
                    'enrollment_number',
                    'semester',
                    'is_email_verified',
                )
            },
        ),
    )

    def verify_email_action(self, request, queryset):
        """Admin action to verify email for selected users."""
        updated = queryset.update(is_email_verified=True, is_active=True)
        self.message_user(request, f'{updated} users have been verified.')

    verify_email_action.short_description = "Verify email for selected users"


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'action', 'target_type', 'target_id', 'ip_address')
    list_filter = ('action', 'target_type')
    search_fields = ('actor__username', 'action', 'summary', 'target_id')
    readonly_fields = ('actor', 'action', 'target_type', 'target_id', 'summary', 'metadata', 'ip_address', 'created_at')
