import calendar
import hashlib
import hmac
import ipaddress
from datetime import datetime

from django.conf import settings
from django.http.request import split_domain_port

HOTES_LOCAUX = ("localhost", "127.0.0.1", "testserver", "[::1]")


def ip_client(request):
    """IP du client : X-Real-IP (posé par PythonAnywhere), sinon REMOTE_ADDR."""
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "").strip()


def hacher_ip(ip):
    """Hash SHA-256 salé (HMAC avec la SECRET_KEY) : l'IP en clair n'est jamais stockée."""
    return hmac.new(settings.SECRET_KEY.encode(), f"signalements:{ip}".encode(), hashlib.sha256).hexdigest()


def est_hote_local(hote):
    """Poste local ou adresse IP du réseau local (test depuis un téléphone sur le Wi-Fi)."""
    if hote in HOTES_LOCAUX:
        return True
    try:
        ip = ipaddress.ip_address(hote)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


def url_absolue(request, chemin):
    """URL absolue, en https hors poste local.

    Derrière le proxy de PythonAnywhere, Django voit la requête en http (pas de
    SECURE_PROXY_SSL_HEADER) : on force https pour les QR codes et les liens des mails."""
    url = request.build_absolute_uri(chemin)
    hote, _ = split_domain_port(request.get_host())
    if url.startswith("http://") and not est_hote_local(hote):
        url = "https://" + url[len("http://"):]
    return url


def soustraire_mois(dt: datetime, mois: int) -> datetime:
    annee, m = dt.year, dt.month - mois
    while m <= 0:
        m += 12
        annee -= 1
    jour = min(dt.day, calendar.monthrange(annee, m)[1])
    return dt.replace(year=annee, month=m, day=jour)
