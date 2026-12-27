from django.apps import AppConfig

# Préfixes d'URL gérés par le module : il fait son propre contrôle d'accès.
# « /signalement » (sans barre) est inclus pour que la redirection vers « /signalement/ »
# ne passe pas par la page de connexion quand l'adresse est tapée à la main.
PREFIXES_MODULE = ["/signalement", "/ca/signalements/"]


class SignalementsConfig(AppConfig):
    name = "signalements"
    verbose_name = "Signalements"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        # Le middleware d'authentification existant (auth_custom.AuthMiddleware)
        # redirige toute URL inconnue vers le login visiteur. Plutôt que de modifier
        # ce fichier, le module déclare ses préfixes dans la liste des URL publiques
        # du middleware : l'accès est ensuite contrôlé par les vues du module.
        try:
            from temple_project.apps.auth_custom import middleware
        except ImportError:  # pragma: no cover
            return
        for prefixe in PREFIXES_MODULE:
            if prefixe not in middleware.URLS_PUBLIQUES:
                middleware.URLS_PUBLIQUES.append(prefixe)

        from . import signals  # noqa: F401
