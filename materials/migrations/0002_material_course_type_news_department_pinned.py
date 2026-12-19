import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('exams', '0004_course_enrollment_attempt_and_quiz_fields'),
        ('materials', '0001_initial'),
        ('users', '0003_department_auditlog_user_fields'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='news',
            options={'ordering': ['-is_pinned', '-created_at']},
        ),
        migrations.AddField(
            model_name='news',
            name='department',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='news_items', to='users.department'),
        ),
        migrations.AddField(
            model_name='news',
            name='is_pinned',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='studymaterial',
            name='course',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='materials', to='exams.course'),
        ),
        migrations.AddField(
            model_name='studymaterial',
            name='material_type',
            field=models.CharField(choices=[('pdf', 'PDF Document'), ('link', 'External Link'), ('notes', 'Lecture Notes')], default='pdf', max_length=16),
        ),
        migrations.AddField(
            model_name='studymaterial',
            name='updated_at',
            field=models.DateTimeField(auto_now=True),
        ),
    ]
