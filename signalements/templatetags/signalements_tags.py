import re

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


_NUMEROS_URGENCE = re.compile(r"(?<![\d+])(112|15|17|18|114)(?![\d])")
_TEL_FR = re.compile(r"(?<![\d+])((?:\+33\s?|0)[1-9](?:[\s.]?\d{2}){4})(?!\d)")


def _lien_tel(numero):
    cible = re.sub(r"[\s.]", "", numero)
    if cible.startswith("0") and len(cible) == 10:
        cible = "+33" + cible[1:]
    return f'<a href="tel:{cible}">{numero}</a>'


@register.simple_tag
def bandeau_urgence(params):
    """Bandeau d'urgence : 1re phrase en gras, numéros cliquables, téléphone du président inséré
    après « le président » (ou ajouté à la fin si le texte ne le mentionne pas)."""
    from django.utils.html import escape
    from django.utils.safestring import mark_safe
    texte = escape(params.texte_bandeau_urgence.strip())
    texte = _TEL_FR.sub(lambda m: "\x00" + m.group(1) + "\x01", texte)
    texte = _NUMEROS_URGENCE.sub(lambda m: _lien_tel(m.group(1)), texte)
    texte = re.sub("\x00(.*?)\x01", lambda m: _lien_tel(m.group(1)), texte)
    tel = (params.telephone_president or "").strip()
    if tel:
        lien = _lien_tel(escape(tel))
        pos = texte.lower().rfind("le président")
        if pos >= 0:
            fin = pos + len("le président")
            texte = texte[:fin] + " : " + lien + texte[fin:]
        else:
            texte += "<br>Président : " + lien
    m = re.match(r"(Urgence[^.!]*[.!])\s*", texte)
    if m:
        texte = "<strong>" + m.group(1) + "</strong> " + texte[m.end():]
    return mark_safe(texte)
