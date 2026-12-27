from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('loges', '0012_loge_membre_association'),
    ]

    operations = [
        migrations.AddField(
            model_name='loge',
            name='date_maj_effectif',
            field=models.DateTimeField(blank=True, null=True, verbose_name='Date MàJ effectif'),
        ),
    ]
