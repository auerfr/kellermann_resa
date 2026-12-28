from django.urls import path

from . import views_ca, views_gestion, views_public

app_name = "signalements"

urlpatterns = [
    # Page publique — URL stable, destinée au QR code de l'affiche
    path("signalement/", views_public.depot, name="depot"),
    path("signalement/merci/", views_public.merci_simple, name="merci_simple"),
    path("signalement/merci/<str:numero>/", views_public.merci, name="merci"),

    # Back-office
    path("ca/signalements/", views_ca.liste, name="liste"),
    path("ca/signalements/<int:pk>/", views_ca.fiche, name="fiche"),
    path("ca/signalements/<int:pk>/commenter/", views_ca.commenter, name="commenter"),
    path("ca/signalements/<int:pk>/statut/", views_ca.changer_statut, name="statut"),
    path("ca/signalements/<int:pk>/assigner/", views_ca.assigner, name="assigner"),
    path("ca/signalements/<int:pk>/m-assigner/", views_ca.m_assigner, name="m_assigner"),
    path("ca/signalements/<int:pk>/fermer/", views_ca.fermer, name="fermer"),
    path("ca/signalements/<int:pk>/rouvrir/", views_ca.rouvrir, name="rouvrir"),
    path("ca/signalements/<int:pk>/corriger/", views_ca.corriger, name="corriger"),
    path("ca/signalements/<int:pk>/ajouter-lieu/", views_ca.ajouter_lieu, name="ajouter_lieu"),
    path("ca/signalements/<int:pk>/supprimer/", views_gestion.supprimer_signalement, name="supprimer"),
    path("ca/signalements/supprimer/", views_gestion.supprimer_lot, name="supprimer_lot"),
    path("ca/signalements/lieux/", views_gestion.lieux, name="lieux"),
    path("ca/signalements/lieux/<int:pk>/supprimer/", views_gestion.supprimer_lieu, name="supprimer_lieu"),
    path("ca/signalements/zones/<int:pk>/supprimer/", views_gestion.supprimer_zone, name="supprimer_zone"),
    path("ca/signalements/photos/<uuid:uuid>/", views_ca.photo, name="photo"),

    # Compte
    path("ca/signalements/connexion/", views_ca.connexion, name="connexion"),
    path("ca/signalements/deconnexion/", views_ca.deconnexion, name="deconnexion"),
    path("ca/signalements/compte/mot-de-passe-oublie/", views_ca.mdp_oublie, name="mdp_oublie"),
    path("ca/signalements/compte/mot-de-passe-oublie/envoye/", views_ca.mdp_oublie_envoye,
         name="mdp_oublie_envoye"),
    path("ca/signalements/compte/definir/<uidb64>/<token>/", views_ca.DefinirMotDePasse.as_view(),
         name="mdp_definir"),
    path("ca/signalements/compte/definir/termine/", views_ca.mdp_termine, name="mdp_termine"),

    # Gestion (administrateurs)
    path("ca/signalements/parametres/", views_gestion.parametres, name="parametres"),
    path("ca/signalements/parametres/production/", views_gestion.passage_production, name="passage_production"),
    path("ca/signalements/parametres/recette/", views_gestion.retour_recette, name="retour_recette"),
    path("ca/signalements/parametres/regenerer-jeton/", views_gestion.regenerer_jeton, name="regenerer_jeton"),
    path("ca/signalements/parametres/qr-test.png", views_gestion.qr_test, name="qr_test"),
    path("ca/signalements/parametres/qr-signalement.<str:format>", views_gestion.qr_definitif,
         name="qr_definitif"),
    path("ca/signalements/membres/", views_gestion.membres, name="membres"),
    path("ca/signalements/membres/<int:pk>/inviter/", views_gestion.inviter_membre, name="inviter_membre"),
]
