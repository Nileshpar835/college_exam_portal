from django.conf import settings
from django.db import models


class StudyMaterial(models.Model):
    MATERIAL_TYPES = (
        ('pdf', 'PDF Document'),
        ('link', 'External Link'),
        ('notes', 'Lecture Notes'),
    )

    title = models.CharField(max_length=200)
    description = models.TextField()
    course = models.ForeignKey(
        'exams.Course',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='materials',
    )
    material_type = models.CharField(max_length=16, choices=MATERIAL_TYPES, default='pdf')
    file_url = models.URLField(null=True, blank=True)
    external_link = models.URLField(null=True, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    subject = models.CharField(max_length=100)

    class Meta:
        indexes = [
            models.Index(fields=['-created_at'], name='mat_created_idx'),
        ]

    def __str__(self):
        return f"{self.title} ({self.subject})"


class News(models.Model):
    title = models.CharField(max_length=200)
    content = models.TextField()
    department = models.ForeignKey(
        'users.Department',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='news_items',
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    is_public = models.BooleanField(default=True)
    is_pinned = models.BooleanField(default=False)

    class Meta:
        ordering = ['-is_pinned', '-created_at']
        indexes = [
            models.Index(fields=['-is_pinned', '-created_at'], name='news_pin_created_idx'),
        ]

    def __str__(self):
        return self.title
