from django.contrib.auth.models import User
from django.core import mail

from signalements.acces import membre_actif
from signalements.models import MembreCA

from .base import BaseSignalements

URL = "/ca/signalements/membres/"


class AjoutMembreTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.admin = self.creer_admin()
        self.client.force_login(self.admin)

    def _ajouter(self, **extra):
        donnees = {"action": "ajouter", "nom_affiche": "Claire", "fonction": "Trésorière",
                   "mail": "Claire@Example.org", "inviter": "on"}
        donnees.update(extra)
        return self.client.post(URL, donnees, follow=True)

    def test_ajout_avec_invitation(self):
        r = self._ajouter(notifie_nouveaux="on")
        m = MembreCA.objects.get()
        self.assertEqual((m.nom_affiche, m.fonction, m.mail, m.notifie_nouveaux, m.actif),
                         ("Claire", "Trésorière", "claire@example.org", True, True))
        self.assertEqual(m.user.username, "ca.claire@example.org")
        self.assertFalse(m.user.is_staff or m.user.is_superuser)
        self.assertFalse(m.user.has_usable_password())
        self.assertIsNotNone(membre_actif(m.user))
        self.assertEqual(mail.outbox[0].to, ["claire@example.org"])
        self.assertIn("Définir mon mot de passe", mail.outbox[0].body)
        self.assertContains(r, "invitation envoyée")

    def test_ajout_sans_invitation(self):
        self._ajouter(inviter="")
        self.assertTrue(MembreCA.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_jamais_rattache_a_un_compte_existant(self):
        User.objects.create_user(username="quelquun", email="claire@example.org", password="x-Test-123456")
        r = self._ajouter()
        self.assertFalse(MembreCA.objects.exists())
        self.assertContains(r, "appartient déjà à un compte")
        r = self._ajouter(mail="admin@example.org")
        self.assertFalse(MembreCA.objects.exists())

    def test_doublon_de_membre_refuse(self):
        self._ajouter()
        r = self._ajouter(nom_affiche="Autre")
        self.assertEqual(MembreCA.objects.count(), 1)
        self.assertContains(r, "appartient déjà à un compte")

    def test_champs_obligatoires(self):
        r = self._ajouter(nom_affiche="", mail="pas-une-adresse")
        self.assertFalse(MembreCA.objects.exists())
        self.assertContains(r, "Indiquez le nom affiché.")
        self.assertContains(r, "Adresse mail invalide.")

    def test_reserve_aux_administrateurs(self):
        alice = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(alice.user)
        r = self.client.post(URL, {"action": "ajouter", "nom_affiche": "X", "mail": "x@example.org"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(MembreCA.objects.count(), 1)

    def test_mise_a_jour_des_cases_toujours_possible(self):
        alice = self.creer_membre("Alice", "alice@example.org")
        self.client.post(URL, {f"actif_{alice.pk}": "on", f"notifie_{alice.pk}": "on"})
        alice.refresh_from_db()
        self.assertTrue(alice.notifie_nouveaux)


class MobileTests(BaseSignalements):
    def test_bootstrap_servi_par_le_site_et_manifeste_back_office(self):
        self.passer_en_production()
        r = self.client.get("/signalement/")
        self.assertContains(r, "signalements/vendor/bootstrap-5.3.3.min.css")
        self.assertNotContains(r, "cdn.jsdelivr.net")
        self.assertNotContains(r, "manifest.webmanifest")
        self.assertContains(r, 'class="sig-envoi"')
        self.assertContains(r, 'data-sujet="Fuite d&#x27;eau"')
        self.assertContains(r, 'id="memoriser-contact"')
        r = self.client.get("/ca/signalements/connexion/")
        self.assertContains(r, "signalements/manifest.webmanifest")

    def test_liste_en_cartes(self):
        alice = self.creer_membre("Alice", "alice@example.org")
        self.creer_signalement(sujet="Porte qui grince")
        self.client.force_login(alice.user)
        r = self.client.get("/ca/signalements/")
        self.assertContains(r, 'class="sig-carte-sig')
        self.assertContains(r, "Porte qui grince", count=2)
