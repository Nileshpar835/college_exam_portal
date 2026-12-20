from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from materials.forms import MaterialForm
from materials.models import News, StudyMaterial
from users.models import Department

User = get_user_model()


class MaterialsAndNewsTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code='IT', name='Information Technology')
        self.faculty = User.objects.create_user(
            username='mat_faculty',
            email='mat_faculty@example.com',
            password='StrongPass123!',
            role='FACULTY',
            department_ref=self.dept,
        )
        self.student = User.objects.create_user(
            username='mat_student',
            email='mat_student@example.com',
            password='StrongPass123!',
            role='STUDENT',
            department_ref=self.dept,
        )

    def test_faculty_can_create_material_link_and_pinned_news(self):
        self.client.force_login(self.faculty)
        mat_resp = self.client.post(
            reverse('materials:material_upload'),
            {
                'title': 'Unit 1 Notes',
                'material_type': 'link',
                'subject': 'Operating Systems',
                'description': 'Lecture slides and exercises',
                'external_link': 'https://example.com/os-notes',
            },
        )
        self.assertRedirects(mat_resp, reverse('materials:material_list'))
        self.assertTrue(StudyMaterial.objects.filter(title='Unit 1 Notes').exists())

        news_resp = self.client.post(
            reverse('materials:news_create'),
            {
                'title': 'Mid-Term Schedule',
                'department': self.dept.id,
                'content': 'Mid-term exams start Monday.',
                'is_public': 'on',
                'is_pinned': 'on',
            },
        )
        self.assertRedirects(news_resp, reverse('materials:news_list'))
        self.assertTrue(News.objects.filter(title='Mid-Term Schedule', is_pinned=True).exists())

        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse('materials:material_list')), 'Unit 1 Notes')
        self.assertContains(self.client.get(reverse('materials:news_list')), 'Mid-Term Schedule')

    def test_fake_pdf_magic_bytes_rejected(self):
        fake_pdf = SimpleUploadedFile('evil.pdf', b'<script>alert(1)</script>', content_type='application/pdf')
        form = MaterialForm(
            data={
                'title': 'Bad Upload',
                'material_type': 'pdf',
                'subject': 'Security',
                'description': 'Spoofed file',
            },
            files={'file': fake_pdf},
        )
        self.assertFalse(form.is_valid())
        self.assertIn('file', form.errors)
