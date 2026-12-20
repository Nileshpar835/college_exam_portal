from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from exams.models import AttemptAnswer, Course, Enrollment, Question, Quiz, QuizAttempt, Result
from users.models import AuditLog, Department

User = get_user_model()


class ExamWorkflowTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='CSE', name='Computer Science')
        self.hod = User.objects.create_user(
            username='hod1',
            email='hod1@example.com',
            password='StrongPass123!',
            role='HOD',
            department_ref=self.dept,
        )
        self.faculty = User.objects.create_user(
            username='faculty1',
            email='faculty1@example.com',
            password='StrongPass123!',
            role='FACULTY',
            department_ref=self.dept,
        )
        self.student = User.objects.create_user(
            username='=cmdstudent',
            email='student1@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department_ref=self.dept,
            enrollment_number='2026CS101',
        )
        self.course = Course.objects.create(
            code='CS301',
            name='Algorithms',
            department=self.dept,
            semester=3,
        )
        self.course.faculty.add(self.faculty)
        Enrollment.objects.create(student=self.student, course=self.course)

    def test_faculty_creates_quiz_and_student_attempts_with_breakdown(self):
        self.client.force_login(self.faculty)
        create_resp = self.client.post(
            reverse('exams:quiz_create'),
            {
                'title': 'Mid-Term Exam',
                'course': self.course.id,
                'description': 'Core algorithms quiz',
                'duration': 30,
                'passing_score': 50,
                'is_published': 'on',
                'show_answers_after_submit': 'on',
                'max_tab_switches': 2,
                'questions-0-text': 'What is binary search complexity?',
                'questions-0-option_1': 'O(n)',
                'questions-0-option_2': 'O(log n)',
                'questions-0-option_3': 'O(n^2)',
                'questions-0-option_4': 'O(1)',
                'questions-0-correct_answer': '2',
                'questions-0-marks': '2',
            },
        )
        self.assertRedirects(create_resp, reverse('exams:quiz_list'))
        quiz = Quiz.objects.get(title='Mid-Term Exam')
        question = quiz.question_set.first()

        # Student opens quiz attempt (creates server-side QuizAttempt)
        self.client.force_login(self.student)
        get_attempt = self.client.get(reverse('exams:quiz_attempt', args=[quiz.id]))
        self.assertEqual(get_attempt.status_code, 200)
        attempt = QuizAttempt.objects.get(user=self.student, quiz=quiz)
        self.assertEqual(attempt.status, 'in_progress')

        # Student submits correct answer
        submit_resp = self.client.post(
            reverse('exams:quiz_attempt', args=[quiz.id]),
            {
                f'q{question.id}': '2',
                'submission_reason': 'manual',
                'security_data': '{"tab_switches": 0}',
            },
        )
        result = Result.objects.get(user=self.student, quiz=quiz)
        self.assertRedirects(submit_resp, reverse('exams:quiz_result', args=[result.id]))
        self.assertEqual(result.score, 100)
        self.assertTrue(result.passed)
        self.assertTrue(AttemptAnswer.objects.filter(attempt=attempt, question=question, is_correct=True).exists())

        # Breakdown renders on result page and /exams/results/ works
        result_page = self.client.get(reverse('exams:quiz_result', args=[result.id]))
        self.assertContains(result_page, 'Question-by-Question Review')
        self.assertEqual(self.client.get(reverse('exams:results')).status_code, 200)

        # Faculty exports CSV gradebook (formula injection neutralized)
        self.client.force_login(self.faculty)
        csv_resp = self.client.get(reverse('exams:export_results'))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b"'=cmdstudent", csv_resp.content)

        # HOD resets attempt with audit log
        self.client.force_login(self.hod)
        reset_resp = self.client.post(reverse('exams:reset_attempt', args=[result.id]))
        self.assertRedirects(reset_resp, reverse('exams:results'))
        self.assertFalse(Result.objects.filter(pk=result.id).exists())
        self.assertTrue(AuditLog.objects.filter(action='result.reset').exists())

    def test_expired_attempt_marks_time_up_server_side(self):
        quiz = Quiz.objects.create(
            title='Timed Quiz',
            description='Short timer',
            course=self.course,
            duration=10,
            creator=self.faculty,
            passing_score=50,
            is_published=True,
        )
        q = Question.objects.create(
            quiz=quiz,
            text='2+2?',
            option_1='3',
            option_2='4',
            option_3='5',
            option_4='6',
            correct_answer=2,
            marks=1,
        )
        attempt = QuizAttempt.objects.create(
            user=self.student,
            quiz=quiz,
            expires_at=timezone.now() - timedelta(minutes=2),
        )
        self.client.force_login(self.student)
        self.client.post(
            reverse('exams:quiz_attempt', args=[quiz.id]),
            {f'q{q.id}': '2', 'submission_reason': 'manual'},
        )
        result = Result.objects.get(user=self.student, quiz=quiz)
        attempt.refresh_from_db()
        self.assertEqual(result.submission_reason, 'time_up')
        self.assertEqual(attempt.status, 'timed_out')

    def test_server_tab_violation_cannot_be_lowered_by_client_post(self):
        quiz = Quiz.objects.create(
            title='Proctored Quiz',
            description='Strict proctoring',
            course=self.course,
            duration=20,
            creator=self.faculty,
            passing_score=50,
            is_published=True,
            max_tab_switches=2,
        )
        q = Question.objects.create(
            quiz=quiz,
            text='1+1?',
            option_1='1',
            option_2='2',
            option_3='3',
            option_4='4',
            correct_answer=2,
            marks=1,
        )
        self.client.force_login(self.student)
        self.client.get(reverse('exams:quiz_attempt', args=[quiz.id]))

        v1 = self.client.post(reverse('exams:record_violation', args=[quiz.id]))
        self.assertEqual(v1.status_code, 200)
        self.assertFalse(v1.json()['auto_submit'])

        v2 = self.client.post(reverse('exams:record_violation', args=[quiz.id]))
        self.assertEqual(v2.status_code, 200)
        self.assertTrue(v2.json()['auto_submit'])

        # Even if attacker sends tab_switches: 0 in POST, server enforces violation
        self.client.post(
            reverse('exams:quiz_attempt', args=[quiz.id]),
            {
                f'q{q.id}': '2',
                'submission_reason': 'manual',
                'security_data': '{"tab_switches": 0}',
            },
        )
        result = Result.objects.get(user=self.student, quiz=quiz)
        attempt = QuizAttempt.objects.get(user=self.student, quiz=quiz)
        self.assertEqual(attempt.tab_switch_count, 2)
        self.assertEqual(result.submission_reason, 'tab_switch_violation')
