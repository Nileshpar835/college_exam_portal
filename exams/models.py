from django.conf import settings
from django.db import models
from django.utils import timezone


class Course(models.Model):
    """University course/subject belonging to a department and semester."""

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=160)
    department = models.ForeignKey(
        'users.Department',
        on_delete=models.CASCADE,
        related_name='courses',
    )
    semester = models.PositiveSmallIntegerField(default=1)
    description = models.TextField(blank=True)
    faculty = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='teaching_courses',
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f"{self.code} — {self.name}"


class Enrollment(models.Model):
    """Student enrollment into a university course."""

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='enrollments',
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='enrollments',
    )
    is_active = models.BooleanField(default=True)
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('student', 'course')
        ordering = ['-enrolled_at']
        indexes = [
            models.Index(fields=['student', 'is_active'], name='enr_student_active_idx'),
        ]

    def __str__(self):
        return f"{self.student.username} -> {self.course.code}"


class Quiz(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField()
    course = models.ForeignKey(
        Course,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='quizzes',
    )
    duration = models.IntegerField(help_text="Duration in minutes")
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_quizzes',
    )
    assigned_faculty = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='assigned_quizzes',
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    passing_score = models.IntegerField(default=40)
    is_published = models.BooleanField(default=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    shuffle_questions = models.BooleanField(default=False)
    show_answers_after_submit = models.BooleanField(default=False)
    max_tab_switches = models.PositiveSmallIntegerField(default=2)

    class Meta:
        indexes = [
            models.Index(fields=['is_published', '-created_at'], name='quiz_pub_created_idx'),
        ]

    @property
    def availability_status(self):
        if not self.is_published:
            return 'draft'
        now = timezone.now()
        if self.starts_at and now < self.starts_at:
            return 'scheduled'
        if self.ends_at and now > self.ends_at:
            return 'closed'
        return 'active'

    def is_available_for_attempt(self):
        return self.availability_status == 'active'

    def __str__(self):
        return self.title


class Question(models.Model):
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE)
    text = models.TextField()
    option_1 = models.CharField(max_length=200)
    option_2 = models.CharField(max_length=200)
    option_3 = models.CharField(max_length=200)
    option_4 = models.CharField(max_length=200)
    correct_answer = models.IntegerField(choices=[(1, 1), (2, 2), (3, 3), (4, 4)])
    marks = models.IntegerField(default=1)

    def option_list(self):
        return [
            (1, self.option_1),
            (2, self.option_2),
            (3, self.option_3),
            (4, self.option_4),
        ]

    def __str__(self):
        return f"{self.quiz.title}: {self.text[:50]}"


class QuizAttempt(models.Model):
    """Server-side timed exam attempt tracking start, deadline, and integrity status."""

    STATUS_CHOICES = (
        ('in_progress', 'In Progress'),
        ('submitted', 'Submitted'),
        ('timed_out', 'Timed Out'),
        ('violation', 'Tab Switch Violation'),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='quiz_attempts',
    )
    quiz = models.ForeignKey(
        Quiz,
        on_delete=models.CASCADE,
        related_name='attempts',
    )
    started_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='in_progress')
    tab_switch_count = models.PositiveIntegerField(default=0)
    security_violations = models.TextField(blank=True, null=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        unique_together = ('user', 'quiz')
        ordering = ['-started_at']

    def remaining_seconds(self):
        if self.status != 'in_progress':
            return 0
        delta = (self.expires_at - timezone.now()).total_seconds()
        return max(0, int(delta))

    def __str__(self):
        return f"{self.user.username} - {self.quiz.title} ({self.status})"


class AttemptAnswer(models.Model):
    """Persisted per-question student selection for grading and post-exam review."""

    attempt = models.ForeignKey(
        QuizAttempt,
        on_delete=models.CASCADE,
        related_name='answers',
    )
    question = models.ForeignKey(
        Question,
        on_delete=models.CASCADE,
        related_name='attempt_answers',
    )
    selected_option = models.PositiveSmallIntegerField(null=True, blank=True)
    is_correct = models.BooleanField(default=False)
    marks_awarded = models.IntegerField(default=0)

    class Meta:
        unique_together = ('attempt', 'question')

    def __str__(self):
        return f"Attempt {self.attempt_id} Q{self.question_id}: {self.selected_option}"


class Result(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE)
    attempt = models.OneToOneField(
        QuizAttempt,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='result',
    )
    score = models.IntegerField()
    completed_at = models.DateTimeField(auto_now_add=True)
    passed = models.BooleanField(default=False)
    submission_reason = models.CharField(
        max_length=20,
        choices=[
            ('manual', 'Manual Submission'),
            ('time_up', 'Time Expired'),
            ('tab_switch_violation', 'Tab Switch Violation'),
        ],
        default='manual',
    )
    security_violations = models.TextField(
        blank=True,
        null=True,
        help_text="JSON data containing security violation details",
    )

    class Meta:
        unique_together = ['user', 'quiz']  # Prevent multiple attempts
        indexes = [
            models.Index(fields=['quiz', '-completed_at'], name='res_quiz_comp_idx'),
            models.Index(fields=['user', '-completed_at'], name='res_user_comp_idx'),
            models.Index(fields=['passed'], name='res_passed_idx'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.quiz.title} ({self.score}%)"
