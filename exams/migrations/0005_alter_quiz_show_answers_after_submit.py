from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('exams', '0004_course_enrollment_attempt_and_quiz_fields'),
    ]

    operations = [
        migrations.AlterField(
            model_name='quiz',
            name='show_answers_after_submit',
            field=models.BooleanField(default=False),
        ),
    ]
