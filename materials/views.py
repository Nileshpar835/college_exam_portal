import logging
import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from exams.models import Course
from users.utils import is_faculty_or_above, is_hod_or_admin, log_audit

from .forms import MaterialForm, NewsForm
from .models import News, StudyMaterial

logger = logging.getLogger(__name__)

try:
    from supabase import create_client
except Exception as exc:
    create_client = None
    logger.warning("Supabase import failed: %s", exc)


def get_supabase_client():
    if not create_client:
        return None, "Supabase client not available. Install: pip install supabase"

    supabase_url = getattr(settings, 'SUPABASE_URL', '').strip()
    supabase_key = getattr(settings, 'SUPABASE_KEY', '').strip()
    supabase_bucket = getattr(settings, 'SUPABASE_BUCKET', 'study-materials')

    if not supabase_url or 'your-supabase-url' in supabase_url:
        return None, "Invalid Supabase URL configuration."

    if not supabase_key or len(supabase_key) < 50:
        return None, "Invalid Supabase API key configuration. Key appears incomplete."

    try:
        supabase = create_client(supabase_url, supabase_key)
        return (supabase, supabase_bucket), None
    except Exception as exc:
        return None, f"Failed to initialize Supabase client: {exc}"


def _upload_to_supabase(uploaded_file, user_id):
    """Upload a PDF to Supabase Storage; returns (public_url, error_message)."""
    supabase_client, error = get_supabase_client()
    if not supabase_client:
        return None, error

    supabase, supabase_bucket = supabase_client
    try:
        file_extension = uploaded_file.name.split('.')[-1] if '.' in uploaded_file.name else 'pdf'
        path = f"uploads/{user_id}/{uuid.uuid4()}.{file_extension}"
        uploaded_file.seek(0)
        file_data = uploaded_file.read()

        supabase.storage.from_(supabase_bucket).upload(
            path,
            file_data,
            file_options={
                "content-type": uploaded_file.content_type or "application/pdf",
                "cache-control": "3600",
                "upsert": False,
            },
        )
        url_result = supabase.storage.from_(supabase_bucket).get_public_url(path)
        if hasattr(url_result, 'data') and hasattr(url_result.data, 'publicUrl'):
            return url_result.data.publicUrl, None
        if isinstance(url_result, str):
            return url_result, None
        return None, "Upload completed, but public URL generation failed."
    except Exception as exc:
        logger.error("Supabase upload error: %s", exc, exc_info=True)
        if 'row-level security policy' in str(exc).lower() or '403' in str(exc):
            return None, "Upload failed due to storage permissions. Please check your Supabase bucket policies."
        return None, f"Upload failed: {exc}"


@login_required
def material_list(request):
    qs = StudyMaterial.objects.select_related('uploaded_by', 'course').order_by('-created_at')
    query = (request.GET.get('q') or '').strip()
    course_filter = (request.GET.get('course') or '').strip()
    type_filter = (request.GET.get('type') or '').strip()

    if query:
        qs = qs.filter(
            Q(title__icontains=query) | Q(subject__icontains=query) | Q(description__icontains=query)
        )
    if course_filter.isdigit():
        qs = qs.filter(course_id=int(course_filter))
    if type_filter in ('pdf', 'link', 'notes'):
        qs = qs.filter(material_type=type_filter)

    return render(
        request,
        'materials/material_list.html',
        {
            'materials': qs,
            'courses': Course.objects.filter(is_active=True).select_related('department'),
            'q': query,
            'course_filter': course_filter,
            'type_filter': type_filter,
        },
    )


@login_required
def material_upload(request):
    if not is_faculty_or_above(request.user):
        messages.error(request, 'Only faculty or HODs can upload study materials.')
        return redirect('materials:material_list')

    if request.method == 'POST':
        form = MaterialForm(request.POST, request.FILES)
        if form.is_valid():
            material = form.save(commit=False)
            material.uploaded_by = request.user

            uploaded_file = request.FILES.get('file')
            if uploaded_file:
                public_url, err = _upload_to_supabase(uploaded_file, request.user.id)
                if err:
                    messages.error(request, err)
                    return render(request, 'materials/material_upload.html', {'form': form})
                material.file_url = public_url

            material.save()
            log_audit(
                request,
                action='material.created',
                target_type='StudyMaterial',
                target_id=material.id,
                summary=f"Published study material '{material.title}' ({material.subject}).",
            )
            messages.success(request, 'Study material saved successfully!')
            return redirect('materials:material_list')
        messages.error(request, 'Please correct the form errors.')
    else:
        form = MaterialForm()

    return render(request, 'materials/material_upload.html', {'form': form})


@login_required
def material_edit(request, pk):
    material = get_object_or_404(StudyMaterial, pk=pk)
    if request.user != material.uploaded_by and not is_hod_or_admin(request.user):
        messages.error(request, 'You do not have permission to edit this material.')
        return redirect('materials:material_list')

    if request.method == 'POST':
        form = MaterialForm(request.POST, request.FILES, instance=material)
        if form.is_valid():
            mat = form.save(commit=False)
            uploaded_file = request.FILES.get('file')
            if uploaded_file:
                public_url, err = _upload_to_supabase(uploaded_file, request.user.id)
                if err:
                    messages.error(request, err)
                    return render(request, 'materials/material_edit.html', {'form': form, 'material': material})
                mat.file_url = public_url

            mat.save()
            log_audit(
                request,
                action='material.updated',
                target_type='StudyMaterial',
                target_id=mat.id,
                summary=f"Updated study material '{mat.title}'.",
            )
            messages.success(request, 'Study material updated successfully!')
            return redirect('materials:material_list')
    else:
        form = MaterialForm(instance=material)

    return render(request, 'materials/material_edit.html', {'form': form, 'material': material})


@login_required
def material_delete(request, pk):
    material = get_object_or_404(StudyMaterial, pk=pk)
    if request.user != material.uploaded_by and not is_hod_or_admin(request.user):
        messages.error(request, 'You do not have permission to delete this material.')
        return redirect('materials:material_list')

    if request.method == 'POST':
        title = material.title
        deleted_id = material.id
        material.delete()
        log_audit(
            request,
            action='material.deleted',
            target_type='StudyMaterial',
            target_id=deleted_id,
            summary=f"Deleted study material '{title}'.",
        )
        messages.success(request, 'Study material deleted successfully!')
        return redirect('materials:material_list')

    return render(request, 'materials/material_confirm_delete.html', {'material': material})


@login_required
def news_list(request):
    news = News.objects.select_related('created_by', 'department').order_by('-is_pinned', '-created_at')
    return render(request, 'materials/news_list.html', {'news_list': news})


@login_required
def news_create(request):
    if not is_faculty_or_above(request.user):
        messages.error(request, 'Only faculty or HODs can post announcements.')
        return redirect('materials:news_list')

    if request.method == 'POST':
        form = NewsForm(request.POST)
        if form.is_valid():
            news = form.save(commit=False)
            news.created_by = request.user
            news.save()
            log_audit(
                request,
                action='news.created',
                target_type='News',
                target_id=news.id,
                summary=f"Posted announcement '{news.title}'.",
            )
            messages.success(request, 'Announcement published!')
            return redirect('materials:news_list')
    else:
        form = NewsForm()
    return render(request, 'materials/news_create.html', {'form': form})


@login_required
@require_POST
def news_delete(request, pk):
    news = get_object_or_404(News, pk=pk)
    if request.user != news.created_by and not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized.')
        return redirect('materials:news_list')

    title = news.title
    news_id = news.id
    news.delete()
    log_audit(
        request,
        action='news.deleted',
        target_type='News',
        target_id=news_id,
        summary=f"Deleted announcement '{title}'.",
    )
    messages.success(request, 'Announcement deleted.')
    return redirect('materials:news_list')
