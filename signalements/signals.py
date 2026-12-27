from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Photo


@receiver(post_delete, sender=Photo)
def supprimer_fichier_photo(sender, instance, **kwargs):
    """Supprime le fichier sur disque quand une photo est supprimée de la base."""
    try:
        instance.chemin_absolu().unlink(missing_ok=True)
    except OSError:
        pass
