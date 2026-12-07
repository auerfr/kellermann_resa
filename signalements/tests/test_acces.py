from django.contrib.auth.models import User
from django.core import mail
from django.urls import reverse

from signalements.models import Evenement

from .base import BaseSignalements

PAGES_GESTION = ["parametres", "membres", "passage_production"]


class AccesTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.s = self.creer_signalement()

    def test_anonyme_redirige_vers_connexion_avec_next(self):
        url = reverse("signalements:fiche", args=[self.s.pk])
        r = self.client.get(url)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, f"/ca/signalements/connexion/?next=%2Fca%2Fsignalements%2F{self.s.pk}%2F")

    def test_membre_inactif_refuse(self):
        m = self.creer_membre("Alice", "alice@example.org", actif=False)
        self.client.force_login(m.user)
        self.assertEqual(self.client.get(reverse("signalements:liste")).status_code, 403)
        self.assertEqual(self.client.post(reverse("signalements:commenter", args=[self.s.pk]),
                                          {"texte": "x"}).status_code, 403)

    def test_membre_inactif_ne_peut_pas_se_connecter(self):
        self.creer_membre("Alice", "alice@example.org", actif=False)
        r = self.client.post(reverse("signalements:connexion"),
                             {"identifiant": "alice@example.org", "mot_de_passe": "MotDePasse-Test-123"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_utilisateur_hors_groupe_refuse(self):
        m = self.creer_membre("Alice", "alice@example.org", groupe=False)
        self.client.force_login(m.user)
        self.assertEqual(self.client.get(reverse("signalements:liste")).status_code, 403)

    def test_utilisateur_quelconque_refuse(self):
        u = User.objects.create_user("quelquun", "q@example.org", "MotDePasse-Test-123")
        self.client.force_login(u)
        self.assertEqual(self.client.get(reverse("signalements:liste")).status_code, 403)

    def test_connexion_par_mail_session_longue_et_next(self):
        self.creer_membre("Alice", "alice@example.org")
        fiche = reverse("signalements:fiche", args=[self.s.pk])
        r = self.client.post(reverse("signalements:connexion") + f"?next={fiche}",
                             {"identifiant": "Alice@Example.org", "mot_de_passe": "MotDePasse-Test-123"})
        self.assertRedirects(r, fiche)
        self.assertGreater(self.client.session.get_expiry_age(), 30 * 24 * 3600)

    def test_next_externe_ignore(self):
        self.creer_membre("Alice", "alice@example.org")
        r = self.client.post(reverse("signalements:connexion") + "?next=https://malveillant.example.org/",
                             {"identifiant": "alice@example.org", "mot_de_passe": "MotDePasse-Test-123"})
        self.assertRedirects(r, reverse("signalements:liste"))

    def test_membre_ca_n_accede_pas_au_reste_du_site(self):
        m = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(m.user)
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        self.assertEqual(self.client.get("/django-admin/").status_code, 302)


class SeparationProfilsTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.s = self.creer_signalement()
        self.admin = self.creer_admin()
        self.membre = self.creer_membre("Alice", "alice@example.org")

    def test_admin_non_membre_ne_peut_pas_traiter(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("signalements:fiche", args=[self.s.pk])).status_code, 200)
        for nom, donnees in [("commenter", {"texte": "x"}), ("m_assigner", {}),
                             ("assigner", {"membre": self.membre.pk}),
                             ("fermer", {"message_cloture": "x"}), ("statut", {"statut": "en_cours"})]:
            r = self.client.post(reverse(f"signalements:{nom}", args=[self.s.pk]), donnees)
            self.assertEqual(r.status_code, 403, nom)
        self.s.refresh_from_db()
        self.assertEqual(self.s.statut, "nouveau")
        self.assertIsNone(self.s.assigne_a)
        self.assertFalse(self.s.evenements.exclude(type=Evenement.CREATION).exists())

    def test_admin_non_membre_absent_de_l_assignation(self):
        self.client.force_login(self.membre.user)
        r = self.client.get(reverse("signalements:fiche", args=[self.s.pk]))
        self.assertNotContains(r, "admin-test")

    def test_membre_ca_403_sur_pages_de_gestion(self):
        self.client.force_login(self.membre.user)
        for nom in PAGES_GESTION:
            self.assertEqual(self.client.get(reverse(f"signalements:{nom}")).status_code, 403, nom)
        self.assertEqual(self.client.post(reverse("signalements:regenerer_jeton")).status_code, 403)
        self.assertEqual(self.client.post(reverse("signalements:inviter_membre", args=[self.membre.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("signalements:qr_test")).status_code, 403)

    def test_admin_accede_aux_pages_de_gestion(self):
        self.client.force_login(self.admin)
        for nom in PAGES_GESTION:
            self.assertEqual(self.client.get(reverse(f"signalements:{nom}")).status_code, 200, nom)

    def test_anonyme_redirige_vers_login_admin_pour_la_gestion(self):
        r = self.client.get(reverse("signalements:parametres"))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.url.startswith("/auth/admin/"))

    def test_page_membres_mise_a_jour_des_cases(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("signalements:membres"), {f"notifie_{self.membre.pk}": "on"})
        self.membre.refresh_from_db()
        self.assertTrue(self.membre.notifie_nouveaux)
        self.assertFalse(self.membre.actif)
        self.assertRedirects(r, reverse("signalements:membres"))

    def test_parametres_edition(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("signalements:parametres"), {
            "texte_bandeau_urgence": "Urgence : 112", "telephone_president": "", "texte_mentions": "Mentions",
            "duree_retention_mois": 6, "nb_photos_max": 3, "limite_envois_par_heure": 5,
            "seuil_anciennete_jours": 14, "mail_signature": "Le CA", "mails_recette": "a@example.org\n\nb@example.org",
        })
        self.assertRedirects(r, reverse("signalements:parametres"))
        self.params.refresh_from_db()
        self.assertEqual(self.params.liste_mails_recette(), ["a@example.org", "b@example.org"])
        self.assertEqual(self.params.mode, "recette")  # le mode ne se change pas par ce formulaire


class MotDePasseTests(BaseSignalements):
    def test_invitation_puis_definition_du_mot_de_passe(self):
        from django.core.management import call_command
        import io
        import os
        import tempfile
        chemin = os.path.join(self.dossier, "membres.csv")
        with open(chemin, "w", encoding="utf-8") as f:
            f.write("nom_affiche;fonction;mail;notifie_nouveaux\nAlice;Maintenance;alice@example.org;oui\n")
        call_command("importer_membres_ca", chemin, "--inviter", "alice@example.org", stdout=io.StringIO())
        self.assertEqual(len(mail.outbox), 1)
        corps = mail.outbox[0].body
        self.assertIn("Définir mon mot de passe", corps)
        self.assertNotIn("MotDePasse", corps)
        lien = next(l for l in corps.split() if "/compte/definir/" in l)
        chemin_lien = lien.split("pythonanywhere.com", 1)[1]
        r = self.client.get(chemin_lien, follow=True)
        self.assertContains(r, "Définir mon mot de passe")
        r = self.client.post(r.redirect_chain[-1][0], {"new_password1": "Kellermann-Devilly-2026!",
                                                        "new_password2": "Kellermann-Devilly-2026!"})
        self.assertRedirects(r, reverse("signalements:mdp_termine"))
        r = self.client.post(reverse("signalements:connexion"),
                             {"identifiant": "alice@example.org", "mot_de_passe": "Kellermann-Devilly-2026!"})
        self.assertRedirects(r, reverse("signalements:liste"))

    def test_jeton_expire_apres_7_jours(self):
        from unittest import mock
        from signalements.jetons import generateur_jeton
        m = self.creer_membre("Alice", "alice@example.org")
        jeton = generateur_jeton.make_token(m.user)
        self.assertTrue(generateur_jeton.check_token(m.user, jeton))
        maintenant = generateur_jeton._now()
        with mock.patch.object(type(generateur_jeton), "_now",
                               return_value=maintenant + __import__("datetime").timedelta(days=6, hours=23)):
            self.assertTrue(generateur_jeton.check_token(m.user, jeton))
        with mock.patch.object(type(generateur_jeton), "_now",
                               return_value=maintenant + __import__("datetime").timedelta(days=7, hours=1)):
            self.assertFalse(generateur_jeton.check_token(m.user, jeton))

    def test_mot_de_passe_oublie_reponse_neutre(self):
        r = self.client.post(reverse("signalements:mdp_oublie"), {"mail": "inconnu@example.org"})
        self.assertRedirects(r, reverse("signalements:mdp_oublie_envoye"))
        self.assertEqual(len(mail.outbox), 0)

    def test_lien_mot_de_passe_oublie_sur_la_page_de_connexion(self):
        self.assertContains(self.client.get(reverse("signalements:connexion")), "Mot de passe oublié")
