from django import forms

from .models import Lieu, MembreCA, ParametresSignalements, Signalement, Zone

AUTRE_LIEU = "autre"


class SignalementForm(forms.Form):
    sujet = forms.CharField(label="Sujet", min_length=3, max_length=120, error_messages={
        "required": "Indiquez un sujet.",
        "min_length": "Le sujet doit faire au moins 3 caractères.",
    })
    zone = forms.ModelChoiceField(queryset=Zone.objects.none(), required=False, error_messages={
        "invalid_choice": "Zone inconnue : rechargez la page.",
    })
    # Id d'un lieu de la liste, « autre » ou vide.
    lieu_liste = forms.CharField(required=False)
    # Lieu en texte libre, ou précision quand un lieu de la liste est choisi.
    lieu = forms.CharField(label="Lieu", max_length=100, required=False)
    description = forms.CharField(label="Description", min_length=10, max_length=4000, widget=forms.Textarea,
                                  error_messages={
                                      "required": "Décrivez le problème.",
                                      "min_length": "La description doit faire au moins 10 caractères.",
                                  })
    contact_nom = forms.CharField(label="Nom", max_length=100, required=False)
    contact_tel = forms.CharField(label="Téléphone", max_length=30, required=False)
    contact_mail = forms.EmailField(label="Mail", required=False, error_messages={
        "invalid": "Adresse mail invalide.",
    })
    # Pot de miel : champ invisible, laissé vide par les humains.
    site_web = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zone"].queryset = Zone.objects.filter(actif=True)

    def clean_lieu_liste(self):
        valeur = (self.cleaned_data.get("lieu_liste") or "").strip()
        if valeur in ("", AUTRE_LIEU):
            return None
        lieu = Lieu.objects.filter(pk=valeur, actif=True).first() if valeur.isdigit() else None
        if lieu is None:
            raise forms.ValidationError("Ce lieu n'est plus proposé : choisissez-en un autre.")
        return lieu

    def clean(self):
        donnees = super().clean()
        for champ in ("sujet", "lieu", "description", "contact_nom", "contact_tel"):
            if isinstance(donnees.get(champ), str):
                donnees[champ] = donnees[champ].strip()
        lieu_choisi = donnees.get("lieu_liste")
        if lieu_choisi is not None:
            # Le lieu de la liste est plus précis que la zone cochée.
            if lieu_choisi.zone_id:
                donnees["zone"] = lieu_choisi.zone
            donnees["lieu"] = " — ".join(x for x in (lieu_choisi.nom, donnees.get("lieu")) if x)
        return donnees


class CommentaireForm(forms.Form):
    texte = forms.CharField(label="Commentaire interne", max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


class StatutForm(forms.Form):
    statut = forms.ChoiceField(choices=[c for c in Signalement.STATUT_CHOICES if c[0] != Signalement.FERME])


class AssignationForm(forms.Form):
    membre = forms.ModelChoiceField(queryset=MembreCA.objects.none(), required=False,
                                    empty_label="— Personne (retirer l'assignation) —")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membre"].queryset = MembreCA.objects.filter(actif=True)
        self.fields["membre"].widget.attrs.update({"class": "form-select form-select-sm", "aria-label": "Membre"})


class ClotureForm(forms.Form):
    message_cloture = forms.CharField(
        label="Message de clôture (envoyé au déclarant s'il a laissé son mail)",
        max_length=1000, widget=forms.Textarea(attrs={"rows": 4}),
        error_messages={"required": "Le message de clôture est obligatoire."})


class CorrectionForm(forms.Form):
    sujet = forms.CharField(min_length=3, max_length=120)
    zone = forms.ModelChoiceField(queryset=Zone.objects.all(), required=False)
    lieu = forms.CharField(max_length=210, required=False)


class AjoutLieuForm(forms.Form):
    nom = forms.CharField(max_length=100, error_messages={"required": "Indiquez le nom du lieu."})
    zone = forms.ModelChoiceField(queryset=Zone.objects.all(), required=False)

    def clean(self):
        donnees = super().clean()
        nom = (donnees.get("nom") or "").strip()
        donnees["nom"] = nom
        if nom and Lieu.existe(nom, donnees.get("zone")):
            raise forms.ValidationError(f"« {nom} » existe déjà dans cette zone.")
        return donnees


class ParametresForm(forms.ModelForm):
    class Meta:
        model = ParametresSignalements
        fields = [
            "texte_bandeau_urgence", "telephone_president", "texte_mentions",
            "duree_retention_mois", "nb_photos_max", "limite_envois_par_heure",
            "seuil_anciennete_jours", "mail_signature", "mails_recette",
        ]
        widgets = {
            "texte_bandeau_urgence": forms.Textarea(attrs={"rows": 2}),
            "texte_mentions": forms.Textarea(attrs={"rows": 3}),
            "mails_recette": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for champ in self.fields.values():
            champ.widget.attrs.setdefault("class", "form-control")

    def clean_mails_recette(self):
        valeur = self.cleaned_data["mails_recette"]
        champ = forms.EmailField()
        for ligne in valeur.splitlines():
            if ligne.strip():
                try:
                    champ.clean(ligne.strip())
                except forms.ValidationError:
                    raise forms.ValidationError(f"Adresse invalide : {ligne.strip()}")
        return "\n".join(l.strip() for l in valeur.splitlines() if l.strip())

    def clean_nb_photos_max(self):
        n = self.cleaned_data["nb_photos_max"]
        if not 0 <= n <= 10:
            raise forms.ValidationError("Entre 0 et 10.")
        return n



class NouveauMembreForm(forms.Form):
    nom_affiche = forms.CharField(label="Nom affiché", max_length=100,
                                  error_messages={"required": "Indiquez le nom affiché."})
    fonction = forms.CharField(label="Fonction", max_length=100, required=False)
    mail = forms.EmailField(label="Adresse mail (identifiant de connexion)", error_messages={
        "required": "Indiquez l'adresse mail.", "invalid": "Adresse mail invalide."})
    notifie_nouveaux = forms.BooleanField(label="Reçoit les nouveaux signalements", required=False)
    inviter = forms.BooleanField(label="Envoyer l'invitation maintenant", required=False, initial=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom, champ in self.fields.items():
            champ.widget.attrs.setdefault("class", "form-check-input" if isinstance(champ, forms.BooleanField)
                                          else "form-control")
        self.fields["mail"].widget.attrs.update({"autocomplete": "off", "inputmode": "email"})

    def clean_mail(self):
        from .comptes import compte_en_conflit
        mail = self.cleaned_data["mail"].strip().lower()
        if compte_en_conflit(mail):
            raise forms.ValidationError(
                "Cette adresse appartient déjà à un compte du site (administrateur, membre existant ou autre). "
                "Pour un compte dédié au suivi des signalements, utilisez une autre adresse "
                "(par exemple un alias « prenom+ca@… »).")
        return mail
