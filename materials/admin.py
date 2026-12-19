from django.contrib import admin
from .models import News, StudyMaterial


@admin.register(StudyMaterial)
class StudyMaterialAdmin(admin.ModelAdmin):
    list_display = ('title', 'subject', 'course', 'material_type', 'uploaded_by', 'created_at')
    list_filter = ('material_type', 'course', 'subject')
    search_fields = ('title', 'subject', 'uploaded_by__username')


@admin.register(News)
class NewsAdmin(admin.ModelAdmin):
    list_display = ('title', 'department', 'created_by', 'is_pinned', 'is_public', 'created_at')
    list_filter = ('is_pinned', 'is_public', 'department')
    search_fields = ('title', 'content')
