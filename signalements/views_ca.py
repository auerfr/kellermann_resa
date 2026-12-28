"""Back-office : liste, fiche, actions de traitement, photos, connexion et compte."""
import unicodedata

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import mails
from .acces import consultation_requise, est_administrateur, membre_actif, membre_requis
from .forms import AjoutLieuForm, AssignationForm, ClotureForm, CommentaireForm, CorrectionForm, StatutForm
from .jetons import generateur_jeton
from .models import Lieu, MembreCA, ParametresSignalements, Photo, Signalement, Evenement, Zone
from .outils import url_absolue

DUREE_SESSION_MEMBRE = 180 * 24 * 3600  # 6 mois sur l'appareil


def rendu(request, template, contexte=None, status=200):
    params = ParametresSignalements.get()
    ctx = {
        "params": params,
        "membre": getattr(request, "membre_ca", None),
        "est_admin": est_administrateur(request.user),
        "nb_ouverts": Signalement.objects.filter(statut__in=Signalement.STATUTS_OUVERTS).count(),
        "recette_sans_mail": params.en_recette and not params.liste_mails_recette(),
    }
    ctx.update(contexte or {})
    return render(request, template, ctx, status=status)


# ── Connexion ────────────────────────────────────────────────────────────────

def _next_sur(request, defaut):
    cible = request.POST.get("next") or request.GET.get("next") or ""
    if cible and url_has_allowed_host_and_scheme(cible, {request.get_host()}, request.is_secure()):
        return cible
    return defaut


def connexion(request):
    suivant = _next_sur(request, reverse("signalements:liste"))
    if request.method == "POST":
        identifiant = request.POST.get("identifiant", "").strip()
        mot_de_passe = request.POST.get("mot_de_passe", "")
        user = None
        for nom in (f"ca.{identifiant.lower()}", identifiant):
            user = authenticate(request, username=nom, password=mot_de_passe)
            if user:
                break
        if user and membre_actif(user):
            login(request, user)
            request.session.set_expiry(DUREE_SESSION_MEMBRE)
            return redirect(suivant)
        if user and est_administrateur(user):
            login(request, user)
            return redirect(suivant)
        messages.error(request, "Identifiants incorrects, ou accès au suivi des signalements désactivé.")
    return rendu(request, "signalements/connexion.html", {"next": suivant})


def deconnexion(request):
    if request.method == "POST":
        logout(request)
    return redirect("signalements:connexion")


def mdp_oublie(request):
    if request.method == "POST":
        mail = request.POST.get("mail", "").strip()
        membre = MembreCA.objects.filter(mail__iexact=mail, actif=True).select_related("user").first() if mail else None
        if membre:
            mails.mail_mot_de_passe_oublie(membre, url_absolue(request, "/"))
        return redirect("signalements:mdp_oublie_envoye")
    return rendu(request, "signalements/compte/mdp_oublie.html")


def mdp_oublie_envoye(request):
    return rendu(request, "signalements/compte/mdp_oublie_envoye.html")


class DefinirMotDePasse(PasswordResetConfirmView):
    token_generator = generateur_jeton
    template_name = "signalements/compte/mdp_definir.html"
    success_url = reverse_lazy("signalements:mdp_termine")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["params"] = ParametresSignalements.get()
        return ctx


def mdp_termine(request):
    return rendu(request, "signalements/compte/mdp_termine.html")


# ── Liste et fiche ───────────────────────────────────────────────────────────


def normaliser_recherche(texte):
    """Minuscules, sans accents, apostrophes et tirets typographiques unifiés."""
    texte = unicodedata.normalize("NFKD", texte or "")
    texte = "".join(c for c in texte if not unicodedata.combining(c)).lower()
    for a, b in (("’", "'"), ("‘", "'"), ("ʼ", "'"), ("`", "'"), ("´", "'"), ("œ", "oe"), ("æ", "ae"),
                 ("–", "-"), ("—", "-")):
        texte = texte.replace(a, b)
    return texte


def _ids_correspondants(qs, q):
    """Signalements dont numéro, sujet, zone, lieu ou description contiennent tous les mots cherchés.
    Fait en Python : volume modeste, et SQLite ne sait comparer ni sans accents ni sans casse hors ASCII."""
    mots = normaliser_recherche(q).split()
    ids = []
    for pk, *champs in qs.values_list("pk", "numero", "sujet", "zone__nom", "lieu", "description"):
        texte = normaliser_recherche(" ".join(c for c in champs if c))
        if all(m in texte for m in mots):
            ids.append(pk)
    return ids


@consultation_requise
def liste(request):
    params = ParametresSignalements.get()
    qs = Signalement.objects.select_related("assigne_a", "zone").annotate(nb_photos=Count("photos"))
    statut = request.GET.get("statut", "ouverts")
    if statut == "ouverts":
        qs = qs.filter(statut__in=Signalement.STATUTS_OUVERTS)
    elif statut in dict(Signalement.STATUT_CHOICES):
        qs = qs.filter(statut=statut)
    else:
        statut = "tous"

    assigne = request.GET.get("assigne", "")
    if assigne == "aucun":
        qs = qs.filter(assigne_a__isnull=True)
    elif assigne == "moi" and request.membre_ca:
        qs = qs.filter(assigne_a=request.membre_ca)
    elif assigne.isdigit():
        qs = qs.filter(assigne_a_id=int(assigne))
    else:
        assigne = ""

    zone = request.GET.get("zone", "")
    if zone == "aucune":
        qs = qs.filter(zone__isnull=True)
    elif zone.isdigit():
        qs = qs.filter(zone_id=int(zone))
    else:
        zone = ""

    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(pk__in=_ids_correspondants(qs, q))

    seuil = timezone.now() - timezone.timedelta(days=params.seuil_anciennete_jours)
    return rendu(request, "signalements/liste.html", {
        "signalements": qs.order_by("-cree_le"),
        "statut": statut, "assigne": assigne, "zone": zone, "q": q, "seuil": seuil,
        "zones": Zone.objects.all(),
        "statuts": Signalement.STATUT_CHOICES,
        "membres": MembreCA.objects.all(),
    })


@consultation_requise
def fiche(request, pk):
    s = get_object_or_404(Signalement.objects.select_related("assigne_a", "zone"), pk=pk)
    return rendu(request, "signalements/fiche.html", {
        "s": s,
        "photos": s.photos.all(),
        "evenements": s.evenements.select_related("auteur"),
        "form_commentaire": CommentaireForm(),
        "form_statut": StatutForm(initial={"statut": s.statut}),
        "form_assignation": AssignationForm(initial={"membre": s.assigne_a_id}),
        "form_cloture": ClotureForm(),
        "form_correction": CorrectionForm(initial={"sujet": s.sujet, "lieu": s.lieu}),
        "zones": Zone.objects.all(),
        "lieu_a_ajouter": _lieu_a_ajouter(s),
    })


@consultation_requise
def photo(request, uuid):
    p = get_object_or_404(Photo, uuid=uuid)
    chemin = p.chemin_absolu()
    if not chemin.exists():
        raise Http404
    reponse = FileResponse(open(chemin, "rb"), content_type="image/jpeg")
    reponse["Cache-Control"] = "private, max-age=3600"
    reponse["X-Content-Type-Options"] = "nosniff"
    return reponse


# ── Actions de traitement (membres CA actifs uniquement) ─────────────────────

def _retour(s, ancre=""):
    return redirect(reverse("signalements:fiche", args=[s.pk]) + ancre)


def _erreurs(request, form):
    for erreurs in form.errors.values():
        for e in erreurs:
            messages.error(request, e)


@require_POST
@membre_requis
def commenter(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    form = CommentaireForm(request.POST)
    if form.is_valid():
        Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.COMMENTAIRE,
                                 texte=form.cleaned_data["texte"])
        messages.success(request, "Commentaire ajouté (interne, aucun mail envoyé).")
    else:
        _erreurs(request, form)
    return _retour(s, "#historique")


@require_POST
@membre_requis
def changer_statut(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    form = StatutForm(request.POST)
    if s.statut == Signalement.FERME:
        messages.error(request, "Ce signalement est fermé : utilisez « Rouvrir ».")
    elif form.is_valid() and form.cleaned_data["statut"] != s.statut:
        ancien = s.get_statut_display()
        s.statut = form.cleaned_data["statut"]
        s.save(update_fields=["statut"])
        Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.STATUT,
                                 ancienne_valeur=ancien, nouvelle_valeur=s.get_statut_display())
        messages.success(request, "Statut modifié.")
    return _retour(s)


def _assigner(request, s, nouveau):
    if nouveau == s.assigne_a:
        return
    ancien = s.assigne_a
    s.assigne_a = nouveau
    s.save(update_fields=["assigne_a"])
    Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.ASSIGNATION,
                             ancienne_valeur=str(ancien) if ancien else None,
                             nouvelle_valeur=str(nouveau) if nouveau else None)
    envoyes = mails.mail_assignation(s, nouveau, request.membre_ca, url_absolue(request, "/"))
    if isinstance(envoyes, mails.EchecEnvoi):
        messages.warning(request, "Assignation enregistrée, mais le mail n'a pas pu être envoyé "
                                  "(erreur inscrite dans le journal du serveur).")
    else:
        messages.success(request, "Assignation enregistrée" + (" ; un mail a été envoyé." if envoyes else "."))


@require_POST
@membre_requis
def assigner(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    form = AssignationForm(request.POST)
    if form.is_valid():
        _assigner(request, s, form.cleaned_data["membre"])
    else:
        _erreurs(request, form)
    return _retour(s)


@require_POST
@membre_requis
def m_assigner(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    _assigner(request, s, request.membre_ca)
    return _retour(s)


@require_POST
@membre_requis
def fermer(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    if s.statut == Signalement.FERME:
        messages.info(request, "Ce signalement est déjà fermé.")
        return _retour(s)
    form = ClotureForm(request.POST)
    if not form.is_valid() or not form.cleaned_data["message_cloture"].strip():
        messages.error(request, "Le message de clôture est obligatoire.")
        return _retour(s, "#cloture")
    ancien = s.get_statut_display()
    s.statut = Signalement.FERME
    s.ferme_le = timezone.now()
    s.message_cloture = form.cleaned_data["message_cloture"].strip()
    s.save(update_fields=["statut", "ferme_le", "message_cloture"])
    Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.CLOTURE,
                             texte=s.message_cloture, ancienne_valeur=ancien, nouvelle_valeur="Fermé")
    envoyes = mails.mail_cloture(s)
    if isinstance(envoyes, mails.EchecEnvoi):
        messages.warning(request, "Signalement fermé, mais le mail au déclarant n'a pas pu être envoyé "
                                  "(erreur inscrite dans le journal du serveur).")
    else:
        messages.success(request, "Signalement fermé" + (" ; le déclarant a été prévenu par mail." if envoyes else "."))
    return _retour(s)


@require_POST
@membre_requis
def rouvrir(request, pk):
    s = get_object_or_404(Signalement, pk=pk)
    if s.statut != Signalement.FERME:
        return _retour(s)
    s.statut = Signalement.EN_COURS
    s.ferme_le = None
    s.message_cloture = None  # le message précédent reste dans l'historique
    s.save(update_fields=["statut", "ferme_le", "message_cloture"])
    Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.REOUVERTURE,
                             ancienne_valeur="Fermé", nouvelle_valeur="En cours")
    messages.success(request, "Signalement rouvert (aucun mail envoyé).")
    return _retour(s)


@require_POST
@membre_requis
def corriger(request, pk):
    s = get_object_or_404(Signalement.objects.select_related("zone"), pk=pk)
    form = CorrectionForm(request.POST)
    if not form.is_valid():
        _erreurs(request, form)
        return _retour(s)
    nouveau_sujet = form.cleaned_data["sujet"].strip()
    nouveau_lieu = form.cleaned_data["lieu"].strip() or None
    for champ, libelle, nouveau in (("sujet", "Sujet", nouveau_sujet), ("lieu", "Lieu", nouveau_lieu)):
        ancien = getattr(s, champ)
        if (ancien or None) != nouveau:
            setattr(s, champ, nouveau)
            Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.CORRECTION,
                                     texte=libelle, ancienne_valeur=ancien, nouvelle_valeur=nouveau)
    nouvelle_zone = form.cleaned_data["zone"]
    if s.zone != nouvelle_zone:
        Evenement.objects.create(signalement=s, auteur=request.membre_ca, type=Evenement.CORRECTION,
                                 texte="Zone", ancienne_valeur=s.zone.nom if s.zone else None,
                                 nouvelle_valeur=nouvelle_zone.nom if nouvelle_zone else None)
        s.zone = nouvelle_zone
    s.save(update_fields=["sujet", "lieu", "zone"])
    messages.success(request, "Sujet et lieu enregistrés.")
    return _retour(s)


def _lieu_a_ajouter(s):
    """Lieu saisi en texte libre et absent de la liste : proposé à l'ajout depuis la fiche."""
    if not s.lieu:
        return None
    nom = s.lieu.split(" — ")[0].strip()[:100]
    if Lieu.existe(nom, s.zone) or Lieu.existe(nom, None):
        return None
    return nom


@require_POST
@consultation_requise
def ajouter_lieu(request, pk):
    """Ajoute à la liste des lieux un lieu saisi en texte libre (membres CA et administrateurs)."""
    s = get_object_or_404(Signalement, pk=pk)
    form = AjoutLieuForm(request.POST)
    if form.is_valid():
        lieu = Lieu.objects.create(nom=form.cleaned_data["nom"], zone=form.cleaned_data["zone"])
        messages.success(request, f"« {lieu} » ajouté à la liste des lieux proposés.")
    else:
        _erreurs(request, form)
    return _retour(s)
