import uuid
from pathlib import Path

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

NOM_GROUPE_CA = "CA Signalements"

TEXTE_BANDEAU_URGENCE_DEFAUT = (
    "Urgence : n'utilisez pas ce formulaire. "
    "Feu, gaz, blessé : sortez si nécessaire et appelez le 112 ou le 18, puis le président."
)
TEXTE_MENTIONS_DEFAUT = (
    "Les informations saisies sont transmises aux membres du CA de l'association Kellermann "
    "pour traiter votre demande. Vos coordonnées sont effacées 6 mois après la clôture du "
    "signalement. Merci de ne pas photographier de personnes."
)


def racine_privee():
    """Répertoire privé des fichiers du module, hors MEDIA_ROOT et hors webroot."""
    return Path(getattr(settings, "SIGNALEMENTS_PRIVATE_ROOT", settings.BASE_DIR / "private_media"))


class ParametresSignalements(models.Model):
    MODE_RECETTE = "recette"
    MODE_PRODUCTION = "production"
    MODE_CHOICES = [(MODE_RECETTE, "Recette (test)"), (MODE_PRODUCTION, "Production")]

    texte_bandeau_urgence = models.TextField("Texte du bandeau d'urgence", default=TEXTE_BANDEAU_URGENCE_DEFAUT)
    telephone_president = models.CharField(
        "Téléphone du président", max_length=30, blank=True,
        help_text="Facultatif. Affiché, cliquable, après « le président » dans le bandeau d'urgence.")
    texte_mentions = models.TextField(
        "Mentions sous le formulaire", default=TEXTE_MENTIONS_DEFAUT,
        help_text="Pensez à mettre à jour la durée si vous modifiez la durée de rétention.")
    duree_retention_mois = models.PositiveSmallIntegerField(
        "Durée de rétention des coordonnées (mois après clôture)", default=6)
    nb_photos_max = models.PositiveSmallIntegerField("Nombre maximal de photos", default=3)
    limite_envois_par_heure = models.PositiveSmallIntegerField(
        "Limite d'envois par heure et par connexion", default=5)
    seuil_anciennete_jours = models.PositiveSmallIntegerField(
        "Seuil d'ancienneté (jours)", default=14,
        help_text="Dans la liste, les signalements ouverts plus anciens sont surlignés.")
    mail_signature = models.CharField("Signature des mails", max_length=200, default="L'association Kellermann")

    mode = models.CharField(max_length=12, choices=MODE_CHOICES, default=MODE_RECETTE)
    jeton_recette = models.UUIDField(default=uuid.uuid4)
    mails_recette = models.TextField(
        "Adresses de recette", blank=True,
        help_text="Une adresse par ligne. En mode recette, tous les mails métier sont redirigés "
                  "vers ces adresses. Vide : aucun mail métier n'est envoyé.")

    class Meta:
        verbose_name = "Paramètres signalements"
        verbose_name_plural = "Paramètres signalements"

    def __str__(self):
        return "Paramètres signalements"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def en_recette(self):
        return self.mode == self.MODE_RECETTE

    def liste_mails_recette(self):
        return [ligne.strip() for ligne in self.mails_recette.splitlines() if ligne.strip()]


class MembreCA(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membre_ca")
    nom_affiche = models.CharField("Nom affiché", max_length=100)
    fonction = models.CharField(max_length=60, blank=True)
    mail = models.EmailField()
    notifie_nouveaux = models.BooleanField("Reçoit les nouveaux signalements", default=False)
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Membre du CA (signalements)"
        verbose_name_plural = "Membres du CA (signalements)"
        ordering = ["nom_affiche"]

    def __str__(self):
        return f"{self.nom_affiche} ({self.fonction})" if self.fonction else self.nom_affiche


class Compteur(models.Model):
    """Séquences de numérotation : une par année, plus une séquence « TEST »."""
    cle = models.CharField(max_length=10, unique=True)
    valeur = models.PositiveIntegerField(default=0)

    @classmethod
    def suivant(cls, cle):
        # À appeler dans transaction.atomic() : l'UPDATE verrouille la ligne
        # (et la base entière sous SQLite) jusqu'à la fin de la transaction.
        cls.objects.get_or_create(cle=cle)
        cls.objects.filter(cle=cle).update(valeur=models.F("valeur") + 1)
        return cls.objects.get(cle=cle).valeur


class Zone(models.Model):
    """Grande zone du bâtiment (étage, extérieur…), proposée en premier sur la page de dépôt."""
    nom = models.CharField(max_length=60, unique=True)
    ordre = models.PositiveSmallIntegerField(default=0, help_text="Ordre d'affichage (croissant).")
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ["ordre", "nom"]
        verbose_name = "Zone"

    def __str__(self):
        return self.nom


class Lieu(models.Model):
    """Endroit précis proposé dans la liste (salle, temple…). Sans zone : proposé pour toutes les zones."""
    nom = models.CharField(max_length=100)
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.PROTECT, related_name="lieux",
                             help_text="Vide : lieu sans étage (escalier, ascenseur…), proposé partout.")
    actif = models.BooleanField(default=True)

    class Meta:
        ordering = ["nom"]
        verbose_name = "Lieu"

    def __str__(self):
        return f"{self.nom} ({self.zone})" if self.zone else self.nom

    @classmethod
    def existe(cls, nom, zone, exclure=None):
        qs = cls.objects.filter(nom__iexact=(nom or "").strip(), zone=zone)
        if exclure is not None:
            qs = qs.exclude(pk=exclure.pk)
        return qs.exists()


class Signalement(models.Model):
    NOUVEAU, EN_COURS, EN_ATTENTE, FERME = "nouveau", "en_cours", "en_attente", "ferme"
    STATUT_CHOICES = [
        (NOUVEAU, "Nouveau"),
        (EN_COURS, "En cours"),
        (EN_ATTENTE, "En attente"),
        (FERME, "Fermé"),
    ]
    STATUTS_OUVERTS = [NOUVEAU, EN_COURS, EN_ATTENTE]

    numero = models.CharField(max_length=20, unique=True)
    cree_le = models.DateTimeField(default=timezone.now, db_index=True)
    sujet = models.CharField(max_length=120)
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.PROTECT, related_name="signalements")
    lieu = models.CharField(max_length=210, blank=True, null=True)
    description = models.TextField(max_length=4000)
    statut = models.CharField(max_length=12, choices=STATUT_CHOICES, default=NOUVEAU, db_index=True)
    assigne_a = models.ForeignKey(MembreCA, null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name="signalements_assignes")
    contact_nom = models.CharField(max_length=100, blank=True, null=True)
    contact_tel = models.CharField(max_length=30, blank=True, null=True)
    contact_mail = models.EmailField(blank=True, null=True)
    ferme_le = models.DateTimeField(null=True, blank=True)
    message_cloture = models.TextField(max_length=1000, blank=True, null=True)
    anonymise_le = models.DateTimeField(null=True, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True, db_index=True)
    est_test = models.BooleanField(default=False, db_index=True)

    class Meta:
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.numero} — {self.sujet}"

    @property
    def emplacement(self):
        """Zone et lieu en une ligne lisible, ex. « 1er étage — Temple A — près de l'orgue »."""
        return " — ".join(x for x in (self.zone.nom if self.zone_id else None, self.lieu) if x)

    @property
    def est_ouvert(self):
        return self.statut != self.FERME

    @property
    def anciennete_jours(self):
        return (timezone.now() - self.cree_le).days

    @classmethod
    def creer(cls, est_test=False, **champs):
        with transaction.atomic():
            if est_test:
                n = Compteur.suivant("TEST")
                numero = f"K-TEST-{n:04d}"
            else:
                annee = timezone.localtime().year
                n = Compteur.suivant(str(annee))
                numero = f"K-{annee}-{n:04d}"
            return cls.objects.create(numero=numero, est_test=est_test, **champs)


class Photo(models.Model):
    signalement = models.ForeignKey(Signalement, on_delete=models.CASCADE, related_name="photos")
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    fichier = models.CharField(max_length=200, help_text="Chemin relatif au répertoire privé")
    cree_le = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["cree_le", "pk"]

    def chemin_absolu(self):
        return racine_privee() / self.fichier


class Evenement(models.Model):
    CREATION, COMMENTAIRE, STATUT, ASSIGNATION = "creation", "commentaire", "statut", "assignation"
    CLOTURE, REOUVERTURE, ANONYMISATION, CORRECTION = "cloture", "reouverture", "anonymisation", "correction"
    TYPE_CHOICES = [
        (CREATION, "Création"),
        (COMMENTAIRE, "Commentaire"),
        (STATUT, "Changement de statut"),
        (ASSIGNATION, "Assignation"),
        (CLOTURE, "Clôture"),
        (REOUVERTURE, "Réouverture"),
        (ANONYMISATION, "Anonymisation"),
        (CORRECTION, "Correction sujet / lieu"),
    ]

    signalement = models.ForeignKey(Signalement, on_delete=models.CASCADE, related_name="evenements")
    cree_le = models.DateTimeField(default=timezone.now)
    auteur = models.ForeignKey(MembreCA, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="evenements")
    type = models.CharField(max_length=15, choices=TYPE_CHOICES)
    texte = models.TextField(blank=True, null=True)
    ancienne_valeur = models.CharField(max_length=200, blank=True, null=True)
    nouvelle_valeur = models.CharField(max_length=200, blank=True, null=True)

    class Meta:
        ordering = ["cree_le", "pk"]
        verbose_name = "Événement"

    def __str__(self):
        return f"{self.signalement.numero} — {self.get_type_display()}"
