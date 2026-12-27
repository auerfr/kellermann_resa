from django.db import migrations

ZONES = ["Rez-de-chaussée", "1er étage", "2e étage", "Extérieur"]


def creer(apps, schema_editor):
    Zone = apps.get_model("signalements", "Zone")
    for i, nom in enumerate(ZONES):
        Zone.objects.get_or_create(nom=nom, defaults={"ordre": (i + 1) * 10})


class Migration(migrations.Migration):
    dependencies = [("signalements", "0003_zone_lieu")]
    operations = [migrations.RunPython(creer, migrations.RunPython.noop)]
