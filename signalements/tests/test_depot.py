import io

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from signalements.models import Evenement, ParametresSignalements, Photo, Signalement

from .base import BaseSignalements, image_jpeg

URL = "/signalement/"


class FormulairePublicTests(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.passer_en_production()

    def test_url_stable(self):
        self.assertEqual(reverse("signalements:depot"), URL)

    def test_page_affiche_formulaire_et_textes_parametres(self):
        self.params.telephone_president = "06 00 00 00 00"
        self.params.save()
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="form-signalement"')
        self.assertContains(r, "<strong>Urgence : n&#x27;utilisez pas ce formulaire.</strong>")
        self.assertContains(r, 'puis le président : <a href="tel:+33600000000">06 00 00 00 00</a>')
        self.assertContains(r, "Astuce : vous pouvez dicter avec le micro de votre clavier.")
        self.assertContains(r, 'aria-describedby="aide-dictee"')
        self.assertNotContains(r, "🎤")
        self.assertContains(r, 'accept="image/*" multiple')
        # Galerie sans « capture » (choix libre), plus un bouton appareil photo dédié (Android 14+).
        self.assertContains(r, 'id="id_photos" class="sig-fichier sig-entree-photos" accept="image/*" multiple>')
        self.assertContains(r, 'id="id_photos_camera" class="sig-fichier sig-entree-photos" accept="image/*" capture="environment">')
        self.assertContains(r, "Prendre une photo")
        self.assertContains(r, 'minlength="10" maxlength="4000"')

    def test_creation_valide(self):
        r = self.client.post(URL, self.donnees_formulaire())
        s = Signalement.objects.get()
        self.assertRedirects(r, reverse("signalements:merci", args=[s.numero]))
        self.assertFalse(s.est_test)
        self.assertEqual(s.statut, Signalement.NOUVEAU)
        self.assertEqual(s.evenements.get().type, Evenement.CREATION)
        page = self.client.get(r.url)
        self.assertContains(page, s.numero)
        self.assertContains(page, "Faire un autre signalement")

    def test_merci_inaccessible_pour_un_autre_numero(self):
        s = self.creer_signalement()
        r = self.client.get(reverse("signalements:merci", args=[s.numero]))
        self.assertRedirects(r, URL)

    def test_sujet_ou_description_vides_refuses(self):
        r = self.client.post(URL, self.donnees_formulaire(sujet="", description=""))
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "Indiquez un sujet.", status_code=400)
        self.assertContains(r, "Décrivez le problème.", status_code=400)
        self.assertContains(r, "Hall", status_code=400)  # les champs saisis sont conservés
        self.assertFalse(Signalement.objects.exists())

    def test_longueurs(self):
        self.client.post(URL, self.donnees_formulaire(sujet="ab", description="court"))
        self.client.post(URL, self.donnees_formulaire(sujet="x" * 121))
        self.client.post(URL, self.donnees_formulaire(lieu="x" * 101))
        self.client.post(URL, self.donnees_formulaire(contact_mail="pas-un-mail"))
        self.assertFalse(Signalement.objects.exists())

    def test_reponse_json_pour_envoi_js(self):
        r = self.client.post(URL, self.donnees_formulaire(sujet=""), HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()["ok"])
        self.assertIn("sujet", r.json()["champs"])
        r = self.client.post(URL, self.donnees_formulaire(), HTTP_X_REQUESTED_WITH="fetch")
        self.assertTrue(r.json()["ok"])
        self.assertIn("/signalement/merci/K-", r.json()["redirect"])

    def test_trois_photos_acceptees_quatrieme_refusee(self):
        r = self.client.post(URL, {**self.donnees_formulaire(), "photos": [image_jpeg() for _ in range(3)]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Photo.objects.count(), 3)
        r = self.client.post(URL, {**self.donnees_formulaire(), "photos": [image_jpeg() for _ in range(4)]})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "3 photos au maximum", status_code=400)
        self.assertEqual(Signalement.objects.count(), 1)

    def test_nombre_de_photos_parametrable(self):
        self.params.nb_photos_max = 1
        self.params.save()
        r = self.client.post(URL, {**self.donnees_formulaire(), "photos": [image_jpeg(), image_jpeg()]})
        self.assertEqual(r.status_code, 400)

    def test_photo_reencodee_redimensionnee_sans_exif(self):
        exif = Image.Exif()
        exif[0x0112] = 6        # orientation : rotation de 90°
        exif[0x010F] = "Fabricant"
        self.client.post(URL, {**self.donnees_formulaire(), "photos": [image_jpeg(4000, 2000, exif=exif)]})
        photo = Photo.objects.get()
        chemin = photo.chemin_absolu()
        self.assertTrue(str(chemin).startswith(self.dossier))
        self.assertRegex(photo.fichier, r"^signalements/\d{4}/[0-9a-f-]{36}\.jpg$")
        with Image.open(chemin) as img:
            self.assertEqual(img.format, "JPEG")
            self.assertLessEqual(max(img.size), 1600)
            self.assertEqual(img.size, (800, 1600))  # orientation appliquée : portrait
            self.assertEqual(len(img.getexif()), 0)

    def test_format_illisible_refuse_proprement(self):
        faux = SimpleUploadedFile("IMG_0001.HEIC", b"\x00\x00\x00\x18ftypheic" + b"0" * 200, content_type="image/heic")
        r = self.client.post(URL, {**self.donnees_formulaire(), "photos": [faux]})
        self.assertEqual(r.status_code, 400)
        self.assertContains(r, "n&#x27;a pas pu être lue", status_code=400)
        self.assertFalse(Signalement.objects.exists())

    def test_fichier_non_image_refuse(self):
        f = SimpleUploadedFile("doc.pdf", b"%PDF-1.4", content_type="application/pdf")
        r = self.client.post(URL, {**self.donnees_formulaire(), "photos": [f]})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Signalement.objects.exists())

    def test_honeypot(self):
        r = self.client.post(URL, self.donnees_formulaire(site_web="http://spam.example.org"))
        self.assertRedirects(r, reverse("signalements:merci_simple"))
        self.assertFalse(Signalement.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_limite_de_debit_par_ip(self):
        self.params.limite_envois_par_heure = 2
        self.params.save()
        for _ in range(2):
            self.assertEqual(self.client.post(URL, self.donnees_formulaire(), HTTP_X_REAL_IP="203.0.113.7").status_code, 302)
        r = self.client.post(URL, self.donnees_formulaire(), HTTP_X_REAL_IP="203.0.113.7")
        self.assertEqual(r.status_code, 429)
        self.assertEqual(Signalement.objects.count(), 2)
        # Une autre IP n'est pas bloquée
        self.assertEqual(self.client.post(URL, self.donnees_formulaire(), HTTP_X_REAL_IP="203.0.113.8").status_code, 302)
        # Au bout d'une heure, la limite est levée
        Signalement.objects.update(cree_le=timezone.now() - timezone.timedelta(minutes=61))
        self.assertEqual(self.client.post(URL, self.donnees_formulaire(), HTTP_X_REAL_IP="203.0.113.7").status_code, 302)

    def test_ip_jamais_stockee_en_clair(self):
        self.client.post(URL, self.donnees_formulaire(), HTTP_X_REAL_IP="203.0.113.7")
        s = Signalement.objects.get()
        self.assertEqual(len(s.ip_hash), 64)
        self.assertNotIn("203.0.113.7", s.ip_hash)

    def test_ip_remote_addr_si_pas_de_x_real_ip(self):
        self.client.post(URL, self.donnees_formulaire(), REMOTE_ADDR="198.51.100.1")
        self.client.post(URL, self.donnees_formulaire(), REMOTE_ADDR="198.51.100.2")
        self.assertEqual(Signalement.objects.values("ip_hash").distinct().count(), 2)


class NumerotationTests(BaseSignalements):
    def test_numerotation_reelle(self):
        annee = timezone.localtime().year
        a = self.creer_signalement()
        b = self.creer_signalement()
        self.assertEqual(a.numero, f"K-{annee}-0001")
        self.assertEqual(b.numero, f"K-{annee}-0002")

    def test_numerotation_test_distincte(self):
        annee = timezone.localtime().year
        t1 = self.creer_signalement(est_test=True)
        r1 = self.creer_signalement()
        t2 = self.creer_signalement(est_test=True)
        self.assertEqual((t1.numero, t2.numero), ("K-TEST-0001", "K-TEST-0002"))
        self.assertEqual(r1.numero, f"K-{annee}-0001")
        self.assertTrue(t1.est_test)

    def test_depot_en_recette_cree_un_signalement_test(self):
        self.client.get(URL + f"?recette={self.params.jeton_recette}")
        self.client.post(URL, self.donnees_formulaire())
        s = Signalement.objects.get()
        self.assertTrue(s.est_test)
        self.assertTrue(s.numero.startswith("K-TEST-"))


class RecettePubliqueTests(BaseSignalements):
    def test_sans_jeton_page_en_preparation(self):
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Module en cours de mise en place")
        self.assertNotContains(r, "<form")
        self.client.post(URL, self.donnees_formulaire())
        self.assertFalse(Signalement.objects.exists())

    def test_mauvais_jeton(self):
        r = self.client.get(URL + "?recette=00000000-0000-0000-0000-000000000000")
        self.assertContains(r, "Module en cours de mise en place")

    def test_jeton_memorise_en_session_et_bandeau_test(self):
        r = self.client.get(URL + f"?recette={self.params.jeton_recette}")
        self.assertContains(r, 'id="form-signalement"')
        self.assertContains(r, "MODE TEST")
        r = self.client.get(URL)  # sans le paramètre : la session suffit
        self.assertContains(r, 'id="form-signalement"')

    def test_jeton_regenere_invalide_la_session(self):
        self.client.get(URL + f"?recette={self.params.jeton_recette}")
        import uuid
        self.params.jeton_recette = uuid.uuid4()
        self.params.save()
        self.assertContains(self.client.get(URL), "Module en cours de mise en place")

    def test_lien_accueil_masque_en_recette_visible_en_production(self):
        self.assertNotContains(self.client.get("/"), "Signaler un problème")
        self.passer_en_production()
        r = self.client.get("/")
        self.assertContains(r, "Signaler un problème")
        self.assertContains(r, 'href="/signalement/"')

    def test_pas_de_bandeau_test_en_production(self):
        self.passer_en_production()
        self.assertNotContains(self.client.get(URL), "MODE TEST")
