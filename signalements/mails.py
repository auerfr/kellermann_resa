"""Mails du module.

Deux familles :
- mails « métier » (nouveau signalement, assignation, clôture) : redirigés vers les
  adresses de recette en mode recette ;
- mails de compte (invitation, mot de passe) : jamais redirigés.

L'envoi passe par la fonction existante send_mail_kellermann (SMTP dynamique).
"""
import logging

from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from temple_project.apps.administration.email_utils import send_mail_kellermann

from .jetons import generateur_jeton
from .models import MembreCA, ParametresSignalements

logger = logging.getLogger(__name__)


class EchecEnvoi(list):
    """Résultat d'un envoi qui a échoué (liste vide, mais distinguable de « rien à envoyer »)."""


def _envoyer(sujet, corps, destinataires):
    """Envoi réel : contrairement à l'usage par défaut, une erreur SMTP n'est pas avalée en silence,
    elle est inscrite dans le journal d'erreurs du serveur et signalée à l'appelant."""
    try:
        send_mail_kellermann(subject=sujet, message=corps, recipient_list=destinataires, fail_silently=False)
    except Exception:  # SMTP, réseau, configuration…
        logger.exception("Signalements : échec d'envoi du mail « %s » à %s", sujet, ", ".join(destinataires))
        return False
    return True


def envoyer_mail_metier(sujet, corps, destinataires):
    """Envoie un mail métier, redirigé en mode recette. Retourne la liste effective des destinataires,
    une liste vide s'il n'y avait rien à envoyer, ou EchecEnvoi() si l'envoi a échoué."""
    destinataires = [d for d in destinataires if d]
    if not destinataires:
        return []
    params = ParametresSignalements.get()
    if params.en_recette:
        recette = params.liste_mails_recette()
        if not recette:
            logger.info("Mode recette sans adresse de recette : mail « %s » non envoyé.", sujet)
            return []
        corps = f"Destinataire réel en production : {', '.join(destinataires)}\n\n{corps}"
        sujet = f"[TEST] {sujet}"
        destinataires = recette
    return destinataires if _envoyer(sujet, corps, destinataires) else EchecEnvoi()


def envoyer_mail_compte(sujet, corps, destinataire):
    """Invitation / mot de passe : jamais redirigé par le mode recette. Retourne True si l'envoi a réussi."""
    return _envoyer(sujet, corps, [destinataire])


def _url(url_site, chemin):
    return url_site.rstrip("/") + chemin


def _lieu(s):
    return s.emplacement or "non précisé"


def mail_nouveau_signalement(signalement, url_site):
    params = ParametresSignalements.get()
    destinataires = list(
        MembreCA.objects.filter(notifie_nouveaux=True, actif=True).values_list("mail", flat=True))
    debut = signalement.description[:300] + ("…" if len(signalement.description) > 300 else "")
    corps = (
        "Un nouveau signalement a été déposé.\n\n"
        f"N° : {signalement.numero}\n"
        f"Sujet : {signalement.sujet}\n"
        f"Lieu : {_lieu(signalement)}\n"
        f"Photos : {signalement.photos.count()}\n\n"
        f"Description (début) :\n{debut}\n\n"
        f"Voir la fiche : {_url(url_site, reverse('signalements:fiche', args=[signalement.pk]))}\n\n"
        f"{params.mail_signature}"
    )
    return envoyer_mail_metier(
        f"[Kellermann] Nouveau signalement {signalement.numero} : {signalement.sujet}", corps, destinataires)


def mail_assignation(signalement, assigne, par, url_site):
    if assigne is None or assigne == par or not assigne.actif:
        return []
    params = ParametresSignalements.get()
    corps = (
        f"Bonjour {assigne.nom_affiche},\n\n"
        f"{par} vous a assigné le signalement suivant.\n\n"
        f"N° : {signalement.numero}\n"
        f"Sujet : {signalement.sujet}\n"
        f"Lieu : {_lieu(signalement)}\n\n"
        f"Voir la fiche : {_url(url_site, reverse('signalements:fiche', args=[signalement.pk]))}\n\n"
        f"{params.mail_signature}"
    )
    return envoyer_mail_metier(
        f"[Kellermann] Signalement {signalement.numero} assigné : {signalement.sujet}", corps, [assigne.mail])


def mail_cloture(signalement):
    """Mail au déclarant : uniquement le message de clôture, jamais de commentaire interne."""
    if not signalement.contact_mail:
        return []
    params = ParametresSignalements.get()
    salutation = f"Bonjour {signalement.contact_nom}," if signalement.contact_nom else "Bonjour,"
    date = timezone.localtime(signalement.cree_le).strftime("%d/%m/%Y")
    corps = (
        f"{salutation}\n\n"
        f"Votre signalement « {signalement.sujet} » du {date} a été clôturé.\n\n"
        f"Message du CA :\n{signalement.message_cloture}\n\n"
        "Merci de votre aide.\n"
        f"{params.mail_signature}\n\n"
        "(Mail automatique, merci de ne pas y répondre.)"
    )
    return envoyer_mail_metier(
        f"[Kellermann] Votre signalement {signalement.numero} est traité", corps, [signalement.contact_mail])


def lien_mot_de_passe(membre, url_site):
    uid = urlsafe_base64_encode(force_bytes(membre.user.pk))
    jeton = generateur_jeton.make_token(membre.user)
    return _url(url_site, reverse("signalements:mdp_definir", args=[uid, jeton]))


def mail_invitation(membre, url_site):
    params = ParametresSignalements.get()
    corps = (
        f"Bonjour {membre.nom_affiche},\n\n"
        "Un compte vous a été ouvert pour suivre les signalements (petits travaux, questions "
        "diverses) déposés dans les locaux de la rue Devilly.\n\n"
        f"Votre identifiant de connexion est votre adresse mail : {membre.mail}\n\n"
        "Pour choisir votre mot de passe, ouvrez ce lien (valable 7 jours) :\n"
        f"Définir mon mot de passe : {lien_mot_de_passe(membre, url_site)}\n\n"
        "Ensuite, vous vous connecterez ici :\n"
        f"{_url(url_site, reverse('signalements:connexion'))}\n\n"
        f"{params.mail_signature}"
    )
    return envoyer_mail_compte("[Kellermann] Votre accès au suivi des signalements", corps, membre.mail)


def mail_mot_de_passe_oublie(membre, url_site):
    params = ParametresSignalements.get()
    corps = (
        f"Bonjour {membre.nom_affiche},\n\n"
        "Vous avez demandé à redéfinir votre mot de passe pour le suivi des signalements.\n\n"
        "Ouvrez ce lien (valable 7 jours) :\n"
        f"Définir mon mot de passe : {lien_mot_de_passe(membre, url_site)}\n\n"
        "Si vous n'êtes pas à l'origine de cette demande, ignorez ce message.\n\n"
        f"{params.mail_signature}"
    )
    return envoyer_mail_compte("[Kellermann] Définir votre mot de passe (signalements)", corps, membre.mail)
