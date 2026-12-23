from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from exams.models import Course, Enrollment, Question, Quiz, Result
from materials.models import News, StudyMaterial
from users.models import AuditLog, Department

User = get_user_model()


class AuthFlowTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(
        EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
        EMAIL_HOST_USER='your-email@gmail.com',
        EMAIL_HOST_PASSWORD='your-app-password',
    )
    def test_register_forces_student_role_and_allows_immediate_login(self):
        response = self.client.post(
            reverse('users:register'),
            {
                'username': 'student1',
                'email': 'student1@example.com',
                'role': 'HOD',  # Must be ignored; public signup is strictly STUDENT
                'department': 'Computer Science',
                'enrollment_number': '2026CS001',
                'semester': 4,
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.assertRedirects(response, reverse('users:login'))

        user = User.objects.get(username='student1')
        self.assertTrue(user.is_active)
        self.assertEqual(user.role, 'STUDENT')
        self.assertIsNotNone(user.department_ref)
        self.assertTrue(AuditLog.objects.filter(action='user.registered', actor=user).exists())

        # Login with username
        login_resp = self.client.post(
            reverse('users:login'),
            {'username': ' student1 ', 'password': 'StrongPass123!'},
            follow=True,
        )
        self.assertRedirects(login_resp, reverse('users:dashboard'))
        self.assertEqual(login_resp.status_code, 200)

        # Logout requires POST; GET must be rejected
        self.assertEqual(self.client.get(reverse('users:logout')).status_code, 405)

        # Logout and login with email (case-insensitive)
        self.client.post(reverse('users:logout'))
        email_login_resp = self.client.post(
            reverse('users:login'),
            {'username': 'STUDENT1@EXAMPLE.COM', 'password': 'StrongPass123!'},
        )
        self.assertRedirects(email_login_resp, reverse('users:dashboard'))

        # Logout and login with enrollment number
        self.client.post(reverse('users:logout'))
        roll_login_resp = self.client.post(
            reverse('users:login'),
            {'username': '2026cs001', 'password': 'StrongPass123!'},
        )
        self.assertRedirects(roll_login_resp, reverse('users:dashboard'))

    def test_login_rescues_existing_unverified_inactive_user(self):
        User.objects.create_user(
            username='legacy_user',
            email='legacy@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
            is_active=False,
            is_email_verified=False,
        )

        response = self.client.post(
            reverse('users:login'),
            {'username': 'legacy_user', 'password': 'StrongPass123!'},
        )
        self.assertRedirects(response, reverse('users:dashboard'))

        user = User.objects.get(username='legacy_user')
        self.assertTrue(user.is_active)

    def test_login_blocks_deactivated_verified_user(self):
        User.objects.create_user(
            username='blocked_user',
            email='blocked@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
            is_active=False,
            is_email_verified=True,
        )

        response = self.client.post(
            reverse('users:login'),
            {'username': 'blocked_user', 'password': 'StrongPass123!'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your account has been deactivated')

    def test_login_throttling_after_repeated_failures(self):
        User.objects.create_user(
            username='valid_user',
            email='valid@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
            is_active=True,
        )

        for _ in range(5):
            resp = self.client.post(
                reverse('users:login'),
                {'username': 'valid_user', 'password': 'WrongPassword!'},
            )
            self.assertEqual(resp.status_code, 200)

        throttled = self.client.post(
            reverse('users:login'),
            {'username': 'valid_user', 'password': 'StrongPass123!'},
        )
        self.assertContains(throttled, 'Too many failed sign-in attempts')

    def test_toggle_user_status_requires_post_and_logs_audit(self):
        hod = User.objects.create_user(
            username='hod_admin',
            email='hod@example.com',
            password='StrongPass123!',
            role='HOD',
            department='CS',
            is_active=True,
        )
        student = User.objects.create_user(
            username='stu_target',
            email='stu@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
            is_active=True,
        )
        self.client.force_login(hod)

        get_resp = self.client.get(reverse('users:toggle_user_status', args=[student.id]))
        self.assertEqual(get_resp.status_code, 405)

        post_resp = self.client.post(reverse('users:toggle_user_status', args=[student.id]))
        self.assertRedirects(post_resp, reverse('users:user_list'))
        student.refresh_from_db()
        self.assertFalse(student.is_active)
        self.assertTrue(AuditLog.objects.filter(action='user.status_toggled', target_id=str(student.id)).exists())

    def test_department_and_audit_pages_permissions(self):
        dept = Department.objects.create(code='CSE', name='Computer Science')
        student = User.objects.create_user(
            username='stu_perm',
            email='stuperm@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department_ref=dept,
        )
        hod = User.objects.create_user(
            username='hod_perm',
            email='hodperm@example.com',
            password='StrongPass123!',
            role='HOD',
            department_ref=dept,
        )

        self.client.force_login(student)
        self.assertRedirects(self.client.get(reverse('users:department_list')), reverse('users:access_denied'))
        self.assertRedirects(self.client.get(reverse('users:audit_logs')), reverse('users:access_denied'))

        self.client.force_login(hod)
        self.assertEqual(self.client.get(reverse('users:department_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('users:audit_logs')).status_code, 200)

    def test_landing_page_renders(self):
        response = self.client.get(reverse('users:landing'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Run timed exams without the chaos.')
        self.assertContains(response, reverse('users:register'))
        self.assertContains(response, reverse('users:login'))
        self.assertNotContains(response, 'Departments switch and stay')
        self.assertNotContains(response, 'Plans that grow with your campus')
        self.assertNotContains(response, 'Questions from admins')

    def test_landing_page_hides_login_register_when_authenticated(self):
        user = User.objects.create_user(
            username='dash_student',
            email='dash_student@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
            is_active=True,
        )
        self.client.force_login(user)

        landing_resp = self.client.get(reverse('users:landing'))
        self.assertEqual(landing_resp.status_code, 200)
        self.assertContains(landing_resp, 'Go to dashboard')
        self.assertContains(landing_resp, 'Sign out')
        self.assertNotContains(landing_resp, 'Create account')
        self.assertNotContains(landing_resp, 'Portal Login')
        self.assertNotContains(landing_resp, '>Sign in<')

    def test_role_dashboards_render(self):
        for role in ('STUDENT', 'FACULTY', 'HOD'):
            user = User.objects.create_user(
                username=f'user_{role.lower()}',
                email=f'{role.lower()}@example.com',
                password='StrongPass123!',
                role=role,
                department='CS',
                is_active=True,
            )
            self.client.force_login(user)
            resp = self.client.get(reverse('users:dashboard'))
            self.assertEqual(resp.status_code, 200)

    def test_ping_endpoint_for_uptimerobot(self):
        get_resp = self.client.get(reverse('users:ping'))
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json(), {'status': 'ok'})

        head_resp = self.client.head(reverse('users:ping'))
        self.assertEqual(head_resp.status_code, 200)

    def test_form_and_list_pages_render(self):
        hod = User.objects.create_user(
            username='hod_render',
            email='hod_render@example.com',
            password='StrongPass123!',
            role='HOD',
            department='CS',
            is_active=True,
        )
        self.client.force_login(hod)

        for url_name in (
            'users:create_faculty',
            'users:user_list',
            'users:department_list',
            'users:department_create',
            'users:audit_logs',
            'users:profile',
            'users:edit_profile',
            'users:change_password',
            'exams:course_list',
            'exams:course_create',
            'exams:quiz_create',
            'exams:quiz_list',
            'exams:results',
            'materials:material_upload',
            'materials:material_list',
            'materials:news_create',
            'materials:news_list',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f'Failed rendering {url_name}')

    def test_admin_path_hidden_and_restricted_to_superuser(self):
        # Default /admin/ must return 404
        self.assertEqual(self.client.get('/admin/').status_code, 404)
        self.assertEqual(self.client.get('/admin/login/').status_code, 404)

        # Landing page must not expose /admin/
        landing = self.client.get(reverse('users:landing'))
        self.assertNotContains(landing, '/admin/')

        # Configured ADMIN_URL works for superusers only
        from django.conf import settings
        admin_login_url = '/' + settings.ADMIN_URL.lstrip('/') + 'login/'
        self.assertEqual(self.client.get(admin_login_url).status_code, 200)

        hod = User.objects.create_user(
            username='hod_non_super',
            email='hodnonsuper@example.com',
            password='StrongPass123!',
            role='HOD',
            is_staff=True,
            is_superuser=False,
        )
        self.client.force_login(hod)
        # Non-superuser staff cannot pass SecureAdminSite.has_permission
        self.assertRedirects(
            self.client.get('/' + settings.ADMIN_URL.lstrip('/')),
            f"{admin_login_url}?next=/{settings.ADMIN_URL.lstrip('/')}",
        )

    def test_spoofed_x_forwarded_for_cannot_bypass_account_throttle(self):
        User.objects.create_user(
            username='target_user',
            email='target@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department='CS',
        )
        for i in range(5):
            self.client.post(
                reverse('users:login'),
                {'username': 'target_user', 'password': 'WrongPassword!'},
                HTTP_X_FORWARDED_FOR=f'203.0.113.{i + 10}',
            )
        locked = self.client.post(
            reverse('users:login'),
            {'username': 'target_user', 'password': 'StrongPass123!'},
            HTTP_X_FORWARDED_FOR='203.0.113.99',
        )
        self.assertContains(locked, 'Too many failed sign-in attempts')

    def test_cross_department_hod_cannot_manage_other_department_users(self):
        dept_a = Department.objects.create(code='CS', name='Computer Science')
        dept_b = Department.objects.create(code='ME', name='Mechanical')
        hod_a = User.objects.create_user(
            username='hod_a',
            email='hoda@example.com',
            password='StrongPass123!',
            role='HOD',
            department_ref=dept_a,
        )
        student_b = User.objects.create_user(
            username='student_b',
            email='studentb@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department_ref=dept_b,
        )
        self.client.force_login(hod_a)
        resp = self.client.post(reverse('users:toggle_user_status', args=[student_b.id]))
        self.assertRedirects(resp, reverse('users:user_list'))
        student_b.refresh_from_db()
        self.assertTrue(student_b.is_active)

    @override_settings(ALLOWED_STUDENT_EMAIL_DOMAINS=['university.edu'], REGISTRATION_ACCESS_CODE='CAMPUS2026')
    def test_registration_domain_and_access_code_gates(self):
        bad_resp = self.client.post(
            reverse('users:register'),
            {
                'username': 'outside_user',
                'email': 'outside@gmail.com',
                'department': 'CS',
                'access_code': 'WRONG',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
        )
        self.assertEqual(bad_resp.status_code, 200)
        self.assertFalse(User.objects.filter(username='outside_user').exists())

    def test_hod_password_reset_forces_one_time_password_update_and_locks_afterward(self):
        dept = Department.objects.create(code='CS', name='Computer Science')
        hod = User.objects.create_user(
            username='hod_reset',
            email='hodreset@example.com',
            password='StrongPass123!',
            role='HOD',
            department_ref=dept,
        )
        student = User.objects.create_user(
            username='stu_reset',
            email='stureset@example.com',
            password='InitialPass123!',
            role='STUDENT',
            department_ref=dept,
        )

        # Student cannot self-reset or trigger HOD reset endpoint
        self.client.force_login(student)
        self.assertRedirects(self.client.get(reverse('users:change_password')), reverse('users:profile'))
        self.assertRedirects(self.client.get(reverse('users:force_password_update')), reverse('users:dashboard'))
        self.assertRedirects(
            self.client.post(reverse('users:reset_user_password', args=[student.id])),
            reverse('users:access_denied'),
        )

        # HOD resets student password to Reset@123
        self.client.force_login(hod)
        reset_resp = self.client.post(reverse('users:reset_user_password', args=[student.id]))
        self.assertRedirects(reset_resp, reverse('users:user_list'))

        student.refresh_from_db()
        self.assertTrue(student.must_change_password)
        self.assertTrue(student.check_password('Reset@123'))
        self.assertTrue(AuditLog.objects.filter(action='user.password_reset_by_hod', target_id=str(student.id)).exists())

        # Student logs in with Reset@123 and is forced to update password
        self.client.logout()
        login_resp = self.client.post(
            reverse('users:login'),
            {'username': 'stu_reset', 'password': 'Reset@123'},
        )
        self.assertRedirects(login_resp, reverse('users:force_password_update'))

        # Middleware blocks access to dashboard and profile until password is updated
        self.assertRedirects(self.client.get(reverse('users:dashboard')), reverse('users:force_password_update'))
        self.assertRedirects(self.client.get(reverse('users:profile')), reverse('users:force_password_update'))

        # Reusing Reset@123 is rejected
        same_pw_resp = self.client.post(
            reverse('users:force_password_update'),
            {'new_password1': 'Reset@123', 'new_password2': 'Reset@123'},
        )
        self.assertEqual(same_pw_resp.status_code, 200)
        student.refresh_from_db()
        self.assertTrue(student.must_change_password)

        # Setting a new custom password succeeds once and locks password updates afterward
        update_resp = self.client.post(
            reverse('users:force_password_update'),
            {'new_password1': 'NewCampusPass99!', 'new_password2': 'NewCampusPass99!'},
        )
        self.assertRedirects(update_resp, reverse('users:dashboard'))
        student.refresh_from_db()
        self.assertFalse(student.must_change_password)
        self.assertTrue(student.check_password('NewCampusPass99!'))
        self.assertTrue(AuditLog.objects.filter(action='user.forced_password_updated', target_id=str(student.id)).exists())

        # Subsequent logins go directly to dashboard and cannot reset password again
        self.client.logout()
        relogin_resp = self.client.post(
            reverse('users:login'),
            {'username': 'stu_reset', 'password': 'NewCampusPass99!'},
        )
        self.assertRedirects(relogin_resp, reverse('users:dashboard'))
        self.assertRedirects(self.client.get(reverse('users:force_password_update')), reverse('users:dashboard'))
        self.assertRedirects(self.client.get(reverse('users:change_password')), reverse('users:profile'))

        # When HOD resets password again, the forced update flow activates again
        self.client.force_login(hod)
        self.client.post(reverse('users:reset_user_password', args=[student.id]))
        student.refresh_from_db()
        self.assertTrue(student.must_change_password)
        self.assertTrue(student.check_password('Reset@123'))

    def test_student_dashboard_and_result_list_query_budget(self):
        dept = Department.objects.create(code='IT', name='Information Technology')
        hod = User.objects.create_user(
            username='hod_perf',
            email='hodperf@example.com',
            password='StrongPass123!',
            role='HOD',
            department_ref=dept,
        )
        student = User.objects.create_user(
            username='stu_perf',
            email='stuperf@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department_ref=dept,
        )
        course = Course.objects.create(code='IT101', name='Intro to IT', department=dept)
        Enrollment.objects.create(student=student, course=course, is_active=True)

        for idx in range(3):
            quiz = Quiz.objects.create(
                title=f'Quiz {idx}',
                description='Perf test',
                course=course,
                duration=15,
                creator=hod,
            )
            Question.objects.create(
                quiz=quiz,
                text='2+2?',
                option_1='3',
                option_2='4',
                option_3='5',
                option_4='6',
                correct_answer=2,
            )
            if idx < 2:
                Result.objects.create(user=student, quiz=quiz, score=80, passed=True)

        StudyMaterial.objects.create(title='Notes 1', description='D1', subject='IT101', uploaded_by=hod)
        News.objects.create(title='Notice 1', content='Welcome', created_by=hod)

        self.client.force_login(student)
        with CaptureQueriesContext(connection) as dash_queries:
            dash_resp = self.client.get(reverse('users:dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertLessEqual(len(dash_queries), 12)

        self.client.force_login(hod)
        with CaptureQueriesContext(connection) as results_queries:
            res_resp = self.client.get(reverse('exams:results'))
        self.assertEqual(res_resp.status_code, 200)
        self.assertLessEqual(len(results_queries), 10)
