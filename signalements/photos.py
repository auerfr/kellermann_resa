"""Traitement serveur des photos : ré-encodage systématique avec Pillow."""
import io

from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .models import Photo, racine_privee

COTE_MAX = 1600
TAILLE_MAX_RECUE = 15 * 1024 * 1024   # envoi direct sans JS : photo brute du téléphone
TAILLE_MAX_STOCKEE = 3 * 1024 * 1024
PIXELS_MAX = 60_000_000


class PhotoInvalide(Exception):
    pass


def reencoder(fichier):
    """Retourne les octets JPEG (≤ 1600 px, orientation corrigée, sans EXIF) ou lève PhotoInvalide."""
    nom = getattr(fichier, "name", "photo")
    if fichier.size > TAILLE_MAX_RECUE:
        raise PhotoInvalide(f"La photo « {nom} » est trop volumineuse (15 Mo maximum).")
    try:
        with Image.open(fichier) as img:
            if img.width * img.height > PIXELS_MAX:
                raise PhotoInvalide(f"La photo « {nom} » est trop grande.")
            img.load()
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                fond = Image.new("RGB", img.size, (255, 255, 255))
                if img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGBA")
                    fond.paste(img, mask=img.getchannel("A"))
                else:
                    fond.paste(img.convert("RGB"))
                img = fond
            img.thumbnail((COTE_MAX, COTE_MAX), Image.LANCZOS)
            sortie = io.BytesIO()
            img.save(sortie, "JPEG", quality=85, optimize=True)  # aucun EXIF transmis
    except PhotoInvalide:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise PhotoInvalide(
            f"La photo « {nom} » n'a pas pu être lue (format non pris en charge, par exemple HEIC). "
            "Choisissez une photo au format JPEG ou PNG, ou prenez-la directement depuis cette page.")
    donnees = sortie.getvalue()
    if len(donnees) > TAILLE_MAX_STOCKEE:
        raise PhotoInvalide(f"La photo « {nom} » est trop volumineuse.")
    return donnees


def enregistrer(signalement, donnees):
    photo = Photo(signalement=signalement)
    annee = timezone.localtime().year
    photo.fichier = f"signalements/{annee}/{photo.uuid}.jpg"
    chemin = photo.chemin_absolu()
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(donnees)
    photo.save()
    return photo
