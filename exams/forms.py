from django import forms
from users.models import CustomUser
from .models import Course, Quiz, Question


class CourseForm(forms.ModelForm):
    faculty = forms.ModelMultipleChoiceField(
        queryset=CustomUser.objects.filter(role__in=('FACULTY', 'HOD'), is_active=True).order_by('username'),
        required=False,
        widget=forms.SelectMultiple(attrs={'class': 'form-select', 'size': 4}),
    )

    class Meta:
        model = Course
        fields = ['code', 'name', 'department', 'semester', 'description', 'faculty', 'is_active']
        widgets = {
            'code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. CS301'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Data Structures & Algorithms'}),
            'department': forms.Select(attrs={'class': 'form-select'}),
            'semester': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 12}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_code(self):
        return (self.cleaned_data.get('code') or '').strip().upper()


class QuizForm(forms.ModelForm):
    starts_at = forms.DateTimeField(
        required=False,
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'],
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'class': 'form-control', 'type': 'datetime-local'},
        ),
    )
    ends_at = forms.DateTimeField(
        required=False,
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'],
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'class': 'form-control', 'type': 'datetime-local'},
        ),
    )

    class Meta:
        model = Quiz
        fields = [
            'title',
            'course',
            'description',
            'duration',
            'passing_score',
            'is_published',
            'starts_at',
            'ends_at',
            'shuffle_questions',
            'show_answers_after_submit',
            'max_tab_switches',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Enter quiz title'}),
            'course': forms.Select(attrs={'class': 'form-select'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Enter quiz description'}),
            'duration': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'placeholder': 'Minutes'}),
            'passing_score': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'max': 100, 'placeholder': 'Percentage'}),
            'is_published': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'shuffle_questions': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'show_answers_after_submit': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'max_tab_switches': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 10}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['course'].queryset = Course.objects.filter(is_active=True).select_related('department')
        self.fields['course'].empty_label = 'General / All Students'

    def clean(self):
        cleaned = super().clean()
        starts_at = cleaned.get('starts_at')
        ends_at = cleaned.get('ends_at')
        if starts_at and ends_at and ends_at <= starts_at:
            self.add_error('ends_at', 'End time must be after the start time.')
        return cleaned


class QuestionForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = ['text', 'option_1', 'option_2', 'option_3', 'option_4', 'correct_answer', 'marks']


QuestionFormSet = forms.inlineformset_factory(
    Quiz, Question, form=QuestionForm,
    extra=1, can_delete=True, min_num=1
)
