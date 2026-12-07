"""Pages de gestion du module : administrateurs (is_staff) uniquement."""
import io
import uuid

import segno
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from PIL import Image, ImageDraw, ImageFont

from . import mails, recette
from .acces import administrateur_requis
from .forms import ParametresForm
from .models import MembreCA, ParametresSignalements
from .outils import url_absolue
from .views_ca import rendu


def url_depot_test(request, params):
    return url_absolue(request, reverse("signalements:depot")) + f"?recette={params.jeton_recette}"


def url_depot_definitive(request):
    return url_absolue(request, reverse("signalements:depot"))


@administrateur_requis
def parametres(request):
    params = ParametresSignalements.get()
    form = ParametresForm(request.POST or None, instance=params)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Paramètres enregistrés.")
        return redirect("signalements:parametres")
    return rendu(request, "signalements/gestion/parametres.html", {
        "form": form,
        "url_test": url_depot_test(request, params) if params.en_recette else None,
        "url_definitive": None if params.en_recette else url_depot_definitive(request),
    })


@administrateur_requis
def passage_production(request):
    params = ParametresSignalements.get()
    if not params.en_recette:
        messages.info(request, "Le module est déjà en production.")
        return redirect("signalements:parametres")
    if request.method == "POST":
        bilan = recette.passer_en_production()
        messages.success(
            request,
            f"Module passé en production. Supprimé : {bilan['signalements']} signalement(s) de test, "
            f"{bilan['evenements']} événement(s), {bilan['photos']} photo(s) "
            f"({bilan['fichiers']} fichier(s) sur disque).")
        return redirect("signalements:parametres")
    return rendu(request, "signalements/gestion/passage_production.html", {"bilan": recette.bilan_purge()})


@require_POST
@administrateur_requis
def retour_recette(request):
    recette.revenir_en_recette()
    messages.success(request, "Module repassé en mode recette. Les vrais signalements n'ont pas été modifiés.")
    return redirect("signalements:parametres")


@require_POST
@administrateur_requis
def regenerer_jeton(request):
    params = ParametresSignalements.get()
    params.jeton_recette = uuid.uuid4()
    params.save()
    messages.success(request, "Nouveau jeton de recette généré : l'ancien lien de test ne fonctionne plus.")
    return redirect("signalements:parametres")


def _png_test(url):
    """PNG du QR code de test, avec une légende « TEST » incrustée sous le code."""
    qr = io.BytesIO()
    segno.make(url, error="m").save(qr, kind="png", scale=10, border=4)
    qr.seek(0)
    img = Image.open(qr).convert("RGB")
    hauteur_legende = 90
    toile = Image.new("RGB", (img.width, img.height + hauteur_legende), "white")
    toile.paste(img, (0, 0))
    dessin = ImageDraw.Draw(toile)
    try:
        police = ImageFont.load_default(size=36)
    except TypeError:  # Pillow < 10.1
        police = ImageFont.load_default()
    for i, texte in enumerate(("TEST - recette", "NE PAS IMPRIMER")):
        largeur = dessin.textlength(texte, font=police)
        dessin.text(((toile.width - largeur) / 2, img.height + 5 + i * 42), texte, fill=(200, 0, 0), font=police)
    sortie = io.BytesIO()
    toile.save(sortie, "PNG")
    return sortie.getvalue()


@administrateur_requis
def qr_test(request):
    params = ParametresSignalements.get()
    if not params.en_recette:
        raise Http404
    reponse = HttpResponse(_png_test(url_depot_test(request, params)), content_type="image/png")
    if request.GET.get("telecharger"):
        reponse["Content-Disposition"] = 'attachment; filename="QR-signalement-TEST.png"'
    return reponse


@administrateur_requis
def qr_definitif(request, format):
    params = ParametresSignalements.get()
    if format not in ("png", "svg") or params.en_recette:
        raise Http404  # aucun QR code définitif avant le passage en production
    qr = segno.make(url_depot_definitive(request), error="q")
    sortie = io.BytesIO()
    if format == "svg":
        qr.save(sortie, kind="svg", scale=20, border=4, xmldecl=True)
        type_mime = "image/svg+xml"
    else:
        qr.save(sortie, kind="png", scale=40, border=4)  # ≈ 1 500 px de côté : impression A4
        type_mime = "image/png"
    reponse = HttpResponse(sortie.getvalue(), content_type=type_mime)
    if request.GET.get("telecharger"):
        reponse["Content-Disposition"] = f'attachment; filename="QR-signalement-Kellermann.{format}"'
    return reponse


@administrateur_requis
def membres(request):
    liste = MembreCA.objects.select_related("user")
    if request.method == "POST":
        for m in liste:
            notifie = f"notifie_{m.pk}" in request.POST
            actif = f"actif_{m.pk}" in request.POST
            if (m.notifie_nouveaux, m.actif) != (notifie, actif):
                m.notifie_nouveaux, m.actif = notifie, actif
                m.save(update_fields=["notifie_nouveaux", "actif"])
        messages.success(request, "Membres mis à jour.")
        return redirect("signalements:membres")
    return rendu(request, "signalements/gestion/membres.html", {"liste": liste})


@require_POST
@administrateur_requis
def inviter_membre(request, pk):
    membre = get_object_or_404(MembreCA.objects.select_related("user"), pk=pk)
    if not membre.actif:
        messages.error(request, f"{membre} est inactif : réactivez-le avant de renvoyer l'invitation.")
    else:
        mails.mail_invitation(membre, url_absolue(request, "/"))
        messages.success(request, f"Invitation renvoyée à {membre}.")
    return redirect("signalements:membres")
