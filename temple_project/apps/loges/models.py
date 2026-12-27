from django.db import models


class Obedience(models.Model):
    nom = models.CharField(max_length=200, unique=True)

    class Meta:
        verbose_name = "Obédience"
        verbose_name_plural = "Obédiences"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Loge(models.Model):
    TYPE_CHOICES = [
        ("loge",       "Loge"),
        ("haut_grade", "Haut Grade"),
    ]

    STATUT_CHOICES = [
        ("active",        "Active"),
        ("a_reconfirmer", "À reconfirmer"),
        ("inactive",      "Inactive"),
    ]

    RITE_CHOICES = [
        ("reaa",      "REAA — Rite Écossais Ancien et Accepté"),
        ("rer",       "RER — Rite Écossais Rectifié"),
        ("rf",        "RF — Rite Français"),
        ("rf_reaa",   "RF/REAA — Rite Français et Rite Écossais Ancien et Accepté"),
        ("rem",       "REM — Rite Écossais Moderne"),
        ("dh",        "DH — Droit Humain"),
        ("mem",       "MEM — Memphis-Misraïm"),
        ("rapmm",     "RAPMM — Rite Ancien et Primitif de Memphis-Misraïm"),
        ("rmfr",      "RMFR — Rite Moderne Français Rectifié"),
        ("emulation", "Emulation"),
        ("marque",    "Marque et York"),
        ("autre",     "Autre"),
    ]

    nom                   = models.CharField(max_length=200)
    abreviation           = models.CharField(max_length=20, blank=True)
    association           = models.CharField(
        max_length=200, blank=True, default="",
        help_text="Nom d'association / atelier complémentaire (ex. « P46 - La Sagesse »)",
    )
    obedience             = models.ForeignKey(Obedience, on_delete=models.PROTECT, related_name="loges")
    type_loge             = models.CharField(max_length=20, choices=TYPE_CHOICES, default="loge")
    rite                  = models.CharField(max_length=20, choices=RITE_CHOICES, blank=True, default="")
    rite_precision        = models.CharField(max_length=200, blank=True, default="")
    # ── Représentant officiel (VM / Président) ───────────────────────────────
    nom_contact           = models.CharField(max_length=200, blank=True, default="",
                                             verbose_name="Nom du vénérable / représentant officiel")
    email                 = models.EmailField(blank=True, verbose_name="Email officiel")
    telephone             = models.CharField(max_length=30, blank=True, default="",
                                             verbose_name="Téléphone officiel")
    # ── Contact opérationnel (réservations / portail) ─────────────────────
    nom_reservations      = models.CharField(max_length=200, blank=True, default="",
                                             verbose_name="Nom du contact réservations",
                                             help_text="Personne qui gère les réservations et le portail. "
                                                       "Si vide, l'email officiel est utilisé.")
    email_reservations    = models.EmailField(blank=True, verbose_name="Email réservations",
                                              help_text="Email auquel envoyer les liens portail et campagnes.")
    telephone_reservations = models.CharField(max_length=30, blank=True, default="",
                                              verbose_name="Téléphone réservations")
    effectif_total        = models.PositiveIntegerField(default=0)
    effectif_moyen_agapes = models.PositiveIntegerField(default=0)
    couverts_habituels    = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Nombre de couverts habituels renseigné par le traiteur (prioritaire sur effectif_moyen_agapes)"
    )
    actif                 = models.BooleanField(default=True)
    date_maj_effectif     = models.DateTimeField(null=True, blank=True, verbose_name="Date MàJ effectif")
    membre_association    = models.BooleanField(
        default=True,
        help_text="Loge adhérente à l'association (cotisation annuelle). "
                  "Décocher pour les occupants occasionnels / externes qui ne paient qu'à la tenue.",
    )
    statut                = models.CharField(
        max_length=15, choices=STATUT_CHOICES, default="active",
        help_text="Active = confirmée ; À reconfirmer = pas de retour pour la nouvelle saison ; Inactive = dissoute/partie",
    )
    created_at            = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Loge"
        verbose_name_plural = "Loges"
        ordering = ["nom"]

    @property
    def email_operationnel(self):
        """Email à utiliser pour les envois opérationnels (portail, campagnes)."""
        return self.email_reservations or self.email

    @property
    def nom_contact_operationnel(self):
        """Nom du contact opérationnel (réservations ou officiel)."""
        return self.nom_reservations or self.nom_contact

    def __str__(self):
        return f"{self.nom} ({self.abreviation})" if self.abreviation else self.nom


class HistoriqueEffectif(models.Model):
    """Enregistre chaque mise à jour d'effectif d'une loge (portail ou admin)."""
    SOURCE_CHOICES = [
        ('portail', 'Portail loge'),
        ('admin',   'Administration'),
    ]
    loge                  = models.ForeignKey(Loge, on_delete=models.CASCADE,
                                              related_name='historique_effectifs')
    effectif_total        = models.PositiveIntegerField()
    effectif_moyen_agapes = models.PositiveIntegerField(default=0)
    enregistre_le         = models.DateTimeField(auto_now_add=True)
    source                = models.CharField(max_length=10, choices=SOURCE_CHOICES,
                                             default='portail')

    class Meta:
        verbose_name        = "Historique effectif"
        verbose_name_plural = "Historiques effectifs"
        ordering            = ['-enregistre_le']

    def __str__(self):
        return f"{self.loge} — {self.effectif_total} ({self.enregistre_le:%d/%m/%Y})"
