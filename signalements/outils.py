import calendar
import hashlib
import hmac
from datetime import datetime

from django.conf import settings

HOTES_LOCAUX = ("localhost", "127.0.0.1", "testserver", "[::1]")


def ip_client(request):
    """IP du client : X-Real-IP (posé par PythonAnywhere), sinon REMOTE_ADDR."""
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "").strip()


def hacher_ip(ip):
    """Hash SHA-256 salé (HMAC avec la SECRET_KEY) : l'IP en clair n'est jamais stockée."""
    return hmac.new(settings.SECRET_KEY.encode(), f"signalements:{ip}".encode(), hashlib.sha256).hexdigest()


def url_absolue(request, chemin):
    """URL absolue, en https hors poste local.

    Derrière le proxy de PythonAnywhere, Django voit la requête en http (pas de
    SECURE_PROXY_SSL_HEADER) : on force https pour les QR codes et les liens des mails."""
    url = request.build_absolute_uri(chemin)
    hote = request.get_host().split(":")[0]
    if url.startswith("http://") and hote not in HOTES_LOCAUX:
        url = "https://" + url[len("http://"):]
    return url


def soustraire_mois(dt: datetime, mois: int) -> datetime:
    annee, m = dt.year, dt.month - mois
    while m <= 0:
        m += 12
        annee -= 1
    jour = min(dt.day, calendar.monthrange(annee, m)[1])
    return dt.replace(year=annee, month=m, day=jour)
