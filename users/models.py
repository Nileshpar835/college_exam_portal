from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
import uuid


class Department(models.Model):
    """Academic department within the university."""

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f"{self.code} — {self.name}"


class CustomUser(AbstractUser):
    ROLES = (
        ('HOD', 'Head of Department'),
        ('FACULTY', 'Faculty'),
        ('STUDENT', 'Student'),
    )

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=ROLES, default='STUDENT')
    department = models.CharField(max_length=100, blank=True, null=True)
    department_ref = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='members',
    )
    enrollment_number = models.CharField(max_length=40, unique=True, null=True, blank=True)
    semester = models.PositiveSmallIntegerField(null=True, blank=True)
    is_email_verified = models.BooleanField(default=False)
    email_verification_token = models.UUIDField(default=uuid.uuid4, unique=True)
    profile_picture = models.ImageField(upload_to='profile_pics/', blank=True, null=True)
    phone_number = models.CharField(max_length=15, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    bio = models.TextField(blank=True, null=True, max_length=500)
    must_change_password = models.BooleanField(default=False, db_index=True)

    class Meta(AbstractUser.Meta):
        indexes = [
            models.Index(fields=['role', 'is_active'], name='usr_role_active_idx'),
        ]

    # Add related_name to avoid clashes
    groups = models.ManyToManyField(
        'auth.Group',
        related_name='custom_user_set',
        blank=True,
        help_text='The groups this user belongs to.',
        verbose_name='groups',
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        related_name='custom_user_set',
        blank=True,
        help_text='Specific permissions for this user.',
        verbose_name='user permissions',
    )

    def save(self, *args, **kwargs):
        # Store blank enrollment numbers as NULL so unique constraint allows multiple unnumbered staff
        if self.enrollment_number is not None:
            self.enrollment_number = self.enrollment_number.strip() or None
        if self.department_ref_id and not self.department:
            self.department = self.department_ref.name
        super().save(*args, **kwargs)

    @property
    def department_display(self):
        if self.department_ref_id:
            return self.department_ref.name
        return self.department or 'Unassigned'

    def __str__(self):
        return f"{self.username} - {self.role}"


class AuditLog(models.Model):
    """Immutable compliance log for administrative, user, and exam actions."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=80, db_index=True)
    target_type = models.CharField(max_length=60, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=255, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        actor_name = self.actor.username if self.actor else 'system'
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {actor_name}: {self.action}"
