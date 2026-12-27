from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('administration', '0026_campagne_envoi'),
    ]

    # Ne fait plus rien : le champ Parametres.schema_actif est déjà créé par 0020_ag_schema_decision.
    # Sur une base neuve, le recréer ici provoquait « duplicate column name: schema_actif_id ».
    # Les bases où 0027 est déjà marquée appliquée (production) ne sont pas concernées.
    operations = []
