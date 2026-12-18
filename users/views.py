from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.conf import settings
from django.shortcuts import get_object_or_404
from django.http import HttpResponseRedirect, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from django.core.mail import EmailMultiAlternatives
from django.db.models import Count, Q
from django.template.loader import render_to_string
from django.utils.html import strip_tags

from .forms import CustomUserCreationForm, UserProfileForm, CustomPasswordChangeForm
from .models import CustomUser
from exams.models import Result, Quiz
from materials.models import News

import logging
import threading
import uuid

logger = logging.getLogger(__name__)



def home(request):
    """
    Redirect users to dashboard if authenticated, otherwise to login.
    """
    if request.user.is_authenticated:
        return redirect('users:dashboard')
    return redirect('users:login')


def landing(request):
    """
    Render the public SaaS-style landing page for College Exam Portal.
    """
    return render(request, 'users/landing.html')


@never_cache
@require_http_methods(["GET", "HEAD"])
def ping(request):
    """
    Lightweight health/uptime endpoint for UptimeRobot keep-alive checks.
    """
    return JsonResponse({"status": "ok"})

def _is_smtp_configured():
    """Return True when an email backend is usable without placeholder SMTP credentials."""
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
    """Deliver verification email off the request thread so SMTP latency never blocks signup."""
    try:
        email.send(fail_silently=True)
    except Exception:
        logger.warning("Background verification email send failed", exc_info=True)


def _send_verification_email(request, user, subject):
    """Send verification email if configured; returns (sent: bool, error: Exception | None)."""
    if not _is_smtp_configured():
        return False, None

    try:
        verify_url = request.build_absolute_uri(
            reverse('users:verify_email', args=[str(user.email_verification_token)])
        )
        html_content = render_to_string('users/verify_email.html', {
            'username': user.username,
            'verify_url': verify_url,
        })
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


def register(request):
    """
    Handle user registration and allow immediate login.
    """
    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            # Keep newly registered users active so failed/unconfigured SMTP never blocks login
            user.is_active = True
            user.save()

            sent, _ = _send_verification_email(
                request, user, "Verify your email - College Exam Portal"
            )
            if sent:
                messages.success(
                    request,
                    'Registration successful 🎉. You can now log in. A verification link has also been sent to your email.',
                )
            else:
                messages.success(request, 'Registration successful 🎉. You can now log in.')

            return redirect('users:login')
    else:
        form = CustomUserCreationForm()

    return render(request, 'users/register.html', {'form': form})


def login_view(request):
    """
    Handle user login with username or email.
    """
    next_url = request.GET.get('next')
    if request.method == 'GET' and next_url and not request.user.is_authenticated:
        messages.error(request, 'You must be logged in to access that page.')

    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        password = request.POST.get('password') or ''

        if not username or not password:
            messages.error(request, 'Please enter both username/email and password.')
            return render(request, 'users/login.html')

        user = authenticate(request, username=username, password=password)

        # Rescue accounts left inactive by earlier unverified-signup flow when password is valid
        if user is None:
            candidates = CustomUser.objects.filter(
                Q(username__iexact=username) | Q(email__iexact=username)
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
            login(request, user)
            messages.success(request, f'Welcome back, {user.username}!')

            redirect_to = request.POST.get('next') or request.GET.get('next')
            if redirect_to and redirect_to.startswith('/') and not redirect_to.startswith('//'):
                return HttpResponseRedirect(redirect_to)

            return redirect('users:dashboard')

        messages.error(request, 'Invalid username/email or password.')

    return render(request, 'users/login.html')


def logout_view(request):
    """
    Logout user and redirect to login page.
    """
    logout(request)
    return redirect('users:login')


def verify_email(request, token):
    """
    Verify user's email using token.
    """
    try:
        user = CustomUser.objects.get(email_verification_token=token)
        user.is_email_verified = True
        user.is_active = True
        user.save()
        messages.success(request, 'Email verified successfully. You can now login.')
    except CustomUser.DoesNotExist:
        messages.error(request, 'Invalid verification link.')
    return redirect('users:login')

def access_denied(request):
    """
    Safe page for unauthorized access attempts.
    """
    # Add context for better user experience
    context = {
        'message': 'You do not have permission to access this page.',
        'redirect_url': reverse('users:login'),
        'redirect_text': 'Go to Login'
    }
    
    # If user is authenticated but doesn't have permission
    if request.user.is_authenticated:
        context.update({
            'message': 'You do not have sufficient permissions to access this page.',
            'redirect_url': reverse('users:dashboard'),
            'redirect_text': 'Go to Dashboard'
        })
    
    return render(request, 'users/access_denied.html', context)

@login_required
def dashboard(request):
    """
    Display dashboard based on user role.
    """
    role = (request.user.role or 'STUDENT').upper()
    template_name = f'users/dashboard_{role.lower()}.html'
    context = {'user': request.user}

    if role == 'HOD':
        role_counts = dict(
            CustomUser.objects.values_list('role').annotate(total=Count('id'))
        )
        context.update({
            'faculty_count': role_counts.get('FACULTY', 0),
            'student_count': role_counts.get('STUDENT', 0),
            'quiz_count': Quiz.objects.count(),
            'recent_results': Result.objects.select_related('user', 'quiz').order_by('-completed_at')[:10],
            'announcements': News.objects.order_by('-created_at')[:10],
        })
    elif role == 'FACULTY':
        from materials.models import StudyMaterial
        context.update({
            'created_quizzes': request.user.created_quizzes.annotate(question_count=Count('question')).order_by('-created_at')[:10],
            'student_results': Result.objects.filter(quiz__creator=request.user).select_related('user', 'quiz').order_by('-completed_at')[:20],
            'materials': StudyMaterial.objects.filter(uploaded_by=request.user).order_by('-created_at')[:10],
            'announcements': News.objects.order_by('-created_at')[:10],
        })
    elif role == 'STUDENT':
        from materials.models import StudyMaterial

        upcoming_quizzes = list(
            Quiz.objects.annotate(question_count=Count('question')).order_by('-created_at')[:10]
        )
        results_by_quiz = {
            r.quiz_id: r
            for r in Result.objects.filter(user=request.user, quiz__in=upcoming_quizzes)
        }
        for quiz in upcoming_quizzes:
            quiz.user_results = results_by_quiz.get(quiz.id)

        context.update({
            'upcoming_quizzes': upcoming_quizzes,
            'materials': StudyMaterial.objects.order_by('-created_at')[:10],
            'user_results': Result.objects.filter(user=request.user).select_related('quiz').order_by('-completed_at')[:10],
            'announcements': News.objects.order_by('-created_at')[:10],
        })

    return render(request, template_name, context)



# new view for HOD to create faculty
@login_required
def create_faculty(request):
    """
    Allow HOD to create a Faculty account with email verification.
    """
    if request.user.role != 'HOD':
        messages.error(request, 'Unauthorized')
        return redirect('users:access_denied')
    
    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.role = 'FACULTY'
            user.is_active = True
            user.is_email_verified = False
            user.save()

            sent, err = _send_verification_email(
                request, user, "Faculty Account - Verify your email"
            )
            if sent:
                messages.success(request, 'Faculty account created. Verification email sent ✅.')
            elif err:
                messages.warning(request, f'Faculty account created, but failed to send email: {err}')
            else:
                messages.success(request, 'Faculty account created successfully.')

            return redirect('users:user_list')
    else:
        form = CustomUserCreationForm(initial={'role': 'FACULTY'})

    return render(request, 'users/create_faculty.html', {'form': form})



@login_required
def edit_user(request, user_id):
    """
    Allow HOD to edit faculty and student details.
    """
    if request.user.role != 'HOD':
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')
    
    user_to_edit = get_object_or_404(CustomUser, id=user_id)
    
    # Prevent HOD from editing other HODs
    if user_to_edit.role == 'HOD':
        messages.error(request, 'Cannot edit HOD accounts.')
        return redirect('users:user_list')
    
    if request.method == 'POST':
        # Update user details
        user_to_edit.username = request.POST.get('username')
        user_to_edit.email = request.POST.get('email')
        user_to_edit.first_name = request.POST.get('first_name', '')
        user_to_edit.last_name = request.POST.get('last_name', '')
        user_to_edit.department = request.POST.get('department')
        
        # Only allow role change between FACULTY and STUDENT
        new_role = request.POST.get('role')
        if new_role in ['FACULTY', 'STUDENT']:
            user_to_edit.role = new_role
        
        try:
            user_to_edit.save()
            messages.success(request, f'User "{user_to_edit.username}" updated successfully.')
            return redirect('users:user_list')
        except Exception as e:
            messages.error(request, f'Error updating user: {str(e)}')
    
    context = {
        'user_to_edit': user_to_edit,
    }
    return render(request, 'users/edit_user.html', context)

@login_required
def delete_user(request, user_id):
    """
    Allow HOD to delete faculty and student accounts.
    """
    if request.user.role != 'HOD':
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')
    
    user_to_delete = get_object_or_404(CustomUser, id=user_id)
    
    # Prevent HOD from deleting other HODs or themselves
    if user_to_delete.role == 'HOD' or user_to_delete == request.user:
        messages.error(request, 'Cannot delete HOD accounts.')
        return redirect('users:user_list')
    
    if request.method == 'POST':
        username = user_to_delete.username
        user_role = user_to_delete.get_role_display()
        user_to_delete.delete()
        messages.success(request, f'{user_role} "{username}" has been deleted successfully.')
        return redirect('users:user_list')
    
    context = {
        'user_to_delete': user_to_delete,
    }
    return render(request, 'users/delete_user.html', context)

@login_required
def toggle_user_status(request, user_id):
    """
    Allow HOD to activate/deactivate user accounts.
    """
    if request.user.role != 'HOD':
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')
    
    user_to_toggle = get_object_or_404(CustomUser, id=user_id)
    
    # Prevent HOD from deactivating other HODs
    if user_to_toggle.role == 'HOD':
        messages.error(request, 'Cannot modify HOD account status.')
        return redirect('users:user_list')
    
    user_to_toggle.is_active = not user_to_toggle.is_active
    user_to_toggle.save()
    
    status = "activated" if user_to_toggle.is_active else "deactivated"
    messages.success(request, f'User "{user_to_toggle.username}" has been {status}.')
    
    return redirect('users:user_list')





@login_required
def user_list(request):
    """
    View for HOD to see lists of students and faculty.
    """
    if request.user.role != 'HOD':
        messages.error(request, 'Unauthorized access.')
        return redirect('users:access_denied')
    
    faculty_list = CustomUser.objects.filter(role='FACULTY').order_by('username')
    student_list = CustomUser.objects.filter(role='STUDENT').order_by('username')
    
    context = {
        'faculty_list': faculty_list,
        'student_list': student_list,
    }
    
    return render(request, 'users/user_list.html', context)

@login_required
def profile(request):
    """Display user profile"""
    return render(request, 'users/profile.html', {'user': request.user})

@login_required
def edit_profile(request):
    """Allow users to edit their profile"""
    if request.method == 'POST':
        form = UserProfileForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile updated successfully! 🎉')
            return redirect('users:profile')
    else:
        form = UserProfileForm(instance=request.user)
    
    return render(request, 'users/edit_profile.html', {'form': form})

@login_required
def change_password(request):
    """Allow users to change their password"""
    if request.method == 'POST':
        form = CustomPasswordChangeForm(user=request.user, data=request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)  # Keep user logged in
            messages.success(request, 'Password changed successfully! 🔒')
            return redirect('users:profile')
    else:
        form = CustomPasswordChangeForm(user=request.user)
    
    return render(request, 'users/change_password.html', {'form': form})

@login_required
def delete_profile_picture(request):
    """Allow users to delete their profile picture"""
    if request.method == 'POST':
        if request.user.profile_picture:
            request.user.profile_picture.delete()
            request.user.save()
            messages.success(request, 'Profile picture removed successfully.')
        return redirect('users:edit_profile')
    return redirect('users:profile')
