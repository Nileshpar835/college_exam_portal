from django.contrib import admin
from .models import AttemptAnswer, Course, Enrollment, Question, Quiz, QuizAttempt, Result


class QuestionInline(admin.TabularInline):
    model = Question
    extra = 1


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'department', 'semester', 'is_active')
    list_filter = ('department', 'semester', 'is_active')
    search_fields = ('code', 'name')


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'is_active', 'enrolled_at')
    list_filter = ('course', 'is_active')
    search_fields = ('student__username', 'student__enrollment_number', 'course__code')


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = ('title', 'course', 'creator', 'duration', 'is_published', 'created_at')
    list_filter = ('is_published', 'course')
    search_fields = ('title', 'creator__username')
    inlines = [QuestionInline]


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
    list_display = ('user', 'quiz', 'status', 'tab_switch_count', 'started_at', 'submitted_at')
    list_filter = ('status', 'quiz')
    search_fields = ('user__username', 'quiz__title')


@admin.register(Result)
class ResultAdmin(admin.ModelAdmin):
    list_display = ('user', 'quiz', 'score', 'passed', 'submission_reason', 'completed_at')
    list_filter = ('passed', 'submission_reason', 'quiz')
    search_fields = ('user__username', 'quiz__title')


admin.site.register(AttemptAnswer)
