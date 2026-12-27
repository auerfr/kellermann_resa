from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0025_facture_type_ponctuelle'),
        ('loges', '0013_loge_date_maj_effectif'),
    ]

    operations = [
        migrations.CreateModel(
            name='CampagneEnvoi',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date_envoi', models.DateTimeField(default=django.utils.timezone.now)),
                ('email_dest', models.EmailField(max_length=254)),
                ('sujet', models.CharField(blank=True, max_length=200)),
                ('loge', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='campagne_envois', to='loges.loge')),
            ],
            options={
                'verbose_name': 'Envoi campagne cotisations',
                'verbose_name_plural': 'Envois campagne cotisations',
                'ordering': ['-date_envoi'],
            },
        ),
    ]
