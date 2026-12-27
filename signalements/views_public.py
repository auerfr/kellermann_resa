"""Page publique de dépôt (sans authentification)."""
import logging
import time

from django.db import models, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from . import mails, photos as photos_srv
from .forms import SignalementForm
from .models import Evenement, Lieu, ParametresSignalements, Signalement, Zone
from .outils import hacher_ip, ip_client, url_absolue

logger = logging.getLogger(__name__)
SEUIL_LENTEUR_S = 5

SUJETS_FREQUENTS = ["Fuite d'eau", "Éclairage", "Porte / serrure", "Chauffage / clim", "Sanitaires",
                    "Propreté", "Matériel cassé"]

CLE_SESSION_RECETTE = "signalements_jeton_recette"
CLE_SESSION_NUMEROS = "signalements_numeros"


def acces_public_autorise(request, params):
    """En production : toujours. En recette : seulement avec le jeton (mémorisé en session)."""
    if not params.en_recette:
        return True
    jeton = request.GET.get("recette")
    if jeton and jeton == str(params.jeton_recette):
        request.session[CLE_SESSION_RECETTE] = jeton
    return request.session.get(CLE_SESSION_RECETTE) == str(params.jeton_recette)


def _contexte(params, **extra):
    return {"params": params, "public": True, **extra}


def _contexte_depot(params, **extra):
    zones = list(Zone.objects.filter(actif=True))
    lieux = (Lieu.objects.filter(actif=True).filter(models.Q(zone__isnull=True) | models.Q(zone__actif=True))
             .select_related("zone").order_by("zone__ordre", "zone__nom", "nom"))
    groupes = {}
    for lieu in lieux:
        groupes.setdefault(lieu.zone.nom if lieu.zone_id else "Toutes zones", []).append(lieu)
    return _contexte(params, zones=zones, groupes_lieux=groupes, sujets_frequents=SUJETS_FREQUENTS, **extra)


def depot(request):
    params = ParametresSignalements.get()
    if not acces_public_autorise(request, params):
        return render(request, "signalements/en_preparation.html", _contexte(params))

    if request.method != "POST":
        return render(request, "signalements/depot.html", _contexte_depot(params, form=SignalementForm()))

    ajax = request.headers.get("X-Requested-With") == "fetch"
    form = SignalementForm(request.POST)

    # Pot de miel rempli : on fait comme si tout s'était bien passé, sans rien enregistrer.
    if request.POST.get("site_web"):
        url = reverse("signalements:merci_simple")
        return JsonResponse({"ok": True, "redirect": url}) if ajax else redirect(url)

    debut = time.monotonic()
    erreurs = []
    statut_http = 400
    ip_hash = hacher_ip(ip_client(request))
    depuis = timezone.now() - timezone.timedelta(hours=1)
    if Signalement.objects.filter(ip_hash=ip_hash, cree_le__gte=depuis).count() >= params.limite_envois_par_heure:
        erreurs.append("Trop d'envois depuis cette connexion. Merci de réessayer dans une heure.")
        statut_http = 429

    fichiers = request.FILES.getlist("photos")
    donnees_photos = []
    if len(fichiers) > params.nb_photos_max:
        erreurs.append(f"Vous pouvez joindre {params.nb_photos_max} photos au maximum.")
    elif not erreurs:
        for f in fichiers:
            if f.content_type and not f.content_type.startswith("image/"):
                erreurs.append(f"Le fichier « {f.name} » n'est pas une image.")
                continue
            try:
                donnees_photos.append(photos_srv.reencoder(f))
            except photos_srv.PhotoInvalide as exc:
                erreurs.append(str(exc))

    duree_photos = time.monotonic() - debut
    if not form.is_valid() or erreurs:
        if ajax:
            return JsonResponse({
                "ok": False,
                "erreurs": erreurs,
                "champs": {k: [str(m) for m in v] for k, v in form.errors.items()},
            }, status=statut_http)
        return render(request, "signalements/depot.html",
                      _contexte_depot(params, form=form, erreurs=erreurs), status=statut_http)

    d = form.cleaned_data
    with transaction.atomic():
        signalement = Signalement.creer(
            est_test=params.en_recette,
            sujet=d["sujet"], zone=d["zone"], lieu=d["lieu"] or None, description=d["description"],
            contact_nom=d["contact_nom"] or None, contact_tel=d["contact_tel"] or None,
            contact_mail=d["contact_mail"] or None, ip_hash=ip_hash,
        )
        for donnees in donnees_photos:
            photos_srv.enregistrer(signalement, donnees)
        Evenement.objects.create(signalement=signalement, type=Evenement.CREATION,
                                 texte="Signalement déposé depuis la page publique.")

    avant_mail = time.monotonic()
    mails.mail_nouveau_signalement(signalement, url_absolue(request, "/"))
    duree_totale = time.monotonic() - debut
    if duree_totale > SEUIL_LENTEUR_S:
        logger.warning("Signalements : dépôt %s traité en %.1f s côté serveur (photos %.1f s, mail %.1f s, "
                       "%d photo(s)).", signalement.numero, duree_totale, duree_photos,
                       time.monotonic() - avant_mail, len(donnees_photos))

    numeros = request.session.get(CLE_SESSION_NUMEROS, [])[-9:]
    request.session[CLE_SESSION_NUMEROS] = numeros + [signalement.numero]
    url = reverse("signalements:merci", args=[signalement.numero])
    return JsonResponse({"ok": True, "redirect": url}) if ajax else redirect(url)


def merci(request, numero):
    params = ParametresSignalements.get()
    if numero not in request.session.get(CLE_SESSION_NUMEROS, []):
        return redirect("signalements:depot")
    return render(request, "signalements/merci.html", _contexte(params, numero=numero))


def merci_simple(request):
    params = ParametresSignalements.get()
    return render(request, "signalements/merci.html", _contexte(params, numero=None))
