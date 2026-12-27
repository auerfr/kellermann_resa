import os

from django.contrib.auth.models import User

from signalements import photos as photos_srv
from signalements.models import Evenement, Photo, Signalement

from .base import BaseSignalements, image_jpeg


class SuppressionTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.admin = self.creer_admin()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.s = self.creer_signalement()
        Evenement.objects.create(signalement=self.s, type=Evenement.CREATION, texte="x")
        photos_srv.enregistrer(self.s, photos_srv.reencoder(image_jpeg()))
        self.url = f"/ca/signalements/{self.s.pk}/supprimer/"

    def test_confirmation_requise(self):
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, "irréversible")
        self.assertContains(r, "1 photo")
        self.client.post(self.url, {"confirmation": "mauvais"})
        self.client.post(self.url, {})
        self.assertTrue(Signalement.objects.filter(pk=self.s.pk).exists())

    def test_suppression_complete(self):
        chemin = Photo.objects.get().chemin_absolu()
        self.assertTrue(os.path.exists(chemin))
        self.client.force_login(self.admin)
        with self.assertLogs("signalements.views_gestion", "WARNING"):
            r = self.client.post(self.url, {"confirmation": self.s.numero}, follow=True)
        self.assertContains(r, "supprimé définitivement")
        self.assertFalse(Signalement.objects.exists())
        self.assertFalse(Photo.objects.exists())
        self.assertFalse(Evenement.objects.exists())
        self.assertFalse(os.path.exists(chemin))

    def test_reserve_aux_administrateurs(self):
        self.client.force_login(self.alice.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"confirmation": self.s.numero}).status_code, 403)
        self.assertNotContains(self.client.get(f"/ca/signalements/{self.s.pk}/"), "Supprimer ce signalement")
        self.assertTrue(Signalement.objects.exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(f"/ca/signalements/{self.s.pk}/"), "Supprimer ce signalement")
