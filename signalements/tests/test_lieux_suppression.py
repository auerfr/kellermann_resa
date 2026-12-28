from signalements.models import Evenement, Lieu, Signalement, Zone

from .base import BaseSignalements

URL_LIEUX = "/ca/signalements/lieux/"


class AjoutPlusieursLignesTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(self.alice.user)
        self.etage1 = Zone.objects.get(nom="1er étage")

    def test_plusieurs_lieux_et_zones_en_un_seul_enregistrement(self):
        self.client.post(URL_LIEUX, {
            "nouveau_lieu_nom": ["Temple Alpha", "", "Escalier"],
            "nouveau_lieu_zone": [str(self.etage1.pk), "", ""],
            "nouvelle_zone_nom": ["Sous-sol", "Combles"], "nouvelle_zone_ordre": ["5", ""],
        })
        self.assertEqual(Lieu.objects.get(nom="Temple Alpha").zone, self.etage1)
        self.assertIsNone(Lieu.objects.get(nom="Escalier").zone)
        self.assertEqual(Zone.objects.get(nom="Sous-sol").ordre, 5)
        self.assertTrue(Zone.objects.filter(nom="Combles").exists())

    def test_doublon_dans_les_nouvelles_lignes_signale(self):
        r = self.client.post(URL_LIEUX, {"nouveau_lieu_nom": ["Temple Alpha", "temple alpha"],
                                         "nouveau_lieu_zone": [str(self.etage1.pk)] * 2}, follow=True)
        self.assertEqual(Lieu.objects.filter(nom__iexact="temple alpha").count(), 1)
        self.assertContains(r, "existe déjà")

    def test_page_affiche_le_nombre_de_signalements_et_les_boutons(self):
        lieu = Lieu.objects.create(nom="Temple Alpha", zone=self.etage1)
        self.creer_signalement(zone=self.etage1, lieu="Temple Alpha — côté orgue")
        r = self.client.get(URL_LIEUX)
        self.assertContains(r, f"/ca/signalements/lieux/{lieu.pk}/supprimer/")
        self.assertContains(r, "Ajouter une ligne")
        self.assertEqual(r.context["liste_lieux"][0].nb_signalements, 1)


class SuppressionLieuTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(self.alice.user)
        self.etage1 = Zone.objects.get(nom="1er étage")
        self.etage2 = Zone.objects.get(nom="2e étage")
        self.lieu = Lieu.objects.create(nom="Temple Alpa", zone=self.etage1)
        self.url = f"/ca/signalements/lieux/{self.lieu.pk}/supprimer/"

    def test_acces_refuse_sans_compte(self):
        self.client.logout()
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self.client.post(self.url, {"choix": "supprimer"})
        self.assertTrue(Lieu.objects.filter(pk=self.lieu.pk).exists())

    def test_lieu_inutilise_supprime_directement(self):
        r = self.client.get(self.url)
        self.assertContains(r, "sans conséquence")
        self.client.post(self.url, {"choix": "supprimer"})
        self.assertFalse(Lieu.objects.filter(pk=self.lieu.pk).exists())

    def test_lieu_utilise_avertit_et_ne_supprime_pas_sur_simple_get(self):
        self.creer_signalement(zone=self.etage1, lieu="Temple Alpa")
        r = self.client.get(self.url)
        self.assertContains(r, "1 signalement")
        self.assertContains(r, "encore ouvert")
        self.assertTrue(Lieu.objects.filter(pk=self.lieu.pk).exists())

    def test_meme_nom_dans_une_autre_zone_non_compte(self):
        self.creer_signalement(zone=self.etage2, lieu="Temple Alpa")
        self.assertContains(self.client.get(self.url), "sans conséquence")

    def test_desactiver(self):
        self.creer_signalement(zone=self.etage1, lieu="Temple Alpa")
        self.client.post(self.url, {"choix": "desactiver"})
        self.lieu.refresh_from_db()
        self.assertFalse(self.lieu.actif)

    def test_supprimer_quand_meme_garde_le_texte(self):
        s = self.creer_signalement(zone=self.etage1, lieu="Temple Alpa — côté orgue")
        self.client.post(self.url, {"choix": "supprimer"})
        self.assertFalse(Lieu.objects.filter(pk=self.lieu.pk).exists())
        s.refresh_from_db()
        self.assertEqual(s.lieu, "Temple Alpa — côté orgue")

    def test_remplacer_reporte_le_lieu_garde_la_precision_et_journalise(self):
        cible = Lieu.objects.create(nom="Temple Alpha", zone=self.etage2)
        s = self.creer_signalement(zone=self.etage1, lieu="Temple Alpa — côté orgue")
        autre = self.creer_signalement(zone=self.etage1, lieu="Temple Alpaga")  # ne doit pas bouger
        self.client.post(self.url, {"choix": "remplacer", "remplacant": cible.pk})
        s.refresh_from_db(); autre.refresh_from_db()
        self.assertEqual((s.lieu, s.zone), ("Temple Alpha — côté orgue", self.etage2))
        self.assertEqual(autre.lieu, "Temple Alpaga")
        self.assertFalse(Lieu.objects.filter(pk=self.lieu.pk).exists())
        textes = set(s.evenements.filter(type=Evenement.CORRECTION).values_list("texte", flat=True))
        self.assertEqual(textes, {"Lieu", "Zone"})
        self.assertEqual(s.evenements.get(texte="Lieu").auteur, self.alice)

    def test_remplacer_sans_cible_ne_fait_rien(self):
        self.creer_signalement(zone=self.etage1, lieu="Temple Alpa")
        r = self.client.post(self.url, {"choix": "remplacer", "remplacant": ""})
        self.assertContains(r, "Choisissez le lieu")
        self.assertTrue(Lieu.objects.filter(pk=self.lieu.pk).exists())

    def test_remplacer_par_lui_meme_refuse(self):
        self.creer_signalement(zone=self.etage1, lieu="Temple Alpa")
        self.client.post(self.url, {"choix": "remplacer", "remplacant": self.lieu.pk})
        self.assertTrue(Lieu.objects.filter(pk=self.lieu.pk).exists())


class SuppressionZoneTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.alice = self.creer_membre("Alice", "alice@example.org")
        self.client.force_login(self.alice.user)
        self.zone = Zone.objects.create(nom="Sous-sol", ordre=5)
        self.rdc = Zone.objects.get(nom="Rez-de-chaussée")
        self.url = f"/ca/signalements/zones/{self.zone.pk}/supprimer/"

    def test_zone_vide_supprimee(self):
        self.assertContains(self.client.get(self.url), "sans conséquence")
        self.client.post(self.url, {"choix": "supprimer"})
        self.assertFalse(Zone.objects.filter(pk=self.zone.pk).exists())

    def test_zone_avec_lieux_sans_signalement_supprimee_avec_ses_lieux(self):
        Lieu.objects.create(nom="Cave", zone=self.zone)
        self.client.post(self.url, {"choix": "supprimer"})
        self.assertFalse(Zone.objects.filter(pk=self.zone.pk).exists())
        self.assertFalse(Lieu.objects.filter(nom="Cave").exists())

    def test_zone_avec_signalements_ne_peut_pas_etre_supprimee_directement(self):
        self.creer_signalement(zone=self.zone, lieu="Cave")
        r = self.client.post(self.url, {"choix": "supprimer"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(Zone.objects.filter(pk=self.zone.pk).exists())

    def test_transferer_lieux_et_signalements(self):
        Lieu.objects.create(nom="Cave", zone=self.zone)
        Lieu.objects.create(nom="Hall", zone=self.zone)
        Lieu.objects.create(nom="Hall", zone=self.rdc)  # doublon dans la zone cible
        s = self.creer_signalement(zone=self.zone, lieu="Cave")
        self.client.post(self.url, {"choix": "transferer", "cible": self.rdc.pk})
        self.assertFalse(Zone.objects.filter(pk=self.zone.pk).exists())
        self.assertEqual(Lieu.objects.get(nom="Cave").zone, self.rdc)
        self.assertEqual(Lieu.objects.filter(nom="Hall").count(), 1)
        s.refresh_from_db()
        self.assertEqual(s.zone, self.rdc)
        ev = s.evenements.get(type=Evenement.CORRECTION)
        self.assertEqual((ev.ancienne_valeur, ev.nouvelle_valeur), ("Sous-sol", "Rez-de-chaussée"))

    def test_desactiver(self):
        self.creer_signalement(zone=self.zone, lieu="Cave")
        self.client.post(self.url, {"choix": "desactiver"})
        self.zone.refresh_from_db()
        self.assertFalse(self.zone.actif)
        self.assertEqual(Signalement.objects.get().zone, self.zone)
