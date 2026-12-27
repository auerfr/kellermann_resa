from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from signalements.models import Evenement, ParametresSignalements, Signalement
from signalements.outils import soustraire_mois


class Command(BaseCommand):
    help = ("Efface les coordonnées des déclarants des signalements fermés depuis plus de "
            "duree_retention_mois (tâche quotidienne, idempotente).")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Affiche sans rien modifier.")

    def handle(self, *args, **options):
        params = ParametresSignalements.get()
        maintenant = timezone.now()
        limite = soustraire_mois(maintenant, params.duree_retention_mois)
        qs = Signalement.objects.filter(statut=Signalement.FERME, ferme_le__lte=limite, anonymise_le__isnull=True)
        cibles = list(qs)
        if options["dry_run"]:
            for s in cibles:
                self.stdout.write(f"[dry-run] {s.numero} (fermé le {timezone.localtime(s.ferme_le):%d/%m/%Y})")
            self.stdout.write(f"[dry-run] {len(cibles)} signalement(s) seraient anonymisé(s).")
            return
        with transaction.atomic():
            for s in cibles:
                s.contact_nom = s.contact_tel = s.contact_mail = None
                s.ip_hash = ""
                s.anonymise_le = maintenant
                s.save(update_fields=["contact_nom", "contact_tel", "contact_mail", "ip_hash", "anonymise_le"])
                Evenement.objects.create(
                    signalement=s, type=Evenement.ANONYMISATION, cree_le=maintenant,
                    texte=f"Coordonnées du déclarant effacées ({params.duree_retention_mois} mois après la clôture).")
        self.stdout.write(f"{len(cibles)} signalement(s) anonymisé(s).")
