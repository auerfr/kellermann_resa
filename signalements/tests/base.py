import io
import shutil
import tempfile

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from signalements.models import NOM_GROUPE_CA, MembreCA, ParametresSignalements, Signalement


def image_jpeg(largeur=200, hauteur=100, couleur=(200, 30, 30), exif=None, nom="photo.jpg"):
    buf = io.BytesIO()
    img = Image.new("RGB", (largeur, hauteur), couleur)
    if exif is not None:
        img.save(buf, "JPEG", exif=exif)
    else:
        img.save(buf, "JPEG")
    return SimpleUploadedFile(nom, buf.getvalue(), content_type="image/jpeg")


class BaseSignalements(TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        surcharge = override_settings(SIGNALEMENTS_PRIVATE_ROOT=self.dossier)
        surcharge.enable()
        self.addCleanup(surcharge.disable)
        self.params = ParametresSignalements.get()

    # ── Aides ───────────────────────────────────────────────────────────────
    def passer_en_production(self):
        self.params.mode = ParametresSignalements.MODE_PRODUCTION
        self.params.save()

    def creer_membre(self, nom, mail, notifie=False, actif=True, groupe=True):
        user = User.objects.create_user(username=f"ca.{mail}", email=mail, password="MotDePasse-Test-123")
        if groupe:
            user.groups.add(Group.objects.get(name=NOM_GROUPE_CA))
        return MembreCA.objects.create(user=user, nom_affiche=nom, fonction="Maintenance", mail=mail,
                                       notifie_nouveaux=notifie, actif=actif)

    def creer_admin(self):
        return User.objects.create_user(username="admin-test", email="admin@example.org",
                                        password="MotDePasse-Test-123", is_staff=True)

    def creer_signalement(self, **champs):
        valeurs = {"sujet": "Fuite cuisine", "description": "Ça goutte sous l'évier depuis hier.",
                   "contact_mail": "declarant@example.org", "contact_nom": "Jean"}
        valeurs.update(champs)
        return Signalement.creer(**valeurs)

    def donnees_formulaire(self, **extra):
        d = {"sujet": "Ampoule grillée", "lieu": "Hall",
             "description": "L'ampoule du hall ne fonctionne plus.", "contact_nom": "",
             "contact_tel": "", "contact_mail": ""}
        d.update(extra)
        return d
