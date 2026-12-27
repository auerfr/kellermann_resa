"""Contrôle d'accès du module : deux profils strictement séparés.

- Administrateur : compte Django is_staff (pages de gestion du module).
- Membre CA : compte dédié, MembreCA actif lié et membre du groupe « CA Signalements »
  (liste, fiches et actions de traitement).
"""
from functools import wraps
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse

from .models import NOM_GROUPE_CA, MembreCA


def membre_actif(user):
    """Retourne le MembreCA actif de l'utilisateur s'il a accès au traitement, sinon None."""
    if not user.is_authenticated:
        return None
    try:
        membre = user.membre_ca
    except MembreCA.DoesNotExist:
        return None
    if not membre.actif or not user.groups.filter(name=NOM_GROUPE_CA).exists():
        return None
    return membre


def est_administrateur(user):
    return user.is_authenticated and user.is_staff


def _vers_connexion(request, url_name="signalements:connexion"):
    return redirect(f"{reverse(url_name)}?{urlencode({'next': request.get_full_path()})}")


def membre_requis(view):
    """Accès réservé aux membres CA actifs (actions de traitement)."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _vers_connexion(request)
        membre = membre_actif(request.user)
        if membre is None:
            raise PermissionDenied
        request.membre_ca = membre
        return view(request, *args, **kwargs)
    return wrapper


def consultation_requise(view):
    """Consultation (liste, fiche, photos) : membres CA actifs et administrateurs."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _vers_connexion(request)
        membre = membre_actif(request.user)
        if membre is None and not est_administrateur(request.user):
            raise PermissionDenied
        request.membre_ca = membre
        return view(request, *args, **kwargs)
    return wrapper


def administrateur_requis(view):
    """Pages de gestion du module : administrateurs (is_staff) uniquement."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            # Les administrateurs se connectent par la page d'administration existante.
            return _vers_connexion(request, "acces:login_admin")
        if not est_administrateur(request.user):
            raise PermissionDenied
        request.membre_ca = membre_actif(request.user)
        return view(request, *args, **kwargs)
    return wrapper
