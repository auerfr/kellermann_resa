from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0023_add_modele_cotisation'),
    ]

    operations = [
        migrations.AddField(
            model_name='parametres',
            name='tresorier_nom',
            field=models.CharField(
                blank=True, max_length=100,
                help_text="Nom complet du/de la trésorier(e) tel qu'il apparaît sur les factures."),
        ),
        migrations.AddField(
            model_name='parametres',
            name='tresorier_titre',
            field=models.CharField(
                blank=True, default='Trésorier(e) Kellermann', max_length=80,
                help_text="Titre affiché sous le nom sur les factures."),
        ),
        migrations.AddField(
            model_name='parametres',
            name='tresorier_email',
            field=models.EmailField(blank=True),
        ),
        migrations.AddField(
            model_name='parametres',
            name='tresorier_telephone',
            field=models.CharField(blank=True, max_length=30),
        ),
        migrations.AddField(
            model_name='parametres',
            name='tresorier_adresse',
            field=models.CharField(
                blank=True, max_length=200,
                help_text="Adresse postale du/de la trésorier(e) pour envoi de chèques."),
        ),
        migrations.AddField(
            model_name='parametres',
            name='iban',
            field=models.CharField(
                blank=True, default='FR76 1470 7001 0100 1194 4438 897', max_length=50,
                help_text="IBAN du compte bancaire de l'association."),
        ),
        migrations.AddField(
            model_name='parametres',
            name='bic',
            field=models.CharField(
                blank=True, default='CCBPFRPPMTZ', max_length=20,
                help_text="BIC / Code SWIFT."),
        ),
    ]
