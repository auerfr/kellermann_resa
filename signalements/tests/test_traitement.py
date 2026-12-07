from django.core import mail
from django.urls import reverse

from signalements import photos as photos_srv
from signalements.models import Evenement, Signalement

from .base import BaseSignalements, image_jpeg


class TraitementTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.passer_en_production()
        self.alice = self.creer_membre("Alice", "alice@example.org", notifie=True)
        self.bob = self.creer_membre("Bob", "bob@example.org")
        self.s = self.creer_signalement()
        self.client.force_login(self.alice.user)

    def url(self, nom):
        return reverse(f"signalements:{nom}", args=[self.s.pk])

    def test_liste_et_fiche(self):
        r = self.client.get(reverse("signalements:liste"))
        self.assertContains(r, self.s.numero)
        r = self.client.get(self.url("fiche"))
        self.assertContains(r, "Fuite cuisine")
        self.assertContains(r, 'href="mailto:declarant@example.org"')
        self.assertContains(r, "Alice (Maintenance)")

    def test_liste_exclut_fermes_par_defaut_filtres_et_recherche(self):
        ferme = self.creer_signalement(sujet="Porte réparée", statut=Signalement.FERME)
        autre = self.creer_signalement(sujet="Chauffage", lieu="Temple Lafayette", assigne_a=self.alice)
        r = self.client.get(reverse("signalements:liste"))
        self.assertNotContains(r, ferme.numero)
        self.assertContains(r, autre.numero)
        r = self.client.get(reverse("signalements:liste"), {"statut": "tous"})
        self.assertContains(r, ferme.numero)
        r = self.client.get(reverse("signalements:liste"), {"assigne": "moi"})
        self.assertContains(r, autre.numero)
        self.assertNotContains(r, self.s.numero)
        r = self.client.get(reverse("signalements:liste"), {"assigne": "aucun"})
        self.assertContains(r, self.s.numero)
        self.assertNotContains(r, autre.numero)
        r = self.client.get(reverse("signalements:liste"), {"q": "lafayette"})
        self.assertContains(r, autre.numero)
        self.assertNotContains(r, self.s.numero)
        r = self.client.get(reverse("signalements:liste"), {"q": "évier"})  # recherche dans la description
        self.assertContains(r, self.s.numero)

    def test_commentaire_sans_mail(self):
        self.client.post(self.url("commenter"), {"texte": "Je passe jeudi."})
        e = self.s.evenements.get(type=Evenement.COMMENTAIRE)
        self.assertEqual(e.auteur, self.alice)
        self.assertEqual(len(mail.outbox), 0)

    def test_changement_de_statut_sans_mail(self):
        self.client.post(self.url("statut"), {"statut": Signalement.EN_ATTENTE})
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.EN_ATTENTE)
        self.assertEqual(len(mail.outbox), 0)
        # Fermer ne passe pas par le changement de statut
        self.client.post(self.url("statut"), {"statut": Signalement.FERME})
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.EN_ATTENTE)

    def test_assignation_a_autrui_envoie_un_mail(self):
        self.client.post(self.url("assigner"), {"membre": self.bob.pk})
        self.s.refresh_from_db()
        self.assertEqual(self.s.assigne_a, self.bob)
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["bob@example.org"])
        self.assertIn(self.s.numero, m.subject)
        self.assertIn("Alice (Maintenance)", m.body)
        self.assertIn(f"/ca/signalements/{self.s.pk}/", m.body)
        self.assertEqual(self.s.evenements.get(type=Evenement.ASSIGNATION).auteur, self.alice)

    def test_auto_assignation_sans_mail(self):
        self.client.post(self.url("m_assigner"))
        self.s.refresh_from_db()
        self.assertEqual(self.s.assigne_a, self.alice)
        self.client.post(self.url("assigner"), {"membre": ""})  # retrait : pas de mail non plus
        self.client.post(self.url("assigner"), {"membre": self.alice.pk})
        self.assertEqual(len(mail.outbox), 0)

    def test_membre_inactif_non_assignable(self):
        self.bob.actif = False
        self.bob.save()
        self.client.post(self.url("assigner"), {"membre": self.bob.pk})
        self.s.refresh_from_db()
        self.assertIsNone(self.s.assigne_a)

    def test_cloture_sans_message_impossible(self):
        self.client.post(self.url("fermer"), {"message_cloture": ""})
        self.client.post(self.url("fermer"), {"message_cloture": "   "})
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.NOUVEAU)
        self.assertEqual(len(mail.outbox), 0)

    def test_cloture_mail_declarant_sans_commentaire_interne(self):
        self.client.post(self.url("commenter"), {"texte": "SECRET-INTERNE : devis trop cher"})
        self.client.post(self.url("fermer"), {"message_cloture": "Le robinet a été changé."})
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.FERME)
        self.assertIsNotNone(self.s.ferme_le)
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["declarant@example.org"])
        self.assertEqual(m.subject, f"[Kellermann] Votre signalement {self.s.numero} est traité")
        self.assertIn("Bonjour Jean,", m.body)
        self.assertIn("Le robinet a été changé.", m.body)
        self.assertIn(self.params.mail_signature, m.body)
        self.assertNotIn("SECRET-INTERNE", m.body)

    def test_cloture_sans_mail_declarant(self):
        s = self.creer_signalement(contact_mail=None)
        self.client.post(reverse("signalements:fermer", args=[s.pk]), {"message_cloture": "Fait."})
        s.refresh_from_db()
        self.assertEqual(s.statut, Signalement.FERME)
        self.assertEqual(len(mail.outbox), 0)

    def test_reouverture_sans_mail_historique_conserve(self):
        self.client.post(self.url("fermer"), {"message_cloture": "Premier message."})
        mail.outbox.clear()
        self.client.post(self.url("rouvrir"))
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, Signalement.EN_COURS)
        self.assertIsNone(self.s.ferme_le)
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(self.s.evenements.filter(type=Evenement.CLOTURE, texte="Premier message.").exists())
        self.assertTrue(self.s.evenements.filter(type=Evenement.REOUVERTURE).exists())

    def test_correction_sujet_lieu_mais_pas_description(self):
        self.client.post(self.url("corriger"), {"sujet": "Fuite évier cuisine", "lieu": "Cuisine",
                                                "description": "modifiée"})
        self.s.refresh_from_db()
        self.assertEqual((self.s.sujet, self.s.lieu), ("Fuite évier cuisine", "Cuisine"))
        self.assertEqual(self.s.description, "Ça goutte sous l'évier depuis hier.")
        self.assertEqual(self.s.evenements.filter(type=Evenement.CORRECTION).count(), 2)


class MailNouveauSignalementTests(BaseSignalements):
    def test_seulement_membres_notifies_et_actifs(self):
        self.passer_en_production()
        self.creer_membre("Alice", "alice@example.org", notifie=True)
        self.creer_membre("Bob", "bob@example.org", notifie=False)
        self.creer_membre("Carole", "carole@example.org", notifie=True, actif=False)
        self.client.post("/signalement/", {**self.donnees_formulaire(), "photos": [image_jpeg()]})
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["alice@example.org"])
        s = Signalement.objects.get()
        self.assertIn(s.numero, m.subject)
        self.assertIn("Photos : 1", m.body)
        self.assertIn("Lieu : Hall", m.body)
        self.assertIn(f"/ca/signalements/{s.pk}/", m.body)


class RedirectionRecetteTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org", notifie=True)
        self.bob = self.creer_membre("Bob", "bob@example.org")
        self.params.mails_recette = "recette1@example.org\nrecette2@example.org"
        self.params.save()

    def test_mails_metier_rediriges(self):
        self.client.get(f"/signalement/?recette={self.params.jeton_recette}")
        self.client.post("/signalement/", self.donnees_formulaire(contact_mail="declarant@example.org"))
        s = Signalement.objects.get()
        self.client.force_login(self.alice.user)
        self.client.post(reverse("signalements:assigner", args=[s.pk]), {"membre": self.bob.pk})
        self.client.post(reverse("signalements:fermer", args=[s.pk]), {"message_cloture": "Fait."})
        self.assertEqual(len(mail.outbox), 3)
        reels = ["alice@example.org", "bob@example.org", "declarant@example.org"]
        for m, reel in zip(mail.outbox, reels):
            self.assertEqual(m.to, ["recette1@example.org", "recette2@example.org"])
            self.assertTrue(m.subject.startswith("[TEST] "))
            self.assertTrue(m.body.startswith(f"Destinataire réel en production : {reel}"))

    def test_sans_adresse_de_recette_aucun_mail_metier_et_avertissement(self):
        self.params.mails_recette = ""
        self.params.save()
        s = self.creer_signalement(est_test=True)
        self.client.force_login(self.alice.user)
        r = self.client.get(reverse("signalements:liste"))
        self.assertContains(r, "aucun mail métier n'est envoyé")
        self.client.post(reverse("signalements:assigner", args=[s.pk]), {"membre": self.bob.pk})
        self.assertEqual(len(mail.outbox), 0)

    def test_invitation_jamais_redirigee(self):
        admin = self.creer_admin()
        self.client.force_login(admin)
        self.client.post(reverse("signalements:inviter_membre", args=[self.bob.pk]))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["bob@example.org"])
        self.assertNotIn("[TEST]", mail.outbox[0].subject)

    def test_mot_de_passe_oublie_jamais_redirige(self):
        self.client.post(reverse("signalements:mdp_oublie"), {"mail": "BOB@example.org"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["bob@example.org"])
        self.assertNotIn("[TEST]", mail.outbox[0].subject)


class PhotosProtegeesTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.s = self.creer_signalement()
        self.photo = photos_srv.enregistrer(self.s, photos_srv.reencoder(image_jpeg()))
        self.url = reverse("signalements:photo", args=[self.photo.uuid])

    def test_photo_inaccessible_sans_connexion(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn("/ca/signalements/connexion/", r.url)

    def test_photo_pas_dans_media(self):
        self.assertFalse(self.url.startswith("/media/"))
        self.assertEqual(self.client.get("/media/" + self.photo.fichier).status_code, 404)

    def test_photo_accessible_membre_et_admin(self):
        membre = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(membre.user)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/jpeg")
        self.client.force_login(self.creer_admin())
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_photo_refusee_membre_inactif(self):
        membre = self.creer_membre("Alice", "alice@example.org", actif=False)
        self.client.force_login(membre.user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
