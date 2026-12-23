import csv
from datetime import timedelta
import json
import random

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, F, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from users.models import CustomUser
from users.utils import get_client_ip, is_faculty_or_above, is_hod_or_admin, log_audit, same_department

from .forms import CourseForm, QuizForm
from .models import AttemptAnswer, Course, Enrollment, Question, Quiz, QuizAttempt, Result


def _csv_safe(value):
    """Prevent spreadsheet formula injection in exported CSV cells."""
    text = '' if value is None else str(value)
    if text and text[0] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + text
    return text


def _extract_questions_from_post(post_data):
    """Extract ordered question dicts submitted from the dynamic quiz builder form."""
    indexed = []
    for key in post_data.keys():
        if key.startswith('questions-') and key.endswith('-text'):
            parts = key.split('-')
            if len(parts) == 3 and parts[1].isdigit():
                indexed.append((int(parts[1]), parts[1]))
    indexed.sort(key=lambda item: item[0])

    questions = []
    for _, index in indexed:
        text = (post_data.get(f'questions-{index}-text') or '').strip()
        option_1 = (post_data.get(f'questions-{index}-option_1') or '').strip()
        option_2 = (post_data.get(f'questions-{index}-option_2') or '').strip()
        option_3 = (post_data.get(f'questions-{index}-option_3') or '').strip()
        option_4 = (post_data.get(f'questions-{index}-option_4') or '').strip()
        correct_answer = post_data.get(f'questions-{index}-correct_answer')
        marks_raw = post_data.get(f'questions-{index}-marks', '1')
        try:
            correct_int = int(correct_answer)
            marks_int = max(1, int(marks_raw))
        except (TypeError, ValueError):
            continue

        if all([text, option_1, option_2, option_3, option_4]) and correct_int in (1, 2, 3, 4):
            questions.append({
                'text': text,
                'option_1': option_1,
                'option_2': option_2,
                'option_3': option_3,
                'option_4': option_4,
                'correct_answer': correct_int,
                'marks': marks_int,
            })
    return questions


def _student_can_access_quiz(user, quiz):
    if user.is_superuser or user.role in ('HOD', 'FACULTY'):
        return True
    if not quiz.is_published:
        return False
    if quiz.course_id:
        has_enrollments = Enrollment.objects.filter(course_id=quiz.course_id, is_active=True).exists()
        if has_enrollments:
            return Enrollment.objects.filter(
                course_id=quiz.course_id, student=user, is_active=True
            ).exists()
    return True


def _can_manage_quiz(user, quiz):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user.role == 'HOD':
        if quiz.course_id and user.department_ref_id:
            return quiz.course.department_id == user.department_ref_id
        return same_department(user, quiz.creator)
    return quiz.creator_id == user.id


def _scoped_results_queryset(user):
    qs = Result.objects.select_related(
        'user', 'user__department_ref', 'quiz', 'quiz__course', 'quiz__creator', 'attempt'
    )
    if user.is_superuser:
        return qs
    if user.role == 'HOD':
        if user.department_ref_id:
            return qs.filter(
                Q(quiz__course__department_id=user.department_ref_id)
                | Q(user__department_ref_id=user.department_ref_id)
            )
        if user.department:
            return qs.filter(user__department__iexact=user.department)
        return qs
    if user.role == 'FACULTY':
        return qs.filter(Q(quiz__creator=user) | Q(quiz__course__faculty=user)).distinct()
    return qs.filter(user=user)


@login_required
def quiz_list(request):
    base_qs = (
        Quiz.objects.select_related('creator', 'course', 'course__department')
        .annotate(question_count=Count('question'))
        .order_by('-created_at')
    )

    query = (request.GET.get('q') or '').strip()
    course_filter = (request.GET.get('course') or '').strip()

    if query:
        base_qs = base_qs.filter(Q(title__icontains=query) | Q(description__icontains=query))
    if course_filter.isdigit():
        base_qs = base_qs.filter(course_id=int(course_filter))

    if request.user.role == 'STUDENT' and not request.user.is_superuser:
        enrolled_course_ids = list(
            Enrollment.objects.filter(student=request.user, is_active=True).values_list('course_id', flat=True)
        )
        base_qs = base_qs.filter(is_published=True)
        if enrolled_course_ids:
            base_qs = base_qs.filter(Q(course_id__in=enrolled_course_ids) | Q(course__isnull=True))
        quizzes = list(base_qs)
        results_by_quiz = {
            r.quiz_id: r
            for r in Result.objects.filter(user=request.user, quiz__in=quizzes)
        }
        for quiz in quizzes:
            quiz.user_results = results_by_quiz.get(quiz.id)
    else:
        quizzes = list(base_qs)

    return render(
        request,
        'exams/quiz_list.html',
        {
            'quizzes': quizzes,
            'courses': Course.objects.filter(is_active=True).select_related('department'),
            'q': query,
            'course_filter': course_filter,
        },
    )


@login_required
def quiz_create(request):
    if not is_faculty_or_above(request.user):
        messages.error(request, 'Students cannot create quizzes.')
        return redirect('exams:quiz_list')

    if request.method == 'POST':
        form = QuizForm(request.POST)
        questions_data = _extract_questions_from_post(request.POST)
        if form.is_valid():
            if not questions_data:
                messages.error(request, 'Please add at least one complete question to the quiz.')
            else:
                with transaction.atomic():
                    quiz = form.save(commit=False)
                    quiz.creator = request.user
                    quiz.save()
                    quiz.assigned_faculty.add(request.user)
                    Question.objects.bulk_create([
                        Question(quiz=quiz, **item) for item in questions_data
                    ])
                log_audit(
                    request,
                    action='quiz.created',
                    target_type='Quiz',
                    target_id=quiz.id,
                    summary=f"Created quiz '{quiz.title}' with {len(questions_data)} questions.",
                )
                messages.success(request, f'Quiz created successfully with {len(questions_data)} questions!')
                return redirect('exams:quiz_list')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = QuizForm()

    return render(request, 'exams/quiz_create.html', {'form': form})


@login_required
def quiz_detail(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related('creator', 'course'), pk=quiz_id)
    if not _student_can_access_quiz(request.user, quiz):
        messages.error(request, 'You do not have access to this quiz.')
        return redirect('exams:quiz_list')

    if request.user.role == 'STUDENT' and not request.user.is_superuser:
        quiz.user_results = Result.objects.filter(user=request.user, quiz=quiz).first()
    else:
        quiz.attempt_count = Result.objects.filter(quiz=quiz).count()

    questions = list(quiz.question_set.order_by('id'))
    return render(request, 'exams/quiz_detail.html', {'quiz': quiz, 'questions': questions})


@login_required
def quiz_attempt(request, quiz_id):
    quiz = get_object_or_404(Quiz.objects.select_related('course'), id=quiz_id)

    if not _student_can_access_quiz(request.user, quiz):
        messages.error(request, 'You are not eligible to access this quiz.')
        return redirect('exams:quiz_list')

    is_student = request.user.role == 'STUDENT' and not request.user.is_superuser
    if is_student:
        existing_result = Result.objects.filter(user=request.user, quiz=quiz).first()
        if existing_result:
            messages.warning(request, 'You have already taken this quiz and cannot retake it.')
            return redirect('exams:quiz_result', result_id=existing_result.id)

        if not quiz.is_available_for_attempt():
            status = quiz.availability_status
            if status == 'scheduled':
                messages.warning(request, 'This quiz is scheduled for a future time window.')
            elif status == 'closed':
                messages.error(request, 'This quiz window has closed.')
            else:
                messages.error(request, 'This quiz is not currently published.')
            return redirect('exams:quiz_detail', quiz_id=quiz.id)

    now = timezone.now()
    attempt, created = QuizAttempt.objects.get_or_create(
        user=request.user,
        quiz=quiz,
        defaults={
            'expires_at': now + timedelta(minutes=max(1, quiz.duration)),
            'ip_address': get_client_ip(request),
        },
    )
    if not created and attempt.status != 'in_progress':
        existing_result = Result.objects.filter(user=request.user, quiz=quiz).first()
        if existing_result:
            return redirect('exams:quiz_result', result_id=existing_result.id)

    if request.method == 'POST':
        with transaction.atomic():
            if is_student:
                existing_result = Result.objects.filter(user=request.user, quiz=quiz).first()
                if existing_result:
                    messages.error(request, 'Quiz submission failed: You have already completed this quiz.')
                    return redirect('exams:quiz_result', result_id=existing_result.id)

            submission_reason = request.POST.get('submission_reason', 'manual')
            if submission_reason not in ('manual', 'time_up', 'tab_switch_violation'):
                submission_reason = 'manual'

            # Enforce server-side deadline (15s network grace window)
            if timezone.now() > attempt.expires_at + timedelta(seconds=15):
                submission_reason = 'time_up'

            security_data = request.POST.get('security_data', '{}')
            try:
                parsed_sec = json.loads(security_data) if security_data else {}
                client_switches = max(0, int(parsed_sec.get('tab_switches', 0)))
            except (TypeError, ValueError, json.JSONDecodeError):
                client_switches = 0

            # Never let client tampering lower the server-recorded violation count
            effective_switches = max(attempt.tab_switch_count, client_switches)
            if effective_switches >= quiz.max_tab_switches:
                submission_reason = 'tab_switch_violation'

            questions = list(quiz.question_set.all())
            score = 0
            total_marks = 0
            answer_records = []

            for question in questions:
                total_marks += question.marks
                raw_selected = request.POST.get(f'q{question.id}')
                try:
                    selected_opt = int(raw_selected) if raw_selected else None
                except (TypeError, ValueError):
                    selected_opt = None
                if selected_opt not in (1, 2, 3, 4):
                    selected_opt = None

                is_correct = selected_opt == question.correct_answer
                awarded = question.marks if is_correct else 0
                if is_correct:
                    score += awarded

                answer_records.append(
                    AttemptAnswer(
                        attempt=attempt,
                        question=question,
                        selected_option=selected_opt,
                        is_correct=is_correct,
                        marks_awarded=awarded,
                    )
                )

            AttemptAnswer.objects.filter(attempt=attempt).delete()
            AttemptAnswer.objects.bulk_create(answer_records)

            percentage = round((score / total_marks) * 100) if total_marks > 0 else 0
            passed = percentage >= quiz.passing_score

            status_map = {
                'manual': 'submitted',
                'time_up': 'timed_out',
                'tab_switch_violation': 'violation',
            }
            attempt.status = status_map[submission_reason]
            attempt.submitted_at = timezone.now()
            attempt.tab_switch_count = max(0, effective_switches)
            attempt.security_violations = security_data
            attempt.save(
                update_fields=['status', 'submitted_at', 'tab_switch_count', 'security_violations']
            )

            result, _ = Result.objects.update_or_create(
                user=request.user,
                quiz=quiz,
                defaults={
                    'attempt': attempt,
                    'score': percentage,
                    'passed': passed,
                    'submission_reason': submission_reason,
                    'security_violations': security_data,
                },
            )

        if submission_reason == 'tab_switch_violation':
            messages.warning(request, 'Quiz was auto-submitted due to tab switching violation.')
        elif submission_reason == 'time_up':
            messages.info(request, 'Quiz was auto-submitted as time expired.')
        else:
            messages.success(request, 'Quiz submitted successfully!')

        return redirect('exams:quiz_result', result_id=result.id)

    questions = list(quiz.question_set.all())
    if quiz.shuffle_questions and len(questions) > 1:
        rng = random.Random(f"{attempt.id}:{request.user.id}")
        rng.shuffle(questions)

    remaining_seconds = attempt.remaining_seconds()
    return render(
        request,
        'exams/quiz_attempt.html',
        {
            'quiz': quiz,
            'attempt': attempt,
            'questions': questions,
            'remaining_seconds': remaining_seconds,
        },
    )


@login_required
@require_POST
def record_tab_violation(request, quiz_id):
    """Server-side atomic tab-switch counter for active exam attempts."""
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    attempt = QuizAttempt.objects.filter(
        user=request.user, quiz=quiz, status='in_progress'
    ).first()
    if not attempt:
        return JsonResponse({'ok': False, 'auto_submit': False}, status=404)

    QuizAttempt.objects.filter(pk=attempt.pk, status='in_progress').update(
        tab_switch_count=F('tab_switch_count') + 1
    )
    attempt.refresh_from_db(fields=['tab_switch_count'])
    auto_submit = attempt.tab_switch_count >= quiz.max_tab_switches
    return JsonResponse({
        'ok': True,
        'tab_switch_count': attempt.tab_switch_count,
        'max_tab_switches': quiz.max_tab_switches,
        'auto_submit': auto_submit,
    })


@login_required
def quiz_result(request, result_id):
    result = get_object_or_404(
        Result.objects.select_related('user', 'quiz', 'quiz__course', 'attempt'),
        pk=result_id,
    )
    can_view = (
        result.user_id == request.user.id
        or _can_manage_quiz(request.user, result.quiz)
    )
    if not can_view:
        messages.error(request, 'You do not have permission to view this result.')
        return redirect('users:access_denied')

    window_closed = result.quiz.ends_at is None or timezone.now() >= result.quiz.ends_at
    show_breakdown = is_faculty_or_above(request.user) or (
        result.quiz.show_answers_after_submit and window_closed
    )
    answer_rows = []
    if show_breakdown and result.attempt_id:
        answer_rows = list(
            AttemptAnswer.objects.filter(attempt_id=result.attempt_id)
            .select_related('question')
            .order_by('question_id')
        )

    return render(
        request,
        'exams/quiz_result.html',
        {
            'result': result,
            'show_breakdown': show_breakdown,
            'answer_rows': answer_rows,
        },
    )


@login_required
def result_list(request):
    """Role-scoped results analytics & gradebook list."""
    qs = _scoped_results_queryset(request.user).order_by('-completed_at')

    quiz_filter = (request.GET.get('quiz') or '').strip()
    status_filter = (request.GET.get('status') or '').strip().lower()
    query = (request.GET.get('q') or '').strip()

    if quiz_filter.isdigit():
        qs = qs.filter(quiz_id=int(quiz_filter))
    if status_filter == 'passed':
        qs = qs.filter(passed=True)
    elif status_filter == 'failed':
        qs = qs.filter(passed=False)
    if query:
        qs = qs.filter(
            Q(user__username__icontains=query)
            | Q(user__enrollment_number__icontains=query)
            | Q(quiz__title__icontains=query)
        )

    stats = qs.aggregate(
        total_count=Count('id'),
        passed_count=Count('id', filter=Q(passed=True)),
        avg_score=Avg('score'),
    )
    total_count = stats['total_count'] or 0
    passed_count = stats['passed_count'] or 0
    avg_score = round(stats['avg_score'] or 0, 1)
    pass_rate = round((passed_count / total_count) * 100, 1) if total_count else 0

    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    available_quizzes = Quiz.objects.all().order_by('title')
    if request.user.role == 'FACULTY' and not request.user.is_superuser:
        available_quizzes = available_quizzes.filter(Q(creator=request.user) | Q(course__faculty=request.user)).distinct()

    return render(
        request,
        'exams/result_list.html',
        {
            'page_obj': page_obj,
            'results': page_obj.object_list,
            'available_quizzes': available_quizzes,
            'total_count': total_count,
            'passed_count': passed_count,
            'avg_score': avg_score,
            'pass_rate': pass_rate,
            'quiz_filter': quiz_filter,
            'status_filter': status_filter,
            'q': query,
            'can_export': is_faculty_or_above(request.user),
            'can_reset': is_hod_or_admin(request.user),
        },
    )


@login_required
def export_results_csv(request):
    """Export filtered gradebook results to CSV for Faculty and HODs."""
    if not is_faculty_or_above(request.user):
        messages.error(request, 'Only faculty or HODs can export gradebooks.')
        return redirect('users:access_denied')

    qs = _scoped_results_queryset(request.user).order_by('quiz__title', 'user__username')
    quiz_filter = (request.GET.get('quiz') or '').strip()
    if quiz_filter.isdigit():
        qs = qs.filter(quiz_id=int(quiz_filter))

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="exam_results.csv"'
    writer = csv.writer(response)
    writer.writerow([
        'Student',
        'Enrollment Number',
        'Email',
        'Department',
        'Quiz',
        'Course',
        'Score (%)',
        'Status',
        'Submission Reason',
        'Tab Switches',
        'Completed At',
    ])

    for res in qs:
        writer.writerow([
            _csv_safe(res.user.username),
            _csv_safe(res.user.enrollment_number or ''),
            _csv_safe(res.user.email),
            _csv_safe(res.user.department_display),
            _csv_safe(res.quiz.title),
            _csv_safe(res.quiz.course.code if res.quiz.course else 'General'),
            res.score,
            'Passed' if res.passed else 'Failed',
            _csv_safe(res.get_submission_reason_display()),
            res.attempt.tab_switch_count if res.attempt else 0,
            res.completed_at.strftime('%Y-%m-%d %H:%M'),
        ])

    log_audit(
        request,
        action='results.exported_csv',
        target_type='Result',
        summary=f"Exported CSV gradebook ({qs.count()} rows).",
    )
    return response


@login_required
@require_POST
def reset_attempt(request, result_id):
    """Allow HOD or Super Admin to reset a student's attempt with an audit trail."""
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Only HOD or Super Admin can reset exam attempts.')
        return redirect('users:access_denied')

    result = get_object_or_404(
        Result.objects.select_related('user', 'user__department_ref', 'quiz', 'quiz__course', 'quiz__creator', 'attempt'),
        pk=result_id,
    )
    if not request.user.is_superuser and not same_department(request.user, result.user) and not _can_manage_quiz(request.user, result.quiz):
        messages.error(request, 'You can only reset attempts within your department.')
        return redirect('users:access_denied')
    student_name = result.user.username
    quiz_title = result.quiz.title
    with transaction.atomic():
        attempt = result.attempt
        result.delete()
        if attempt:
            attempt.delete()
        else:
            QuizAttempt.objects.filter(user=result.user, quiz=result.quiz).delete()

    log_audit(
        request,
        action='result.reset',
        target_type='Quiz',
        target_id=result.quiz_id,
        summary=f"Reset attempt for '{student_name}' on '{quiz_title}'.",
    )
    messages.success(request, f'Attempt reset for {student_name} on "{quiz_title}".')
    return redirect('exams:results')


@login_required
def quiz_edit(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)

    if not _can_manage_quiz(request.user, quiz):
        messages.error(request, 'You do not have permission to edit this quiz.')
        return redirect('exams:quiz_detail', quiz_id=quiz.id)

    if request.method == 'POST':
        form = QuizForm(request.POST, instance=quiz)
        questions_data = _extract_questions_from_post(request.POST)
        if form.is_valid():
            if not questions_data:
                messages.error(request, 'Please keep at least one complete question in the quiz.')
            else:
                with transaction.atomic():
                    quiz = form.save()
                    quiz.question_set.all().delete()
                    Question.objects.bulk_create([
                        Question(quiz=quiz, **item) for item in questions_data
                    ])
                log_audit(
                    request,
                    action='quiz.updated',
                    target_type='Quiz',
                    target_id=quiz.id,
                    summary=f"Updated quiz '{quiz.title}' ({len(questions_data)} questions).",
                )
                messages.success(request, f'Quiz updated successfully with {len(questions_data)} questions!')
                return redirect('exams:quiz_detail', quiz_id=quiz.id)
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = QuizForm(instance=quiz)

    return render(request, 'exams/quiz_edit.html', {'form': form, 'quiz': quiz})


@login_required
@require_POST
def quiz_toggle_publish(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)
    if not _can_manage_quiz(request.user, quiz):
        messages.error(request, 'Unauthorized.')
        return redirect('exams:quiz_detail', quiz_id=quiz.id)

    quiz.is_published = not quiz.is_published
    quiz.save(update_fields=['is_published'])
    state = 'published' if quiz.is_published else 'moved to draft'
    log_audit(
        request,
        action='quiz.publish_toggled',
        target_type='Quiz',
        target_id=quiz.id,
        summary=f"Quiz '{quiz.title}' {state}.",
    )
    messages.success(request, f'Quiz "{quiz.title}" is now {state}.')
    return redirect('exams:quiz_detail', quiz_id=quiz.id)


@login_required
@require_POST
def quiz_clone(request, quiz_id):
    if not is_faculty_or_above(request.user):
        messages.error(request, 'Unauthorized.')
        return redirect('exams:quiz_list')

    source = get_object_or_404(Quiz.objects.select_related('course', 'creator'), pk=quiz_id)
    if not _can_manage_quiz(request.user, source):
        messages.error(request, 'You do not have permission to clone this quiz.')
        return redirect('exams:quiz_list')
    with transaction.atomic():
        clone = Quiz.objects.create(
            title=f"{source.title} (Copy)",
            description=source.description,
            course=source.course,
            duration=source.duration,
            creator=request.user,
            passing_score=source.passing_score,
            is_published=False,
            shuffle_questions=source.shuffle_questions,
            show_answers_after_submit=source.show_answers_after_submit,
            max_tab_switches=source.max_tab_switches,
        )
        clone.assigned_faculty.add(request.user)
        Question.objects.bulk_create([
            Question(
                quiz=clone,
                text=q.text,
                option_1=q.option_1,
                option_2=q.option_2,
                option_3=q.option_3,
                option_4=q.option_4,
                correct_answer=q.correct_answer,
                marks=q.marks,
            )
            for q in source.question_set.all()
        ])
    log_audit(
        request,
        action='quiz.cloned',
        target_type='Quiz',
        target_id=clone.id,
        summary=f"Cloned '{source.title}' as '{clone.title}'.",
    )
    messages.success(request, f'Created draft copy "{clone.title}".')
    return redirect('exams:quiz_edit', quiz_id=clone.id)


@login_required
def quiz_delete(request, quiz_id):
    quiz = get_object_or_404(Quiz, pk=quiz_id)

    if not _can_manage_quiz(request.user, quiz):
        messages.error(request, 'You do not have permission to delete this quiz.')
        return redirect('exams:quiz_detail', quiz_id=quiz.id)

    if request.method == 'POST':
        quiz_title = quiz.title
        deleted_id = quiz.id
        quiz.delete()
        log_audit(
            request,
            action='quiz.deleted',
            target_type='Quiz',
            target_id=deleted_id,
            summary=f"Deleted quiz '{quiz_title}'.",
        )
        messages.success(request, f'Quiz "{quiz_title}" has been deleted successfully.')
        return redirect('exams:quiz_list')

    return render(request, 'exams/quiz_delete.html', {'quiz': quiz})


@login_required
def course_list(request):
    """Browse university courses and enrollment counts."""
    qs = (
        Course.objects.select_related('department')
        .prefetch_related('faculty')
        .annotate(
            student_count=Count('enrollments', filter=Q(enrollments__is_active=True), distinct=True),
            quiz_count=Count('quizzes', distinct=True),
        )
        .order_by('code')
    )
    enrolled_ids = set()
    if request.user.role == 'STUDENT' and not request.user.is_superuser:
        enrolled_ids = set(
            Enrollment.objects.filter(student=request.user, is_active=True).values_list('course_id', flat=True)
        )

    return render(
        request,
        'exams/course_list.html',
        {
            'courses': qs,
            'enrolled_ids': enrolled_ids,
            'can_manage': is_hod_or_admin(request.user),
        },
    )


@login_required
def course_create(request):
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Only HOD or Super Admin can create courses.')
        return redirect('users:access_denied')

    initial = {}
    if request.user.department_ref_id:
        initial['department'] = request.user.department_ref_id

    if request.method == 'POST':
        form = CourseForm(request.POST)
        if form.is_valid():
            course = form.save()
            log_audit(
                request,
                action='course.created',
                target_type='Course',
                target_id=course.id,
                summary=f"Created course {course.code} — {course.name}.",
            )
            messages.success(request, f'Course "{course.code}" created.')
            return redirect('exams:course_detail', course_id=course.id)
    else:
        form = CourseForm(initial=initial)

    return render(request, 'exams/course_form.html', {'form': form, 'is_edit': False})


@login_required
def course_edit(request, course_id):
    if not is_hod_or_admin(request.user):
        messages.error(request, 'Unauthorized.')
        return redirect('users:access_denied')

    course = get_object_or_404(Course, pk=course_id)
    if request.method == 'POST':
        form = CourseForm(request.POST, instance=course)
        if form.is_valid():
            course = form.save()
            log_audit(
                request,
                action='course.updated',
                target_type='Course',
                target_id=course.id,
                summary=f"Updated course {course.code} — {course.name}.",
            )
            messages.success(request, f'Course "{course.code}" updated.')
            return redirect('exams:course_detail', course_id=course.id)
    else:
        form = CourseForm(instance=course)

    return render(request, 'exams/course_form.html', {'form': form, 'course': course, 'is_edit': True})


@login_required
def course_detail(request, course_id):
    course = get_object_or_404(Course.objects.select_related('department').prefetch_related('faculty'), pk=course_id)
    enrollments = list(
        course.enrollments.filter(is_active=True).select_related('student', 'student__department_ref')
    )
    quizzes = list(course.quizzes.annotate(question_count=Count('question')).order_by('-created_at'))
    is_enrolled = any(e.student_id == request.user.id for e in enrollments)

    available_students = CustomUser.objects.none()
    if is_faculty_or_above(request.user):
        enrolled_student_ids = [e.student_id for e in enrollments]
        available_students = (
            CustomUser.objects.filter(role='STUDENT', is_active=True)
            .exclude(id__in=enrolled_student_ids)
            .only('id', 'username', 'first_name', 'last_name', 'enrollment_number')
            .order_by('username')
        )

    return render(
        request,
        'exams/course_detail.html',
        {
            'course': course,
            'enrollments': enrollments,
            'quizzes': quizzes,
            'is_enrolled': is_enrolled,
            'available_students': available_students,
            'can_manage': is_faculty_or_above(request.user),
        },
    )


@login_required
@require_POST
def course_enroll(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    if is_faculty_or_above(request.user):
        student_id = request.POST.get('student_id')
        if student_id:
            student = get_object_or_404(CustomUser, pk=student_id, role='STUDENT')
        else:
            student = request.user
    elif request.user.role == 'STUDENT':
        student = request.user
    else:
        return redirect('users:access_denied')

    enrollment, created = Enrollment.objects.get_or_create(
        student=student,
        course=course,
        defaults={'is_active': True},
    )
    if not created and not enrollment.is_active:
        enrollment.is_active = True
        enrollment.save(update_fields=['is_active'])

    log_audit(
        request,
        action='course.enrolled',
        target_type='Course',
        target_id=course.id,
        summary=f"Enrolled '{student.username}' in {course.code}.",
    )
    messages.success(request, f'Enrolled {student.username} in {course.code}.')
    return redirect('exams:course_detail', course_id=course.id)


@login_required
@require_POST
def course_unenroll(request, course_id, enrollment_id):
    course = get_object_or_404(Course, pk=course_id)
    enrollment = get_object_or_404(Enrollment, pk=enrollment_id, course=course)
    if not is_faculty_or_above(request.user) and enrollment.student_id != request.user.id:
        return redirect('users:access_denied')

    student_name = enrollment.student.username
    enrollment.delete()
    log_audit(
        request,
        action='course.unenrolled',
        target_type='Course',
        target_id=course.id,
        summary=f"Removed '{student_name}' from {course.code}.",
    )
    messages.success(request, f'Removed {student_name} from {course.code}.')
    return redirect('exams:course_detail', course_id=course.id)
