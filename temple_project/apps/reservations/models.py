import uuid
from django.db import models
from django.conf import settings
from temple_project.apps.loges.models import Loge


class Temple(models.Model):
    NOM_CHOICES = [
        ("lafayette",  "Temple Lafayette"),
        ("liberte",    "Temple Liberté"),
        ("egalite",    "Temple Égalité"),
        ("fraternite", "Temple Fraternité"),
    ]
    nom       = models.CharField(max_length=50, choices=NOM_CHOICES, unique=True)
    description = models.TextField(blank=True)
    capacite  = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "Temple"
        verbose_name_plural = "Temples"

    def __str__(self):
        return self.get_nom_display()


class Cabinet(models.Model):
    nom    = models.CharField(max_length=50)
    numero = models.PositiveSmallIntegerField(unique=True)

    class Meta:
        verbose_name = "Cabinet de réflexion"
        verbose_name_plural = "Cabinets de réflexion"
        ordering = ["numero"]

    def __str__(self):
        return f"Cabinet {self.numero} – {self.nom}"


class SalleReunion(models.Model):
    TYPE_CHOICES = [
        ("reunion", "Réunion"),
        ("cabinet_reflexion", "Cabinet de réflexion"),
        ("agapes", "Agapes"),
    ]

    nom         = models.CharField(max_length=100)
    type_salle  = models.CharField(max_length=20, choices=TYPE_CHOICES, default="reunion")
    capacite    = models.PositiveSmallIntegerField()
    description = models.TextField(blank=True)
    actif       = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Salle de réunion"
        verbose_name_plural = "Salles de réunion"
        ordering = ["capacite", "nom"]

    def __str__(self):
        return f"{self.nom} ({self.capacite} places)"


class Indisponibilite(models.Model):
    date_debut = models.DateField()
    date_fin   = models.DateField()
    motif      = models.TextField()
    temples    = models.ManyToManyField(Temple, blank=True, related_name="indisponibilites")
    salles     = models.ManyToManyField(SalleReunion, blank=True, related_name="indisponibilites")

    class Meta:
        verbose_name = "Indisponibilité"
        verbose_name_plural = "Indisponibilités"
        ordering = ["date_debut"]

    def __str__(self):
        return f"Indispo {self.date_debut} → {self.date_fin}"


class RegleRecurrence(models.Model):
    JOUR_CHOICES = [
        (0, "Lundi"), (1, "Mardi"), (2, "Mercredi"),
        (3, "Jeudi"), (4, "Vendredi"), (5, "Samedi"), (6, "Dimanche"),
    ]
    SEMAINE_CHOICES = [
        (1, "1re semaine"), (2, "2e semaine"),
        (3, "3e semaine"), (4, "4e semaine"), (-1, "Dernière semaine"),
    ]

    loge           = models.ForeignKey(Loge, on_delete=models.CASCADE, related_name="regles")
    temple         = models.ForeignKey(Temple, on_delete=models.PROTECT)
    jour_semaine   = models.PositiveSmallIntegerField(choices=JOUR_CHOICES)
    numero_semaine = models.SmallIntegerField(choices=SEMAINE_CHOICES)
    heure_debut    = models.TimeField(default="19:30")
    heure_fin      = models.TimeField(default="22:30")
    mois_actifs    = models.JSONField(
        default=list,
        blank=True,
        help_text="Mois actifs (1=Jan … 12=Déc). Laisser vide = tous les mois (sauf juillet-août)."
    )
    actif          = models.BooleanField(default=True)
    date_debut     = models.DateField(
        null=True, blank=True,
        help_text="Début de validité (laisser vide = début de saison sept.)"
    )
    date_fin       = models.DateField(
        null=True, blank=True,
        help_text="Fin de validité (laisser vide = fin de saison juin)"
    )
    dates_exclues  = models.JSONField(
        default=list, blank=True,
        help_text="Dates (ISO) déplacées/annulées exceptionnellement : la "
                  "régénération ne recrée pas la tenue à ces dates."
    )

    class Meta:
        verbose_name = "Règle de récurrence"
        verbose_name_plural = "Règles de récurrence"

    def __str__(self):
        return (
            f"{self.loge} – "
            f"{self.get_numero_semaine_display()} "
            f"{self.get_jour_semaine_display()}"
        )


class DemandeRegleRecurrence(models.Model):
    """Demande front-end d'une loge pour créer une règle de récurrence."""
    STATUT_CHOICES = [
        ("attente",  "En attente"),
        ("validee",  "Validée"),
        ("refusee",  "Refusée"),
    ]

    uuid            = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    loge            = models.ForeignKey(Loge, on_delete=models.CASCADE, related_name="demandes_regle")
    temple          = models.ForeignKey(Temple, on_delete=models.PROTECT)
    jour_semaine    = models.PositiveSmallIntegerField(choices=RegleRecurrence.JOUR_CHOICES)
    numero_semaine  = models.SmallIntegerField(choices=RegleRecurrence.SEMAINE_CHOICES)
    heure_debut     = models.TimeField()
    heure_fin       = models.TimeField()
    mois_actifs     = models.JSONField(default=list, blank=True)
    nom_demandeur   = models.CharField(max_length=100)
    email_demandeur = models.EmailField()
    commentaire     = models.TextField(blank=True)
    statut          = models.CharField(max_length=10, choices=STATUT_CHOICES, default="attente")
    date_demande    = models.DateTimeField(auto_now_add=True)
    regle_creee     = models.ForeignKey(
        RegleRecurrence, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="demande_source"
    )
    commentaire_admin = models.TextField(blank=True)

    class Meta:
        verbose_name = "Demande de règle de récurrence"
        verbose_name_plural = "Demandes de règles de récurrence"
        ordering = ["-date_demande"]

    def __str__(self):
        return (
            f"{self.loge} – {self.get_numero_semaine_display()} "
            f"{self.get_jour_semaine_display()} [{self.get_statut_display()}]"
        )


class Reservation(models.Model):
    TYPE_CHOICES = [
        ("reguliere",     "Régulière"),
        ("exceptionnelle","Exceptionnelle"),
        ("congres",       "Congrès / Session régionale"),
    ]
    SOUS_TYPE_CHOICES = [
        ("standard", "Standard"),
        ("tbf",      "Tenue Blanche Fermée"),
        ("tbo",      "Tenue Blanche Ouverte"),
        ("funebre",  "Funèbre"),
    ]
    STATUT_CHOICES = [
        ("attente",  "En attente"),
        ("validee",  "Validée"),
        ("refusee",  "Refusée"),
    ]

    uuid             = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    loge             = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL, related_name="reservations"
    )
    nom_organisation = models.CharField(
        max_length=200, blank=True,
        help_text="Si la loge n'est pas dans la liste, saisissez son nom ici."
    )
    temple           = models.ForeignKey(Temple, on_delete=models.PROTECT)
    cabinets         = models.ManyToManyField(SalleReunion, blank=True, related_name='reservations_cabinets')
    type_reservation = models.CharField(max_length=20, choices=TYPE_CHOICES, default="reguliere")
    sous_type        = models.CharField(max_length=10, choices=SOUS_TYPE_CHOICES, default="standard")
    profanes_admis   = models.BooleanField(default=False)
    statut           = models.CharField(max_length=20, choices=STATUT_CHOICES, default="attente")
    date             = models.DateField()
    date_fin         = models.DateField(
        null=True, blank=True,
        help_text="Congrès : dernier jour. La facturation compte les jours du début à la fin."
    )
    heure_debut      = models.TimeField()
    heure_fin        = models.TimeField()
    besoin_agapes    = models.BooleanField(default=False)
    nombre_repas     = models.PositiveIntegerField(default=0)
    besoin_micro     = models.BooleanField(default=False)
    besoin_enceintes = models.BooleanField(default=False)
    nom_demandeur    = models.CharField(max_length=200)
    email_demandeur  = models.EmailField()
    commentaire      = models.TextField(blank=True)
    tarif            = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    facturable       = models.BooleanField(
        default=True,
        help_text="Décocher si cette occupation ne doit pas être facturée (accord préalable, tenue funèbre gratuite…)",
    )
    regle_source     = models.ForeignKey(
        RegleRecurrence, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at       = models.DateTimeField(auto_now_add=True)
    updated_at       = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Réservation"
        verbose_name_plural = "Réservations"
        ordering = ["date", "heure_debut"]

    def nom_demandeur_ou_org(self):
        return self.loge.nom if self.loge else (self.nom_organisation or self.nom_demandeur)

    def __str__(self):
        org = self.loge or self.nom_organisation or self.nom_demandeur
        return f"{org} – {self.date} {self.heure_debut} ({self.temple})"


class DemandeAccesPortail(models.Model):
    STATUT_CHOICES = [
        ("attente", "En attente"),
        ("validee", "Validée"),
        ("refusee", "Refusée"),
    ]

    loge             = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL, related_name="demandes_portail"
    )
    nom_loge_libre   = models.CharField(max_length=200, blank=True, help_text="Si la loge n'est pas dans la liste")
    nom_venerable    = models.CharField(max_length=200)
    email            = models.EmailField()
    message          = models.TextField(blank=True)
    statut           = models.CharField(max_length=10, choices=STATUT_CHOICES, default="attente")
    token            = models.UUIDField(default=uuid.uuid4, unique=True)
    created_at       = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Demande d'accès portail"
        verbose_name_plural = "Demandes d'accès portail"
        ordering = ["-created_at"]

    def nom_loge_display(self):
        return self.loge.nom if self.loge else self.nom_loge_libre

    def __str__(self):
        return f"{self.nom_loge_display()} — {self.nom_venerable} [{self.get_statut_display()}]"


class ReservationSalle(models.Model):
    STATUT_CHOICES = [
        ("attente", "En attente"),
        ("validee", "Validée"),
        ("refusee", "Refusée"),
    ]

    TYPE_REUNION_CHOICES = [
        ("reunion",  "Réunion de travail"),
        ("chantier", "Chantier (apprentis / compagnons)"),
        ("conseil",  "Conseil d'officiers"),
        ("banquet",  "Banquet d'ordre"),
        ("autre",    "Autre"),
    ]

    HORAIRES_SUGGERES = [
        ("09:00", "09h00"),
        ("10:00", "10h00"),
        ("14:00", "14h00"),
        ("19:00", "19h00"),
        ("19:30", "19h30"),
        ("20:00", "20h00"),
    ]

    NOMBRE_CABINETS_CHOICES = [
        (1, "1 cabinet"),
        (2, "2 cabinets"),
        (3, "3 cabinets"),
    ]

    uuid            = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    loge            = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='reservations_salle'
    )
    salle           = models.ForeignKey(
        SalleReunion, on_delete=models.PROTECT, related_name="reservations"
    )
    date            = models.DateField()
    heure_debut     = models.TimeField()
    heure_fin       = models.TimeField()
    statut          = models.CharField(max_length=20, choices=STATUT_CHOICES, default="attente")
    nom_demandeur   = models.CharField(max_length=200)
    email_demandeur = models.EmailField()
    organisation    = models.CharField(max_length=200, blank=True, help_text="Loge, atelier ou autre")
    objet           = models.CharField(max_length=300, help_text="Objet de la réunion")
    nombre_participants = models.PositiveSmallIntegerField(default=1)
    nombre_cabinets  = models.PositiveSmallIntegerField(default=1, choices=NOMBRE_CABINETS_CHOICES)
    cabinet_prefere  = models.ForeignKey(
        SalleReunion, null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='reservations_preferees',
    )
    commentaire     = models.TextField(blank=True)
    type_reunion    = models.CharField(
        max_length=20, choices=TYPE_REUNION_CHOICES, default="reunion", blank=True,
        help_text="Nature de la réunion (permet au traiteur d'anticiper les besoins)"
    )
    facturable      = models.BooleanField(
        default=True,
        help_text="Cocher si cette réservation doit être facturée (à décocher pour les réunions internes non facturées)"
    )
    group_uuid      = models.UUIDField(
        null=True, blank=True, db_index=True,
        help_text="UUID partagé pour les réservations multi-salles créées en une seule opération"
    )
    regle_source    = models.ForeignKey(
        'RegleRecurrenceSalle', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='reservations_generees'
    )
    created_at      = models.DateTimeField(auto_now_add=True)
    updated_at      = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Réservation de salle"
        verbose_name_plural = "Réservations de salles"
        ordering = ["date", "heure_debut"]

    def __str__(self):
        return f"{self.salle} – {self.date} {self.heure_debut} ({self.nom_demandeur})"


class RegleRecurrenceSalle(models.Model):
    """Règle de récurrence pour les salles de réunion/cabinets/agapes."""
    JOUR_CHOICES = [
        (0, "Lundi"), (1, "Mardi"), (2, "Mercredi"),
        (3, "Jeudi"), (4, "Vendredi"), (5, "Samedi"), (6, "Dimanche"),
    ]
    SEMAINE_CHOICES = [
        (1, "1re semaine"), (2, "2e semaine"),
        (3, "3e semaine"), (4, "4e semaine"), (-1, "Dernière semaine"),
    ]

    loge            = models.ForeignKey(
        Loge, on_delete=models.CASCADE, related_name="regles_salle"
    )
    salles          = models.ManyToManyField(
        SalleReunion, blank=False, related_name="regles_recurrence",
        help_text="Salles réservées à chaque occurrence (peut en inclure plusieurs)"
    )
    jour_semaine    = models.PositiveSmallIntegerField(choices=JOUR_CHOICES)
    numero_semaine  = models.SmallIntegerField(choices=SEMAINE_CHOICES)
    heure_debut     = models.TimeField(default="19:30")
    heure_fin       = models.TimeField(default="22:30")
    mois_actifs     = models.JSONField(
        default=list, blank=True,
        help_text="Mois actifs (1=Jan…12=Déc). Laisser vide = tous sauf juillet-août."
    )
    actif           = models.BooleanField(default=True)
    date_debut      = models.DateField(null=True, blank=True)
    date_fin        = models.DateField(null=True, blank=True)
    dates_exclues   = models.JSONField(
        default=list, blank=True,
        help_text="Dates ISO exclues (annulées/déplacées) — pas recréées à la régénération."
    )
    objet           = models.CharField(max_length=300, blank=True, default="Réunion")
    nombre_participants = models.PositiveSmallIntegerField(
        default=0, help_text="0 = non renseigné"
    )

    class Meta:
        verbose_name = "Règle de récurrence salle"
        verbose_name_plural = "Règles de récurrence salles"

    def __str__(self):
        return (
            f"{self.loge} – "
            f"{self.get_numero_semaine_display()} "
            f"{self.get_jour_semaine_display()}"
        )


class DemandeRegleRecurrenceSalle(models.Model):
    """Demande front-end (portail loge) pour créer une règle de récurrence sur des salles."""
    STATUT_CHOICES = [
        ("attente", "En attente"),
        ("validee", "Validée"),
        ("refusee", "Refusée"),
    ]

    uuid             = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    loge             = models.ForeignKey(Loge, on_delete=models.CASCADE, related_name="demandes_regle_salle")
    salles           = models.ManyToManyField(SalleReunion, blank=False, related_name="demandes_recurrence")
    jour_semaine     = models.PositiveSmallIntegerField(choices=RegleRecurrenceSalle.JOUR_CHOICES)
    numero_semaine   = models.SmallIntegerField(choices=RegleRecurrenceSalle.SEMAINE_CHOICES)
    heure_debut      = models.TimeField()
    heure_fin        = models.TimeField()
    mois_actifs      = models.JSONField(default=list, blank=True)
    objet            = models.CharField(max_length=300, blank=True, default="Réunion")
    nombre_participants = models.PositiveSmallIntegerField(default=0)
    type_reunion     = models.CharField(max_length=20, choices=ReservationSalle.TYPE_REUNION_CHOICES, default="reunion")
    nom_demandeur    = models.CharField(max_length=100)
    email_demandeur  = models.EmailField()
    commentaire      = models.TextField(blank=True)
    statut           = models.CharField(max_length=10, choices=STATUT_CHOICES, default="attente")
    date_demande     = models.DateTimeField(auto_now_add=True)
    regle_creee      = models.ForeignKey(
        RegleRecurrenceSalle, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="demande_source"
    )
    commentaire_admin = models.TextField(blank=True)

    class Meta:
        verbose_name = "Demande de récurrence salle"
        verbose_name_plural = "Demandes de récurrence salles"
        ordering = ["-date_demande"]

    def __str__(self):
        return (
            f"{self.loge} – {self.get_numero_semaine_display()} "
            f"{self.get_jour_semaine_display()} [{self.get_statut_display()}]"
        )


class BlocageCreneaux(models.Model):
    """Blocage d'un créneau sur une ou plusieurs salles agapes (visible en rouge dans le calendrier)."""
    date        = models.DateField(verbose_name="Date de début")
    date_fin    = models.DateField(null=True, blank=True, verbose_name="Date de fin (optionnel)")
    heure_debut = models.TimeField()
    heure_fin   = models.TimeField()
    salles      = models.ManyToManyField(SalleReunion, blank=True, related_name="blocages")
    temples     = models.ManyToManyField(Temple, blank=True, related_name="blocages")
    motif       = models.CharField(max_length=300)
    created_by  = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="blocages_crees"
    )
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Blocage de créneau"
        verbose_name_plural = "Blocages de créneaux"
        ordering = ["date", "heure_debut"]

    def __str__(self):
        return f"Blocage {self.date} {self.heure_debut}–{self.heure_fin} : {self.motif}"


# ── Workflow de validation de saison par les loges ────────────────────────────

class ValidationSaison(models.Model):
    """Suivi de la validation d'une saison projetée pour une loge donnée."""
    STATUT_CHOICES = [
        ('attente',  'En attente'),   # créée, email pas encore envoyé
        ('ouverte',  'Ouverte'),      # email envoyé, loge peut répondre
        ('soumise',  'Soumise'),      # loge a soumis sa réponse
        ('traitee',  'Traitée'),      # admin a pris en compte
    ]

    loge             = models.ForeignKey(
        Loge, on_delete=models.CASCADE, related_name='validations_saison'
    )
    annee            = models.PositiveSmallIntegerField(
        help_text="Année de début de saison (ex. 2025 pour 2025-2026)"
    )
    statut           = models.CharField(max_length=10, choices=STATUT_CHOICES, default='attente')
    date_envoi       = models.DateTimeField(null=True, blank=True)
    date_reponse     = models.DateTimeField(null=True, blank=True)
    commentaire_loge = models.TextField(blank=True)

    class Meta:
        verbose_name = "Validation de saison"
        verbose_name_plural = "Validations de saison"
        unique_together = [('loge', 'annee')]
        ordering = ['annee', 'loge__nom']

    def __str__(self):
        return f"{self.loge} – Saison {self.annee}-{self.annee + 1} [{self.get_statut_display()}]"

    def nb_anomalies(self):
        return self.lignes.filter(avis__in=['deplacer', 'annuler']).count()

    def nb_annuler(self):
        return self.lignes.filter(avis='annuler').count()

    def nb_deplacer(self):
        return self.lignes.filter(avis='deplacer').count()

    def nb_ok(self):
        return self.lignes.filter(avis='ok').count()


class ValidationSaisonLigne(models.Model):
    """Avis de la loge sur une tenue projetée de sa saison."""
    AVIS_CHOICES = [
        ('attente',  'Non répondu'),   # valeur initiale — loge n'a pas encore répondu
        ('ok',       'Confirmée'),
        ('deplacer', 'À déplacer'),
        ('annuler',  'À annuler'),
    ]

    validation  = models.ForeignKey(
        ValidationSaison, on_delete=models.CASCADE, related_name='lignes'
    )
    regle       = models.ForeignKey(
        RegleRecurrence, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='validation_lignes'
    )
    date        = models.DateField()
    heure_debut = models.TimeField()
    heure_fin   = models.TimeField()
    temple_nom  = models.CharField(max_length=200)  # snapshot au moment de l'ouverture
    avis        = models.CharField(max_length=10, choices=AVIS_CHOICES, default='attente')
    commentaire = models.TextField(blank=True)

    class Meta:
        verbose_name = "Ligne de validation de saison"
        verbose_name_plural = "Lignes de validation de saison"
        ordering = ['date']

    def __str__(self):
        return f"{self.validation.loge} – {self.date} [{self.get_avis_display()}]"


class MessageContact(models.Model):
    """Message reçu via le formulaire de contact « Message libre » — alimente la
    messagerie admin (lu / traité / répondu)."""
    STATUT_CHOICES = [
        ('nouveau', 'Nouveau'),
        ('lu',      'Lu'),
        ('traite',  'Traité'),
    ]
    nom          = models.CharField(max_length=200)
    email        = models.EmailField()
    loge         = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL, related_name='messages_contact'
    )
    sujet        = models.CharField(max_length=200, blank=True)
    message      = models.TextField()
    created_at   = models.DateTimeField(auto_now_add=True)
    statut       = models.CharField(max_length=10, choices=STATUT_CHOICES, default='nouveau')
    reponse      = models.TextField(blank=True)
    date_reponse = models.DateTimeField(null=True, blank=True)
    repondu_par  = models.CharField(max_length=150, blank=True)
    emis         = models.BooleanField(default=False, help_text="Message émis par l'admin (sortant)")

    class Meta:
        verbose_name = "Message de contact"
        verbose_name_plural = "Messages de contact"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.nom} — {self.sujet or '(sans objet)'} ({self.get_statut_display()})"

    @property
    def repondu(self):
        return bool(self.reponse)


class AccessLog(models.Model):
    """Trace les accès au site : connexions calendrier (visiteur) et accès portails loges."""
    TYPE_CHOICES = [
        ('portail',    'Accès portail loge'),
        ('calendrier', 'Connexion calendrier'),
    ]
    type       = models.CharField(max_length=20, choices=TYPE_CHOICES, db_index=True)
    loge       = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL, related_name='access_logs'
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Log d'accès"
        verbose_name_plural = "Logs d'accès"
        ordering = ['-created_at']


class DemandeModificationReservation(models.Model):
    TYPE_CHOICES = [
        ('annulation',  'Annulation'),
        ('deplacement', 'Déplacement de date'),
    ]
    STATUT_CHOICES = [
        ('attente',  'En attente'),
        ('acceptee', 'Acceptée'),
        ('refusee',  'Refusée'),
    ]
    reservation       = models.ForeignKey(
        'Reservation', null=True, blank=True,
        on_delete=models.CASCADE, related_name='demandes_modif'
    )
    reservation_salle = models.ForeignKey(
        'ReservationSalle', null=True, blank=True,
        on_delete=models.CASCADE, related_name='demandes_modif'
    )
    loge              = models.ForeignKey(
        Loge, null=True, blank=True, on_delete=models.SET_NULL, related_name='demandes_modif'
    )
    type_demande      = models.CharField(max_length=15, choices=TYPE_CHOICES)
    nouvelle_date     = models.DateField(null=True, blank=True)
    motif             = models.TextField(blank=True)
    statut            = models.CharField(max_length=10, choices=STATUT_CHOICES, default='attente')
    commentaire_admin = models.TextField(blank=True)
    created_at        = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = "Demande de modification"
        verbose_name_plural = "Demandes de modification"

    def __str__(self):
        resa = self.reservation or self.reservation_salle
        return f"{self.get_type_demande_display()} — {resa} [{self.get_statut_display()}]"
