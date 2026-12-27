import csv

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q

from signalements import mails
from signalements.models import NOM_GROUPE_CA, MembreCA

URL_SITE_DEFAUT = "https://kellermanadmin.eu.pythonanywhere.com"
ENTETE = ["nom_affiche", "fonction", "mail", "notifie_nouveaux"]


def nom_utilisateur(mail):
    return f"ca.{mail.lower()}"


class Command(BaseCommand):
    help = ("Crée ou met à jour les comptes dédiés des membres du CA (module Signalements) "
            "depuis un CSV « ; » UTF-8 : nom_affiche;fonction;mail;notifie_nouveaux (oui/non).")

    def add_arguments(self, parser):
        parser.add_argument("chemin_csv")
        parser.add_argument("--inviter", nargs="+", default=[], metavar="MAIL",
                            help="N'envoyer l'invitation qu'à ces adresses.")
        parser.add_argument("--inviter-tous", action="store_true", help="Envoyer l'invitation à tous.")
        parser.add_argument("--dry-run", action="store_true", help="Simule sans rien écrire ni envoyer.")
        parser.add_argument("--url-site", default=URL_SITE_DEFAUT, help="URL du site pour les liens des mails.")

    def _lire(self, chemin):
        try:
            with open(chemin, encoding="utf-8-sig", newline="") as f:
                lignes = list(csv.reader(f, delimiter=";"))
        except OSError as exc:
            raise CommandError(f"Impossible de lire {chemin} : {exc}")
        except UnicodeDecodeError:
            raise CommandError("Le fichier doit être encodé en UTF-8.")
        if not lignes or [c.strip().lower() for c in lignes[0]] != ENTETE:
            raise CommandError("En-tête attendu : " + ";".join(ENTETE))
        return lignes[1:]

    def handle(self, *args, **options):
        User = get_user_model()
        dry = options["dry_run"]
        a_inviter = {m.strip().lower() for m in options["inviter"]}
        prefixe = "[dry-run] " if dry else ""
        membres_a_inviter = []
        stats = {"crees": 0, "maj": 0, "ignores": 0}

        with transaction.atomic():
            groupe, _ = Group.objects.get_or_create(name=NOM_GROUPE_CA)
            for num, ligne in enumerate(self._lire(options["chemin_csv"]), start=2):
                if not any(c.strip() for c in ligne):
                    continue
                if len(ligne) != 4:
                    self.stderr.write(f"Ligne {num} ignorée : 4 colonnes attendues.")
                    stats["ignores"] += 1
                    continue
                nom, fonction, mail, notifie = (c.strip() for c in ligne)
                mail = mail.lower()
                try:
                    validate_email(mail)
                except ValidationError:
                    self.stderr.write(f"Ligne {num} ignorée : adresse mail invalide.")
                    stats["ignores"] += 1
                    continue
                if notifie.lower() not in ("oui", "non") or not nom:
                    self.stderr.write(f"Ligne {num} ignorée : nom vide ou notifie_nouveaux différent de oui/non.")
                    stats["ignores"] += 1
                    continue

                membre = MembreCA.objects.filter(user__username=nom_utilisateur(mail)).select_related("user").first()
                conflits = User.objects.filter(Q(email__iexact=mail) | Q(username__iexact=nom_utilisateur(mail)))
                if membre:
                    conflits = conflits.exclude(pk=membre.user_id)
                if conflits.exists():
                    self.stderr.write(self.style.WARNING(
                        f"AVERTISSEMENT ligne {num} ignorée : l'adresse {mail} appartient déjà à un compte "
                        "existant qui n'a pas été créé par cette commande (compte administrateur ou autre). "
                        "Aucun rattachement n'est fait : utilisez une autre adresse pour le compte dédié."))
                    stats["ignores"] += 1
                    continue

                if membre is None:
                    user = User.objects.create_user(username=nom_utilisateur(mail), email=mail, password=None)
                    user.is_staff = user.is_superuser = False
                    user.save()
                    membre = MembreCA(user=user, mail=mail)
                    stats["crees"] += 1
                    action = "créé"
                else:
                    stats["maj"] += 1
                    action = "mis à jour"
                membre.nom_affiche = nom
                membre.fonction = fonction
                membre.notifie_nouveaux = notifie.lower() == "oui"
                membre.save()
                membre.user.groups.add(groupe)
                self.stdout.write(f"{prefixe}{membre} : {action}.")

                if options["inviter_tous"] or mail in a_inviter:
                    membres_a_inviter.append(membre)

            if dry:
                transaction.set_rollback(True)

        inconnus = a_inviter - {m.mail.lower() for m in membres_a_inviter}
        for mail in sorted(inconnus):
            self.stderr.write(f"--inviter {mail} : adresse absente du CSV (ou ligne ignorée), pas d'invitation.")

        for membre in membres_a_inviter:
            if dry:
                self.stdout.write(f"[dry-run] Invitation qui serait envoyée à {membre}.")
            elif not membre.actif:
                self.stderr.write(f"{membre} est inactif : invitation non envoyée.")
            else:
                if mails.mail_invitation(membre, options["url_site"]):
                    self.stdout.write(f"Invitation envoyée à {membre}.")
                else:
                    self.stderr.write(f"ÉCHEC de l'envoi de l'invitation à {membre} (voir le message ci-dessus).")

        self.stdout.write(self.style.SUCCESS(
            f"{prefixe}Terminé : {stats['crees']} créé(s), {stats['maj']} mis à jour, {stats['ignores']} ignoré(s)."))
