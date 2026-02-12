from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('decisionspace', '0007_decisionspace_target_countries'),
    ]

    operations = [
        migrations.AlterField(
            model_name='decisionprompt',
            name='source',
            field=models.CharField(
                choices=[
                    ('ai_generated', 'AI Generated'),
                    ('manual', 'Manual'),
                    ('validated', 'Validated'),
                    ('web_discovered', 'Web Discovered'),
                ],
                default='manual',
                help_text='How this prompt was created',
                max_length=20,
            ),
        ),
    ]
