from django.contrib import admin

from .models import Evenement, Lieu, MembreCA, ParametresSignalements, Photo, Signalement, Zone


@admin.register(ParametresSignalements)
class ParametresSignalementsAdmin(admin.ModelAdmin):
    readonly_fields = ("mode", "jeton_recette")
    fieldsets = (
        ("Textes affichés", {"fields": ("texte_bandeau_urgence", "telephone_president", "texte_mentions",
                                        "mail_signature")}),
        ("Réglages", {"fields": ("duree_retention_mois", "nb_photos_max", "limite_envois_par_heure",
                                 "seuil_anciennete_jours")}),
        ("Mode recette", {"fields": ("mode", "jeton_recette", "mails_recette"),
                          "description": "Le passage en production se fait depuis /ca/signalements/parametres/."}),
    )

    def has_add_permission(self, request):
        return not ParametresSignalements.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MembreCA)
class MembreCAAdmin(admin.ModelAdmin):
    list_display = ("nom_affiche", "fonction", "mail", "notifie_nouveaux", "actif")
    list_editable = ("notifie_nouveaux", "actif")
    readonly_fields = ("user", "mail")
    fields = ("user", "nom_affiche", "fonction", "mail", "notifie_nouveaux", "actif")

    def has_add_permission(self, request):
        return False  # comptes créés uniquement par la commande importer_membres_ca

    def has_delete_permission(self, request, obj=None):
        return False  # désactiver plutôt que supprimer : l'historique garde ses auteurs


class PhotoInline(admin.TabularInline):
    model = Photo
    extra = 0
    readonly_fields = ("uuid", "fichier", "cree_le")
    can_delete = False


class EvenementInline(admin.TabularInline):
    model = Evenement
    extra = 0
    readonly_fields = ("cree_le", "auteur", "type", "texte", "ancienne_valeur", "nouvelle_valeur")
    can_delete = False


@admin.register(Signalement)
class SignalementAdmin(admin.ModelAdmin):
    list_display = ("numero", "cree_le", "sujet", "zone", "lieu", "statut", "assigne_a", "est_test")
    list_filter = ("statut", "est_test")
    search_fields = ("numero", "sujet", "lieu", "description")
    readonly_fields = [f.name for f in Signalement._meta.fields]
    inlines = [PhotoInline, EvenementInline]

    def has_add_permission(self, request):
        return False


@admin.register(Zone)
class ZoneAdmin(admin.ModelAdmin):
    list_display = ("nom", "ordre", "actif")
    list_editable = ("ordre", "actif")


@admin.register(Lieu)
class LieuAdmin(admin.ModelAdmin):
    list_display = ("nom", "zone", "actif")
    list_editable = ("actif",)
    list_filter = ("zone", "actif")
    search_fields = ("nom",)
