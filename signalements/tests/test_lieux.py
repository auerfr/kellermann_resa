from django.contrib.auth.models import User
from django.core import mail

from signalements.models import Evenement, Lieu, Signalement, Zone

from .base import BaseSignalements

URL = "/signalement/"
URL_LIEUX = "/ca/signalements/lieux/"


class ZonesInitialesTests(BaseSignalements):
    def test_zones_creees_et_liste_des_lieux_vide(self):
        self.assertEqual(list(Zone.objects.values_list("nom", flat=True)),
                         ["Rez-de-chaussée", "1er étage", "2e étage", "Extérieur"])
        self.assertFalse(Lieu.objects.exists())


class DepotAvecLieuTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.passer_en_production()
        self.rdc = Zone.objects.get(nom="Rez-de-chaussée")
        self.etage1 = Zone.objects.get(nom="1er étage")

    def test_formulaire_sans_lieux_propose_les_zones_et_le_texte_libre(self):
        r = self.client.get(URL)
        self.assertContains(r, "Rez-de-chaussée")
        self.assertContains(r, "Autre / je ne sais pas")
        self.assertContains(r, 'id="bloc-lieu-liste" ', count=0)
        self.assertContains(r, 'class="mb-3 d-none" id="bloc-lieu-liste"')

    def test_formulaire_liste_seulement_les_lieux_actifs(self):
        Lieu.objects.create(nom="Temple Alpha", zone=self.etage1)
        Lieu.objects.create(nom="Ancienne salle", zone=self.etage1, actif=False)
        Lieu.objects.create(nom="Escalier principal")
        r = self.client.get(URL)
        self.assertContains(r, "Temple Alpha")
        self.assertContains(r, "Escalier principal")
        self.assertContains(r, "Toutes zones")
        self.assertNotContains(r, "Ancienne salle")

    def test_texte_libre_et_zone(self):
        self.client.post(URL, self.donnees_formulaire(zone=self.rdc.pk, lieu="Vestiaire"))
        s = Signalement.objects.get()
        self.assertEqual((s.zone, s.lieu), (self.rdc, "Vestiaire"))
        self.assertEqual(s.emplacement, "Rez-de-chaussée — Vestiaire")

    def test_lieu_de_la_liste_avec_precision(self):
        temple = Lieu.objects.create(nom="Temple Alpha", zone=self.etage1)
        self.client.post(URL, self.donnees_formulaire(zone=self.etage1.pk, lieu_liste=temple.pk,
                                                      lieu="près de l'orgue"))
        s = Signalement.objects.get()
        self.assertEqual(s.lieu, "Temple Alpha — près de l'orgue")
        self.assertEqual(s.emplacement, "1er étage — Temple Alpha — près de l'orgue")

    def test_zone_deduite_du_lieu_choisi(self):
        temple = Lieu.objects.create(nom="Temple Alpha", zone=self.etage1)
        self.client.post(URL, self.donnees_formulaire(lieu_liste=temple.pk, lieu=""))
        s = Signalement.objects.get()
        self.assertEqual((s.zone, s.lieu), (self.etage1, "Temple Alpha"))

    def test_lieu_toutes_zones_garde_la_zone_cochee(self):
        escalier = Lieu.objects.create(nom="Escalier principal")
        self.client.post(URL, self.donnees_formulaire(zone=self.etage1.pk, lieu_liste=escalier.pk, lieu=""))
        s = Signalement.objects.get()
        self.assertEqual((s.zone, s.lieu), (self.etage1, "Escalier principal"))

    def test_sans_zone_ni_lieu(self):
        self.client.post(URL, self.donnees_formulaire(zone="", lieu_liste="autre", lieu=""))
        s = Signalement.objects.get()
        self.assertIsNone(s.zone)
        self.assertIsNone(s.lieu)
        self.assertEqual(s.emplacement, "")

    def test_lieu_inactif_ou_inconnu_refuse_sans_perte(self):
        ancien = Lieu.objects.create(nom="Ancienne salle", actif=False)
        for valeur in (ancien.pk, 9999, "abc"):
            r = self.client.post(URL, self.donnees_formulaire(lieu_liste=valeur), HTTP_X_REQUESTED_WITH="fetch")
            self.assertEqual(r.status_code, 400)
            self.assertIn("lieu_liste", r.json()["champs"])
        self.assertFalse(Signalement.objects.exists())

    def test_zone_inactive_refusee(self):
        self.rdc.actif = False
        self.rdc.save()
        r = self.client.post(URL, self.donnees_formulaire(zone=self.rdc.pk), HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 400)
        self.assertIn("zone", r.json()["champs"])

    def test_mail_contient_zone_et_lieu(self):
        self.creer_membre("Alice", "alice@example.org", notifie=True)
        self.client.post(URL, self.donnees_formulaire(zone=self.rdc.pk, lieu="Cuisine"))
        self.assertIn("Lieu : Rez-de-chaussée — Cuisine", mail.outbox[0].body)


class GestionLieuxTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.rdc = Zone.objects.get(nom="Rez-de-chaussée")

    def test_acces(self):
        r = self.client.get(URL_LIEUX)
        self.assertEqual(r.status_code, 302)
        autre = User.objects.create_user(username="visiteur", password="MotDePasse-Test-123")
        self.client.force_login(autre)
        self.assertEqual(self.client.get(URL_LIEUX).status_code, 403)
        self.client.force_login(self.alice.user)
        self.assertEqual(self.client.get(URL_LIEUX).status_code, 200)
        self.client.force_login(self.creer_admin())
        self.assertEqual(self.client.get(URL_LIEUX).status_code, 200)

    def _poster(self, **extra):
        donnees = {}
        for z in Zone.objects.all():
            donnees.update({f"zone_nom_{z.pk}": z.nom, f"zone_ordre_{z.pk}": z.ordre})
            if z.actif:
                donnees[f"zone_actif_{z.pk}"] = "on"
        for l in Lieu.objects.all():
            donnees.update({f"lieu_nom_{l.pk}": l.nom, f"lieu_zone_{l.pk}": l.zone_id or ""})
            if l.actif:
                donnees[f"lieu_actif_{l.pk}"] = "on"
        donnees.update(extra)
        return self.client.post(URL_LIEUX, donnees, follow=True)

    def test_membre_ajoute_lieu_et_zone(self):
        self.client.force_login(self.alice.user)
        self._poster(nouveau_lieu_nom="Temple Alpha", nouveau_lieu_zone=self.rdc.pk,
                     nouvelle_zone_nom="Sous-sol")
        self.assertTrue(Lieu.objects.filter(nom="Temple Alpha", zone=self.rdc).exists())
        sous_sol = Zone.objects.get(nom="Sous-sol")
        self.assertEqual(sous_sol.ordre, 50)

    def test_admin_ajoute_lieu_sans_zone(self):
        self.client.force_login(self.creer_admin())
        self._poster(nouveau_lieu_nom="Ascenseur")
        self.assertIsNone(Lieu.objects.get(nom="Ascenseur").zone)

    def test_renommer_deplacer_desactiver(self):
        lieu = Lieu.objects.create(nom="Salle A", zone=self.rdc)
        etage1 = Zone.objects.get(nom="1er étage")
        self.client.force_login(self.alice.user)
        self._poster(**{f"lieu_nom_{lieu.pk}": "Salle Alpha", f"lieu_zone_{lieu.pk}": etage1.pk,
                        f"lieu_actif_{lieu.pk}": ""})
        lieu.refresh_from_db()
        self.assertEqual((lieu.nom, lieu.zone), ("Salle Alpha", etage1))
        # Case décochée : le navigateur n'envoie pas le champ.
        donnees = {f"lieu_nom_{lieu.pk}": "Salle Alpha", f"lieu_zone_{lieu.pk}": etage1.pk}
        self.client.post(URL_LIEUX, {**{f"zone_nom_{z.pk}": z.nom for z in Zone.objects.all()},
                                     **{f"zone_actif_{z.pk}": "on" for z in Zone.objects.all()}, **donnees})
        lieu.refresh_from_db()
        self.assertFalse(lieu.actif)

    def test_doublons_refuses(self):
        Lieu.objects.create(nom="Cuisine", zone=self.rdc)
        self.client.force_login(self.alice.user)
        r = self._poster(nouveau_lieu_nom="cuisine", nouveau_lieu_zone=self.rdc.pk, nouvelle_zone_nom="1ER ÉTAGE")
        self.assertEqual(Lieu.objects.filter(nom__iexact="cuisine").count(), 1)
        self.assertEqual(Zone.objects.filter(nom__iexact="1er étage").count(), 1)
        self.assertContains(r, "existe déjà")

    def test_meme_nom_dans_deux_zones_autorise(self):
        Lieu.objects.create(nom="Sanitaires", zone=self.rdc)
        self.client.force_login(self.alice.user)
        self._poster(nouveau_lieu_nom="Sanitaires", nouveau_lieu_zone=Zone.objects.get(nom="1er étage").pk)
        self.assertEqual(Lieu.objects.filter(nom="Sanitaires").count(), 2)

    def test_nom_vide_refuse(self):
        self.client.force_login(self.alice.user)
        r = self._poster(**{f"zone_nom_{self.rdc.pk}": "  "})
        self.rdc.refresh_from_db()
        self.assertEqual(self.rdc.nom, "Rez-de-chaussée")
        self.assertContains(r, "doit garder un nom")


class AjoutDepuisFicheTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.rdc = Zone.objects.get(nom="Rez-de-chaussée")
        self.s = self.creer_signalement(zone=self.rdc, lieu="Vestiaire du fond")
        self.url_fiche = f"/ca/signalements/{self.s.pk}/"
        self.url_ajout = f"/ca/signalements/{self.s.pk}/ajouter-lieu/"

    def test_proposition_affichee_puis_masquee(self):
        self.client.force_login(self.alice.user)
        r = self.client.get(self.url_fiche)
        self.assertContains(r, "Ajouter à la liste")
        self.assertContains(r, "Rez-de-chaussée — Vestiaire du fond")
        self.client.post(self.url_ajout, {"nom": "Vestiaire", "zone": self.rdc.pk})
        self.assertTrue(Lieu.objects.filter(nom="Vestiaire", zone=self.rdc).exists())
        Lieu.objects.create(nom="Vestiaire du fond", zone=self.rdc)
        self.assertNotContains(self.client.get(self.url_fiche), "Ajouter à la liste")

    def test_lieu_choisi_dans_la_liste_non_propose(self):
        Lieu.objects.create(nom="Temple Alpha", zone=self.rdc)
        s = self.creer_signalement(zone=self.rdc, lieu="Temple Alpha — près de l'orgue")
        self.client.force_login(self.alice.user)
        self.assertNotContains(self.client.get(f"/ca/signalements/{s.pk}/"), "Ajouter à la liste")

    def test_administrateur_peut_ajouter(self):
        self.client.force_login(self.creer_admin())
        self.client.post(self.url_ajout, {"nom": "Vestiaire du fond", "zone": self.rdc.pk})
        self.assertTrue(Lieu.objects.filter(nom="Vestiaire du fond").exists())

    def test_doublon_et_anonyme_refuses(self):
        r = self.client.post(self.url_ajout, {"nom": "Vestiaire"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Lieu.objects.exists())
        Lieu.objects.create(nom="Vestiaire", zone=self.rdc)
        self.client.force_login(self.alice.user)
        r = self.client.post(self.url_ajout, {"nom": "vestiaire", "zone": self.rdc.pk}, follow=True)
        self.assertEqual(Lieu.objects.count(), 1)
        self.assertContains(r, "existe déjà")


class ListeEtCorrectionTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.rdc = Zone.objects.get(nom="Rez-de-chaussée")
        self.etage1 = Zone.objects.get(nom="1er étage")
        self.client.force_login(self.alice.user)

    def test_filtre_par_zone(self):
        a = self.creer_signalement(sujet="Sujet rdc", zone=self.rdc)
        self.creer_signalement(sujet="Sujet étage", zone=self.etage1)
        self.creer_signalement(sujet="Sujet sans zone")
        r = self.client.get("/ca/signalements/", {"zone": self.rdc.pk})
        self.assertContains(r, "Sujet rdc")
        self.assertNotContains(r, "Sujet étage")
        r = self.client.get("/ca/signalements/", {"zone": "aucune"})
        self.assertContains(r, "Sujet sans zone")
        self.assertNotContains(r, "Sujet rdc")
        self.assertEqual(a.zone, self.rdc)

    def test_correction_de_zone_historisee(self):
        s = self.creer_signalement(zone=self.rdc, lieu="Hall")
        self.client.post(f"/ca/signalements/{s.pk}/corriger/",
                         {"sujet": s.sujet, "zone": self.etage1.pk, "lieu": "Palier"})
        s.refresh_from_db()
        self.assertEqual((s.zone, s.lieu), (self.etage1, "Palier"))
        ev = Evenement.objects.get(signalement=s, type=Evenement.CORRECTION, texte="Zone")
        self.assertEqual((ev.ancienne_valeur, ev.nouvelle_valeur), ("Rez-de-chaussée", "1er étage"))

    def test_zone_utilisee_non_supprimable(self):
        from django.db.models import ProtectedError
        self.creer_signalement(zone=self.rdc)
        with self.assertRaises(ProtectedError):
            self.rdc.delete()
