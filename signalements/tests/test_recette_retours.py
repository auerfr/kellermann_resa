"""Corrections issues de la recette du 27/12/2026."""
from unittest import mock

from django.core import mail

from signalements import mails
from signalements.models import Signalement

from .base import BaseSignalements

PANNE_SMTP = mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages",
                        side_effect=OSError("SMTP indisponible"))


class EchecsDEnvoiTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.passer_en_production()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.bob = self.creer_membre("Bob", "bob@example.org")
        self.s = self.creer_signalement()
        self.client.force_login(self.alice.user)

    def test_assignation_mail_en_echec_signale_et_journalise(self):
        with PANNE_SMTP, self.assertLogs("signalements.mails", "ERROR") as journal:
            r = self.client.post(f"/ca/signalements/{self.s.pk}/assigner/", {"membre": self.bob.pk}, follow=True)
        self.s.refresh_from_db()
        self.assertEqual(self.s.assigne_a, self.bob)
        self.assertContains(r, "le mail n&#x27;a pas pu être envoyé")
        self.assertIn("assigné", journal.output[0])

    def test_assignation_mail_reussi(self):
        r = self.client.post(f"/ca/signalements/{self.s.pk}/assigner/", {"membre": self.bob.pk}, follow=True)
        self.assertContains(r, "un mail a été envoyé")
        self.assertEqual(mail.outbox[0].to, ["bob@example.org"])

    def test_cloture_mail_en_echec_signalee(self):
        with PANNE_SMTP, self.assertLogs("signalements.mails", "ERROR"):
            r = self.client.post(f"/ca/signalements/{self.s.pk}/fermer/", {"message_cloture": "Réparé."}, follow=True)
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.FERME)
        self.assertContains(r, "n&#x27;a pas pu être envoyé")

    def test_depot_reste_enregistre_si_le_mail_echoue(self):
        self.client.logout()
        self.alice.notifie_nouveaux = True
        self.alice.save()
        with PANNE_SMTP, self.assertLogs("signalements.mails", "ERROR"):
            r = self.client.post("/signalement/", self.donnees_formulaire(), HTTP_X_REQUESTED_WITH="fetch")
        self.assertTrue(r.json()["ok"])
        self.assertEqual(Signalement.objects.count(), 2)

    def test_resultats_distincts(self):
        self.assertEqual(mails.envoyer_mail_metier("s", "c", []), [])
        with PANNE_SMTP, self.assertLogs("signalements.mails", "ERROR"):
            self.assertIsInstance(mails.envoyer_mail_metier("s", "c", ["x@example.org"]), mails.EchecEnvoi)
            self.assertFalse(mails.mail_invitation(self.bob, "https://exemple.test"))


class InterfaceTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.passer_en_production()

    def test_adresse_sans_barre_finale_redirige_vers_le_formulaire(self):
        r = self.client.get("/signalement")
        self.assertEqual(r.status_code, 301)
        self.assertEqual(r["Location"], "/signalement/")

    def test_page_de_depot_a_une_barre_de_progression(self):
        self.assertContains(self.client.get("/signalement/"), 'id="progression-envoi"')

    def test_fiche_enregistrement_automatique_et_visionneuse(self):
        alice = self.creer_membre("Alice", "alice@example.org")
        s = self.creer_signalement()
        self.client.force_login(alice.user)
        r = self.client.get(f"/ca/signalements/{s.pk}/")
        self.assertContains(r, "data-auto-envoi")
        self.assertContains(r, 'id="sig-visionneuse"')
        self.assertNotContains(r, 'target="_blank"')

    def test_depot_lent_journalise(self):
        with mock.patch("signalements.views_public.SEUIL_LENTEUR_S", -1), \
                self.assertLogs("signalements.views_public", "WARNING") as journal:
            self.client.post("/signalement/", self.donnees_formulaire())
        self.assertIn("traité en", journal.output[0])
