from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reservations', '0029_demandemodificationreservation'),
    ]

    operations = [
        migrations.AddField(
            model_name='reservation',
            name='facturable',
            field=models.BooleanField(
                default=True,
                help_text="Décocher si cette occupation ne doit pas être facturée (accord préalable, tenue funèbre gratuite…)",
            ),
        ),
    ]
