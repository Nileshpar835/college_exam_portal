from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('users', '0003_department_auditlog_user_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='customuser',
            name='must_change_password',
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddIndex(
            model_name='customuser',
            index=models.Index(fields=['role', 'is_active'], name='usr_role_active_idx'),
        ),
    ]
