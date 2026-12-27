"""Création des comptes dédiés des membres du CA (commande d'import et page Membres).

Règles communes :
- identifiant « ca.<mail> », jamais administrateur ;
- jamais de rattachement à un compte existant qui n'a pas été créé ainsi ;
- aucun mot de passe : la personne le choisit via le lien d'invitation.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db.models import Q

from .models import NOM_GROUPE_CA, MembreCA


def nom_utilisateur(mail):
    return f"ca.{mail.lower()}"


def compte_en_conflit(mail, membre=None):
    """Vrai si l'adresse appartient déjà à un compte qui n'est pas le compte dédié de ce membre."""
    User = get_user_model()
    conflits = User.objects.filter(Q(email__iexact=mail) | Q(username__iexact=nom_utilisateur(mail)))
    if membre is not None:
        conflits = conflits.exclude(pk=membre.user_id)
    return conflits.exists()


def creer_membre(nom, fonction, mail, notifie_nouveaux=False):
    """Crée le compte dédié et la fiche MembreCA. L'appelant a vérifié compte_en_conflit()."""
    User = get_user_model()
    mail = mail.lower()
    user = User.objects.create_user(username=nom_utilisateur(mail), email=mail, password=None)
    user.is_staff = user.is_superuser = False
    user.save()
    user.groups.add(Group.objects.get_or_create(name=NOM_GROUPE_CA)[0])
    return MembreCA.objects.create(user=user, mail=mail, nom_affiche=nom, fonction=fonction,
                                   notifie_nouveaux=notifie_nouveaux)
