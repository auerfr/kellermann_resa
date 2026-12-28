"""Retours de la 2e recette de Gaétan : bandeau d'urgence, recherche tolérante."""
from django.template import Context, Template

from signalements.models import ParametresSignalements, Zone

from .base import BaseSignalements


def rendu_bandeau(texte, tel=""):
    p = ParametresSignalements(texte_bandeau_urgence=texte, telephone_president=tel)
    return Template("{% load signalements_tags %}{% bandeau_urgence p %}").render(Context({"p": p}))


class BandeauUrgenceTests(BaseSignalements):
    def test_numeros_cliquables_et_president(self):
        html = rendu_bandeau(ParametresSignalements._meta.get_field("texte_bandeau_urgence").default,
                             "06 12 34 56 78")
        self.assertTrue(html.startswith("<strong>Urgence : n&#x27;utilisez pas ce formulaire.</strong> "))
        self.assertIn('<a href="tel:112">112</a> ou le <a href="tel:18">18</a>', html)
        self.assertIn('puis le président : <a href="tel:+33612345678">06 12 34 56 78</a>.', html)

    def test_sans_telephone_et_texte_personnalise(self):
        html = rendu_bandeau("Appelez le 18 <b>vite</b>.")
        self.assertIn('<a href="tel:18">18</a>', html)
        self.assertIn("&lt;b&gt;vite&lt;/b&gt;", html)  # texte des paramètres échappé
        self.assertNotIn("Président", html)
        html = rendu_bandeau("Appelez le 18.", "+33 6 12 34 56 78")
        self.assertIn('<br>Président : <a href="tel:+33612345678">+33 6 12 34 56 78</a>', html)

    def test_numero_de_telephone_dans_le_texte(self):
        html = rendu_bandeau("Gardien : 06.11.22.33.44, ou le 112.")
        self.assertIn('<a href="tel:+33611223344">06.11.22.33.44</a>', html)
        self.assertIn('<a href="tel:112">112</a>', html)
        self.assertEqual(html.count("<a "), 2)


class RechercheTolerante(BaseSignalements):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.creer_membre("Alice", "alice@example.org").user)
        etage = Zone.objects.get(nom="1er étage")
        self.s_courbe = self.creer_signalement(sujet="Fuite d’eau au plafond", zone=etage, lieu="Temple Alpha")
        self.s_droite = self.creer_signalement(sujet="Fuite d'eau cuisine", description="Voilà le souci.")
        self.s_autre = self.creer_signalement(sujet="Ampoule grillée", description="Dans le hall.")

    def chercher(self, q):
        r = self.client.get("/ca/signalements/", {"q": q})
        return {s.pk for s in r.context["signalements"]}

    def test_apostrophes_droite_et_courbe(self):
        self.assertEqual(self.chercher("fuite d'eau"), {self.s_courbe.pk, self.s_droite.pk})
        self.assertEqual(self.chercher("fuite d’eau"), {self.s_courbe.pk, self.s_droite.pk})

    def test_accents_et_majuscules(self):
        self.assertEqual(self.chercher("voila"), {self.s_droite.pk})
        self.assertEqual(self.chercher("VOILÀ"), {self.s_droite.pk})
        self.assertEqual(self.chercher("grillee"), {self.s_autre.pk})

    def test_zone_et_plusieurs_mots(self):
        self.assertEqual(self.chercher("étage"), {self.s_courbe.pk})
        self.assertEqual(self.chercher("etage alpha"), {self.s_courbe.pk})
        self.assertEqual(self.chercher("fuite hall"), set())

    def test_numero(self):
        self.assertEqual(self.chercher(self.s_autre.numero.lower()), {self.s_autre.pk})
