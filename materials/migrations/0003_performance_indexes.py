from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('materials', '0002_material_course_type_news_department_pinned'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='studymaterial',
            index=models.Index(fields=['-created_at'], name='mat_created_idx'),
        ),
        migrations.AddIndex(
            model_name='news',
            index=models.Index(fields=['-is_pinned', '-created_at'], name='news_pin_created_idx'),
        ),
    ]
