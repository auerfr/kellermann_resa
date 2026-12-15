from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('loges', '0013_loge_date_maj_effectif'),
    ]

    operations = [
        migrations.AddField(
            model_name='loge',
            name='nom_reservations',
            field=models.CharField(blank=True, default='', max_length=200,
                                   verbose_name='Nom du contact réservations',
                                   help_text='Personne qui gère les réservations et le portail. Si vide, l\'email officiel est utilisé.'),
        ),
        migrations.AddField(
            model_name='loge',
            name='email_reservations',
            field=models.EmailField(blank=True, verbose_name='Email réservations',
                                    help_text='Email auquel envoyer les liens portail et campagnes.'),
        ),
        migrations.AddField(
            model_name='loge',
            name='telephone_reservations',
            field=models.CharField(blank=True, default='', max_length=30,
                                   verbose_name='Téléphone réservations'),
        ),
        migrations.AlterField(
            model_name='loge',
            name='nom_contact',
            field=models.CharField(blank=True, default='', max_length=200,
                                   verbose_name='Nom du vénérable / représentant officiel'),
        ),
        migrations.AlterField(
            model_name='loge',
            name='email',
            field=models.EmailField(blank=True, verbose_name='Email officiel'),
        ),
        migrations.AlterField(
            model_name='loge',
            name='telephone',
            field=models.CharField(blank=True, default='', max_length=30,
                                   verbose_name='Téléphone officiel'),
        ),
    ]
