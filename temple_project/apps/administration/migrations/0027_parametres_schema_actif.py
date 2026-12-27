import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0026_campagne_envoi'),
    ]

    operations = [
        migrations.AddField(
            model_name='parametres',
            name='schema_actif',
            field=models.ForeignKey(
                blank=True,
                help_text='Schéma de tarification voté en AG et actuellement en vigueur.',
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='+',
                to='administration.schematarification',
            ),
        ),
    ]
