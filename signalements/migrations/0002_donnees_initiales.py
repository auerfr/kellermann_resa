from django.db import migrations


def creer(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    Group.objects.get_or_create(name="CA Signalements")
    Parametres = apps.get_model("signalements", "ParametresSignalements")
    if not Parametres.objects.filter(pk=1).exists():
        Parametres.objects.create(pk=1)


class Migration(migrations.Migration):
    dependencies = [
        ("signalements", "0001_initial"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]
    operations = [migrations.RunPython(creer, migrations.RunPython.noop)]
