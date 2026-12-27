from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0024_tresorier_rib'),
    ]

    operations = [
        migrations.AddField(
            model_name='facture',
            name='type_facture',
            field=models.CharField(
                choices=[('annuelle', 'Cotisations annuelles'), ('ponctuelle', 'Ponctuelle — événement')],
                default='annuelle',
                db_index=True,
                max_length=20,
            ),
        ),
        migrations.RemoveConstraint(
            model_name='facture',
            name='finance_facture_loge_saison_uniq',
        ),
        migrations.AddConstraint(
            model_name='facture',
            constraint=models.UniqueConstraint(
                condition=models.Q(type_facture='annuelle'),
                fields=['loge', 'saison'],
                name='finance_facture_loge_saison_uniq',
            ),
        ),
    ]
