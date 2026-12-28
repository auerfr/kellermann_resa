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


class SuppressionEnBlocTests(BaseSignalements):
    URL = "/ca/signalements/supprimer/"

    def setUp(self):
        super().setUp()
        self.admin = self.creer_admin()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.s1 = self.creer_signalement(sujet="Premier")
        self.s2 = self.creer_signalement(sujet="Deuxième")
        self.s3 = self.creer_signalement(sujet="Troisième")
        photos_srv.enregistrer(self.s1, photos_srv.reencoder(image_jpeg()))

    def ids(self, *sigs):
        return [str(s.pk) for s in sigs]

    def test_cases_a_cocher_pour_les_administrateurs_seulement(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get("/ca/signalements/"), 'id="form-lot"')
        self.client.force_login(self.alice.user)
        self.assertNotContains(self.client.get("/ca/signalements/"), 'id="form-lot"')

    def test_page_de_confirmation_puis_suppression(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.URL, {"ids": self.ids(self.s1, self.s2)})
        self.assertContains(r, "Supprimer définitivement 2 signalements ?")
        self.assertContains(r, "1 photo")
        self.assertEqual(Signalement.objects.count(), 3)
        r = self.client.post(self.URL, {"ids": self.ids(self.s1, self.s2), "confirmation": "non"})
        self.assertContains(r, "Mot de confirmation incorrect")
        self.assertEqual(Signalement.objects.count(), 3)
        chemin = Photo.objects.get().chemin_absolu()
        with self.assertLogs("signalements.views_gestion", "WARNING"):
            r = self.client.post(self.URL, {"ids": self.ids(self.s1, self.s2), "confirmation": "supprimer"},
                                 follow=True)
        self.assertContains(r, "2 signalements supprimés définitivement")
        self.assertEqual(list(Signalement.objects.values_list("pk", flat=True)), [self.s3.pk])
        self.assertFalse(Photo.objects.exists())
        self.assertFalse(os.path.exists(chemin))

    def test_selection_vide(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.URL, {"confirmation": "SUPPRIMER"}, follow=True)
        self.assertContains(r, "Aucun signalement sélectionné.")
        self.assertEqual(Signalement.objects.count(), 3)

    def test_reserve_aux_administrateurs(self):
        self.client.force_login(self.alice.user)
        r = self.client.post(self.URL, {"ids": self.ids(self.s1), "confirmation": "SUPPRIMER"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Signalement.objects.count(), 3)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.URL).status_code, 405)
