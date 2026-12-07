"""Opérations du mode recette : passage en production et retour en recette."""
import uuid

from django.db import transaction

from .models import Compteur, Evenement, ParametresSignalements, Photo, Signalement


def bilan_purge():
    tests = Signalement.objects.filter(est_test=True)
    photos = Photo.objects.filter(signalement__in=tests)
    return {
        "signalements": tests.count(),
        "evenements": Evenement.objects.filter(signalement__in=tests).count(),
        "photos": photos.count(),
        "fichiers": sum(1 for p in photos if p.chemin_absolu().exists()),
    }


def passer_en_production():
    """Supprime définitivement les données de test (fichiers compris) et passe en production."""
    bilan = bilan_purge()
    with transaction.atomic():
        tests = Signalement.objects.filter(est_test=True)
        chemins = [p.chemin_absolu() for p in Photo.objects.filter(signalement__in=tests)]
        Evenement.objects.filter(signalement__in=tests).delete()
        Photo.objects.filter(signalement__in=tests).delete()  # le signal post_delete efface les fichiers
        tests.delete()
        Compteur.objects.filter(cle="TEST").delete()
        params = ParametresSignalements.get()
        params.jeton_recette = uuid.uuid4()
        params.mode = ParametresSignalements.MODE_PRODUCTION
        params.save()
    for chemin in chemins:  # filet de sécurité si un fichier a échappé au signal
        chemin.unlink(missing_ok=True)
    return bilan


def revenir_en_recette():
    """Retour en mode recette : les vrais signalements ne sont pas touchés."""
    params = ParametresSignalements.get()
    params.mode = ParametresSignalements.MODE_RECETTE
    params.save()
