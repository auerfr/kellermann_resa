from django import template
from django.urls import reverse

from ..models import ParametresSignalements

register = template.Library()


@register.simple_tag
def url_signalement_public():
    """URL de la page de dépôt si le module est en production, sinon chaîne vide."""
    try:
        params = ParametresSignalements.get()
    except Exception:  # table absente (migrations non appliquées) : on n'affiche rien
        return ""
    return "" if params.en_recette else reverse("signalements:depot")
