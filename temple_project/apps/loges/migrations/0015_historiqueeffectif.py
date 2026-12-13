from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('loges', '0014_loge_contact_reservations'),
    ]

    operations = [
        migrations.CreateModel(
            name='HistoriqueEffectif',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('effectif_total', models.PositiveIntegerField()),
                ('effectif_moyen_agapes', models.PositiveIntegerField(default=0)),
                ('enregistre_le', models.DateTimeField(auto_now_add=True)),
                ('source', models.CharField(
                    choices=[('portail', 'Portail loge'), ('admin', 'Administration')],
                    default='portail', max_length=10,
                )),
                ('loge', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='historique_effectifs',
                    to='loges.loge',
                )),
            ],
            options={
                'verbose_name': 'Historique effectif',
                'verbose_name_plural': 'Historiques effectifs',
                'ordering': ['-enregistre_le'],
            },
        ),
    ]
