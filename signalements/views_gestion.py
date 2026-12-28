"""Pages de gestion du module : administrateurs (is_staff) uniquement."""
import io
import logging
import uuid

import segno
from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from PIL import Image, ImageDraw, ImageFont

from . import mails, recette
from .acces import administrateur_requis, consultation_requise
from .comptes import creer_membre
from .forms import NouveauMembreForm, ParametresForm
from .models import Evenement, Lieu, MembreCA, ParametresSignalements, Signalement, Zone
from .outils import url_absolue
from .views_ca import rendu

logger = logging.getLogger(__name__)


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
    form_ajout = NouveauMembreForm(initial={"inviter": True})
    if request.method == "POST" and request.POST.get("action") == "ajouter":
        form_ajout = NouveauMembreForm(request.POST)
        if form_ajout.is_valid():
            d = form_ajout.cleaned_data
            membre = creer_membre(d["nom_affiche"].strip(), d["fonction"].strip(), d["mail"], d["notifie_nouveaux"])
            if not d["inviter"]:
                messages.success(request, f"{membre} ajouté. Pensez à lui envoyer l'invitation.")
            elif mails.mail_invitation(membre, url_absolue(request, "/")):
                messages.success(request, f"{membre} ajouté ; invitation envoyée à {membre.mail}.")
            else:
                messages.warning(request, f"{membre} ajouté, mais l'invitation n'a pas pu être envoyée "
                                          "(erreur inscrite dans le journal du serveur). Réessayez avec "
                                          "« Renvoyer l'invitation ».")
            return redirect("signalements:membres")
    elif request.method == "POST":
        for m in liste:
            erreur = _changer_mail(m, request.POST.get(f"mail_{m.pk}"))
            if erreur:
                messages.error(request, erreur)
            elif erreur is False:
                messages.success(request, f"Adresse de {m} remplacée par {m.mail} : c'est aussi son nouvel "
                                          "identifiant de connexion ; son mot de passe ne change pas.")
            notifie = f"notifie_{m.pk}" in request.POST
            actif = f"actif_{m.pk}" in request.POST
            if (m.notifie_nouveaux, m.actif) != (notifie, actif):
                m.notifie_nouveaux, m.actif = notifie, actif
                m.save(update_fields=["notifie_nouveaux", "actif"])
        messages.success(request, "Membres mis à jour.")
        return redirect("signalements:membres")
    return rendu(request, "signalements/gestion/membres.html", {"liste": liste, "form_ajout": form_ajout})


def _changer_mail(membre, saisie):
    """Remplace l'adresse (et donc l'identifiant) d'un membre.
    Renvoie None si rien ne change, False si c'est fait, ou un message d'erreur."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    from .comptes import compte_en_conflit, nom_utilisateur
    if saisie is None:
        return None
    mail = saisie.strip().lower()
    if not mail or mail == membre.mail.lower():
        return None
    try:
        validate_email(mail)
    except ValidationError:
        return f"Adresse invalide pour {membre} : « {saisie.strip()} ». Rien n'a été changé pour ce membre."
    if compte_en_conflit(mail, membre):
        return (f"L'adresse {mail} appartient déjà à un autre compte du site : "
                f"l'adresse de {membre} n'a pas été changée.")
    ancienne = membre.mail
    user = membre.user
    user.email, user.username = mail, nom_utilisateur(mail)
    user.save(update_fields=["email", "username"])
    membre.mail = mail
    membre.save(update_fields=["mail"])
    logger.warning("Signalements : adresse de %s changée (%s -> %s).", membre, ancienne, mail)
    return False


@require_POST
@administrateur_requis
def inviter_membre(request, pk):
    membre = get_object_or_404(MembreCA.objects.select_related("user"), pk=pk)
    if not membre.actif:
        messages.error(request, f"{membre} est inactif : réactivez-le avant de renvoyer l'invitation.")
    else:
        if mails.mail_invitation(membre, url_absolue(request, "/")):
            messages.success(request, f"Invitation renvoyée à {membre}.")
        else:
            messages.error(request, f"L'invitation à {membre} n'a pas pu être envoyée "
                                    "(erreur inscrite dans le journal du serveur).")
    return redirect("signalements:membres")


# ── Lieux (membres CA et administrateurs) ──────────────────────────────────

def _entier(valeur, defaut=0):
    try:
        return max(0, min(int(valeur), 32767))
    except (TypeError, ValueError):
        return defaut


def _zone_postee(valeur):
    return Zone.objects.filter(pk=valeur).first() if (valeur or "").isdigit() else None


@consultation_requise
def lieux(request):
    """Liste des zones et des lieux proposés sur la page de dépôt : ajout, renommage, désactivation."""
    if request.method == "POST":
        erreurs, modifs = [], 0
        for z in Zone.objects.all():
            nom = request.POST.get(f"zone_nom_{z.pk}", "").strip()[:60]
            ordre = _entier(request.POST.get(f"zone_ordre_{z.pk}"), z.ordre)
            actif = f"zone_actif_{z.pk}" in request.POST
            if not nom:
                erreurs.append(f"La zone « {z.nom} » doit garder un nom.")
                continue
            if nom.lower() != z.nom.lower() and Zone.objects.filter(nom__iexact=nom).exclude(pk=z.pk).exists():
                erreurs.append(f"La zone « {nom} » existe déjà.")
                continue
            if (z.nom, z.ordre, z.actif) != (nom, ordre, actif):
                z.nom, z.ordre, z.actif = nom, ordre, actif
                z.save()
                modifs += 1
        for l in Lieu.objects.select_related("zone"):
            nom = request.POST.get(f"lieu_nom_{l.pk}", "").strip()[:100]
            zone = _zone_postee(request.POST.get(f"lieu_zone_{l.pk}"))
            actif = f"lieu_actif_{l.pk}" in request.POST
            if not nom:
                erreurs.append(f"Le lieu « {l.nom} » doit garder un nom.")
                continue
            if Lieu.existe(nom, zone, exclure=l):
                erreurs.append(f"Le lieu « {nom} » existe déjà dans cette zone.")
                continue
            if (l.nom, l.zone_id, l.actif) != (nom, zone.pk if zone else None, actif):
                l.nom, l.zone, l.actif = nom, zone, actif
                l.save()
                modifs += 1

        # Nouvelles lignes : le formulaire peut en contenir plusieurs (bouton « + Ajouter une ligne »).
        noms_zones = request.POST.getlist("nouvelle_zone_nom")
        ordres_zones = request.POST.getlist("nouvelle_zone_ordre")
        for i, nom in enumerate(noms_zones):
            nom = nom.strip()[:60]
            if not nom:
                continue
            if Zone.objects.filter(nom__iexact=nom).exists():
                erreurs.append(f"La zone « {nom} » existe déjà.")
                continue
            ordre = _entier(ordres_zones[i] if i < len(ordres_zones) else None,
                            (Zone.objects.order_by("-ordre").values_list("ordre", flat=True).first() or 0) + 10)
            Zone.objects.create(nom=nom, ordre=ordre)
            modifs += 1
        noms_lieux = request.POST.getlist("nouveau_lieu_nom")
        zones_lieux = request.POST.getlist("nouveau_lieu_zone")
        for i, nom in enumerate(noms_lieux):
            nom = nom.strip()[:100]
            if not nom:
                continue
            zone = _zone_postee(zones_lieux[i] if i < len(zones_lieux) else None)
            if Lieu.existe(nom, zone):
                erreurs.append(f"Le lieu « {nom} » existe déjà dans cette zone.")
                continue
            Lieu.objects.create(nom=nom, zone=zone)
            modifs += 1

        for e in erreurs:
            messages.error(request, e)
        if modifs:
            messages.success(request, f"{modifs} modification(s) enregistrée(s).")
        elif not erreurs:
            messages.info(request, "Aucune modification.")
        return redirect("signalements:lieux")

    liste_lieux = list(Lieu.objects.select_related("zone").order_by("zone__ordre", "zone__nom", "nom"))
    for l in liste_lieux:
        l.nb_signalements = signalements_du_lieu(l).count()
    zones = list(Zone.objects.all())
    for z in zones:
        z.nb_signalements = z.signalements.count()
    return rendu(request, "signalements/gestion/lieux.html", {"zones": zones, "liste_lieux": liste_lieux})


def signalements_du_lieu(lieu):
    """Signalements déposés sur ce lieu. Le lieu est enregistré en texte (« Nom » ou « Nom — précision »)."""
    qs = Signalement.objects.filter(Q(lieu__iexact=lieu.nom) | Q(lieu__istartswith=f"{lieu.nom} — "))
    return qs.filter(zone=lieu.zone) if lieu.zone_id else qs


def _journaliser_correction(s, auteur, libelle, ancien, nouveau):
    Evenement.objects.create(signalement=s, auteur=auteur, type=Evenement.CORRECTION, texte=libelle,
                             ancienne_valeur=(ancien or "")[:200] or None, nouvelle_valeur=(nouveau or "")[:200] or None)


@consultation_requise
def supprimer_lieu(request, pk):
    """Suppression d'un lieu de la liste. S'il a servi : désactiver, remplacer par un autre lieu, ou supprimer
    quand même (les signalements gardent leur lieu, qui est enregistré en texte)."""
    lieu = get_object_or_404(Lieu.objects.select_related("zone"), pk=pk)
    concernes = list(signalements_du_lieu(lieu).select_related("zone").order_by("-cree_le"))
    autres = Lieu.objects.exclude(pk=lieu.pk).select_related("zone").order_by("zone__ordre", "zone__nom", "nom")
    erreur = None
    if request.method == "POST":
        choix = request.POST.get("choix")
        auteur = getattr(request, "membre_ca", None)
        if choix == "desactiver":
            lieu.actif = False
            lieu.save(update_fields=["actif"])
            messages.success(request, f"« {lieu.nom} » n'est plus proposé sur la page de dépôt.")
            return redirect("signalements:lieux")
        if choix == "supprimer":
            lieu.delete()
            suite = f" Les {len(concernes)} signalement(s) concerné(s) gardent leur lieu." if concernes else ""
            messages.success(request, f"Lieu « {lieu.nom} » supprimé.{suite}")
            return redirect("signalements:lieux")
        if choix == "remplacer":
            valeur = request.POST.get("remplacant", "")
            cible = autres.filter(pk=valeur).first() if valeur.isdigit() else None
            if cible is None:
                erreur = "Choisissez le lieu qui remplace celui-ci."
            else:
                with transaction.atomic():
                    for s in concernes:
                        nouveau = (cible.nom + s.lieu[len(lieu.nom):])[:210]  # garde la précision éventuelle
                        if nouveau != s.lieu:
                            _journaliser_correction(s, auteur, "Lieu", s.lieu, nouveau)
                            s.lieu = nouveau
                        if cible.zone_id and s.zone_id != cible.zone_id:
                            _journaliser_correction(s, auteur, "Zone", s.zone.nom if s.zone else None, cible.zone.nom)
                            s.zone = cible.zone
                        s.save(update_fields=["lieu", "zone"])
                    lieu.delete()
                messages.success(request, f"« {lieu.nom} » remplacé par « {cible.nom} » dans {len(concernes)} "
                                          f"signalement(s), puis supprimé de la liste.")
                return redirect("signalements:lieux")
        elif erreur is None:
            erreur = "Choisissez une option."
    return rendu(request, "signalements/gestion/supprimer_lieu.html", {
        "lieu": lieu, "concernes": concernes, "autres": autres, "erreur": erreur,
        "ouverts": [s for s in concernes if s.statut in Signalement.STATUTS_OUVERTS],
    })


@consultation_requise
def supprimer_zone(request, pk):
    """Suppression d'une zone. Si des lieux ou des signalements y sont rattachés : désactiver,
    ou les transférer dans une autre zone avant de la supprimer."""
    zone = get_object_or_404(Zone, pk=pk)
    concernes = list(zone.signalements.order_by("-cree_le"))
    lieux_zone = list(zone.lieux.all())
    autres = Zone.objects.exclude(pk=zone.pk)
    erreur = None
    if request.method == "POST":
        choix = request.POST.get("choix")
        auteur = getattr(request, "membre_ca", None)
        if choix == "desactiver":
            zone.actif = False
            zone.save(update_fields=["actif"])
            messages.success(request, f"La zone « {zone.nom} » n'est plus proposée sur la page de dépôt.")
            return redirect("signalements:lieux")
        if choix == "supprimer" and not concernes:
            with transaction.atomic():
                zone.lieux.all().delete()
                zone.delete()
            suite = f" avec ses {len(lieux_zone)} lieu(x)" if lieux_zone else ""
            messages.success(request, f"Zone « {zone.nom} » supprimée{suite}.")
            return redirect("signalements:lieux")
        if choix == "transferer":
            valeur = request.POST.get("cible", "")
            cible = autres.filter(pk=valeur).first() if valeur.isdigit() else None
            if cible is None:
                erreur = "Choisissez la zone qui reçoit les lieux et les signalements."
            else:
                with transaction.atomic():
                    for l in lieux_zone:
                        if Lieu.existe(l.nom, cible):
                            l.delete()  # déjà présent dans la zone cible : doublon inutile
                        else:
                            l.zone = cible
                            l.save(update_fields=["zone"])
                    for s in concernes:
                        _journaliser_correction(s, auteur, "Zone", zone.nom, cible.nom)
                        s.zone = cible
                        s.save(update_fields=["zone"])
                    zone.delete()
                messages.success(request, f"Zone « {zone.nom} » supprimée : {len(lieux_zone)} lieu(x) et "
                                          f"{len(concernes)} signalement(s) transférés vers « {cible.nom} ».")
                return redirect("signalements:lieux")
        elif erreur is None:
            erreur = "Choisissez une option."
    return rendu(request, "signalements/gestion/supprimer_zone.html", {
        "zone": zone, "concernes": concernes, "lieux_zone": lieux_zone, "autres": autres, "erreur": erreur,
    })


# ── Suppression d'un signalement (administrateurs, avec confirmation) ──────

@administrateur_requis
def supprimer_signalement(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    if request.method == "POST" and request.POST.get("confirmation") == s.numero:
        numero, nb_photos = s.numero, s.photos.count()
        s.delete()  # photos, fichiers et historique compris
        logger.warning("Signalements : %s supprimé par %s (%d photo(s)).", numero, request.user.username, nb_photos)
        messages.success(request, f"Signalement {numero} supprimé définitivement.")
        return redirect("signalements:liste")
    return rendu(request, "signalements/gestion/supprimer.html", {
        "s": s, "nb_photos": s.photos.count(), "nb_evenements": s.evenements.count(),
    })


@administrateur_requis
@require_POST
def supprimer_lot(request):
    """Suppression en bloc depuis la liste : page de confirmation, puis « SUPPRIMER » à taper."""
    ids = [int(i) for i in request.POST.getlist("ids") if i.isdigit()]
    selection = list(Signalement.objects.filter(pk__in=ids).order_by("cree_le"))
    if not selection:
        messages.info(request, "Aucun signalement sélectionné.")
        return redirect("signalements:liste")
    if request.POST.get("confirmation", "").strip().upper() == "SUPPRIMER":
        numeros, nb_photos = [], 0
        for s in selection:
            numeros.append(s.numero)
            nb_photos += s.photos.count()
            s.delete()  # photos, fichiers et historique compris
        logger.warning("Signalements : %s supprimé(s) en bloc par %s (%d photo(s)).",
                       ", ".join(numeros), request.user.username, nb_photos)
        messages.success(request, f"{len(numeros)} signalement{'s' if len(numeros) > 1 else ''} "
                                  f"supprimé{'s' if len(numeros) > 1 else ''} définitivement : {', '.join(numeros)}.")
        return redirect("signalements:liste")
    return rendu(request, "signalements/gestion/supprimer_lot.html", {
        "selection": selection,
        "nb_photos": sum(s.photos.count() for s in selection),
        "ouverts": [s for s in selection if s.est_ouvert],
        "confirmation_erronee": "confirmation" in request.POST,
    })
