from django import forms
from django.contrib.auth.forms import PasswordChangeForm, UserCreationForm
from .models import CustomUser, Department


class StudentRegistrationForm(UserCreationForm):
    """Public self-registration form locked strictly to the Student role."""

    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'student@university.edu'}),
    )
    first_name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'First name'}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Last name'}),
    )
    enrollment_number = forms.CharField(
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. 2026CS042'}),
    )
    department_ref = forms.ModelChoiceField(
        queryset=Department.objects.filter(is_active=True),
        required=False,
        empty_label='Select department',
        label='Department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    department = forms.CharField(
        max_length=100,
        required=False,
        label='Department Name (if not listed)',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Computer Science'}),
    )
    semester = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=12,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': '1–8'}),
    )

    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = (
            'username',
            'email',
            'first_name',
            'last_name',
            'enrollment_number',
            'department_ref',
            'department',
            'semester',
            'password1',
            'password2',
        )
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Choose a username'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['password1'].widget.attrs.update({'class': 'form-control'})
        self.fields['password2'].widget.attrs.update({'class': 'form-control'})

    def clean_enrollment_number(self):
        value = (self.cleaned_data.get('enrollment_number') or '').strip()
        if not value:
            return None
        if CustomUser.objects.filter(enrollment_number__iexact=value).exists():
            raise forms.ValidationError('A student with this enrollment number already exists.')
        return value

    def clean(self):
        cleaned = super().clean()
        dept_ref = cleaned.get('department_ref')
        dept_text = (cleaned.get('department') or '').strip()
        if not dept_ref and not dept_text:
            self.add_error('department', 'Please select or enter your department.')
        return cleaned


class FacultyCreationForm(UserCreationForm):
    """HOD / Super Admin form for provisioning Faculty accounts."""

    email = forms.EmailField(required=True, widget=forms.EmailInput(attrs={'class': 'form-control'}))
    first_name = forms.CharField(max_length=150, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    last_name = forms.CharField(max_length=150, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    department_ref = forms.ModelChoiceField(
        queryset=Department.objects.filter(is_active=True),
        required=False,
        empty_label='Select department',
        label='Department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    department = forms.CharField(
        max_length=100,
        required=False,
        label='Department Name (if not listed)',
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )

    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = (
            'username',
            'email',
            'first_name',
            'last_name',
            'department_ref',
            'department',
            'password1',
            'password2',
        )
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['password1'].widget.attrs.update({'class': 'form-control'})
        self.fields['password2'].widget.attrs.update({'class': 'form-control'})

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('department_ref') and not (cleaned.get('department') or '').strip():
            self.add_error('department', 'Please select or enter a department.')
        return cleaned


# Backward-compatible alias
CustomUserCreationForm = StudentRegistrationForm


class AdminUserEditForm(forms.ModelForm):
    """Validated user management form for HOD / Super Admin."""

    department_ref = forms.ModelChoiceField(
        queryset=Department.objects.filter(is_active=True),
        required=False,
        empty_label='Select department',
        label='Department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = CustomUser
        fields = [
            'username',
            'email',
            'first_name',
            'last_name',
            'role',
            'department_ref',
            'department',
            'enrollment_number',
            'semester',
        ]
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'role': forms.Select(attrs={'class': 'form-select'}),
            'department': forms.TextInput(attrs={'class': 'form-control'}),
            'enrollment_number': forms.TextInput(attrs={'class': 'form-control'}),
            'semester': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 12}),
        }

    def __init__(self, *args, allow_hod_role=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not allow_hod_role:
            self.fields['role'].choices = [
                choice for choice in CustomUser.ROLES if choice[0] in ('FACULTY', 'STUDENT')
            ]

    def clean_enrollment_number(self):
        value = (self.cleaned_data.get('enrollment_number') or '').strip()
        if not value:
            return None
        qs = CustomUser.objects.filter(enrollment_number__iexact=value).exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Another user already uses this enrollment number.')
        return value


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ['code', 'name', 'description', 'is_active']
        widgets = {
            'code': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. CSE'}),
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Computer Science & Engineering'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_code(self):
        return (self.cleaned_data.get('code') or '').strip().upper()


class UserProfileForm(forms.ModelForm):
    """Form for updating user profile information."""

    class Meta:
        model = CustomUser
        fields = ['first_name', 'last_name', 'email', 'department', 'phone_number', 'address', 'bio', 'profile_picture']
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'department': forms.TextInput(attrs={'class': 'form-control'}),
            'phone_number': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+1234567890'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'bio': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Tell us about yourself...'}),
            'profile_picture': forms.FileInput(attrs={'class': 'form-control', 'accept': 'image/*'}),
        }


class CustomPasswordChangeForm(PasswordChangeForm):
    """Custom password change form with clean styling."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.update({'class': 'form-control'})

        self.fields['old_password'].widget.attrs.update({'placeholder': 'Enter current password'})
        self.fields['new_password1'].widget.attrs.update({'placeholder': 'Enter new password'})
        self.fields['new_password2'].widget.attrs.update({'placeholder': 'Confirm new password'})
