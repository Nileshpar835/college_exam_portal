from django import forms
from exams.models import Course
from users.models import Department
from .models import News, StudyMaterial


class MaterialForm(forms.ModelForm):
    file = forms.FileField(
        required=False,
        help_text='Upload a PDF file (max 10 MB).',
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'application/pdf'}),
    )

    class Meta:
        model = StudyMaterial
        fields = ['title', 'course', 'material_type', 'subject', 'description', 'file_url', 'external_link']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Unit 3 — Binary Search Trees'}),
            'course': forms.Select(attrs={'class': 'form-select'}),
            'material_type': forms.Select(attrs={'class': 'form-select'}),
            'subject': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Data Structures'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'file_url': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://... (auto-filled when uploading a PDF)'}),
            'external_link': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://...'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['course'].queryset = Course.objects.filter(is_active=True).select_related('department')
        self.fields['course'].empty_label = 'General / All Courses'

    def clean_file(self):
        f = self.cleaned_data.get('file')
        if not f:
            return f
        content_type = getattr(f, 'content_type', '') or ''
        name = (getattr(f, 'name', '') or '').lower()
        if content_type != 'application/pdf' and not name.endswith('.pdf'):
            raise forms.ValidationError('Only PDF files are allowed.')
        if f.size and f.size > 10 * 1024 * 1024:
            raise forms.ValidationError('File too large (max 10 MB).')
        f.seek(0)
        header = f.read(5)
        f.seek(0)
        if header != b'%PDF-':
            raise forms.ValidationError('Invalid PDF file content.')
        return f

    def _validate_http_url(self, value):
        if value and not value.lower().startswith(('http://', 'https://')):
            raise forms.ValidationError('Only http:// or https:// URLs are allowed.')
        return value

    def clean_external_link(self):
        return self._validate_http_url(self.cleaned_data.get('external_link'))

    def clean_file_url(self):
        return self._validate_http_url(self.cleaned_data.get('file_url'))


class NewsForm(forms.ModelForm):
    class Meta:
        model = News
        fields = ['title', 'department', 'content', 'is_public', 'is_pinned']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Announcement headline'}),
            'department': forms.Select(attrs={'class': 'form-select'}),
            'content': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Write the announcement details...'}),
            'is_public': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'is_pinned': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['department'].queryset = Department.objects.filter(is_active=True)
        self.fields['department'].empty_label = 'Campus-wide (All Departments)'
