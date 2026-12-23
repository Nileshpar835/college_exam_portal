from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('exams', '0005_alter_quiz_show_answers_after_submit'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='enrollment',
            index=models.Index(fields=['student', 'is_active'], name='enr_student_active_idx'),
        ),
        migrations.AddIndex(
            model_name='quiz',
            index=models.Index(fields=['is_published', '-created_at'], name='quiz_pub_created_idx'),
        ),
        migrations.AddIndex(
            model_name='result',
            index=models.Index(fields=['quiz', '-completed_at'], name='res_quiz_comp_idx'),
        ),
        migrations.AddIndex(
            model_name='result',
            index=models.Index(fields=['user', '-completed_at'], name='res_user_comp_idx'),
        ),
        migrations.AddIndex(
            model_name='result',
            index=models.Index(fields=['passed'], name='res_passed_idx'),
        ),
    ]
