import logging
import re
import threading

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.mail import EmailMultiAlternatives
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import strip_tags
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from exams.models import Course, Enrollment, Quiz, Result
from materials.models import News, StudyMaterial

from .forms import (
    AdminUserEditForm,
    CustomPasswordChangeForm,
    DepartmentForm,
    FacultyCreationForm,
    ForcedPasswordSetForm,
    StudentRegistrationForm,
    UserProfileForm,
)
from .models import AuditLog, CustomUser, Department
from .utils import (
    can_manage_user,
    clear_login_throttle,
    is_hod_or_admin,
    is_login_throttled,
    is_signup_throttled,
    log_audit,
    record_failed_login,
    record_signup,
)

logger = logging.getLogger(__name__)


def home(request):
    """Redirect authenticated users to dashboard, otherwise to login."""
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    return redirect('users:login')


def landing(request):
    """Render the public landing page for College Exam Portal."""
    return render(request, 'users/landing.html')


@never_cache
@require_http_methods(["GET", "HEAD"])
def ping(request):
    """Lightweight health/uptime endpoint for UptimeRobot keep-alive checks."""
    return JsonResponse({"status": "ok"})


def _is_smtp_configured():
    backend = getattr(settings, 'EMAIL_BACKEND', '')
    if 'smtp' not in backend.lower():
        return True
    host_user = getattr(settings, 'EMAIL_HOST_USER', '')
    host_password = getattr(settings, 'EMAIL_HOST_PASSWORD', '')
    return bool(
        host_user
        and host_user != 'your-email@gmail.com'
        and host_password
        and host_password != 'your-app-password'
    )


def _send_email_async(email):
    try:
        email.send(fail_silently=True)
    except Exception:
        logger.warning("Background verification email send failed", exc_info=True)


def _send_verification_email(request, user, subject):
    if not _is_smtp_configured():
        return False, None

    try:
        verify_url = request.build_absolute_uri(
            reverse('users:verify_email', args=[str(user.email_verification_token)])
        )
        html_content = render_to_string(
            'users/verify_email.html',
            {'username': user.username, 'verify_url': verify_url},
        )
        text_content = strip_tags(html_content)

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', settings.EMAIL_HOST_USER),
            to=[user.email],
        )
        email.attach_alternative(html_content, "text/html")

        backend = getattr(settings, 'EMAIL_BACKEND', '')
        if 'smtp' in backend.lower():
            threading.Thread(target=_send_email_async, args=(email,), daemon=True).start()
        else:
            email.send()
        return True, None
    except Exception as exc:
        return False, exc


def _resolve_or_create_department(dept_ref, dept_text):
    """Return a Department instance from either selection or typed name."""
    if dept_ref:
        return dept_ref
    clean_name = (dept_text or '').strip()
    if not clean_name:
        return None
    existing = Department.objects.filter(name__iexact=clean_name).first()
    if existing:
        return existing
    base = re.sub(r'[^A-Z0-9]+', '', clean_name.upper())[:12] or 'DEPT'
    code = base
    suffix = 1
    while Department.objects.filter(code=code).exists():
        code = f"{base[:10]}{suffix}"
        suffix += 1
    return Department.objects.create(code=code, name=clean_name)


def register(request):
    """Public student self-registration (strictly scoped to STUDENT role and rate-limited)."""
    if request.method == 'POST':
        if is_signup_throttled(request):
            messages.error(request, 'Too many registration attempts. Please try again later.')
            return render(request, 'users/register.html', {'form': StudentRegistrationForm(request.POST)})

        form = StudentRegistrationForm(request.POST)
        if form.is_valid():
            record_signup(request)
            user = form.save(commit=False)
            user.role = 'STUDENT'
            user.is_active = True
            dept = _resolve_or_create_department(
                form.cleaned_data.get('department_ref'),
                form.cleaned_data.get('department'),
            )
            if dept:
                user.department_ref = dept
                user.department = dept.name
            user.save()

            log_audit(
                request,
                action='user.registered',
                target_type='CustomUser',
                target_id=user.id,
                summary=f"Student '{user.username}' registered ({user.department_display}).",
                actor=user,
            )

            sent, _ = _send_verification_email(
                request, user, "Verify your email - College Exam Portal"
            )
            if sent:
                messages.success(
                    request,
                    'Registration successful 🎉. You can now sign in. A verification link has also been sent to your email.',
                )
            else:
                messages.success(request, 'Registration successful 🎉. You can now sign in.')

            return redirect('users:login')
    else:
        form = StudentRegistrationForm()

    return render(request, 'users/register.html', {'form': form})


def login_view(request):
    """Handle user sign-in with username, email, or enrollment number and brute-force throttling."""
    next_url = request.GET.get('next')
    if request.method == 'GET' and next_url and not request.user.is_authenticated:
        messages.error(request, 'You must be logged in to access that page.')

    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''

        if not username or not password:
            messages.error(request, 'Please enter both username/email and password.')
            return render(request, 'users/login.html')

        if is_login_throttled(request, username):
            messages.error(
                request,
                'Too many failed sign-in attempts. Please wait 5 minutes before trying again.',
            )
            return render(request, 'users/login.html')

        user = authenticate(request, username=username, password=password)

        # Rescue legacy unverified inactive accounts if credentials are valid
        if user is None:
            candidates = CustomUser.objects.filter(
                Q(username__iexact=username)
                | Q(email__iexact=username)
                | Q(enrollment_number__iexact=username)
            )
            for candidate in candidates:
                if candidate.check_password(password):
                    if not candidate.is_active and not candidate.is_email_verified:
                        candidate.is_active = True
                        candidate.save(update_fields=['is_active'])
                        user = authenticate(request, username=username, password=password)
                    elif not candidate.is_active:
                        messages.error(
                            request,
                            'Your account has been deactivated. Please contact the administrator.',
                        )
                        return render(request, 'users/login.html')
                    break

        if user is not None:
            clear_login_throttle(request, username)
            login(request, user)
            if getattr(user, 'must_change_password', False):
                messages.warning(
                    request,
                    'Your password was reset by an HOD. Set a new password before continuing.',
                )
                return redirect('users:force_password_update')

            messages.success(request, f'Welcome back, {user.username}!')

            redirect_to = request.POST.get('next') or request.GET.get('next')
            if redirect_to and redirect_to.startswith('/') and not redirect_to.startswith('//'):
                return HttpResponseRedirect(redirect_to)

            return redirect('users:dashboard')

        record_failed_login(request, username)
        messages.error(request, 'Invalid username/email or password.')

    return render(request, 'users/login.html')


@require_POST
def logout_view(request):
    """Logout user via POST only to prevent CSRF forced-logout."""
    logout(request)
    return redirect('users:login')


def verify_email(request, token):
    """Verify user's email using verification token."""
    try:
        user = CustomUser.objects.get(email_verification_token=token)
        user.is_email_verified = True
        user.is_active = True
        user.save(update_fields=['is_email_verified', 'is_active'])
        messages.success(request, 'Email verified successfully. You can now sign in.')
    except CustomUser.DoesNotExist:
        messages.error(request, 'Invalid verification link.')
    return redirect('users:login')


def access_denied(request):
    """Safe page for unauthorized access attempts."""
    context = {
        'message': 'You do not have permission to access this page.',
        'redirect_url': reverse('users:login'),
        'redirect_text': 'Go to Login',
    }
    if request.user.is_authenticated:
        context.update({
            'message': 'You do not have sufficient permissions to access this page.',
            'redirect_url': reverse('users:dashboard'),
            'redirect_text': 'Go to Dashboard',
        })
    return render(request, 'users/access_denied.html', context)


@login_required
def dashboard(request):
    """Display role-based dashboard for Student, Faculty, or HOD / Super Admin."""
    if request.user.is_superuser and request.user.role != 'HOD':
        role = 'HOD'
    else:
        role = (request.user.role or 'STUDENT').upper()
    template_name = f'users/dashboard_{role.lower()}.html'
    context = {'user': request.user}

    if role == 'HOD':
        user_qs = CustomUser.objects.all()
        if not request.user.is_superuser and request.user.department_ref_id:
            user_qs = user_qs.filter(
                Q(department_ref=request.user.department_ref)
                | Q(department__iexact=request.user.department_ref.name)
            )
        role_counts = dict(user_qs.values_list('role').annotate(total=Count('id')))
        context.update({
            'faculty_count': role_counts.get('FACULTY', 0),
            'student_count': role_counts.get('STUDENT', 0),
            'quiz_count': Quiz.objects.count(),
            'course_count': Course.objects.filter(is_active=True).count(),
            'department_count': Department.objects.filter(is_active=True).count(),
            'recent_results': (
                Result.objects.select_related('user', 'quiz')
                .only('id', 'score', 'passed', 'completed_at', 'user__username', 'quiz__title')
                .order_by('-completed_at')[:10]
            ),
            'announcements': News.objects.only('id', 'title', 'content', 'created_at', 'is_pinned').order_by('-is_pinned', '-created_at')[:10],
            'recent_logs': AuditLog.objects.select_related('actor').only('id', 'action', 'summary', 'created_at', 'actor__username')[:6],
        })
    elif role == 'FACULTY':
        context.update({
            'created_quizzes': (
                request.user.created_quizzes
                .select_related('course')
                .annotate(question_count=Count('question'))
                .order_by('-created_at')[:10]
            ),
            'teaching_courses': request.user.teaching_courses.select_related('department').filter(is_active=True)[:6],
            'student_results': (
                Result.objects.filter(quiz__creator=request.user)
                .select_related('user', 'quiz')
                .order_by('-completed_at')[:20]
            ),
            'materials': StudyMaterial.objects.filter(uploaded_by=request.user).select_related('course').order_by('-created_at')[:10],
            'announcements': News.objects.only('id', 'title', 'content', 'created_at', 'is_pinned').order_by('-is_pinned', '-created_at')[:10],
        })
    else:
        enrolled_course_ids = list(
            Enrollment.objects.filter(student=request.user, is_active=True).values_list('course_id', flat=True)
        )
        quiz_qs = (
            Quiz.objects.filter(is_published=True)
            .select_related('course')
            .annotate(question_count=Count('question'))
            .order_by('-created_at')
        )
        if enrolled_course_ids:
            quiz_qs = quiz_qs.filter(Q(course_id__in=enrolled_course_ids) | Q(course__isnull=True))

        upcoming_quizzes = list(quiz_qs[:10])
        results_by_quiz = {
            r.quiz_id: r
            for r in Result.objects.filter(user=request.user, quiz__in=upcoming_quizzes).only('id', 'quiz_id', 'score', 'passed')
        }
        for quiz in upcoming_quizzes:
            quiz.user_results = results_by_quiz.get(quiz.id)

        context.update({
            'upcoming_quizzes': upcoming_quizzes,
            'enrolled_courses': enrolled_course_ids,
            'materials': (
                StudyMaterial.objects.only('id', 'title', 'subject', 'created_at', 'file_url', 'external_link')
                .order_by('-created_at')[:10]
            ),
            'user_results': (
                Result.objects.filter(user=request.user)
                .select_related('quiz')
                .only('id', 'score', 'passed', 'completed_at', 'quiz__id', 'quiz__title')
                .order_by('-completed_at')[:10]
            ),
            'announcements': News.objects.only('id', 'title', 'content', 'created_at', 'is_pinned').order_by('-is_pinned', '-created_at')[:10],
        })

    return render(request, template_name, context)


@login_required
def create_faculty(request):
    """Allow HOD or Super Admin to provision a Faculty account."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized')
        return redirect('users:access_denied')

    initial = {}
    if request.user.department_ref_id:
        initial['department_ref'] = request.user.department_ref_id
        initial['department'] = request.user.department_ref.name
    elif request.user.department:
        initial['department'] = request.user.department

    if request.method == 'POST':
        form = FacultyCreationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.role = 'FACULTY'
            user.is_active = True
            user.is_email_verified = False
            dept = _resolve_or_create_department(
                form.cleaned_data.get('department_ref'),
                form.cleaned_data.get('department'),
            )
            if dept:
                user.department_ref = dept
                user.department = dept.name
            user.save()

            log_audit(
                request,
                action='user.faculty_created',
                target_type='CustomUser',
                target_id=user.id,
                summary=f"Created faculty account '{user.username}' ({user.department_display}).",
            )

            sent, err = _send_verification_email(
                request, user, "Faculty Account - Verify your email"
            )
            if sent:
                messages.success(request, 'Faculty account created. Verification email sent.')
            elif err:
                messages.warning(request, f'Faculty account created, but failed to send email: {err}')
            else:
                messages.success(request, 'Faculty account created successfully.')

            return redirect('users:user_list')
    else:
        form = FacultyCreationForm(initial=initial)

    return render(request, 'users/create_faculty.html', {'form': form})


@login_required
def edit_user(request, user_id):
    """Allow HOD or Super Admin to edit faculty and student details cleanly with form validation."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    user_to_edit = get_object_or_404(CustomUser, id=user_id)

    if not can_manage_user(request.user, user_to_edit):
        messages.error(request, 'You do not have permission to edit this user.')
        return redirect('users:user_list')

    if request.method == 'POST':
        form = AdminUserEditForm(
            request.POST,
            instance=user_to_edit,
            allow_hod_role=request.user.is_superuser,
        )
        if form.is_valid():
            updated = form.save(commit=False)
            dept = _resolve_or_create_department(
                form.cleaned_data.get('department_ref'),
                form.cleaned_data.get('department'),
            )
            if dept:
                updated.department_ref = dept
                updated.department = dept.name
            updated.save()
            log_audit(
                request,
                action='user.updated',
                target_type='CustomUser',
                target_id=updated.id,
                summary=f"Updated account '{updated.username}' (role={updated.role}).",
            )
            messages.success(request, f'User "{updated.username}" updated successfully.')
            return redirect('users:user_list')
    else:
        form = AdminUserEditForm(
            instance=user_to_edit,
            allow_hod_role=request.user.is_superuser,
        )

    return render(
        request,
        'users/edit_user.html',
        {'user_to_edit': user_to_edit, 'form': form},
    )


@login_required
def delete_user(request, user_id):
    """Allow HOD or Super Admin to delete faculty and student accounts."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    user_to_delete = get_object_or_404(CustomUser, id=user_id)

    if not can_manage_user(request.user, user_to_delete):
        messages.error(request, 'Cannot delete this account.')
        return redirect('users:user_list')

    if request.method == 'POST':
        username = user_to_delete.username
        user_role = user_to_delete.get_role_display()
        deleted_id = user_to_delete.id
        user_to_delete.delete()
        log_audit(
            request,
            action='user.deleted',
            target_type='CustomUser',
            target_id=deleted_id,
            summary=f"Deleted {user_role} '{username}'.",
        )
        messages.success(request, f'{user_role} "{username}" has been deleted successfully.')
        return redirect('users:user_list')

    return render(request, 'users/delete_user.html', {'user_to_delete': user_to_delete})


@login_required
@require_POST
def toggle_user_status(request, user_id):
    """Allow HOD or Super Admin to activate/deactivate user accounts via POST."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    user_to_toggle = get_object_or_404(CustomUser, id=user_id)

    if not can_manage_user(request.user, user_to_toggle):
        messages.error(request, 'Cannot modify this account status.')
        return redirect('users:user_list')

    user_to_toggle.is_active = not user_to_toggle.is_active
    user_to_toggle.save(update_fields=['is_active'])

    status = "activated" if user_to_toggle.is_active else "deactivated"
    log_audit(
        request,
        action='user.status_toggled',
        target_type='CustomUser',
        target_id=user_to_toggle.id,
        summary=f"{status.capitalize()} user '{user_to_toggle.username}'.",
        metadata={'is_active': user_to_toggle.is_active},
    )
    messages.success(request, f'User "{user_to_toggle.username}" has been {status}.')
    return redirect('users:user_list')


@login_required
@require_POST
def reset_user_password(request, user_id):
    """Allow HOD or Super Admin to reset a user's password to the temporary default."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    target_user = get_object_or_404(CustomUser, id=user_id)
    if target_user.id == request.user.id or not can_manage_user(request.user, target_user):
        messages.error(request, 'Cannot reset password for this account.')
        return redirect('users:user_list')

    target_user.set_password(ForcedPasswordSetForm.TEMP_RESET_PASSWORD)
    target_user.must_change_password = True
    target_user.save(update_fields=['password', 'must_change_password'])

    log_audit(
        request,
        action='user.password_reset_by_hod',
        target_type='CustomUser',
        target_id=target_user.id,
        summary=f"Reset password for '{target_user.username}' to temporary default and required update on next login.",
    )
    messages.success(
        request,
        f'Password for "{target_user.username}" was reset to {ForcedPasswordSetForm.TEMP_RESET_PASSWORD}. They will be required to update it on their next login.',
    )

    next_url = request.POST.get('next')
    if next_url and next_url.startswith('/') and not next_url.startswith('//'):
        return HttpResponseRedirect(next_url)
    return redirect('users:user_list')


@login_required
def user_list(request):
    """Paginated, filterable directory of campus users for HOD and Super Admin."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    scope_qs = CustomUser.objects.select_related('department_ref').order_by('role', 'username')
    if not request.user.is_superuser:
        scope_qs = scope_qs.exclude(role='HOD').exclude(is_superuser=True)
        if request.user.department_ref_id:
            scope_qs = scope_qs.filter(
                Q(department_ref=request.user.department_ref)
                | Q(department__iexact=request.user.department_ref.name)
            )
        elif request.user.department:
            scope_qs = scope_qs.filter(department__iexact=request.user.department)

    qs = scope_qs
    query = (request.GET.get('q') or '').strip()
    role_filter = (request.GET.get('role') or '').strip().upper()
    dept_filter = (request.GET.get('dept') or '').strip()
    status_filter = (request.GET.get('status') or '').strip().lower()

    if query:
        qs = qs.filter(
            Q(username__icontains=query)
            | Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(enrollment_number__icontains=query)
        )
    if role_filter in ('FACULTY', 'STUDENT', 'HOD'):
        qs = qs.filter(role=role_filter)
    if dept_filter.isdigit():
        qs = qs.filter(department_ref_id=int(dept_filter))
    if status_filter == 'active':
        qs = qs.filter(is_active=True)
    elif status_filter == 'inactive':
        qs = qs.filter(is_active=False)

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    role_counts = dict(
        scope_qs.exclude(role='HOD')
        .values_list('role')
        .annotate(total=Count('id'))
    )

    context = {
        'page_obj': page_obj,
        'users_list': page_obj.object_list,
        'departments': Department.objects.filter(is_active=True).only('id', 'code', 'name'),
        'faculty_count': role_counts.get('FACULTY', 0),
        'student_count': role_counts.get('STUDENT', 0),
        'q': query,
        'role_filter': role_filter,
        'dept_filter': dept_filter,
        'status_filter': status_filter,
    }
    return render(request, 'users/user_list.html', context)


@login_required
def department_list(request):
    """List university departments with member and course counts."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    departments = Department.objects.annotate(
        member_count=Count('members', distinct=True),
        course_count=Count('courses', distinct=True),
    ).order_by('code')
    return render(request, 'users/department_list.html', {'departments': departments})


@login_required
def department_create(request):
    """Create a new university department."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    if request.method == 'POST':
        form = DepartmentForm(request.POST)
        if form.is_valid():
            dept = form.save()
            log_audit(
                request,
                action='department.created',
                target_type='Department',
                target_id=dept.id,
                summary=f"Created department {dept.code} — {dept.name}.",
            )
            messages.success(request, f'Department "{dept.name}" created.')
            return redirect('users:department_list')
    else:
        form = DepartmentForm()
    return render(request, 'users/department_form.html', {'form': form, 'is_edit': False})


@login_required
def department_edit(request, dept_id):
    """Edit an existing university department."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    dept = get_object_or_404(Department, pk=dept_id)
    if request.method == 'POST':
        form = DepartmentForm(request.POST, instance=dept)
        if form.is_valid():
            dept = form.save()
            log_audit(
                request,
                action='department.updated',
                target_type='Department',
                target_id=dept.id,
                summary=f"Updated department {dept.code} — {dept.name}.",
            )
            messages.success(request, f'Department "{dept.name}" updated.')
            return redirect('users:department_list')
    else:
        form = DepartmentForm(instance=dept)
    return render(request, 'users/department_form.html', {'form': form, 'department': dept, 'is_edit': True})


@login_required
def audit_log_list(request):
    """View system audit trail (HOD and Super Admin)."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')

    logs = AuditLog.objects.select_related('actor', 'actor__department_ref')
    if not request.user.is_superuser:
        if request.user.department_ref_id:
            logs = logs.filter(
                Q(actor__department_ref=request.user.department_ref) | Q(actor=request.user)
            )
        elif request.user.department:
            logs = logs.filter(
                Q(actor__department__iexact=request.user.department) | Q(actor=request.user)
            )
    action_filter = (request.GET.get('action') or '').strip()
    query = (request.GET.get('q') or '').strip()
    if action_filter:
        logs = logs.filter(action=action_filter)
    if query:
        logs = logs.filter(
            Q(summary__icontains=query)
            | Q(actor__username__icontains=query)
            | Q(action__icontains=query)
        )

    paginator = Paginator(logs, 30)
    page_obj = paginator.get_page(request.GET.get('page'))
    distinct_actions = AuditLog.objects.values_list('action', flat=True).distinct().order_by('action')

    return render(
        request,
        'users/audit_log_list.html',
        {
            'page_obj': page_obj,
            'logs': page_obj.object_list,
            'distinct_actions': distinct_actions,
            'action_filter': action_filter,
            'q': query,
        },
    )


@login_required
def profile(request):
    """Display user profile."""
    return render(request, 'users/profile.html', {'user': request.user})


@login_required
def edit_profile(request):
    """Allow users to edit their profile."""
    if request.method == 'POST':
        form = UserProfileForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile updated successfully!')
            return redirect('users:profile')
    else:
        form = UserProfileForm(instance=request.user)

    return render(request, 'users/edit_profile.html', {'form': form})


@login_required
@never_cache
def force_password_update(request):
    """One-time password update required right after an HOD password reset."""
    if not getattr(request.user, 'must_change_password', False):
        messages.error(request, 'Password update is only allowed after an HOD resets your password.')
        return redirect('users:dashboard')

    if request.method == 'POST':
        form = ForcedPasswordSetForm(user=request.user, data=request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.must_change_password = False
            user.save(update_fields=['password', 'must_change_password'])
            update_session_auth_hash(request, user)
            log_audit(
                request,
                action='user.forced_password_updated',
                target_type='CustomUser',
                target_id=user.id,
                summary=f"User '{user.username}' completed forced password update after HOD reset.",
            )
            messages.success(request, 'Your password has been updated. Self-service password resets remain locked until an HOD resets it again.')
            return redirect('users:dashboard')
    else:
        form = ForcedPasswordSetForm(user=request.user)

    return render(request, 'users/force_password_update.html', {'form': form})


@login_required
def change_password(request):
    """Allow HOD/Super Admin to update password; lock other users unless HOD reset was issued."""
    if getattr(request.user, 'must_change_password', False):
        return redirect('users:force_password_update')
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Password changes are restricted. Ask your HOD to reset your password if needed.')
        return redirect('users:profile')

    if request.method == 'POST':
        form = CustomPasswordChangeForm(user=request.user, data=request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)
            log_audit(
                request,
                action='user.password_changed',
                target_type='CustomUser',
                target_id=user.id,
                summary=f"User '{user.username}' changed password.",
            )
            messages.success(request, 'Password changed successfully!')
            return redirect('users:profile')
    else:
        form = CustomPasswordChangeForm(user=request.user)

    return render(request, 'users/change_password.html', {'form': form})


@login_required
@require_POST
def delete_profile_picture(request):
    """Allow users to delete their profile picture via POST."""
    if request.user.profile_picture:
        request.user.profile_picture.delete()
        request.user.save(update_fields=['profile_picture'])
        messages.success(request, 'Profile picture removed successfully.')
    return redirect('users:edit_profile')
