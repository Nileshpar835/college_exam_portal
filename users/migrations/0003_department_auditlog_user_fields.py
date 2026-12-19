import re
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_departments(apps, schema_editor):
    Department = apps.get_model('users', 'Department')
    CustomUser = apps.get_model('users', 'CustomUser')

    # Normalize blank enrollment numbers to NULL before any unique lookups
    CustomUser.objects.filter(enrollment_number='').update(enrollment_number=None)

    existing_names = (
        CustomUser.objects.exclude(department__isnull=True)
        .exclude(department__exact='')
        .values_list('department', flat=True)
        .distinct()
    )

    dept_by_key = {d.name.strip().lower(): d for d in Department.objects.all()}
    used_codes = set(Department.objects.values_list('code', flat=True))

    for raw_name in existing_names:
        clean_name = (raw_name or '').strip()
        if not clean_name:
            continue
        key = clean_name.lower()
        dept = dept_by_key.get(key)
        if not dept:
            base = re.sub(r'[^A-Z0-9]+', '', clean_name.upper())[:12] or 'DEPT'
            code = base
            suffix = 1
            while code in used_codes:
                code = f"{base[:10]}{suffix}"
                suffix += 1
            dept = Department.objects.create(code=code, name=clean_name)
            dept_by_key[key] = dept
            used_codes.add(code)

    for user in CustomUser.objects.filter(department_ref__isnull=True).exclude(department__isnull=True):
        clean = (user.department or '').strip().lower()
        if clean in dept_by_key:
            user.department_ref = dept_by_key[clean]
            user.save(update_fields=['department_ref'])


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0002_customuser_address_customuser_bio_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='Department',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=20, unique=True)),
                ('name', models.CharField(max_length=120, unique=True)),
                ('description', models.TextField(blank=True)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'ordering': ['name'],
            },
        ),
        migrations.CreateModel(
            name='AuditLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('action', models.CharField(db_index=True, max_length=80)),
                ('target_type', models.CharField(blank=True, max_length=60)),
                ('target_id', models.CharField(blank=True, max_length=64)),
                ('summary', models.CharField(blank=True, max_length=255)),
                ('metadata', models.JSONField(blank=True, default=dict)),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='audit_logs', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddField(
            model_name='customuser',
            name='department_ref',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='members', to='users.department'),
        ),
        migrations.AddField(
            model_name='customuser',
            name='enrollment_number',
            field=models.CharField(blank=True, max_length=40, null=True, unique=True),
        ),
        migrations.AddField(
            model_name='customuser',
            name='semester',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_departments, migrations.RunPython.noop),
    ]
