import io
import os
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from signalements import photos as photos_srv
from signalements.models import (NOM_GROUPE_CA, Compteur, Evenement, MembreCA, ParametresSignalements, Photo,
                                 Signalement)

from .base import BaseSignalements, image_jpeg


class QRCodeTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.creer_admin())

    def test_qr_definitif_404_en_recette(self):
        for fmt in ("png", "svg"):
            self.assertEqual(self.client.get(reverse("signalements:qr_definitif", args=[fmt])).status_code, 404)
        r = self.client.get(reverse("signalements:parametres"))
        self.assertContains(r, "QR code de TEST — réservé à la recette, ne pas imprimer pour l'affiche")
        self.assertContains(r, f"?recette={self.params.jeton_recette}")
        self.assertNotContains(r, reverse("signalements:qr_definitif", args=["png"]))
        r = self.client.get(reverse("signalements:qr_test"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")

    def test_qr_definitif_disponible_en_production(self):
        self.passer_en_production()
        r = self.client.get(reverse("signalements:qr_definitif", args=["png"]) + "?telecharger=1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertIn("attachment", r["Content-Disposition"])
        r = self.client.get(reverse("signalements:qr_definitif", args=["svg"]))
        self.assertEqual(r["Content-Type"], "image/svg+xml")
        self.assertIn(b"<svg", r.content)
        self.assertEqual(self.client.get(reverse("signalements:qr_definitif", args=["gif"])).status_code, 404)
        # Le QR de test disparaît
        self.assertEqual(self.client.get(reverse("signalements:qr_test")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("signalements:parametres")), "QR code de TEST")

    def test_retour_en_recette_rend_le_qr_definitif_indisponible(self):
        self.passer_en_production()
        reel = self.creer_signalement()
        self.client.post(reverse("signalements:retour_recette"))
        self.params.refresh_from_db()
        self.assertTrue(self.params.en_recette)
        self.assertEqual(self.client.get(reverse("signalements:qr_definitif", args=["png"])).status_code, 404)
        self.assertTrue(Signalement.objects.filter(pk=reel.pk).exists())

    def test_regenerer_jeton(self):
        ancien = self.params.jeton_recette
        self.client.post(reverse("signalements:regenerer_jeton"))
        self.params.refresh_from_db()
        self.assertNotEqual(self.params.jeton_recette, ancien)

    def test_url_https_hors_local(self):
        from signalements.views_gestion import url_depot_definitive
        from django.test import RequestFactory
        req = RequestFactory().get("/", HTTP_HOST="kellermanadmin.eu.pythonanywhere.com")
        with self.settings(ALLOWED_HOSTS=["kellermanadmin.eu.pythonanywhere.com"]):
            self.assertEqual(url_depot_definitive(req), "https://kellermanadmin.eu.pythonanywhere.com/signalement/")

    def test_url_http_conservee_sur_le_reseau_local(self):
        from signalements.views_gestion import url_depot_definitive
        from django.test import RequestFactory
        req = RequestFactory().get("/", HTTP_HOST="192.168.1.23:8000")
        with self.settings(ALLOWED_HOSTS=["192.168.1.23"]):
            self.assertEqual(url_depot_definitive(req), "http://192.168.1.23:8000/signalement/")


class PassageProductionTests(BaseSignalements):
    def test_purge_complete(self):
        reel = self.creer_signalement()
        photo_reelle = photos_srv.enregistrer(reel, photos_srv.reencoder(image_jpeg()))
        tests = [self.creer_signalement(est_test=True) for _ in range(2)]
        fichiers = []
        for t in tests:
            Evenement.objects.create(signalement=t, type=Evenement.COMMENTAIRE, texte="essai")
            fichiers.append(photos_srv.enregistrer(t, photos_srv.reencoder(image_jpeg())).chemin_absolu())
        self.assertTrue(all(f.exists() for f in fichiers))
        ancien_jeton = self.params.jeton_recette

        self.client.force_login(self.creer_admin())
        r = self.client.get(reverse("signalements:passage_production"))
        self.assertContains(r, "<strong>2</strong> signalement(s) de test")
        self.assertContains(r, "<strong>2</strong> fichier(s) sur disque")
        r = self.client.post(reverse("signalements:passage_production"), follow=True)
        self.assertContains(r, "Supprimé : 2 signalement(s) de test, 2 événement(s), 2 photo(s) (2 fichier(s) sur disque)")

        self.assertFalse(Signalement.objects.filter(est_test=True).exists())
        self.assertFalse(Evenement.objects.filter(signalement__est_test=True).exists())
        self.assertFalse(any(f.exists() for f in fichiers))
        self.assertTrue(Signalement.objects.filter(pk=reel.pk).exists())
        self.assertTrue(photo_reelle.chemin_absolu().exists())
        self.assertFalse(Compteur.objects.filter(cle="TEST").exists())
        self.params.refresh_from_db()
        self.assertEqual(self.params.mode, ParametresSignalements.MODE_PRODUCTION)
        self.assertNotEqual(self.params.jeton_recette, ancien_jeton)

    def test_numerotation_reelle_demarre_a_0001_apres_recette(self):
        self.client.get(f"/signalement/?recette={self.params.jeton_recette}")
        self.client.post("/signalement/", self.donnees_formulaire())
        from signalements.recette import passer_en_production
        passer_en_production()
        self.client.post("/signalement/", self.donnees_formulaire())
        self.assertEqual(Signalement.objects.get().numero, f"K-{timezone.localtime().year}-0001")


class AnonymisationTests(BaseSignalements):
    def fermer(self, s, il_y_a_jours):
        s.statut = Signalement.FERME
        s.ferme_le = timezone.now() - timedelta(days=il_y_a_jours)
        s.message_cloture = "Fait"
        s.save()

    def test_anonymisation(self):
        ancien = self.creer_signalement(contact_tel="0600000000", ip_hash="a" * 64)
        self.fermer(ancien, 200)
        recent = self.creer_signalement()
        self.fermer(recent, 150)
        ouvert = self.creer_signalement()
        ouvert.cree_le = timezone.now() - timedelta(days=400)
        ouvert.save()

        sortie = io.StringIO()
        call_command("anonymiser_signalements", "--dry-run", stdout=sortie)
        self.assertIn("1 signalement(s) seraient anonymisé(s)", sortie.getvalue())
        ancien.refresh_from_db()
        self.assertIsNotNone(ancien.contact_mail)

        call_command("anonymiser_signalements", stdout=io.StringIO())
        ancien.refresh_from_db()
        self.assertIsNone(ancien.contact_nom)
        self.assertIsNone(ancien.contact_tel)
        self.assertIsNone(ancien.contact_mail)
        self.assertEqual(ancien.ip_hash, "")
        self.assertIsNotNone(ancien.anonymise_le)
        self.assertEqual(ancien.message_cloture, "Fait")  # conservé
        self.assertEqual(ancien.evenements.filter(type=Evenement.ANONYMISATION).count(), 1)
        recent.refresh_from_db()
        ouvert.refresh_from_db()
        self.assertIsNotNone(recent.contact_mail)
        self.assertIsNotNone(ouvert.contact_mail)

        # Idempotente
        call_command("anonymiser_signalements", stdout=io.StringIO())
        self.assertEqual(ancien.evenements.filter(type=Evenement.ANONYMISATION).count(), 1)

    def test_duree_parametrable(self):
        self.params.duree_retention_mois = 1
        self.params.save()
        s = self.creer_signalement()
        self.fermer(s, 40)
        call_command("anonymiser_signalements", stdout=io.StringIO())
        s.refresh_from_db()
        self.assertIsNotNone(s.anonymise_le)

    def test_fiche_affiche_anonymise(self):
        s = self.creer_signalement()
        self.fermer(s, 400)
        call_command("anonymiser_signalements", stdout=io.StringIO())
        m = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(m.user)
        self.assertContains(self.client.get(reverse("signalements:fiche", args=[s.pk])), "anonymisées le")


class ImportMembresTests(BaseSignalements):
    def ecrire_csv(self, lignes):
        chemin = os.path.join(self.dossier, "membres.csv")
        with open(chemin, "w", encoding="utf-8") as f:
            f.write("nom_affiche;fonction;mail;notifie_nouveaux\n" + "\n".join(lignes) + "\n")
        return chemin

    def importer(self, *args):
        sortie, erreurs = io.StringIO(), io.StringIO()
        call_command("importer_membres_ca", *args, stdout=sortie, stderr=erreurs)
        return sortie.getvalue(), erreurs.getvalue()

    def test_creation_compte_dedie_non_staff(self):
        chemin = self.ecrire_csv(["Alice;Maintenance;Alice@Example.org;oui", "Bob;Trésorier;bob@example.org;non"])
        self.importer(chemin)
        alice = MembreCA.objects.get(mail="alice@example.org")
        self.assertEqual(alice.user.username, "ca.alice@example.org")
        self.assertFalse(alice.user.is_staff)
        self.assertFalse(alice.user.is_superuser)
        self.assertFalse(alice.user.has_usable_password())
        self.assertTrue(alice.user.groups.filter(name=NOM_GROUPE_CA).exists())
        self.assertTrue(alice.notifie_nouveaux)
        self.assertEqual(str(alice), "Alice (Maintenance)")
        self.assertFalse(MembreCA.objects.get(mail="bob@example.org").notifie_nouveaux)
        self.assertEqual(len(mail.outbox), 0)  # pas d'invitation sans --inviter

    def test_ligne_ignoree_si_mail_d_un_compte_existant(self):
        admin = User.objects.create_user("admin", "admin@example.org", "x", is_staff=True)
        chemin = self.ecrire_csv(["Moi;Président;admin@example.org;oui"])
        _, erreurs = self.importer(chemin, "--inviter-tous")
        self.assertIn("AVERTISSEMENT", erreurs)
        self.assertIn("admin@example.org", erreurs)
        self.assertFalse(MembreCA.objects.exists())
        admin.refresh_from_db()
        self.assertFalse(admin.groups.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_reimport_sans_doublon(self):
        chemin = self.ecrire_csv(["Alice;Maintenance;alice@example.org;non"])
        self.importer(chemin)
        chemin = self.ecrire_csv(["Alice D.;Travaux;alice@example.org;oui"])
        sortie, erreurs = self.importer(chemin)
        self.assertEqual(MembreCA.objects.count(), 1)
        self.assertEqual(User.objects.filter(username="ca.alice@example.org").count(), 1)
        alice = MembreCA.objects.get()
        self.assertEqual((alice.nom_affiche, alice.fonction, alice.notifie_nouveaux), ("Alice D.", "Travaux", True))
        self.assertNotIn("AVERTISSEMENT", erreurs)

    def test_dry_run(self):
        chemin = self.ecrire_csv(["Alice;Maintenance;alice@example.org;oui"])
        sortie, _ = self.importer(chemin, "--dry-run", "--inviter-tous")
        self.assertIn("[dry-run]", sortie)
        self.assertFalse(MembreCA.objects.exists())
        self.assertFalse(User.objects.filter(username__startswith="ca.").exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_invitation_seulement_aux_mails_listes(self):
        chemin = self.ecrire_csv(["Alice;Maintenance;alice@example.org;oui", "Bob;Trésorier;bob@example.org;non",
                                  "Carole;Secrétaire;carole@example.org;non"])
        self.importer(chemin, "--inviter", "alice@example.org", "BOB@example.org")
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["alice@example.org", "bob@example.org"])
        mail.outbox.clear()
        self.importer(chemin, "--inviter-tous")
        self.assertEqual(len(mail.outbox), 3)

    def test_entete_invalide(self):
        from django.core.management.base import CommandError
        chemin = os.path.join(self.dossier, "mauvais.csv")
        with open(chemin, "w", encoding="utf-8") as f:
            f.write("nom,mail\nA,a@example.org\n")
        with self.assertRaises(CommandError):
            self.importer(chemin)

    def test_lignes_invalides_ignorees(self):
        chemin = self.ecrire_csv(["Alice;Maintenance;pas-un-mail;oui", "Bob;Trésorier;bob@example.org;peut-être",
                                  "Carole;Secrétaire;carole@example.org;non"])
        self.importer(chemin)
        self.assertEqual(list(MembreCA.objects.values_list("mail", flat=True)), ["carole@example.org"])


class InitialisationTests(BaseSignalements):
    def test_groupe_et_parametres_crees_par_migration(self):
        self.assertTrue(Group.objects.filter(name=NOM_GROUPE_CA).exists())
        p = ParametresSignalements.objects.get(pk=1)
        self.assertEqual((p.mode, p.duree_retention_mois, p.nb_photos_max, p.limite_envois_par_heure,
                          p.seuil_anciennete_jours), ("recette", 6, 3, 5, 14))
        self.assertEqual(p.mails_recette, "")
        self.assertIn("n'utilisez pas ce formulaire", p.texte_bandeau_urgence)
        self.assertIn("appelez le 112 ou le 18", p.texte_bandeau_urgence)

    def test_signalement_ancien_surligne(self):
        m = self.creer_membre("Alice", "alice@example.org")
        s = self.creer_signalement()
        s.cree_le = timezone.now() - timedelta(days=20)
        s.save()
        self.client.force_login(m.user)
        self.assertContains(self.client.get(reverse("signalements:liste")), "sig-ancien")
