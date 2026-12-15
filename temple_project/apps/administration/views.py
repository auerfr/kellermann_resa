from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.conf import settings
from temple_project.apps.administration.email_utils import send_mail_kellermann, get_email_admin, get_email_traiteur
from django.http import HttpResponse
from datetime import date, timedelta
import calendar
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

from temple_project.apps.reservations.models import (
    Reservation, RegleRecurrence, Temple, SalleReunion, ReservationSalle,
    DemandeAccesPortail, ValidationSaison, ValidationSaisonLigne,
    Indisponibilite, BlocageCreneaux, RegleRecurrenceSalle,
    DemandeRegleRecurrenceSalle, DemandeRegleRecurrence,
)
from temple_project.apps.loges.models import Loge, Obedience
from .models import (
    Parametres, JournalEvenement, Annonce, FAQ, PosteCharge,
    SchemaTarification, DecisionAG, POSTES_BUDGET, Facture, LigneFacture,
)
from django.db import models as dj_models
from .journal import log_evenement
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from functools import wraps
from django.core.exceptions import PermissionDenied
from django.contrib.auth.views import redirect_to_login


def staff_required(view_func):
    """Réserve la vue aux administrateurs (is_staff) : les membres connectés non
    staff reçoivent un 403, les visiteurs sont redirigés vers la connexion.
    Protège notamment les coordonnées des loges (annuaire, fiches)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_staff:
            raise PermissionDenied
        return view_func(request, *args, **kwargs)
    return _wrapped


# ── Tableau de bord ───────────────────────────────────────────────────────────

@staff_required
def tableau_de_bord(request):
    reservations_attente  = Reservation.objects.filter(statut='attente').select_related('loge', 'temple').order_by('date')
    # Fusionner Reservation (tenues) + ReservationSalle (salles/cabinets) pour l'affichage récent
    _recentes_tenues = Reservation.objects.order_by('-created_at').select_related('loge', 'temple')[:20]
    _recentes_salles = ReservationSalle.objects.order_by('-created_at').select_related('loge', 'salle')[:20]
    _items_recents = []
    for r in _recentes_tenues:
        _items_recents.append({
            'kind': 'Tenue',
            'loge_nom': r.loge.abreviation if r.loge else '—',
            'date': r.date,
            'lieu': str(r.temple) if r.temple else '—',
            'statut': r.statut,
            'created_at': r.created_at,
        })
    for r in _recentes_salles:
        if r.type_reunion == 'cabinet_reflexion':
            kind = 'Cabinet'
        else:
            kind = 'Salle'
        _items_recents.append({
            'kind': kind,
            'loge_nom': r.loge.abreviation if r.loge else (r.organisation[:20] or r.nom_demandeur[:20]),
            'date': r.date,
            'lieu': str(r.salle) if r.salle else '—',
            'statut': r.statut,
            'created_at': r.created_at,
        })
    _items_recents.sort(key=lambda x: x['created_at'], reverse=True)
    reservations_recentes = _items_recents[:15]
    reservations_salle_attente = ReservationSalle.objects.filter(
        statut='attente'
    ).select_related('salle').order_by('date')
    demandes_portail_attente = DemandeAccesPortail.objects.filter(statut='attente').order_by('created_at')
    demandes_recsalle_attente = DemandeRegleRecurrenceSalle.objects.filter(statut='attente').select_related('loge').order_by('date_demande')
    demandes_rectemple_attente = DemandeRegleRecurrence.objects.filter(statut='attente').select_related('loge').order_by('date_demande')
    from temple_project.apps.reservations.models import MessageContact, DemandeModificationReservation
    messages_nouveaux = MessageContact.objects.filter(statut='nouveau').order_by('-created_at')
    demandes_modif_attente = DemandeModificationReservation.objects.filter(statut='attente').select_related('loge', 'reservation', 'reservation_salle').order_by('created_at')
    context = {
        'attente':                  reservations_attente,
        'recentes':                 reservations_recentes,
        'nb_attente':               reservations_attente.count(),
        'nb_loges':                 Loge.objects.filter(actif=True).count(),
        'nb_reservations':          Reservation.objects.count(),
        'nb_regles':                RegleRecurrence.objects.filter(actif=True).count(),
        'attente_salles':           reservations_salle_attente,
        'nb_attente_salles':        reservations_salle_attente.count(),
        'demandes_portail':         demandes_portail_attente,
        'nb_demandes_portail':      demandes_portail_attente.count(),
        'demandes_recsalle':        demandes_recsalle_attente,
        'nb_demandes_recsalle':     demandes_recsalle_attente.count(),
        'demandes_rectemple':       demandes_rectemple_attente,
        'nb_demandes_rectemple':    demandes_rectemple_attente.count(),
        'messages_nouveaux':        messages_nouveaux,
        'nb_messages_nx':           messages_nouveaux.count(),
        'demandes_modif_attente':   demandes_modif_attente,
        'nb_demandes_modif':        demandes_modif_attente.count(),
    }
    return render(request, 'administration/tableau_de_bord.html', context)


# ── Tarification ──────────────────────────────────────────────────────────────

def _exceptionnelle_facturable(date_):
    """Une occupation exceptionnelle n'est facturée que le week-end (samedi/dimanche)
    ou hors période d'ouverture (juillet/août). Les tenues de semaine en saison ne
    sont pas facturées."""
    return date_.weekday() >= 5 or date_.month in (7, 8)


def _reservation_facturable(resa, params):
    """Détermine si une réservation est facturable selon toutes les règles."""
    # Marquée explicitement non-facturable lors de la validation
    if not getattr(resa, 'facturable', True):
        return False
    # Jamais les réservations récurrentes (générées par une règle)
    if resa.regle_source_id:
        return False
    # Tarifs non rétroactifs : rien avant leur date d'entrée en vigueur (vote AG)
    if params.tarif_date_effet and resa.date < params.tarif_date_effet:
        return False
    if resa.type_reservation == 'congres':
        return True
    if resa.type_reservation == 'exceptionnelle':
        return _exceptionnelle_facturable(resa.date)
    return False


def tarif_reservation(resa, params=None):
    """Tarif d'une réservation (0 si non facturable)."""
    from decimal import Decimal
    if params is None:
        params = Parametres.get_instance()
    if not _reservation_facturable(resa, params):
        return Decimal('0')
    if resa.type_reservation == 'congres':
        jours = 1
        if resa.date_fin and resa.date_fin > resa.date:
            jours = (resa.date_fin - resa.date).days
        return params.tarif_congres_jour * jours
    # Tenue funèbre : tarif spécifique (week-end / vacances)
    if resa.sous_type == 'funebre':
        return params.tarif_funebre
    return params.tarif_exc_avec_agapes if resa.besoin_agapes else params.tarif_exc_sans_agapes


# ── Validation réservations ───────────────────────────────────────────────────

@staff_required
def valider_reservation(request, pk):
    resa = get_object_or_404(Reservation, pk=pk)

    # Détection conflits (réservations validées qui chevauchent, même temple)
    conflits = Reservation.objects.filter(
        temple=resa.temple,
        date=resa.date,
        statut='validee',
        heure_debut__lt=resa.heure_fin,
        heure_fin__gt=resa.heure_debut,
    ).exclude(pk=pk).select_related('loge')

    # Autres demandes EN ATTENTE sur le même créneau (priorité au premier)
    demandes_attente = Reservation.objects.filter(
        temple=resa.temple, date=resa.date,
        heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
        statut='attente',
    ).exclude(pk=pk).select_related('loge')

    # Blocages / indisponibilités sur le temple
    blocages = BlocageCreneaux.objects.filter(
        temples=resa.temple, date=resa.date,
        heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
    )
    indisponibilites = Indisponibilite.objects.filter(
        temples=resa.temple, date_debut__lte=resa.date, date_fin__gte=resa.date,
    )

    # Temples alternatifs libres si le créneau est occupé
    temples_alternatives = []
    if conflits.exists() or blocages.exists() or indisponibilites.exists():
        for tp in Temple.objects.exclude(pk=resa.temple_id).order_by('nom'):
            if not _temple_occupe(tp, resa.date, resa.heure_debut, resa.heure_fin):
                temples_alternatives.append(tp)

    if request.method == 'POST':
        action            = request.POST.get('action')
        commentaire_admin = request.POST.get('commentaire_admin', '').strip()

        if action not in ('valider', 'refuser'):
            messages.error(request, "Action invalide.")
            return redirect('administration:tableau_de_bord')

        resa.statut = 'validee' if action == 'valider' else 'refusee'
        if action == 'valider':
            # L'admin peut corriger le type avant que le tarif soit figé
            type_corrige = request.POST.get('type_reservation', '').strip()
            if type_corrige in ('reguliere', 'exceptionnelle', 'congres'):
                resa.type_reservation = type_corrige
            # Case "Ne pas facturer" (exceptionnelle/congrès uniquement)
            if resa.type_reservation in ('exceptionnelle', 'congres'):
                resa.facturable = request.POST.get('facturable') == 'on'
            # Fige le tarif en vigueur au moment de la validation
            resa.tarif = tarif_reservation(resa)
        resa.save()

        _envoyer_email_decision(resa, action, commentaire_admin)

        if action == 'valider':
            messages.success(request, f"Demande de {resa.loge} validée — email envoyé à {resa.email_demandeur}.")
            log_evenement('validation_reservation',
                f"Réservation validée : {resa.loge} — {resa.date:%d/%m/%Y} {resa.heure_debut:%H:%M}–{resa.heure_fin:%H:%M} ({resa.temple})",
                request=request, objet=resa)
        else:
            messages.warning(request, f"Demande de {resa.loge} refusée — email envoyé à {resa.email_demandeur}.")
            log_evenement('refus_reservation',
                f"Réservation refusée : {resa.loge} — {resa.date:%d/%m/%Y} {resa.heure_debut:%H:%M}–{resa.heure_fin:%H:%M} ({resa.temple})",
                request=request, objet=resa)

        return redirect('administration:tableau_de_bord')

    occupants_rec = _occupants_recurrents(
        resa.temple, resa.date, resa.heure_debut, resa.heure_fin, exclure_pk=resa.pk
    ) if conflits.exists() else []

    return render(request, 'administration/valider_reservation.html', {
        'reservation':         resa,
        'conflits':            conflits,
        'demandes_attente':    demandes_attente,
        'blocages':            blocages,
        'indisponibilites':    indisponibilites,
        'temples_alternatives': temples_alternatives,
        'occupants_recurrents': occupants_rec,
        'echange_next':         request.get_full_path(),
        'loge_panel':          _get_loge_panel(resa.loge, exclude_pk=resa.pk, model='temple'),
    })


@staff_required
def valider_reservation_salle(request, pk):
    resa = get_object_or_404(ReservationSalle, pk=pk)
    is_cabinet = resa.salle.type_salle == 'cabinet_reflexion'

    # Détection conflits (non applicable aux cabinets — chacun a sa propre salle)
    conflits = ReservationSalle.objects.filter(
        salle=resa.salle,
        date=resa.date,
        statut='validee',
        heure_debut__lt=resa.heure_fin,
        heure_fin__gt=resa.heure_debut,
    ).exclude(pk=pk)

    # Disponibilité des cabinets (en excluant la demande en cours)
    cabinets_dispo = []
    if is_cabinet:
        for cabinet in SalleReunion.objects.filter(type_salle='cabinet_reflexion', actif=True).order_by('nom'):
            occupe = ReservationSalle.objects.filter(
                salle=cabinet,
                date=resa.date,
                heure_debut__lt=resa.heure_fin,
                heure_fin__gt=resa.heure_debut,
                statut__in=['attente', 'validee'],
            ).exclude(pk=pk).exists()
            cabinets_dispo.append({
                'cabinet': cabinet,
                'libre': not occupe,
                'prefere': resa.cabinet_prefere_id == cabinet.pk,
            })

    # Autres demandes EN ATTENTE sur le même créneau (priorité au premier)
    demandes_attente = ReservationSalle.objects.filter(
        salle=resa.salle, date=resa.date,
        heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
        statut='attente',
    ).exclude(pk=pk).select_related('loge')

    # Blocages / indisponibilités sur la salle
    blocages = BlocageCreneaux.objects.filter(
        salles=resa.salle, date=resa.date,
        heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
    )
    indisponibilites = Indisponibilite.objects.filter(
        salles=resa.salle, date_debut__lte=resa.date, date_fin__gte=resa.date,
    )

    # Salles alternatives libres (même type) si le créneau est occupé
    salles_alternatives = []
    if not is_cabinet and (conflits.exists() or blocages.exists() or indisponibilites.exists()):
        for s in SalleReunion.objects.filter(
            type_salle=resa.salle.type_salle, actif=True,
        ).exclude(pk=resa.salle_id).order_by('nom'):
            if not _salle_occupee(s, resa.date, resa.heure_debut, resa.heure_fin):
                salles_alternatives.append(s)

    if request.method == 'POST':
        action            = request.POST.get('action')
        commentaire_admin = request.POST.get('commentaire_admin', '').strip()

        if action not in ('valider', 'refuser'):
            messages.error(request, "Action invalide.")
            return redirect('administration:tableau_de_bord')

        if action == 'valider' and is_cabinet:
            cabinet_attribue_id = request.POST.get('cabinet_attribue_id')
            if cabinet_attribue_id:
                try:
                    resa.salle = SalleReunion.objects.get(pk=cabinet_attribue_id, type_salle='cabinet_reflexion')
                except SalleReunion.DoesNotExist:
                    pass

        resa.statut = 'validee' if action == 'valider' else 'refusee'
        if 'facturable' in request.POST:
            resa.facturable = request.POST.get('facturable') == 'on'
        resa.save()

        _envoyer_email_decision_salle(resa, action, commentaire_admin)

        if action == 'valider':
            messages.success(request, f"Demande de salle pour {resa.organisation} validée — email envoyé à {resa.email_demandeur}.")
            log_evenement('validation_reservation',
                f"Réservation salle validée : {resa.organisation} — {resa.date:%d/%m/%Y} {resa.heure_debut:%H:%M}–{resa.heure_fin:%H:%M} ({resa.salle})",
                request=request, objet=resa)
        else:
            messages.warning(request, f"Demande de salle pour {resa.organisation} refusée — email envoyé à {resa.email_demandeur}.")
            log_evenement('refus_reservation',
                f"Réservation salle refusée : {resa.organisation} — {resa.date:%d/%m/%Y} {resa.heure_debut:%H:%M}–{resa.heure_fin:%H:%M} ({resa.salle})",
                request=request, objet=resa)

        return redirect('administration:tableau_de_bord')

    return render(request, 'administration/valider_reservation_salle.html', {
        'reservation':      resa,
        'conflits':         conflits,
        'is_cabinet':       is_cabinet,
        'cabinets_dispo':   cabinets_dispo,
        'demandes_attente': demandes_attente,
        'blocages':         blocages,
        'indisponibilites': indisponibilites,
        'salles_alternatives': salles_alternatives,
        'loge_panel':       _get_loge_panel(resa.loge, exclude_pk=resa.pk, model='salle'),
    })


def _envoyer_email_decision(resa, action, commentaire_admin=''):
    validee = (action == 'valider')
    sujet = (
        f"[Kellermann] Votre demande du {resa.date:%d/%m/%Y} a été validée"
        if validee else
        f"[Kellermann] Votre demande du {resa.date:%d/%m/%Y} n'a pas pu être accordée"
    )
    corps = f"""Bonjour {resa.nom_demandeur},

{"Votre demande de réservation a été validée." if validee else "Votre demande de réservation n'a pas pu être acceptée."}

Détails :
  Temple    : {resa.temple}
  Date      : {resa.date:%d/%m/%Y}
  Horaires  : {resa.heure_debut:%H:%M} - {resa.heure_fin:%H:%M}
  Type      : {resa.get_type_reservation_display()}
"""
    if resa.besoin_agapes:
        corps += f"  Agapes    : {resa.nombre_repas} couverts\n"
    if commentaire_admin:
        corps += f"\nMessage de l'administrateur :\n{commentaire_admin}\n"
    corps += "\nFraternellement,\nL'administration des Temples Kellermann\n"

    try:
        destinataires = [resa.email_demandeur]
        # CC traiteur si agapes validée
        if resa.besoin_agapes and action == 'valider':
            email_t = get_email_traiteur()
            if email_t:
                destinataires.append(email_t)
        send_mail_kellermann(sujet, corps, destinataires, fail_silently=False)
    except Exception as e:
        print(f"Erreur email décision : {e}")


@staff_required
def valider_acces_portail(request, pk):
    demande = get_object_or_404(DemandeAccesPortail, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action not in ('valider', 'refuser'):
            messages.error(request, "Action invalide.")
            return redirect('administration:tableau_de_bord')

        demande.statut = 'validee' if action == 'valider' else 'refusee'
        demande.save()

        if action == 'valider':
            lien = request.build_absolute_uri(f'/reservations/portail/{demande.token}/')
            send_mail_kellermann(
                subject="[Kellermann] Votre accès au portail loge a été validé",
                message=(
                    f"Bonjour {demande.nom_venerable},\n\n"
                    f"Votre demande d'accès au portail loge a été validée.\n\n"
                    f"Vous pouvez accéder à votre espace loge via le lien suivant :\n"
                    f"{lien}\n\n"
                    f"Ce lien est personnel — ne le partagez pas.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email],
            )
            messages.success(request, f"Accès validé pour {demande.nom_loge_display()} — lien envoyé à {demande.email}.")
        else:
            send_mail_kellermann(
                subject="[Kellermann] Votre demande d'accès portail",
                message=(
                    f"Bonjour {demande.nom_venerable},\n\n"
                    f"Votre demande d'accès au portail loge n'a pas pu être accordée.\n\n"
                    f"Pour toute question, contactez l'administration.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email],
            )
            messages.warning(request, f"Demande refusée pour {demande.nom_loge_display()}.")

        return redirect('administration:tableau_de_bord')

    return render(request, 'administration/valider_acces_portail.html', {'demande': demande})


@staff_required
def valider_demande_modif(request, pk):
    from temple_project.apps.reservations.models import DemandeModificationReservation
    from temple_project.apps.administration.email_utils import send_mail_kellermann
    dmr = get_object_or_404(DemandeModificationReservation, pk=pk)
    if dmr.statut != 'attente':
        messages.warning(request, f"Cette demande a déjà été traitée (statut : {dmr.get_statut_display()}).")
        return redirect('administration:tableau_de_bord')

    resa = dmr.reservation or dmr.reservation_salle
    is_temple = dmr.reservation is not None

    if request.method == 'POST':
        decision     = request.POST.get('decision')
        commentaire  = request.POST.get('commentaire', '').strip()

        if decision == 'accepter':
            if dmr.type_demande == 'annulation':
                # 1. Collecter les demandes sœurs pour notification avant de les refuser
                if dmr.reservation_id:
                    _soeurs = list(DemandeModificationReservation.objects.filter(
                        reservation_id=dmr.reservation_id, statut='attente'
                    ).exclude(pk=dmr.pk).select_related('loge'))
                    DemandeModificationReservation.objects.filter(
                        reservation_id=dmr.reservation_id, statut='attente'
                    ).exclude(pk=dmr.pk).update(
                        statut='refusee',
                        reservation=None,
                        commentaire_admin="Réservation annulée via une autre demande simultanée."
                    )
                elif dmr.reservation_salle_id:
                    _soeurs = list(DemandeModificationReservation.objects.filter(
                        reservation_salle_id=dmr.reservation_salle_id, statut='attente'
                    ).exclude(pk=dmr.pk).select_related('loge'))
                    DemandeModificationReservation.objects.filter(
                        reservation_salle_id=dmr.reservation_salle_id, statut='attente'
                    ).exclude(pk=dmr.pk).update(
                        statut='refusee',
                        reservation_salle=None,
                        commentaire_admin="Réservation annulée via une autre demande simultanée."
                    )
                else:
                    _soeurs = []
                # Notifier les loges dont la demande a été auto-refusée
                for _soeur in _soeurs:
                    _email_s = _soeur.loge.email if _soeur.loge else None
                    if _email_s:
                        send_mail_kellermann(
                            subject="[Kellermann] Votre demande a été annulée automatiquement",
                            message=(
                                f"Bonjour,\n\n"
                                f"Votre demande de {_soeur.get_type_demande_display().lower()} "
                                f"a été automatiquement refusée car la réservation concernée "
                                f"a été annulée suite à une autre demande.\n\n"
                                f"Cordialement,\nL'équipe Kellermann"
                            ),
                            recipient_list=[_email_s],
                        )
                # 2. Garder les références, puis nullifier les FK du DMR principal
                #    avant de supprimer la réservation — évite que la CASCADE supprime le DMR
                resa_to_delete  = dmr.reservation
                salle_to_delete = dmr.reservation_salle
                dmr.reservation       = None
                dmr.reservation_salle = None
                dmr.statut = 'acceptee'
                dmr.commentaire_admin = commentaire
                dmr.save()
                # 3. Supprimer la réservation — la CASCADE ne touche plus au DMR
                if resa_to_delete:
                    resa_to_delete.delete()
                elif salle_to_delete:
                    salle_to_delete.delete()
                result_msg = "annulée"
            elif dmr.type_demande == 'deplacement' and dmr.nouvelle_date:
                if dmr.reservation:
                    dmr.reservation.date = dmr.nouvelle_date
                    dmr.reservation.save()
                elif dmr.reservation_salle:
                    dmr.reservation_salle.date = dmr.nouvelle_date
                    dmr.reservation_salle.save()
                dmr.statut = 'acceptee'
                dmr.commentaire_admin = commentaire
                dmr.save()
                result_msg = f"déplacée au {dmr.nouvelle_date.strftime('%d/%m/%Y')}"
            else:
                dmr.statut = 'acceptee'
                dmr.commentaire_admin = commentaire
                dmr.save()
                result_msg = "mise à jour"

            # Notify loge
            if dmr.loge and dmr.loge.email:
                send_mail_kellermann(
                    subject=f"[Kellermann] Votre demande de modification a été acceptée",
                    message=(
                        f"Bonjour,\n\n"
                        f"Votre demande de {dmr.get_type_demande_display().lower()} a été acceptée.\n"
                        f"La réservation a été {result_msg}.\n\n"
                        f"Commentaire de l'administration : {commentaire or '(aucun)'}\n\n"
                        f"Cordialement,\nL'équipe Kellermann"
                    ),
                    recipient_list=[dmr.loge.email],
                )
            messages.success(request, f"Demande acceptée — réservation {result_msg}.")
        else:
            dmr.statut = 'refusee'
            dmr.commentaire_admin = commentaire
            dmr.save()
            if dmr.loge and dmr.loge.email:
                send_mail_kellermann(
                    subject=f"[Kellermann] Votre demande de modification a été refusée",
                    message=(
                        f"Bonjour,\n\n"
                        f"Votre demande de {dmr.get_type_demande_display().lower()} n'a pas pu être accordée.\n\n"
                        f"Motif : {commentaire or '(non précisé)'}\n\n"
                        f"Cordialement,\nL'équipe Kellermann"
                    ),
                    recipient_list=[dmr.loge.email],
                )
            messages.success(request, "Demande refusée.")

        return redirect('administration:tableau_de_bord')

    # Autres demandes en attente pour la même réservation (avertissement admin)
    _autres_qs = DemandeModificationReservation.objects.filter(statut='attente').exclude(pk=dmr.pk)
    if dmr.reservation_id:
        _autres_qs = _autres_qs.filter(reservation_id=dmr.reservation_id)
    elif dmr.reservation_salle_id:
        _autres_qs = _autres_qs.filter(reservation_salle_id=dmr.reservation_salle_id)
    else:
        _autres_qs = _autres_qs.none()

    return render(request, 'administration/valider_demande_modif.html', {
        'dmr': dmr,
        'resa': resa,
        'is_temple': is_temple,
        'autres_demandes_attente': list(_autres_qs.select_related('loge')),
    })


def _envoyer_email_decision_salle(resa, action, commentaire_admin=''):
    validee = (action == 'valider')
    is_cabinet = resa.salle.type_salle == 'cabinet_reflexion'

    if is_cabinet:
        sujet = (
            f"[Kellermann] Votre demande de cabinet du {resa.date:%d/%m/%Y} a été validée"
            if validee else
            f"[Kellermann] Votre demande de cabinet du {resa.date:%d/%m/%Y} n'a pas pu être accordée"
        )
        if validee:
            corps = f"""Bonjour {resa.nom_demandeur},

Votre demande de cabinet de réflexion a été validée.

Cabinet attribué : {resa.salle.nom}
Date             : {resa.date:%d/%m/%Y}
Horaires         : {resa.heure_debut:%H:%M} - {resa.heure_fin:%H:%M}
Objet            : {resa.objet}
"""
        else:
            corps = f"""Bonjour {resa.nom_demandeur},

Votre demande de cabinet de réflexion du {resa.date:%d/%m/%Y} n'a pas pu être accordée.

Date     : {resa.date:%d/%m/%Y}
Horaires : {resa.heure_debut:%H:%M} - {resa.heure_fin:%H:%M}
Objet    : {resa.objet}
"""
    else:
        sujet = (
            f"[Kellermann] Votre demande de salle du {resa.date:%d/%m/%Y} a été validée"
            if validee else
            f"[Kellermann] Votre demande de salle du {resa.date:%d/%m/%Y} n'a pas pu être accordée"
        )
        corps = f"""Bonjour {resa.nom_demandeur},

{"Votre demande de réservation de salle a été validée." if validee else "Votre demande de réservation de salle n'a pas pu être acceptée."}

Détails :
  Salle     : {resa.salle}
  Date      : {resa.date:%d/%m/%Y}
  Horaires  : {resa.heure_debut:%H:%M} - {resa.heure_fin:%H:%M}
  Objet     : {resa.objet}
"""

    if commentaire_admin:
        corps += f"\nMessage de l'administrateur :\n{commentaire_admin}\n"
    corps += "\nFraternellement,\nL'administration des Temples Kellermann\n"

    try:
        send_mail_kellermann(sujet, corps, [resa.email_demandeur], fail_silently=False)
    except Exception as e:
        print(f"Erreur email decision salle : {e}")


# ── Règles de récurrence ──────────────────────────────────────────────────────

@staff_required
def regles_liste(request):
    regles = RegleRecurrence.objects.select_related('loge', 'loge__obedience', 'temple').order_by('temple__nom', 'jour_semaine', 'numero_semaine')
    if request.GET.get('temple'):
        regles = regles.filter(temple_id=request.GET['temple'])
    if request.GET.get('loge'):
        regles = regles.filter(loge_id=request.GET['loge'])
    return render(request, 'administration/regles_liste.html', {
        'regles': regles, 'temples': Temple.objects.all(),
        'loges': Loge.objects.filter(actif=True).order_by('nom'),
        'nb_regles': regles.count(),
    })


@staff_required
def regle_form(request, pk=None):
    regle = get_object_or_404(RegleRecurrence, pk=pk) if pk else None
    if request.method == 'POST':
        try:
            mois_actifs = [int(m) for m in request.POST.getlist('mois_actifs') if m.isdigit()]
            data = {
                'loge_id': request.POST['loge'], 'temple_id': request.POST['temple'],
                'jour_semaine': int(request.POST['jour_semaine']),
                'numero_semaine': int(request.POST['numero_semaine']),
                'heure_debut': request.POST['heure_debut'], 'heure_fin': request.POST['heure_fin'],
                'mois_actifs': mois_actifs,
                'actif': request.POST.get('actif') == 'on',
                'date_debut': request.POST.get('date_debut') or None,
                'date_fin': request.POST.get('date_fin') or None,
            }
            if regle:
                for k, v in data.items():
                    setattr(regle, k, v)
                regle.save()
                messages.success(request, "Règle modifiée.")
            else:
                RegleRecurrence.objects.create(**data)
                messages.success(request, "Règle ajoutée.")
            return redirect('administration:regles_liste')
        except Exception as e:
            messages.error(request, f"Erreur : {e}")

    return render(request, 'administration/regle_form.html', {
        'regle': regle, 'temples': Temple.objects.all(),
        'loges': Loge.objects.filter(actif=True).order_by('nom'),
        'jours': RegleRecurrence.JOUR_CHOICES,
        'semaines': RegleRecurrence.SEMAINE_CHOICES,
        'horaires': [
            ('09:00','09h00'),('09:30','09h30'),('10:00','10h00'),('10:30','10h30'),
            ('11:00','11h00'),('11:30','11h30'),('12:00','12h00'),
            ('14:00','14h00'),('14:30','14h30'),('15:00','15h00'),('15:30','15h30'),
            ('16:00','16h00'),('16:30','16h30'),('17:00','17h00'),
            ('19:00','19h00'),('19:30','19h30'),('20:00','20h00'),('20:30','20h30'),
            ('21:00','21h00'),('22:00','22h00'),('22:30','22h30'),('23:00','23h00'),
        ],
        'tranches': [
            ('matin',    'Matin',       '09:00', '12:00'),
            ('apmidi',   'Après-midi',  '14:00', '17:00'),
            ('soir',     'Soir',        '19:00', '22:30'),
            ('journee',  'Journée',     '09:00', '17:00'),
        ],
        'mois_choices': [
            (1,'Janvier'),(2,'Février'),(3,'Mars'),(4,'Avril'),
            (5,'Mai'),(6,'Juin'),(7,'Juillet'),(8,'Août'),
            (9,'Septembre'),(10,'Octobre'),(11,'Novembre'),(12,'Décembre'),
        ],
    })


@staff_required
def regle_supprimer(request, pk):
    regle = get_object_or_404(RegleRecurrence, pk=pk)
    if request.method == 'POST':
        nb = Reservation.objects.filter(regle_source=regle).count()
        regle.delete()
        messages.success(request, f"Règle supprimée ({nb} réservations conservées).")
        return redirect('administration:regles_liste')
    return render(request, 'administration/regle_supprimer.html', {'regle': regle})


# ── Regénération intelligente ─────────────────────────────────────────────────

@staff_required
def regenerer_intelligent(request):
    if request.method == 'POST':
        annee     = int(request.POST.get('annee', date.today().year))
        loge_id   = request.POST.get('loge') or None
        temple_id = request.POST.get('temple') or None
        mode      = request.POST.get('mode', 'ajouter')

        regles = RegleRecurrence.objects.filter(actif=True).select_related('loge', 'temple')
        if loge_id:
            regles = regles.filter(loge_id=loge_id)
        if temple_id:
            regles = regles.filter(temple_id=temple_id)

        # Saison maçonnique : 1er sept. (annee) → 30 juin (annee+1), hors juil/août
        d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)

        cree = conflit = 0
        conflits_details = []
        for regle in regles:
            dates_saison = [
                d for d in (
                    _calculer_dates_regle(regle, annee) +
                    _calculer_dates_regle(regle, annee + 1)
                )
                if d1 <= d <= d2 and d.month not in [7, 8]
                and not (regle.date_fin and d > regle.date_fin)
                and not (regle.date_debut and d < regle.date_debut)
            ]

            if mode == 'remplacer':
                Reservation.objects.filter(
                    regle_source=regle,
                    date__gte=d1, date__lte=d2,
                ).delete()

            exclues = set(regle.dates_exclues or [])
            for d in dates_saison:
                if d.isoformat() in exclues:
                    continue
                if Reservation.objects.filter(
                    temple=regle.temple, date=d,
                    statut__in=['validee', 'attente'],
                    heure_debut__lt=regle.heure_fin,
                    heure_fin__gt=regle.heure_debut
                ).exclude(regle_source=regle).exists():
                    conflit += 1
                    conflits_details.append({
                        'loge_id': regle.loge_id,
                        'temple_id': regle.temple_id,
                        'date': d.isoformat(),
                        'hd': regle.heure_debut.strftime('%H:%M'),
                        'hf': regle.heure_fin.strftime('%H:%M'),
                    })
                    continue
                if not Reservation.objects.filter(regle_source=regle, date=d).exists():
                    Reservation.objects.create(
                        loge=regle.loge, temple=regle.temple, date=d,
                        heure_debut=regle.heure_debut, heure_fin=regle.heure_fin,
                        type_reservation='reguliere', statut='validee',
                        nom_demandeur='Generation automatique',
                        email_demandeur=regle.loge.email or settings.DEFAULT_FROM_EMAIL,
                        regle_source=regle,
                    )
                    cree += 1

        if conflits_details:
            request.session['regen_conflits'] = conflits_details
            messages.warning(request, f"{cree} tenues créées. {conflit} conflit(s) : "
                             "voir les suggestions de placement ci-dessous.")
            return redirect('administration:regenerer_conflits')
        messages.success(request, f"{cree} tenues créées pour la saison {annee}/{annee + 1}.")
        return redirect('administration:tableau_de_bord')

    return render(request, 'administration/regenerer.html', {
        'annees': [date.today().year, date.today().year + 1],
        'loges': Loge.objects.filter(actif=True).order_by('nom'),
        'temples': Temple.objects.all(),
    })


@staff_required
def regenerer_conflits(request):
    """Rapport des conflits de régénération : pour chaque tenue récurrente qui
    n'a pas pu être créée (temple occupé), propose les temples LIBRES du créneau
    et permet de placer la tenue en 1 clic (ou d'ignorer)."""
    conflits = request.session.get('regen_conflits', [])

    if request.method == 'POST':
        idx = int(request.POST.get('index', -1))
        action = request.POST.get('action')
        if 0 <= idx < len(conflits):
            item = conflits[idx]
            if action == 'placer':
                loge   = Loge.objects.filter(pk=item['loge_id']).first()
                temple = Temple.objects.filter(pk=request.POST.get('temple_choisi')).first()
                d  = date.fromisoformat(item['date'])
                hd = _to_time(item['hd']); hf = _to_time(item['hf'])
                if loge and temple and not _temple_occupe(temple, d, hd, hf):
                    Reservation.objects.create(
                        loge=loge, temple=temple, date=d,
                        heure_debut=hd, heure_fin=hf,
                        type_reservation='reguliere', statut='validee',
                        nom_demandeur='Placement (conflit régénération)',
                        email_demandeur=loge.email or settings.DEFAULT_FROM_EMAIL,
                        commentaire=(f"Placée sur {temple} le {d:%d/%m/%Y} car le temple "
                                     "d'origine était déjà occupé (retardataire)."),
                    )
                    messages.success(request, f"Tenue de {loge} placée sur {temple} le {d:%d/%m/%Y}.")
                    conflits.pop(idx)
                else:
                    messages.error(request, "Placement impossible : ce temple n'est plus libre.")
            elif action == 'ignorer':
                conflits.pop(idx)
        request.session['regen_conflits'] = conflits
        return redirect('administration:regenerer_conflits')

    lignes = []
    for i, item in enumerate(conflits):
        temple = Temple.objects.filter(pk=item['temple_id']).first()
        d  = date.fromisoformat(item['date'])
        hd = _to_time(item['hd']); hf = _to_time(item['hf'])
        occ = []
        for r in Reservation.objects.filter(
            temple=temple, date=d, heure_debut__lt=hf, heure_fin__gt=hd,
            statut__in=['validee', 'attente'],
        ).select_related('loge'):
            occ.append(str(r.loge or r.nom_organisation or r.nom_demandeur))
        libres = [t for t in Temple.objects.exclude(pk=temple.pk).order_by('nom')
                  if not _temple_occupe(t, d, hd, hf)]
        lignes.append({
            'index': i,
            'loge': Loge.objects.filter(pk=item['loge_id']).first(),
            'temple': temple, 'date': d, 'hd': item['hd'], 'hf': item['hf'],
            'occupant': ', '.join(occ), 'libres': libres,
        })
    return render(request, 'administration/regenerer_conflits.html', {'lignes': lignes})


def _occupants_recurrents(temple, date_r, hd, hf, exclure_pk=None):
    """Loges dont une tenue occupe déjà ce temple/créneau — pour proposer un
    échange bienveillant. Renvoie [{resa, loge, libres:[temples libres]}]."""
    hd_t = _to_time(hd); hf_t = _to_time(hf)
    qs = Reservation.objects.filter(
        temple=temple, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
        statut__in=['validee', 'attente'], loge__isnull=False,
    ).select_related('loge')
    if exclure_pk:
        qs = qs.exclude(pk=exclure_pk)
    libres = [t for t in Temple.objects.exclude(pk=temple.pk).order_by('nom')
              if not _temple_occupe(t, date_r, hd_t, hf_t)]
    return [{'resa': r, 'loge': r.loge, 'libres': libres} for r in qs]


def _exclure_date_regle(resa):
    """Avant de déplacer une tenue issue d'une règle, on marque sa date d'origine
    comme exclue sur la règle, pour que la régénération ne la recrée pas."""
    regle = resa.regle_source
    if not regle:
        return
    iso = resa.date.isoformat()
    exclues = list(regle.dates_exclues or [])
    if iso not in exclues:
        exclues.append(iso)
        regle.dates_exclues = exclues
        regle.save(update_fields=['dates_exclues'])


@staff_required
def echanger_tenue(request):
    """Déplace exceptionnellement UNE tenue vers un temple libre (échange
    bienveillant), libérant ainsi le temple d'origine. La tenue est détachée de
    sa règle (regle_source=NULL) pour ne pas être écrasée à la régénération."""
    if request.method != 'POST':
        return redirect('administration:tableau_de_bord')
    resa   = get_object_or_404(Reservation, pk=request.POST.get('resa_id'))
    temple = get_object_or_404(Temple, pk=request.POST.get('temple_id'))
    nxt    = request.POST.get('next') or 'administration:tableau_de_bord'

    if _temple_occupe(temple, resa.date, resa.heure_debut, resa.heure_fin):
        messages.error(request, f"{temple} n'est plus libre sur ce créneau.")
    else:
        ancien = resa.temple
        note = (f"Déplacée de {ancien} vers {temple} le {date.today():%d/%m/%Y} "
                "(échange bienveillant).")
        _exclure_date_regle(resa)
        resa.temple = temple
        resa.regle_source = None
        resa.commentaire = (resa.commentaire + "\n" if resa.commentaire else "") + note
        resa.save()
        messages.success(request, f"Tenue de {resa.loge} déplacée sur {temple}. "
                         f"« {ancien} » est désormais libre le {resa.date:%d/%m/%Y}.")
        log_evenement('modification_reservation', f"{note} (loge {resa.loge})",
                      request=request, objet=resa)
    return redirect(nxt)


@staff_required
def deplacer_tenue(request):
    """Déplace exceptionnellement UNE tenue vers une autre DATE (échange de dates
    entre loges), avec contrôle du créneau. La tenue est détachée de sa règle
    (regle_source=NULL) pour ne pas être recréée à sa date d'origine lors d'une
    régénération."""
    if request.method != 'POST':
        return redirect('administration:tableau_de_bord')
    resa = get_object_or_404(Reservation, pk=request.POST.get('resa_id'))
    nxt  = request.POST.get('next') or 'administration:tableau_de_bord'
    try:
        nd = date.fromisoformat(request.POST.get('nouvelle_date', ''))
    except ValueError:
        messages.error(request, "Date invalide.")
        return redirect(nxt)

    # Temple cible : celui choisi (si fourni) sinon le temple actuel
    cible = Temple.objects.filter(pk=request.POST.get('nouveau_temple')).first() or resa.temple

    conflit = Reservation.objects.filter(
        temple=cible, date=nd,
        heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
        statut__in=['validee', 'attente'],
    ).exclude(pk=resa.pk).select_related('loge').first()

    if conflit and request.POST.get('forcer') != 'on':
        qui = conflit.loge or conflit.nom_organisation or conflit.nom_demandeur
        libres = [t for t in Temple.objects.exclude(pk=cible.pk).order_by('nom')
                  if not _temple_occupe(t, nd, resa.heure_debut, resa.heure_fin)]
        suff = (" Temples libres ce jour-là : " + ", ".join(str(t) for t in libres) + "."
                if libres else " Aucun autre temple n'est libre ce jour-là.")
        messages.warning(request, f"{cible} est déjà occupé le {nd:%d/%m/%Y} par {qui}."
                         + suff + " Choisissez un temple libre, ou cochez « Forcer ».")
        return redirect(nxt)

    ancienne = resa.date
    ancien_temple = resa.temple
    note = f"Déplacée du {ancienne:%d/%m/%Y} au {nd:%d/%m/%Y}"
    if cible.pk != ancien_temple.pk:
        note += f", et de « {ancien_temple} » vers « {cible} »"
    note += " (échange)."
    _exclure_date_regle(resa)
    resa.date = nd
    resa.temple = cible
    resa.regle_source = None
    resa.commentaire = (resa.commentaire + "\n" if resa.commentaire else "") + note
    resa.save()
    messages.success(request, f"Tenue de {resa.loge} déplacée au {nd:%d/%m/%Y} ({cible}).")
    log_evenement('modification_reservation', f"{note} (loge {resa.loge})",
                  request=request, objet=resa)
    return redirect(nxt)


@staff_required
def annuler_tenue(request):
    """Supprime UNE tenue (occurrence), en marquant sa date comme exclue sur sa
    règle pour qu'elle ne soit pas recréée à la régénération. Utile pour retirer
    un doublon ou une occurrence annulée exceptionnellement."""
    if request.method != 'POST':
        return redirect('administration:tableau_de_bord')
    resa = get_object_or_404(Reservation, pk=request.POST.get('resa_id'))
    nxt  = request.POST.get('next') or 'administration:tableau_de_bord'
    info = f"{resa.loge} — {resa.date:%d/%m/%Y} {resa.heure_debut:%H:%M} ({resa.temple})"
    _exclure_date_regle(resa)
    log_evenement('modification_reservation', f"Tenue annulée : {info}",
                  request=request, objet=resa)
    resa.delete()
    messages.success(request, f"Tenue annulée : {info}.")
    return redirect(nxt)


def _audit_capacite(annee):
    """Analyse de capacité. Deux vues :
    - HOMES récurrents du soir : (temple × jour lun-sam × position 1-4) → combien
      de créneaux récurrents restent libres ≈ combien de loges en plus.
    - OCCUPATION calendaire du soir sur la saison → taux d'occupation par temple
      et nombre de soirées libres (location ponctuelle « vendable »)."""
    from collections import defaultdict
    from datetime import time, timedelta

    JF = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim']
    JOURS = [0, 1, 2, 3, 4, 5]        # lundi → samedi (soirs)
    JOURS_LV = [0, 1, 2, 3, 4]        # lundi → vendredi
    POS = [1, 2, 3, 4]
    temples = list(Temple.objects.all().order_by('nom'))

    # ── Homes récurrents du soir ──────────────────────────────────────────────
    taken = defaultdict(set)          # temple_id → {(jour, position)}
    for r in RegleRecurrence.objects.filter(actif=True):
        if r.heure_debut.hour < 17 or r.jour_semaine not in JOURS:
            continue
        if r.numero_semaine == -1:
            positions = [4]
        elif r.numero_semaine == 0:   # règle "toutes les semaines"
            positions = [1, 2, 3, 4]
        elif r.numero_semaine in POS:
            positions = [r.numero_semaine]
        else:
            positions = []
        for p in positions:
            taken[r.temple_id].add((r.jour_semaine, p))

    par_temple = []
    occ_total = occ_lv = 0
    libres_par_jour = {JF[j]: 0 for j in JOURS}
    for t in temples:
        occ = len(taken[t.id])
        par_temple.append({'temple': str(t), 'total': len(JOURS) * len(POS),
                           'occ': occ, 'libres': len(JOURS) * len(POS) - occ})
        occ_total += occ
        occ_lv += len([1 for (j, p) in taken[t.id] if j in JOURS_LV])
        for j in JOURS:
            for p in POS:
                if (j, p) not in taken[t.id]:
                    libres_par_jour[JF[j]] += 1
    total_homes = len(temples) * len(JOURS) * len(POS)
    total_lv = len(temples) * len(JOURS_LV) * len(POS)

    # ── Occupation calendaire du soir sur la saison ──────────────────────────
    d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)
    dates_elig = []
    d = d1
    while d <= d2:
        if d.weekday() in JOURS and d.month not in (7, 8):
            dates_elig.append(d)
        d += timedelta(days=1)
    occ_map = defaultdict(set)
    for tid, dd in Reservation.objects.filter(
        date__gte=d1, date__lte=d2, statut__in=['validee', 'attente'],
        heure_fin__gt=time(18, 0), heure_debut__lt=time(23, 0),
    ).values_list('temple_id', 'date'):
        occ_map[tid].add(dd)
    cal = []
    n = len(dates_elig)
    tot_occ = 0
    for t in temples:
        occ = sum(1 for dd in dates_elig if dd in occ_map[t.id])
        tot_occ += occ
        cal.append({'temple': str(t), 'dates': n, 'occ': occ, 'libres': n - occ,
                    'taux': round(100 * occ / n, 1) if n else 0})

    # ── Capacité WEEK-END matin & après-midi (samedi + dimanche) ─────────────
    BANDES = [('Matin', time(8, 0), time(13, 0)),
              ('Après-midi', time(13, 0), time(18, 0))]
    JOURS_WE = [5, 6]                 # samedi, dimanche
    JN = {5: 'Samedi', 6: 'Dimanche'}

    def _positions(num):
        if num == -1:
            return [4]
        if num == 0:
            return [1, 2, 3, 4]
        return [num] if num in POS else []

    def bande_of(h):
        if h < time(13, 0):
            return 'Matin'
        if h < time(18, 0):
            return 'Après-midi'
        return 'Soir'

    # homes week-end : (temple × jour_we × bande × position)
    we_taken = defaultdict(set)       # temple_id → {(jour, bande, pos)}
    for r in RegleRecurrence.objects.filter(actif=True, jour_semaine__in=JOURS_WE):
        b = bande_of(r.heure_debut)
        if b == 'Soir':
            continue
        for p in _positions(r.numero_semaine):
            we_taken[r.temple_id].add((r.jour_semaine, b, p))

    we_par_temple, we_occ = [], 0
    for t in temples:
        occ = len(we_taken[t.id])
        we_par_temple.append({'temple': str(t), 'total': len(JOURS_WE) * len(BANDES) * len(POS),
                              'occ': occ, 'libres': len(JOURS_WE) * len(BANDES) * len(POS) - occ})
        we_occ += occ
    we_par_case = []
    for wd in JOURS_WE:
        for bname, _, _ in BANDES:
            occ = sum(1 for t in temples for (j, b, p) in we_taken[t.id] if j == wd and b == bname)
            tot = len(temples) * len(POS)
            we_par_case.append({'jour': JN[wd], 'partie': bname, 'total': tot,
                                'occ': occ, 'libres': tot - occ})
    we_total = len(temples) * len(JOURS_WE) * len(BANDES) * len(POS)

    # occupation calendaire week-end matin/après-midi
    we_dates = {wd: [] for wd in JOURS_WE}
    dd = d1
    while dd <= d2:
        if dd.weekday() in JOURS_WE and dd.month not in (7, 8):
            we_dates[dd.weekday()].append(dd)
        dd += timedelta(days=1)
    occ_we = defaultdict(set)          # (temple_id, jour, bande) → {dates}
    for tid, ddate, hd_, hf_ in Reservation.objects.filter(
        date__gte=d1, date__lte=d2, statut__in=['validee', 'attente'],
    ).values_list('temple_id', 'date', 'heure_debut', 'heure_fin'):
        wd = ddate.weekday()
        if wd not in JOURS_WE or ddate.month in (7, 8):
            continue
        for bname, bs, be in BANDES:
            if hd_ < be and hf_ > bs:
                occ_we[(tid, wd, bname)].add(ddate)
    we_cal = []
    for wd in JOURS_WE:
        nd = len(we_dates[wd])
        for bname, _, _ in BANDES:
            occ = sum(len(occ_we[(t.id, wd, bname)]) for t in temples)
            slots = nd * len(temples)
            we_cal.append({'jour': JN[wd], 'partie': bname, 'dates': slots, 'occ': occ,
                           'libres': slots - occ,
                           'taux': round(100 * occ / slots, 1) if slots else 0})

    return {
        'annee': annee, 'nb_temples': len(temples),
        'homes': {'total': total_homes, 'occ': occ_total, 'libres': total_homes - occ_total,
                  'total_lv': total_lv, 'occ_lv': occ_lv, 'libres_lv': total_lv - occ_lv,
                  'par_temple': par_temple, 'libres_par_jour': libres_par_jour},
        'calendrier': {'par_temple': cal, 'dates_par_temple': n,
                       'total_dates': n * len(temples), 'total_occ': tot_occ,
                       'total_libres': n * len(temples) - tot_occ,
                       'taux': round(100 * tot_occ / (n * len(temples)), 1) if n and temples else 0},
        'weekend': {'homes': {'total': we_total, 'occ': we_occ, 'libres': we_total - we_occ,
                              'par_case': we_par_case, 'par_temple': we_par_temple},
                    'calendrier': {'par_case': we_cal}},
    }


def _info_resa(r, kind):
    if kind == 'temple':
        who = r.loge.abreviation if r.loge else (r.nom_organisation or r.nom_demandeur or '?')
        nom = r.loge.nom if r.loge else (r.nom_organisation or r.nom_demandeur or '')
        typ = r.get_type_reservation_display()
    else:
        who = r.loge.abreviation if r.loge else (r.organisation or r.nom_demandeur or '?')
        nom = r.loge.nom if r.loge else (r.organisation or '')
        typ = r.objet or 'Réservation'
    return {'pk': r.pk, 'who': who, 'nom': nom, 'hd': r.heure_debut, 'hf': r.heure_fin,
            'typ': typ, 'loge_id': r.loge_id}


def _scan_conflits():
    """Catapultages : deux structures DIFFÉRENTES sur le même lieu/créneau
    (temples et salles), à partir d'aujourd'hui."""
    from collections import defaultdict
    today = date.today()

    def sig(r, orgf):
        if r.loge_id:
            return ('L', r.loge_id)
        return ('O', (getattr(r, orgf, '') or r.nom_demandeur or '').strip().lower())

    confs = []

    def scan(qs, fkid, orgf, kind, lieu_attr):
        par = defaultdict(list)
        for r in qs:
            par[(getattr(r, fkid), r.date)].append(r)
        for (_, dd), items in par.items():
            items.sort(key=lambda x: x.heure_debut)
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    a, b = items[i], items[j]
                    if (a.heure_debut < b.heure_fin and a.heure_fin > b.heure_debut
                            and sig(a, orgf) != sig(b, orgf)):
                        confs.append({'kind': kind, 'lieu': str(getattr(a, lieu_attr)),
                                      'date': dd, 'a': _info_resa(a, kind), 'b': _info_resa(b, kind)})

    scan(Reservation.objects.filter(statut__in=['validee', 'attente'], date__gte=today)
         .select_related('loge', 'temple'), 'temple_id', 'nom_organisation', 'temple', 'temple')
    scan(ReservationSalle.objects.filter(statut__in=['validee', 'attente'], date__gte=today)
         .select_related('loge', 'salle'), 'salle_id', 'organisation', 'salle', 'salle')
    confs.sort(key=lambda c: (c['date'], c['lieu']))
    return confs


@staff_required
def conflits(request):
    """Page de gestion des conflits / catapultages (lecture + annulation)."""
    if request.method == 'POST' and request.POST.get('action') == 'annuler':
        kind, pk = request.POST.get('kind'), request.POST.get('pk')
        if kind == 'temple':
            r = Reservation.objects.filter(pk=pk).first()
            if r:
                info = f"{r.temple} — {r.date:%d/%m/%Y}"
                _exclure_date_regle(r)
                r.delete()
                messages.success(request, f"Réservation temple annulée ({info}).")
        elif kind == 'salle':
            r = ReservationSalle.objects.filter(pk=pk).first()
            if r:
                info = f"{r.salle} — {r.date:%d/%m/%Y}"
                r.delete()
                messages.success(request, f"Réservation salle annulée ({info}).")
        return redirect('administration:conflits')
    return render(request, 'administration/conflits.html', {'conflits': _scan_conflits()})


def _occupation_temples(annee):
    """Occupation des temples par créneau (matin/après-midi/soir) sur la saison
    sept→juin, et capacité d'accueil (loge = 2 tenues/mois×10 = 20/an ;
    haut grade = 1/mois×10 = 10/an ; un créneau = 1 daypart × 1 temple × 1 jour)."""
    from datetime import time, timedelta
    from collections import defaultdict
    d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)
    DAYPARTS = [('matin', time(8, 0), time(13, 0)),
                ('apres', time(13, 0), time(18, 0)),
                ('soir', time(18, 0), time(23, 59))]
    temples = list(Temple.objects.all().order_by('nom'))
    dates, d = [], d1
    while d <= d2:
        if d.month not in (7, 8):
            dates.append(d)
        d += timedelta(days=1)
    n = len(dates) or 1
    occ = defaultdict(set)
    for tid, dd, hd, hf in Reservation.objects.filter(
        date__gte=d1, date__lte=d2, statut__in=['validee', 'attente']
    ).values_list('temple_id', 'date', 'heure_debut', 'heure_fin'):
        if dd.month in (7, 8):
            continue
        for name, ds, de in DAYPARTS:
            if hd < de and hf > ds:
                occ[tid].add((dd, name))
    lignes, tot = [], 0
    for t in temples:
        o = len(occ[t.id]); tot += o
        p = {nm: sum(1 for (x, y) in occ[t.id] if y == nm) for nm, _, _ in DAYPARTS}
        lignes.append({
            'nom': str(t).replace('Temple ', ''),
            'occ_pct': round(100 * o / (n * 3)), 'libres': n * 3 - o,
            'matin_pct': round(100 * p['matin'] / n),
            'aprem_pct': round(100 * p['apres'] / n),
            'soir_pct': round(100 * p['soir'] / n),
        })
    grand = (len(temples) or 1) * n * 3
    libre = grand - tot
    soir_occ = sum(1 for tid in occ for (x, y) in occ[tid] if y == 'soir')
    soir_tot = (len(temples) or 1) * n
    soir_libre = soir_tot - soir_occ

    # ── Soir EN SEMAINE (lundi→vendredi) : le créneau réellement demandé par les loges
    dates_sem = {dd for dd in dates if dd.weekday() < 5}
    n_sem = len(dates_sem) or 1
    soir_sem_occ = sum(1 for tid in occ for (x, y) in occ[tid] if y == 'soir' and x in dates_sem)
    soir_sem_tot = (len(temples) or 1) * n_sem
    soir_sem_libre = soir_sem_tot - soir_sem_occ

    return {
        'annee': annee, 'nb_jours': len(dates), 'nb_jours_sem': len(dates_sem), 'par_temple_max': n * 3,
        'temples': lignes,
        'occ_global': round(100 * tot / grand), 'libres': libre,
        'libres_pct': round(100 * libre / grand),
        'soir_occ_pct': round(100 * soir_occ / soir_tot), 'soir_libres': soir_libre,
        'cap_tous_bleues': libre // 20, 'cap_tous_hg': libre // 10,
        'cap_soir_bleues': soir_libre // 20, 'cap_soir_hg': soir_libre // 10,
        # Soir en semaine (Lun-Ven) — capacité réaliste pour les loges
        'soir_sem_occ_pct': round(100 * soir_sem_occ / soir_sem_tot), 'soir_sem_libres': soir_sem_libre,
        'cap_sem_bleues': soir_sem_libre // 20, 'cap_sem_hg': soir_sem_libre // 10,
    }


def _creneaux_libres(annee, temple_id=None):
    """Catalogue des créneaux récurrents entièrement LIBRES sur la saison
    (temple × jour × semaine 1-4 × moment). Une loge bleue en combine 2 (mêmes
    ou différents temples/semaines), un haut grade en prend 1."""
    import calendar
    from datetime import time
    # (moment, début, fin, jours concernés) — tous les moments, tous les jours :
    # le soir en semaine reste le cas principal, mais la journée (matin/après-midi)
    # est proposable aussi, à la marge (personnes âgées, professions particulières).
    DP = [('soir', time(18, 0), time(23, 59), range(0, 7)),
          ('après-midi', time(13, 0), time(18, 0), range(0, 7)),
          ('matin', time(8, 0), time(13, 0), range(0, 7))]
    JF = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    POS = {1: '1re', 2: '2e', 3: '3e', 4: '4e'}
    MOIS = [(annee, m) for m in (9, 10, 11, 12)] + [(annee + 1, m) for m in (1, 2, 3, 4, 5, 6)]

    occ = set()
    for tid, dd, hd, hf in Reservation.objects.filter(
        date__gte=date(annee, 9, 1), date__lte=date(annee + 1, 6, 30),
        statut__in=['validee', 'attente'],
    ).values_list('temple_id', 'date', 'heure_debut', 'heure_fin'):
        for nm, ds, de, _ in DP:
            if hd < de and hf > ds:
                occ.add((tid, dd, nm))

    def dates_motif(wd, pos):
        out = []
        for an, mois in MOIS:
            js = [d for d in range(1, calendar.monthrange(an, mois)[1] + 1)
                  if date(an, mois, d).weekday() == wd]
            if pos <= len(js):
                out.append(date(an, mois, js[pos - 1]))
        return out

    temples = list(Temple.objects.filter(pk=temple_id) if temple_id else Temple.objects.all())
    charge = {t.id: sum(1 for (tid, d, nm) in occ if tid == t.id) for t in temples}
    temples.sort(key=lambda t: charge.get(t.id, 0))

    out = []
    for t in temples:
        nom = str(t).replace('Temple ', '')
        for nm, ds, de, wds in DP:
            for wd in wds:
                for pos in (1, 2, 3, 4):
                    dm = dates_motif(wd, pos)
                    if len(dm) >= 6 and all((t.id, d, nm) not in occ for d in dm):
                        out.append({'temple': nom, 'temple_id': t.id, 'jour': JF[wd],
                                    'jour_idx': wd, 'semaine': POS[pos], 'creneau': nm})
    return out


def _creneaux_fenetre(annee, deb, fin, jours):
    """Nombre de créneaux récurrents (temple × jour × position 1-4) où la fenêtre
    horaire [deb, fin[ est 100 % libre sur la saison — pour les jours donnés."""
    import calendar
    MOIS = [(annee, m) for m in (9, 10, 11, 12)] + [(annee + 1, m) for m in (1, 2, 3, 4, 5, 6)]
    occ = set()
    for tid, dd in Reservation.objects.filter(
        date__gte=date(annee, 9, 1), date__lte=date(annee + 1, 6, 30),
        statut__in=['validee', 'attente'], heure_debut__lt=fin, heure_fin__gt=deb,
    ).values_list('temple_id', 'date'):
        occ.add((tid, dd))

    def dates_motif(wd, pos):
        out = []
        for an, mois in MOIS:
            js = [d for d in range(1, calendar.monthrange(an, mois)[1] + 1)
                  if date(an, mois, d).weekday() == wd]
            if pos <= len(js):
                out.append(date(an, mois, js[pos - 1]))
        return out

    n = 0
    for t in Temple.objects.all():
        for wd in jours:
            for pos in (1, 2, 3, 4):
                dm = dates_motif(wd, pos)
                if len(dm) >= 6 and all((t.id, d) not in occ for d in dm):
                    n += 1
    return n


def _occupation_full(annee, temple_id=None, moment='', inclure_weekend=False):
    """Contexte complet occupation/capacité/potentiel d'une saison, partagé par la
    page et l'export PDF. Par défaut, les créneaux listés excluent le week-end
    (les loges se réunissent surtout en soirée du lundi au vendredi)."""
    tous_creneaux = _creneaux_libres(annee, temple_id)
    creneaux = tous_creneaux
    if moment in ('soir', 'après-midi', 'matin'):
        creneaux = [c for c in creneaux if c['creneau'] == moment]
    if not inclure_weekend:
        creneaux = [c for c in creneaux if c['jour_idx'] < 5]
    ctx = _occupation_temples(annee)

    # Capacité RÉELLE = créneaux récurrents 100 % libres le soir en semaine (cohérent
    # avec la liste des créneaux disponibles). Une loge bleue = 2 créneaux, un haut
    # grade = 1. Bien plus fiable que le décompte de soirées de calendrier isolées.
    all_slots = _creneaux_libres(annee)
    nb_slots = sum(1 for c in all_slots if c['creneau'] == 'soir' and c['jour_idx'] < 5)
    ctx['nb_slots_soir_sem'] = nb_slots
    ctx['cap_sem_bleues'] = nb_slots // 2
    ctx['cap_sem_hg'] = nb_slots
    # Maximum en créneaux récurrents, tous moments/jours confondus (même modèle)
    ctx['nb_slots_tous'] = len(all_slots)
    ctx['cap_tous_bleues'] = len(all_slots) // 2
    ctx['cap_tous_hg'] = len(all_slots)

    # Info : fenêtre spécifique 16h-19h en semaine (tenue courte de fin d'après-midi,
    # possible avant les tenues du soir de 20h) — capacité "cachée".
    from datetime import time as _t
    nb_16_19 = _creneaux_fenetre(annee, _t(16, 0), _t(19, 0), range(5))
    ctx['fin_aprem'] = {'slots': nb_16_19, 'cap_loges': nb_16_19 // 2, 'cap_hg': nb_16_19}
    params = Parametres.get_instance()
    MB_MIN, MB_MAX = 15, 20
    T_LOGE, T_HG = float(params.tarif_membre_loge), float(params.tarif_membre_hg)
    ctx['fin'] = {
        't_loge': T_LOGE, 't_hg': T_HG, 'mb_min': MB_MIN, 'mb_max': MB_MAX,
        'loge_min': MB_MIN * T_LOGE, 'loge_max': MB_MAX * T_LOGE,
        'hg_min': round(MB_MIN * T_HG, 2), 'hg_max': round(MB_MAX * T_HG, 2),
        'cap_loges': ctx['cap_sem_bleues'], 'cap_hg': ctx['cap_sem_hg'],
        'pot_loges_min': round(ctx['cap_sem_bleues'] * MB_MIN * T_LOGE),
        'pot_loges_max': round(ctx['cap_sem_bleues'] * MB_MAX * T_LOGE),
        'pot_hg_min': round(ctx['cap_sem_hg'] * MB_MIN * T_HG),
        'pot_hg_max': round(ctx['cap_sem_hg'] * MB_MAX * T_HG),
    }
    ctx['creneaux_libres'] = creneaux
    return ctx


@staff_required
def occupation(request):
    defaut = date.today().year if date.today().month >= 7 else date.today().year - 1
    try:
        annee = int(request.GET.get('annee', defaut))
    except (TypeError, ValueError):
        annee = defaut
    try:
        temple_id = int(request.GET.get('temple') or 0) or None
    except (TypeError, ValueError):
        temple_id = None
    moment = request.GET.get('moment', 'soir')
    weekend = request.GET.get('weekend')
    ctx = _occupation_full(annee, temple_id, moment, inclure_weekend=(weekend == '1'))
    ctx['annees'] = [defaut - 1, defaut, defaut + 1]
    ctx['tous_temples'] = Temple.objects.all().order_by('nom')
    ctx['temple_sel'] = temple_id
    ctx['moment_sel'] = moment
    ctx['weekend_sel'] = weekend

    # Simulation financière personnalisable via GET
    params = Parametres.get_instance()

    def _float_param(name, default_float):
        raw = request.GET.get(name, '').replace(',', '.').strip()
        if raw:
            try:
                v = float(raw)
                if v > 0:
                    return v
            except ValueError:
                pass
        return default_float

    def _int_param(name, default_int):
        try:
            v = int(request.GET.get(name, '') or default_int)
            return max(1, v)
        except (TypeError, ValueError):
            return default_int

    # Tarifs : utiliser ceux des params, avec fallback si non configurés (0 ou None)
    tarif_lb_defaut = float(params.tarif_membre_loge) if params.tarif_membre_loge else 85.0
    tarif_hg_defaut = float(params.tarif_membre_hg) if params.tarif_membre_hg else 22.8

    t_loge = _float_param('t_loge', tarif_lb_defaut)
    t_hg   = _float_param('t_hg',   tarif_hg_defaut)
    mb_min = _int_param('mb_min', 15)
    mb_max = max(mb_min, _int_param('mb_max', 20))

    cap_loges = ctx['cap_sem_bleues']
    cap_hg    = ctx['cap_sem_hg']
    fin_custom = {
        't_loge': t_loge, 't_hg': t_hg,
        'mb_min': mb_min, 'mb_max': mb_max,
        'loge_min': round(mb_min * t_loge),
        'loge_max': round(mb_max * t_loge),
        'hg_min':   round(mb_min * t_hg),
        'hg_max':   round(mb_max * t_hg),
        'cap_loges': cap_loges, 'cap_hg': cap_hg,
        'pot_loges_min': round(cap_loges * mb_min * t_loge),
        'pot_loges_max': round(cap_loges * mb_max * t_loge),
        'pot_hg_min':    round(cap_hg * mb_min * t_hg),
        'pot_hg_max':    round(cap_hg * mb_max * t_hg),
    }
    ctx['fin'] = fin_custom
    ctx['params'] = params
    ctx['sim_t_loge'] = t_loge
    ctx['sim_t_hg'] = t_hg
    ctx['sim_mb_min'] = mb_min
    ctx['sim_mb_max'] = mb_max
    return render(request, 'administration/occupation.html', ctx)


@staff_required
def occupation_export_pdf(request):
    """Export PDF « présentation » (bureau / AG) : constat d'occupation + capacité
    restante + potentiel financier + créneaux disponibles."""
    defaut = date.today().year if date.today().month >= 7 else date.today().year - 1
    try:
        annee = int(request.GET.get('annee', defaut))
    except (TypeError, ValueError):
        annee = defaut
    inclure_weekend = request.GET.get('weekend') == '1'
    ctx = _occupation_full(annee, moment='soir', inclure_weekend=inclure_weekend)
    log_evenement('export_occupation_pdf',
                  f"Export présentation occupation saison {annee}-{annee + 1}",
                  request=request, objet_type='systeme')
    return _occupation_pdf(ctx, annee, inclure_weekend)


def _occupation_pdf(ctx, annee, inclure_weekend=False):
    import io
    from django.utils import timezone
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.graphics.shapes import Drawing
    from reportlab.graphics.charts.barcharts import VerticalBarChart

    navy = colors.HexColor('#0F2137'); gold = colors.HexColor('#C8A84B')
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle('h1', parent=styles['Title'], textColor=navy, fontSize=17, alignment=0)
    h2 = ParagraphStyle('h2', parent=styles['Heading2'], textColor=navy, fontSize=12)
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=9.5, leading=13)
    small = ParagraphStyle('sm', parent=styles['Normal'], textColor=colors.HexColor('#64748B'), fontSize=9)

    def tstyle():
        return TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), navy), ('TEXTCOLOR', (0, 0), (-1, 0), gold),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'), ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2E8F0')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 6), ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ])

    temples = ctx['temples']; fin = ctx['fin']

    def chart_soir():
        dr = Drawing(460, 150)
        bc = VerticalBarChart()
        bc.x, bc.y, bc.width, bc.height = 30, 24, 420, 108
        bc.data = [[t['soir_pct'] for t in temples]]
        bc.categoryAxis.categoryNames = [t['nom'].replace('Temple ', '') for t in temples]
        bc.categoryAxis.labels.fontSize = 8
        bc.categoryAxis.labels.fillColor = colors.HexColor('#64748B')
        bc.valueAxis.valueMin = 0; bc.valueAxis.valueMax = 100
        bc.valueAxis.labels.fontSize = 8
        bc.valueAxis.labels.fillColor = colors.HexColor('#94A3B8')
        bc.bars[0].fillColor = gold; bc.bars[0].strokeColor = None
        bc.barWidth = 14
        dr.add(bc)
        return dr

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=1.4 * cm, bottomMargin=1.4 * cm,
                            leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            title=f"Occupation {annee}-{annee + 1}")
    E = [Paragraph(f"Occupation des temples et capacité — saison {annee}–{annee + 1}", h1),
         Paragraph(f"{ctx['nb_jours']} jours × 3 créneaux · édité le {timezone.localtime().strftime('%d/%m/%Y')}", small),
         Spacer(1, 0.35 * cm),
         Paragraph(f"Occupation globale : <b>{ctx['occ_global']} %</b> &nbsp;·&nbsp; occupation soir en semaine : "
                   f"<b>{ctx['soir_sem_occ_pct']} %</b> &nbsp;·&nbsp; créneaux récurrents soir en semaine libres (Lun-Ven) : "
                   f"<b>{ctx['nb_slots_soir_sem']}</b>", body),
         Spacer(1, 0.3 * cm),
         Paragraph("Taux d'occupation du soir par temple", h2), chart_soir(), Spacer(1, 0.25 * cm),
         Paragraph("Occupation par temple", h2), Spacer(1, 0.1 * cm)]

    rows = [['Temple', 'Global', 'Matin', 'Après-midi', 'Soir', 'Libres']]
    for t in temples:
        rows.append([t['nom'], f"{t['occ_pct']} %", f"{t['matin_pct']} %",
                     f"{t['aprem_pct']} %", f"{t['soir_pct']} %", t['libres']])
    rows.append(['GLOBAL', f"{ctx['occ_global']} %", '', '', f"{ctx['soir_occ_pct']} %", ctx['libres']])
    tt = Table(rows, hAlign='LEFT'); tt.setStyle(tstyle())
    E += [tt, Spacer(1, 0.4 * cm),
          Paragraph("Capacité d'accueil — le soir en semaine (Lun-Ven)", h2),
          Paragraph(f"Il reste <b>{ctx['nb_slots_soir_sem']}</b> créneaux récurrents 100 % libres le soir en semaine "
                    f"(hors vacances d'été). Une loge bleue en occupe 2, un haut grade 1 : on peut donc encore "
                    f"accueillir ~<b>{ctx['cap_sem_bleues']}</b> loges bleues <b>ou</b> ~<b>{ctx['cap_sem_hg']}</b> "
                    f"hauts grades. C'est la capacité réaliste, les loges se réunissant surtout du lundi au "
                    f"vendredi en soirée.", body),
          Spacer(1, 0.3 * cm),
          Paragraph("Potentiel financier annuel", h2),
          Paragraph(f"• En loges bleues : <b>{fin['pot_loges_min']} – {fin['pot_loges_max']} €/an</b> "
                    f"(~{fin['cap_loges']} loges × {fin['mb_min']}–{fin['mb_max']} membres × {fin['t_loge']} €).", body),
          Paragraph(f"• En hauts grades : <b>{fin['pot_hg_min']} – {fin['pot_hg_max']} €/an</b> "
                    f"(~{fin['cap_hg']} ateliers × {fin['mb_min']}–{fin['mb_max']} membres × {fin['t_hg']} €).", body),
          Paragraph("Une loge bleue rapporte ~2× plus par créneau qu'un haut grade. Tarifs paramétrables (Facturation).", small),
          Spacer(1, 0.35 * cm)]

    cl = ctx['creneaux_libres']
    _porte = "week-end inclus" if inclure_weekend else "soir en semaine, Lun-Ven"
    E += [Paragraph(f"Créneaux disponibles à proposer — {_porte} ({len(cl)})", h2), Spacer(1, 0.1 * cm)]
    crows = [['Temple', 'Jour', 'Semaine', 'Moment']]
    for c in cl[:40]:
        crows.append([c['temple'], c['jour'].capitalize(), f"{c['semaine']} sem.", c['creneau']])
    ct = Table(crows, repeatRows=1, hAlign='LEFT'); ct.setStyle(tstyle())
    E += [ct]
    if len(cl) > 40:
        E += [Spacer(1, 0.1 * cm), Paragraph(f"… et {len(cl) - 40} autres créneaux (voir la page en ligne).", small)]

    doc.build(E)
    buf.seek(0)
    resp = HttpResponse(buf.read(), content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="occupation_kellermann_{annee}-{annee + 1}.pdf"'
    return resp


@staff_required
def statistiques(request):
    """Fusionnée dans la page unique Statistiques & reporting (exports:reporting)."""
    return redirect('exports:reporting')


def _statistiques_ancienne(request):
    """(Conservée pour référence, non routée.) Synthèse loges par type/statut/obédience."""
    from django.db.models import Count, Sum, Avg, Q
    actives = Loge.objects.exclude(statut='inactive')
    today = date.today()
    annee = today.year if today.month >= 7 else today.year - 1
    d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)

    par_obd = list(actives.values('obedience__nom').annotate(
        n=Count('id'),
        loges=Count('id', filter=Q(type_loge='loge')),
        hg=Count('id', filter=Q(type_loge='haut_grade')),
        eff=Sum('effectif_total'),
    ).order_by('-n'))

    ctx = {
        'annee': annee,
        'nb_total': actives.count(),
        'nb_loges': actives.filter(type_loge='loge').count(),
        'nb_hg': actives.filter(type_loge='haut_grade').count(),
        'nb_active': actives.filter(statut='active').count(),
        'nb_reconf': actives.filter(statut='a_reconfirmer').count(),
        'nb_inactive': Loge.objects.filter(statut='inactive').count(),
        'effectif_total': actives.aggregate(s=Sum('effectif_total'))['s'] or 0,
        'agapes_moy': round(actives.filter(effectif_moyen_agapes__gt=0)
                            .aggregate(a=Avg('effectif_moyen_agapes'))['a'] or 0),
        'nb_avec_effectif': actives.filter(effectif_total__gt=0).count(),
        'par_obedience': par_obd,
        'nb_tenues': Reservation.objects.filter(date__gte=d1, date__lte=d2,
                                                statut='validee').count(),
        'nb_exc': Reservation.objects.filter(date__gte=d1, date__lte=d2, statut='validee',
                                             type_reservation='exceptionnelle').count(),
        'nb_regles': RegleRecurrence.objects.filter(actif=True).count(),
    }
    return render(request, 'administration/statistiques.html', ctx)


@staff_required
def relance_contacts(request):
    """Relance des loges qui n'ont pas confirmé la saison : envoi d'un rappel
    par email à celles qui en ont un, liste de celles à joindre autrement."""
    from django.db.models import Q

    if request.method == 'POST' and request.POST.get('action') == 'relancer':
        pks = [int(x) for x in request.POST.getlist('loges') if x.isdigit()]
        cibles = Loge.objects.filter(pk__in=pks).exclude(email='').exclude(email__isnull=True)
        n = 0
        for loge in cibles:
            send_mail_kellermann(
                subject="Rappel — Confirmation de votre calendrier / fiche de recensement",
                message=(
                    f"Bonjour,\n\n"
                    f"Sauf erreur, nous n'avons pas encore reçu la confirmation de votre "
                    f"calendrier de tenues (ou votre fiche de recensement) pour la nouvelle saison.\n\n"
                    f"Merci de nous revenir dès que possible afin de finaliser la réservation "
                    f"de vos temples et salles.\n\n"
                    f"Bien fraternellement,\nLes Temples Kellermann"
                ),
                recipient_list=[loge.email],
            )
            n += 1
        messages.success(request, f"{n} rappel(s) envoyé(s).")
        log_evenement('envoi_emails_saison', f"Relance contacts : {n} email(s)",
                      request=request, objet_type='systeme')
        return redirect('administration:relance_contacts')

    a_reconfirmer = Loge.objects.exclude(statut='inactive').filter(
        statut='a_reconfirmer').select_related('obedience').order_by('nom')
    avec_email = [l for l in a_reconfirmer if l.email]
    sans_email = Loge.objects.exclude(statut='inactive').filter(
        Q(email='') | Q(email__isnull=True)).select_related('obedience').order_by('nom')
    return render(request, 'administration/relance_contacts.html', {
        'avec_email': avec_email, 'sans_email': sans_email,
    })


@staff_required
def accueil(request):
    """Hub d'accueil : avancement de la saison, alertes, raccourcis."""
    from django.db.models import Q
    today = date.today()
    annee = today.year if today.month >= 7 else today.year - 1
    d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)
    actives = Loge.objects.exclude(statut='inactive')
    nb_loges = actives.count()
    nb_tenues = Reservation.objects.filter(
        date__gte=d1, date__lte=d2, statut='validee', type_reservation='reguliere').count()
    vs_total = ValidationSaison.objects.filter(annee=annee).count()
    vs_soumises = ValidationSaison.objects.filter(
        annee=annee, statut__in=['soumise', 'traitee']).count()
    params = Parametres.get_instance()

    def etape(nom, ok, detail, encours=False):
        return {'nom': nom, 'ok': ok, 'encours': encours and not ok, 'detail': detail}

    etapes = [
        etape('Import', nb_loges > 0, f"{nb_loges} loges"),
        etape('Régénérer', nb_tenues > 0, f"{nb_tenues} tenues"),
        etape('Validation', vs_total > 0 and vs_soumises == vs_total,
              (f"{vs_soumises}/{vs_total}" if vs_total else "non ouverte"),
              encours=vs_total > 0),
        etape('Facturation', False,
              "active" if params.facturation_active else "désactivée"),
    ]
    occ = _occupation_temples(annee)
    alerts = {
        'conflits': len(_scan_conflits()),
        'a_reconfirmer': Loge.objects.filter(statut='a_reconfirmer').count(),
        'sans_email': actives.filter(Q(email='') | Q(email__isnull=True)).count(),
        'occ_soir_libre': 100 - occ['soir_occ_pct'],
    }
    return render(request, 'administration/accueil.html', {
        'annee': annee, 'nb_loges': nb_loges, 'etapes': etapes, 'alerts': alerts,
    })


@staff_required
def sante_donnees(request):
    """Tableau de bord de la qualité des données : conflits, tenues orphelines,
    doublons, loges sans contact/récurrence, à reconfirmer."""
    from django.db.models import Count, Q

    if request.method == 'POST' and request.POST.get('action') == 'purger_orphelines':
        n = Reservation.objects.filter(loge__isnull=True, type_reservation='reguliere').delete()[0]
        messages.success(request, f"{n} tenue(s) orpheline(s) supprimée(s).")
        return redirect('administration:sante_donnees')

    conflits = _scan_conflits()
    orph_temple = Reservation.objects.filter(loge__isnull=True, type_reservation='reguliere').count()
    orph_salle = ReservationSalle.objects.filter(loge__isnull=True).count()
    doublons_regles = (RegleRecurrence.objects
                       .values('loge', 'temple', 'jour_semaine', 'numero_semaine',
                               'heure_debut', 'heure_fin')
                       .annotate(n=Count('id')).filter(n__gt=1).count())
    actives = Loge.objects.exclude(statut='inactive')
    sans_email = actives.filter(Q(email='') | Q(email__isnull=True)).count()
    sans_regle = actives.annotate(
        nr=Count('regles', filter=Q(regles__actif=True))).filter(nr=0).count()
    a_reconfirmer = Loge.objects.filter(statut='a_reconfirmer').count()

    indicateurs = [
        {'label': 'Catapultages (conflits de créneau)', 'valeur': len(conflits),
         'url': 'administration:conflits', 'icone': '⚠️',
         'aide': 'Deux structures sur le même lieu/créneau.'},
        {'label': 'Tenues orphelines (sans loge)', 'valeur': orph_temple,
         'action': 'purger_orphelines', 'icone': '👻',
         'aide': 'Tenues récurrentes détachées de leur loge — à purger.'},
        {'label': 'Réservations de salle sans loge', 'valeur': orph_salle,
         'url': 'administration:rattachement_salles', 'icone': '🪑',
         'aide': 'Salles non rattachées — cliquez pour les relier à une loge.'},
        {'label': 'Doublons de règles de récurrence', 'valeur': doublons_regles,
         'url': 'administration:doublons_regles', 'icone': '🔁',
         'aide': 'Cliquez pour voir et supprimer les règles en double.'},
        {'label': 'Loges actives sans email', 'valeur': sans_email,
         'url': 'administration:annuaire', 'icone': '✉️',
         'aide': 'Impossible de les contacter / leur envoyer la validation.'},
        {'label': 'Loges actives sans récurrence', 'valeur': sans_regle,
         'url': 'administration:annuaire', 'icone': '📅',
         'aide': 'Aucune règle active — structures à clarifier.'},
        {'label': 'Loges à reconfirmer', 'valeur': a_reconfirmer,
         'url': 'administration:loges_saison', 'icone': '⏳',
         'aide': 'N’ont pas confirmé la saison.'},
    ]
    total_pb = sum(1 for i in indicateurs if i['valeur'])
    return render(request, 'administration/sante_donnees.html', {
        'indicateurs': indicateurs, 'total_pb': total_pb, 'conflits': conflits,
    })


@staff_required
def annuaire(request):
    """Annuaire admin : toutes les loges avec coordonnées (association, contact,
    email, téléphone) et créneaux, pour joindre facilement une structure."""
    from django.db.models import Q
    q       = request.GET.get('q', '').strip()
    f_type  = request.GET.get('type', '')
    f_statut = request.GET.get('statut', '')
    f_obd   = request.GET.get('obedience', '')

    loges = Loge.objects.select_related('obedience').order_by('nom')
    if q:
        loges = loges.filter(
            Q(nom__icontains=q) | Q(abreviation__icontains=q) | Q(association__icontains=q)
            | Q(nom_contact__icontains=q) | Q(email__icontains=q))
    if f_type in ('loge', 'haut_grade'):
        loges = loges.filter(type_loge=f_type)
    if f_statut in ('active', 'a_reconfirmer', 'inactive'):
        loges = loges.filter(statut=f_statut)
    if f_obd:
        loges = loges.filter(obedience__nom=f_obd)

    JF = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim']
    POS = {1: '1re', 2: '2e', 3: '3e', 4: '4e', -1: 'Der'}
    lignes = []
    nb = {'active': 0, 'a_reconfirmer': 0, 'inactive': 0, 'sans_email': 0}
    for l in loges:
        rec = [f"{POS.get(r.numero_semaine, r.numero_semaine)} {JF[r.jour_semaine]} "
               f"{str(r.temple).replace('Temple ', '')}"
               for r in l.regles.filter(actif=True).select_related('temple')]
        lignes.append({'loge': l, 'recurrences': ' · '.join(rec)})
        nb[l.statut] = nb.get(l.statut, 0) + 1
        if not l.email:
            nb['sans_email'] += 1

    return render(request, 'administration/annuaire.html', {
        'lignes': lignes, 'total': len(lignes), 'nb': nb,
        'q': q, 'f_type': f_type, 'f_statut': f_statut, 'f_obd': f_obd,
        'obediences': Obedience.objects.order_by('nom'),
    })


def _fusionner_loges(garder, suppr, appliquer):
    """Réaffecte toutes les données de `suppr` vers `garder`, puis supprime `suppr`.
    Renvoie un rapport {libellé: nombre}. Avec appliquer=False, ne fait qu'estimer
    (lecture seule). Logique alignée sur la commande `fusionner_loges`."""
    from django.db import transaction
    from temple_project.apps.reservations.models import ValidationSaison, RegleRecurrence
    report = {}

    def _collecte(apply_writes):
        # ValidationSaison est unique par (loge, année) : on retire les doublons d'abord
        annees = set(ValidationSaison.objects.filter(loge=garder).values_list('annee', flat=True))
        conflits = ValidationSaison.objects.filter(loge=suppr, annee__in=annees)
        if conflits.exists():
            report['Validations de saison en doublon (supprimées)'] = conflits.count()
            if apply_writes:
                conflits.delete()
        # Réaffectation générique de toutes les FK pointant vers Loge
        for rel in Loge._meta.related_objects:
            fname = rel.field.name
            Model = rel.related_model
            base = Model.objects.filter(**{fname: suppr})
            n = base.count()
            if n:
                report[f"{Model._meta.verbose_name} ({fname})"] = n
                if apply_writes:
                    base.update(**{fname: garder})

    if not appliquer:
        _collecte(False)
        return report

    with transaction.atomic():
        _collecte(True)
        # Complète les coordonnées manquantes de la loge conservée
        for champ in ('email', 'telephone', 'nom_contact', 'rite', 'rite_precision', 'association',
                      'email_reservations', 'telephone_reservations', 'nom_reservations'):
            if not getattr(garder, champ, '') and getattr(suppr, champ, ''):
                setattr(garder, champ, getattr(suppr, champ))
        garder.save()
        suppr.delete()
        # Dédoublonnage des règles après réaffectation
        vues, doublons = set(), 0
        for r in RegleRecurrence.objects.filter(loge=garder).order_by('pk'):
            key = (r.temple_id, r.jour_semaine, r.numero_semaine, r.heure_debut, r.heure_fin)
            if key in vues:
                r.delete(); doublons += 1
            else:
                vues.add(key)
        if doublons:
            report['Règles en double supprimées'] = doublons
    return report


@staff_required
def fusion_loges(request):
    """Fusion de deux loges en double depuis l'admin (remplace la commande shell).
    Étape 1 : simulation (aperçu des objets réaffectés). Étape 2 : application."""
    loges  = Loge.objects.select_related('obedience').order_by('nom')
    garder = suppr = report = None

    if request.method == 'POST':
        try:
            gid = int(request.POST.get('garder') or 0)
            sid = int(request.POST.get('supprimer') or 0)
        except (ValueError, TypeError):
            gid = sid = 0
        garder = Loge.objects.filter(pk=gid).first()
        suppr  = Loge.objects.filter(pk=sid).first()
        action = request.POST.get('action')

        if not garder or not suppr:
            messages.error(request, "Sélectionnez deux loges valides.")
            garder = suppr = None
        elif garder.pk == suppr.pk:
            messages.error(request, "La loge à conserver et celle à supprimer doivent être différentes.")
            garder = suppr = None
        elif action == 'appliquer':
            nom_suppr = suppr.nom
            report = _fusionner_loges(garder, suppr, appliquer=True)
            log_evenement('fusion_loges',
                f"Fusion : « {nom_suppr} » absorbée dans « {garder.nom} » "
                f"({sum(report.values())} objet(s) réaffectés)",
                request=request, objet=garder)
            messages.success(request,
                f"Fusion effectuée : « {nom_suppr} » a été absorbée dans « {garder.nom} ».")
            return redirect('administration:fusion_loges')
        else:  # simuler
            report = _fusionner_loges(garder, suppr, appliquer=False)

    return render(request, 'administration/fusion_loges.html', {
        'loges': loges, 'garder': garder, 'suppr': suppr, 'report': report,
    })


@staff_required
def recherche_globale(request):
    """Recherche unique : loges, tenues et salles à venir, ou occupation d'un jour
    précis si la requête est une date (jj/mm ou jj/mm/aaaa)."""
    import re, datetime
    from django.db.models import Q

    q = request.GET.get('q', '').strip()
    loges = tenues = salles = []
    date_detectee = None

    if q:
        loges = (Loge.objects.filter(
                    Q(nom__icontains=q) | Q(abreviation__icontains=q) | Q(association__icontains=q)
                    | Q(nom_contact__icontains=q) | Q(email__icontains=q))
                 .select_related('obedience').order_by('nom')[:40])

        m = re.match(r'^(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?$', q)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
            y = int(y) if y else datetime.date.today().year
            if y < 100:
                y += 2000
            try:
                date_detectee = datetime.date(y, mo, d)
            except ValueError:
                date_detectee = None

        today = datetime.date.today()
        if date_detectee:
            tenues = (Reservation.objects.filter(date=date_detectee, statut__in=['validee', 'attente'])
                      .select_related('loge', 'temple').order_by('heure_debut')[:60])
            salles = (ReservationSalle.objects.filter(date=date_detectee, statut__in=['validee', 'attente'])
                      .select_related('salle', 'loge').order_by('heure_debut')[:60])
        else:
            tenues = (Reservation.objects.filter(
                        Q(loge__nom__icontains=q) | Q(loge__abreviation__icontains=q)
                        | Q(temple__nom__icontains=q) | Q(nom_organisation__icontains=q),
                        date__gte=today, statut__in=['validee', 'attente'])
                      .select_related('loge', 'temple').order_by('date')[:40])
            salles = (ReservationSalle.objects.filter(
                        Q(organisation__icontains=q) | Q(loge__nom__icontains=q) | Q(salle__nom__icontains=q),
                        date__gte=today, statut__in=['validee', 'attente'])
                      .select_related('salle', 'loge').order_by('date')[:40])

    return render(request, 'administration/recherche.html', {
        'q': q, 'loges': loges, 'tenues': tenues, 'salles': salles,
        'date_detectee': date_detectee,
    })


@staff_required
def doublons_regles(request):
    """Liste les règles de récurrence en double (même loge/temple/jour/numéro de
    semaine) et permet de supprimer les surnuméraires en un clic (on garde la plus
    ancienne). Remplace la commande shell dedup_regles."""
    from django.db.models import Count

    def _groupes():
        # Vrai doublon = tout identique, HORAIRES COMPRIS. Deux règles le même
        # jour/semaine mais à des heures différentes sont deux tenues distinctes
        # (ex. une le matin, une l'après-midi) — pas des doublons.
        cles = (RegleRecurrence.objects
                .values('loge', 'temple', 'jour_semaine', 'numero_semaine',
                        'heure_debut', 'heure_fin')
                .annotate(n=Count('id')).filter(n__gt=1))
        out = []
        for c in cles:
            regles = list(RegleRecurrence.objects.filter(
                loge=c['loge'], temple=c['temple'],
                jour_semaine=c['jour_semaine'], numero_semaine=c['numero_semaine'],
                heure_debut=c['heure_debut'], heure_fin=c['heure_fin'],
            ).select_related('loge', 'temple').order_by('id'))
            out.append(regles)
        return out

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'tout':
            total = 0
            for regles in _groupes():
                garder = regles[0]
                for extra in regles[1:]:
                    extra.delete(); total += 1
            log_evenement('dedup_regles', f"{total} doublon(s) de règle supprimé(s) (dédup globale)",
                          request=request)
            messages.success(request, f"{total} doublon(s) de règle supprimé(s).")
        else:
            r = RegleRecurrence.objects.filter(pk=request.POST.get('supprimer') or 0).select_related('loge').first()
            if r:
                nom = str(r)
                r.delete()
                log_evenement('dedup_regles', f"Règle en double supprimée : {nom} (id={r.pk})",
                              request=request, objet=None)
                messages.success(request, "Règle en double supprimée.")
        return redirect('administration:doublons_regles')

    JOUR = dict(RegleRecurrence.JOUR_CHOICES)
    SEM  = dict(RegleRecurrence.SEMAINE_CHOICES)
    groupes = []
    for regles in _groupes():
        groupes.append({
            'loge': regles[0].loge, 'temple': regles[0].temple,
            'jour': JOUR.get(regles[0].jour_semaine), 'semaine': SEM.get(regles[0].numero_semaine),
            'garder': regles[0], 'extras': regles[1:],
        })
    return render(request, 'administration/doublons_regles.html', {'groupes': groupes})


@staff_required
def messagerie(request):
    """Boîte de réception des messages du formulaire de contact."""
    from temple_project.apps.reservations.models import MessageContact
    f = request.GET.get('statut', '')
    qs = MessageContact.objects.all()
    if f in ('nouveau', 'lu', 'traite'):
        qs = qs.filter(statut=f)
    counts = {
        'tous':    MessageContact.objects.count(),
        'nouveau': MessageContact.objects.filter(statut='nouveau').count(),
        'lu':      MessageContact.objects.filter(statut='lu').count(),
        'traite':  MessageContact.objects.filter(statut='traite').count(),
    }
    return render(request, 'administration/messagerie.html',
                  {'messages_list': list(qs[:300]), 'counts': counts, 'f': f})


@staff_required
def message_detail(request, pk):
    """Détail d'un message + réponse par email (enregistrée)."""
    from temple_project.apps.reservations.models import MessageContact
    m = get_object_or_404(MessageContact, pk=pk)

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'repondre':
            reponse    = request.POST.get('reponse', '').strip()
            email_dest = request.POST.get('email_dest', '').strip() or m.email
            if not reponse:
                messages.error(request, "Le message de réponse est vide.")
            else:
                send_mail_kellermann(
                    subject=f"Re : {m.sujet or 'votre message'} — Temples Kellermann",
                    message=(
                        f"Bonjour {m.nom},\n\n{reponse}\n\n"
                        f"— — —\n"
                        f"En réponse à votre message du {m.created_at:%d/%m/%Y} :\n"
                        f"« {m.message} »"
                    ),
                    recipient_list=[email_dest],
                )
                if email_dest != m.email:
                    m.email = email_dest
                m.reponse = reponse
                m.date_reponse = timezone.now()
                m.repondu_par = request.user.get_username()
                m.statut = 'traite'
                m.save()
                log_evenement('reponse_message',
                              f"Réponse envoyée à {email_dest} (message #{m.pk})",
                              request=request, objet=m)
                messages.success(request, f"Réponse envoyée à {email_dest}.")
            return redirect('administration:message_detail', pk=m.pk)
        elif action == 'traite':
            m.statut = 'traite'; m.save(update_fields=['statut'])
            messages.success(request, "Message marqué comme traité.")
            return redirect('administration:messagerie')
        elif action == 'rouvrir':
            m.statut = 'lu'; m.save(update_fields=['statut'])
            return redirect('administration:message_detail', pk=m.pk)
        elif action == 'supprimer':
            m.delete()
            messages.success(request, "Message supprimé.")
            return redirect('administration:messagerie')

    # Marque comme lu à la première ouverture
    if m.statut == 'nouveau':
        m.statut = 'lu'
        m.save(update_fields=['statut'])
    return render(request, 'administration/message_detail.html', {'m': m})


@staff_required
def messagerie_nouveau(request):
    """Composer un message sortant vers un contact de loge."""
    from temple_project.apps.loges.models import Loge
    from temple_project.apps.reservations.models import MessageContact

    loges = Loge.objects.filter(email__gt='').order_by('nom')

    if request.method == 'POST':
        nom_dest   = request.POST.get('nom_dest', '').strip()
        email_dest = request.POST.get('email_dest', '').strip()
        sujet      = request.POST.get('sujet', '').strip()
        corps      = request.POST.get('corps', '').strip()

        if not email_dest or not corps:
            messages.error(request, "L'adresse email et le message sont obligatoires.")
        else:
            send_mail_kellermann(
                subject=sujet or "Message — Temples Kellermann",
                message=corps,
                recipient_list=[email_dest],
            )
            MessageContact.objects.create(
                nom=nom_dest or email_dest,
                email=email_dest,
                sujet=sujet,
                message=corps,
                statut='traite',
                reponse=corps,
                date_reponse=timezone.now(),
                repondu_par=request.user.get_username(),
                emis=True,
            )
            log_evenement('message_emis',
                          f"Message émis vers {email_dest}",
                          request=request)
            messages.success(request, f"Message envoyé à {email_dest}.")
            return redirect('administration:messagerie')

    return render(request, 'administration/messagerie_nouveau.html', {'loges': loges})


@staff_required
def rattachement_salles(request):
    """Rattache manuellement à une loge les réservations de salle sans loge que
    l'auto-rattachement (par nom d'organisation) n'a pas su relier. En un clic,
    par organisation (toutes les réservations d'un même nom) ou à l'unité."""
    from collections import OrderedDict
    from temple_project.apps.reservations.signals import match_loge_par_organisation

    if request.method == 'POST':
        loge = Loge.objects.filter(pk=request.POST.get('loge') or 0).first()
        resa_id = request.POST.get('resa_id')
        org     = request.POST.get('organisation')
        if not loge:
            messages.error(request, "Sélectionnez une loge avant de rattacher.")
        elif resa_id:
            n = ReservationSalle.objects.filter(pk=resa_id, loge__isnull=True).update(loge=loge)
            if n:
                log_evenement('rattachement_salle',
                    f"Réservation salle #{resa_id} rattachée à « {loge.nom} »",
                    request=request, objet=loge)
                messages.success(request, f"Réservation rattachée à « {loge.nom} ».")
        elif org is not None:
            n = ReservationSalle.objects.filter(loge__isnull=True, organisation=org).update(loge=loge)
            log_evenement('rattachement_salle',
                f"{n} réservation(s) « {org} » rattachée(s) à « {loge.nom} »",
                request=request, objet=loge)
            messages.success(request, f"{n} réservation(s) « {org or '—'} » rattachée(s) à « {loge.nom} ».")
        return redirect('administration:rattachement_salles')

    orphelines = (ReservationSalle.objects.filter(loge__isnull=True)
                  .select_related('salle').order_by('organisation', 'date'))
    groupes, isolees = OrderedDict(), []
    for r in orphelines:
        key = (r.organisation or '').strip()
        if key:
            g = groupes.get(key)
            if not g:
                g = {'organisation': key, 'count': 0, 'exemples': [],
                     'suggestion': match_loge_par_organisation(key)}
                groupes[key] = g
            g['count'] += 1
            if len(g['exemples']) < 4:
                g['exemples'].append(r)
        else:
            isolees.append(r)

    return render(request, 'administration/rattachement_salles.html', {
        'groupes': list(groupes.values()), 'isolees': isolees,
        'loges': Loge.objects.order_by('nom'), 'total': orphelines.count(),
    })


@staff_required
def audit_export_excel(request):
    """Export Excel d'audit (à transmettre par mail) : tenues orphelines,
    doublons le même jour, loges sans contact, loges sans récurrence."""
    from collections import defaultdict
    from django.db.models import Q, Count
    from openpyxl.utils import get_column_letter

    JF = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']
    hf = Font(bold=True, color="FFFFFF")
    hfill = PatternFill("solid", fgColor="0F2137")
    ctr = Alignment(horizontal="center", vertical="center", wrap_text=True)

    wb = openpyxl.Workbook()

    def remplir(ws, headers, rows, widths):
        for c, h in enumerate(headers, 1):
            cell = ws.cell(1, c, h)
            cell.font = hf; cell.fill = hfill; cell.alignment = ctr
        for r, row in enumerate(rows, 2):
            for c, v in enumerate(row, 1):
                ws.cell(r, c, v)
        ws.freeze_panes = "A2"
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    # 1) Tenues orphelines (sans loge)
    orph = Reservation.objects.filter(loge__isnull=True).select_related('temple').order_by('date', 'heure_debut')
    rows1 = [[
        t.date.strftime('%d/%m/%Y'), JF[t.date.weekday()],
        str(t.temple), t.heure_debut.strftime('%H:%M'), t.heure_fin.strftime('%H:%M'),
        t.get_type_reservation_display(), t.get_statut_display(),
        t.nom_demandeur or '', (t.commentaire or '')[:250],
    ] for t in orph]
    ws1 = wb.active; ws1.title = "Tenues orphelines"
    remplir(ws1, ["Date", "Jour", "Temple", "Début", "Fin", "Type", "Statut",
                  "Demandeur", "Commentaire"], rows1, [12, 11, 18, 8, 8, 16, 12, 22, 40])

    # 2) Doublons le même jour (tenues qui se chevauchent)
    parjour = defaultdict(list)
    for t in Reservation.objects.filter(
        loge__isnull=False, statut__in=['validee', 'attente']
    ).select_related('loge', 'temple'):
        parjour[(t.loge_id, t.date)].append(t)
    rows2 = []
    for (lid, d), items in parjour.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x.heure_debut)
        overlap = any(
            items[i].heure_debut < items[j].heure_fin and items[i].heure_fin > items[j].heure_debut
            for i in range(len(items)) for j in range(i + 1, len(items))
        )
        if overlap:
            lg = items[0].loge
            detail = ' ; '.join(f"{x.temple} {x.heure_debut:%H:%M}-{x.heure_fin:%H:%M}" for x in items)
            rows2.append([lg.abreviation, lg.nom, d.strftime('%d/%m/%Y'), JF[d.weekday()], len(items), detail])
    rows2.sort(key=lambda r: (r[0], r[2]))
    ws2 = wb.create_sheet("Doublons meme jour")
    remplir(ws2, ["Abrév.", "Loge", "Date", "Jour", "Nb tenues", "Détail (temple heure)"],
            rows2, [10, 34, 12, 11, 10, 55])

    actives = Loge.objects.exclude(statut='inactive')

    # 3) Loges sans contact
    sans_contact = actives.filter(
        Q(email='') | Q(email__isnull=True)
    ).filter(telephone='').filter(nom_contact='').select_related('obedience').order_by('nom')
    rows3 = [[l.abreviation, l.nom, l.get_statut_display(),
              l.obedience.nom if l.obedience else ''] for l in sans_contact]
    ws3 = wb.create_sheet("Loges sans contact")
    remplir(ws3, ["Abrév.", "Loge", "Statut", "Obédience"], rows3, [10, 34, 16, 16])

    # 4) Loges sans règle de récurrence
    sans_regle = actives.annotate(
        nr=Count('regles', filter=Q(regles__actif=True))).filter(nr=0).order_by('nom')
    rows4 = [[l.abreviation, l.nom, l.get_statut_display()] for l in sans_regle]
    ws4 = wb.create_sheet("Loges sans recurrence")
    remplir(ws4, ["Abrév.", "Loge", "Statut"], rows4, [10, 34, 16])

    # 5) Capacité / créneaux disponibles
    annee = date.today().year if date.today().month >= 9 else date.today().year - 1
    cap = _audit_capacite(annee)
    h = cap['homes']; cal = cap['calendrier']
    rows5 = [
        [f"Saison {annee}/{annee+1} — 1er sept. au 30 juin (hors juillet & août)", "", "", ""],
        ["HOMES RÉCURRENTS DU SOIR (temple x jour lun-sam x position 1-4)", "", "", ""],
        ["", "Total", "Occupés", "Libres"],
        ["Lun-Sam", h['total'], h['occ'], h['libres']],
        ["Lun-Ven (cœur)", h['total_lv'], h['occ_lv'], h['libres_lv']],
        ["", "", "", ""],
        ["Par temple (lun-sam)", "Total", "Occupés", "Libres"],
    ]
    for pt in h['par_temple']:
        rows5.append([pt['temple'], pt['total'], pt['occ'], pt['libres']])
    rows5.append(["", "", "", ""])
    rows5.append(["Créneaux-soir LIBRES par jour", "", "", ""])
    for j, v in h['libres_par_jour'].items():
        rows5.append([j, v, "", ""])
    rows5.append(["", "", "", ""])
    rows5.append([f"OCCUPATION CALENDAIRE DU SOIR ({cal['dates_par_temple']} soirées éligibles/temple)", "", "", ""])
    rows5.append(["Temple", "Soirées", "Occupées", "Libres"])
    for c in cal['par_temple']:
        rows5.append([c['temple'], c['dates'], c['occ'], f"{c['libres']} ({100-c['taux']:.0f}% libre)"])
    rows5.append(["GLOBAL", cal['total_dates'], cal['total_occ'], f"{cal['total_libres']} ({100-cal['taux']:.0f}% libre)"])
    we = cap['weekend']
    rows5.append(["", "", "", ""])
    rows5.append(["WEEK-END MATIN & APRÈS-MIDI (samedi + dimanche)", "", "", ""])
    rows5.append([f"Homes récurrents (temple x jour x partie x pos 1-4)", we['homes']['total'],
                  we['homes']['occ'], we['homes']['libres']])
    rows5.append(["Par case", "Total", "Occupés", "Libres"])
    for cs in we['homes']['par_case']:
        rows5.append([f"{cs['jour']} {cs['partie']}", cs['total'], cs['occ'], cs['libres']])
    rows5.append(["Occupation calendaire week-end", "Créneaux", "Occupés", "Libres"])
    for cs in we['calendrier']['par_case']:
        rows5.append([f"{cs['jour']} {cs['partie']}", cs['dates'], cs['occ'],
                      f"{cs['libres']} ({100-cs['taux']:.0f}% libre)"])
    ws5 = wb.create_sheet("Capacite creneaux")
    remplir(ws5, ["Indicateur", "Total", "Occupés", "Libres"], rows5, [52, 12, 12, 20])

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Kellermann_Audit_{date.today():%Y%m%d}.xlsx"'
    wb.save(response)
    return response


# ── Import Excel ──────────────────────────────────────────────────────────────

@staff_required
def import_excel(request):
    errors = []
    stats  = None
    analyse = None
    if request.method == 'POST' and request.FILES.get('fichier'):
        try:
            wb = openpyxl.load_workbook(request.FILES['fichier'], data_only=True)
            if 'confirmer' in request.POST:
                stats, errors = _importer_donnees(wb)
                if not errors:
                    messages.success(request, (
                        f"Import réussi — Loges : {stats['loges']} nouvelle(s), {stats.get('loges_maj', 0)} mise(s) à jour · "
                        f"Règles : {stats['regles']} nouvelle(s), {stats.get('regles_maj', 0)} mise(s) à jour · "
                        f"Réservations ponctuelles : {stats.get('ponctuelles', 0)}."))
                    log_evenement('import_excel',
                        f"Import Excel : loges {stats['loges']}+{stats.get('loges_maj', 0)}maj, "
                        f"règles {stats['regles']}+{stats.get('regles_maj', 0)}maj, "
                        f"ponctuelles {stats.get('ponctuelles', 0)}",
                        request=request, objet_type='systeme')
                    return redirect('administration:tableau_de_bord')
            else:
                analyse = _analyser_import(wb)
        except Exception as e:
            errors.append(f"Erreur : {e}")
    return render(request, 'administration/import_excel.html', {'errors': errors, 'stats': stats, 'analyse': analyse})


# ── Template Excel ────────────────────────────────────────────────────────────

def _style_header(ws, row, cols, hf, hfill, ctr, thin):
    for col, h in enumerate(cols, 1):
        c = ws.cell(row=row, column=col, value=h)
        c.font = hf; c.fill = hfill; c.alignment = ctr; c.border = thin

def _style_row(ws, row, vals, thin, ctr, fill=None):
    for ci, v in enumerate(vals, 1):
        c = ws.cell(row=row, column=ci, value=v)
        c.border = thin; c.alignment = ctr
        if fill: c.fill = fill

@staff_required
def telecharger_template_excel(request):
    """Template vierge avec exemples, listes déroulantes et onglet Référence."""
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    hf    = Font(bold=True, color="FFFFFF", size=11)
    hfill = PatternFill("solid", fgColor="0F2137")
    ex    = PatternFill("solid", fgColor="EFF6FF")   # ligne exemple
    ctr   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin  = Border(left=Side(style='thin'), right=Side(style='thin'),
                   top=Side(style='thin'), bottom=Side(style='thin'))

    # ── Onglet RÉFÉRENCE ──────────────────────────────────────────────────────
    ws_ref = wb.active
    ws_ref.title = "RÉFÉRENCE"
    _style_header(ws_ref, 1, ["Temples","Obédiences","Types loge","Rites","Jours","N° semaine","Mois (n°)","Mois (nom)"], hf, hfill, ctr, thin)
    ref_data = [
        ("Lafayette",  "GODF",   "loge",       "reaa", "Lundi",    1, 1, "Janvier"),
        ("Égalité",    "GLdF",   "haut_grade", "rer",  "Mardi",    2, 2, "Février"),
        ("Fraternité", "GLNF",   "",           "rf",   "Mercredi", 3, 3, "Mars"),
        ("Liberté",    "GLAMF",  "",           "rem",  "Jeudi",    4, 4, "Avril"),
        ("",           "GODF-RF","",           "dh",   "Vendredi",-1, 5, "Mai"),
        ("",           "",       "",           "mem",  "Samedi",   "", 6, "Juin"),
        ("",           "",       "",           "autre","Dimanche", "", 7, "Juillet"),
        ("",           "",       "",           "",     "",         "", 8, "Août"),
        ("",           "",       "",           "",     "",         "", 9, "Septembre"),
        ("",           "",       "",           "",     "",         "",10, "Octobre"),
        ("",           "",       "",           "",     "",         "",11, "Novembre"),
        ("",           "",       "",           "",     "",         "",12, "Décembre"),
    ]
    for ri, row in enumerate(ref_data, 2):
        _style_row(ws_ref, ri, row, thin, ctr)
    ws_ref.cell(row=14, column=1, value="N° semaine : 1=1re, 2=2e, 3=3e, 4=4e, -1=Dernière")
    ws_ref.cell(row=15, column=4, value="Rites : reaa, rer, rf, rem, dh, mem, autre (laisser vide si inconnu)")
    for col, w in zip(['A','B','C','D','E','F','G','H'], [14,12,12,8,12,12,10,12]):
        ws_ref.column_dimensions[col].width = w
    ws_ref.freeze_panes = "A2"

    # ── Onglet LOGES ─────────────────────────────────────────────────────────
    ws_l = wb.create_sheet("LOGES")
    headers_l = ["Abréviation *","Nom complet *","Obédience *","Type *","Rite","Email","Effectif total","Moy. agapes","Nom du contact","Téléphone","Association"]
    _style_header(ws_l, 1, headers_l, hf, hfill, ctr, thin)
    # Lignes exemple
    _style_row(ws_l, 2, ["3P","Les 3 Piliers","GODF","loge","reaa","contact@loge.fr",45,30,"Jean Dupont","06 12 34 56 78","Les Amis des 3 Piliers"], thin, ctr, ex)
    _style_row(ws_l, 3, ["14GO","14/Consistoire GODF","GODF","haut_grade","rf","",20,0,"","","P12 - Consistoire"], thin, ctr, ex)
    # Validations
    dv_obe  = DataValidation(type="list", formula1="RÉFÉRENCE!$B$2:$B$6", allow_blank=True,  showDropDown=False)
    dv_type = DataValidation(type="list", formula1='"loge,haut_grade"',   allow_blank=False, showDropDown=False)
    dv_rite = DataValidation(type="list", formula1="RÉFÉRENCE!$D$2:$D$8", allow_blank=True,  showDropDown=False)
    ws_l.add_data_validation(dv_obe);  dv_obe.sqref  = "C2:C500"
    ws_l.add_data_validation(dv_type); dv_type.sqref = "D2:D500"
    ws_l.add_data_validation(dv_rite); dv_rite.sqref = "E2:E500"
    for col, w in zip(['A','B','C','D','E','F','G','H','I','J','K'], [12,38,12,12,8,28,14,12,22,16,26]):
        ws_l.column_dimensions[col].width = w
    ws_l.freeze_panes = "A2"
    ws_l.row_dimensions[1].height = 30

    # ── Onglet RÈGLES RÉCURRENCE ─────────────────────────────────────────────
    ws_r = wb.create_sheet("RÈGLES RÉCURRENCE")
    headers_r = ["Abréviation *","Nom complet *","Obédience *","Type *",
                 "Temple *","Jour *","N° semaine *","Heure début","Heure fin",
                 "Mois actifs (ex: 9,10,11,12,1,2,3,4,5,6)"]
    _style_header(ws_r, 1, headers_r, hf, hfill, ctr, thin)
    _style_row(ws_r, 2, ["3P","Les 3 Piliers","GODF","loge","Lafayette","Dimanche",2,"19:30","22:30","9,10,11,12,1,2,3,4,5,6"], thin, ctr, ex)
    _style_row(ws_r, 3, ["14GO","14/Consistoire","GODF","haut_grade","Égalité","Lundi",1,"14:00","17:00","5,6,9,10"], thin, ctr, ex)
    # Validations
    dv_t = DataValidation(type="list", formula1="RÉFÉRENCE!$A$2:$A$5", allow_blank=False, showDropDown=False)
    dv_j = DataValidation(type="list", formula1="RÉFÉRENCE!$D$2:$D$8", allow_blank=False, showDropDown=False)
    dv_s = DataValidation(type="list", formula1="RÉFÉRENCE!$E$2:$E$6", allow_blank=False, showDropDown=False)
    ws_r.add_data_validation(dv_t); dv_t.sqref = "E2:E500"
    ws_r.add_data_validation(dv_j); dv_j.sqref = "F2:F500"
    ws_r.add_data_validation(dv_s); dv_s.sqref = "G2:G500"
    for col, w in zip(range(1, 11), [12,38,12,12,14,12,12,12,12,38]):
        ws_r.column_dimensions[get_column_letter(col)].width = w
    ws_r.freeze_panes = "A2"
    ws_r.row_dimensions[1].height = 30

    # ── Onglet DATES PONCTUELLES ───────────────────────────────────────────────
    ws_p = wb.create_sheet("DATES PONCTUELLES")
    headers_p = ["Abréviation *","Nom complet *","Date * (AAAA-MM-JJ)","Heure début","Heure fin",
                 "Temple / Salle *","Type (temple/salle_reunion/cabinet_reflexion/banquet)","Objet / Remarque"]
    _style_header(ws_p, 1, headers_p, hf, hfill, ctr, thin)
    _style_row(ws_p, 2, ["3P","Les 3 Piliers","2026-11-14","09:00","17:00","Lafayette","temple","Tenue exceptionnelle"], thin, ctr, ex)
    _style_row(ws_p, 3, ["3P","Les 3 Piliers","2026-12-06","19:00","22:30","Oie et le Grill","banquet","Banquet d'ordre"], thin, ctr, ex)
    _style_row(ws_p, 4, ["14GO","14/Consistoire","2026-10-18","14:00","17:00","Salle James Anderson","salle_reunion","Réunion de bureau"], thin, ctr, ex)
    for col, w in zip(range(1, 9), [12,34,20,12,12,26,44,34]):
        ws_p.column_dimensions[get_column_letter(col)].width = w
    ws_p.freeze_panes = "A2"
    ws_p.row_dimensions[1].height = 30

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="Kellermann_Import_Template.xlsx"'
    wb.save(response)
    return response


@staff_required
def telecharger_export_excel(request):
    """Export des données existantes (loges + règles) au même format que le template."""
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    hf    = Font(bold=True, color="FFFFFF", size=11)
    hfill = PatternFill("solid", fgColor="0F2137")
    alt   = PatternFill("solid", fgColor="F8FAFC")
    ctr   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin  = Border(left=Side(style='thin'), right=Side(style='thin'),
                   top=Side(style='thin'), bottom=Side(style='thin'))

    # ── Loges ────────────────────────────────────────────────────────────────
    ws_l = wb.active
    ws_l.title = "LOGES"
    headers_l = ["Abréviation","Nom complet","Obédience","Type","Rite","Email","Effectif total","Moy. agapes","Nom du contact","Téléphone","Association"]
    _style_header(ws_l, 1, headers_l, hf, hfill, ctr, thin)
    for ri, loge in enumerate(Loge.objects.select_related('obedience').order_by('nom'), 2):
        fill = None if ri % 2 == 0 else alt
        _style_row(ws_l, ri, [
            loge.abreviation, loge.nom,
            loge.obedience.nom if loge.obedience else "",
            loge.type_loge, loge.rite or "",
            loge.email or "",
            loge.effectif_total or "", loge.effectif_moyen_agapes or "",
            loge.nom_contact or "", loge.telephone or "", loge.association or "",
        ], thin, ctr, fill)
    for col, w in zip(['A','B','C','D','E','F','G','H','I','J','K'], [12,38,12,12,8,28,14,12,22,16,26]):
        ws_l.column_dimensions[col].width = w
    ws_l.freeze_panes = "A2"

    # ── Règles ───────────────────────────────────────────────────────────────
    ws_r = wb.create_sheet("RÈGLES RÉCURRENCE")
    headers_r = ["Abréviation","Nom complet","Obédience","Type",
                 "Temple","Jour","N° semaine","Heure début","Heure fin","Mois actifs"]
    _style_header(ws_r, 1, headers_r, hf, hfill, ctr, thin)
    JOURS = dict(RegleRecurrence.JOUR_CHOICES)
    for ri, reg in enumerate(RegleRecurrence.objects.select_related('loge','loge__obedience','temple').order_by('loge__nom'), 2):
        fill = None if ri % 2 == 0 else alt
        mois_str = ",".join(str(m) for m in reg.mois_actifs) if reg.mois_actifs else ""
        _style_row(ws_r, ri, [
            reg.loge.abreviation, reg.loge.nom,
            reg.loge.obedience.nom if reg.loge.obedience else "",
            reg.loge.type_loge,
            reg.temple.get_nom_display().replace("Temple ", ""),
            JOURS.get(reg.jour_semaine, ""),
            reg.numero_semaine,
            reg.heure_debut.strftime("%H:%M"),
            reg.heure_fin.strftime("%H:%M"),
            mois_str,
        ], thin, ctr, fill)
    for col, w in zip(range(1, 11), [12,38,12,12,14,12,12,12,12,30]):
        ws_r.column_dimensions[get_column_letter(col)].width = w
    ws_r.freeze_panes = "A2"

    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="Kellermann_Export_{date.today():%Y%m%d}.xlsx"'
    wb.save(response)
    return response


# ── Génération annuelle ───────────────────────────────────────────────────────

@staff_required
def generer_reservations_annuelles(request):
    if request.method == 'POST':
        annee = int(request.POST.get('annee', date.today().year + 1))
        regles = RegleRecurrence.objects.filter(actif=True).select_related('loge', 'temple')
        created = 0
        for regle in regles:
            for d in _calculer_dates_regle(regle, annee):
                if d.month in [7, 8]:
                    continue
                if not Reservation.objects.filter(loge=regle.loge, date=d, regle_source=regle).exists():
                    Reservation.objects.create(
                        loge=regle.loge, temple=regle.temple, date=d,
                        heure_debut=regle.heure_debut, heure_fin=regle.heure_fin,
                        type_reservation='reguliere', statut='validee',
                        nom_demandeur='Generation automatique',
                        email_demandeur=regle.loge.email or settings.DEFAULT_FROM_EMAIL,
                        regle_source=regle,
                    )
                    created += 1
        messages.success(request, f"{created} réservations générées pour {annee}.")
    return redirect('administration:tableau_de_bord')


# ── Reset / Nettoyage calendrier ─────────────────────────────────────────────

@staff_required
def reset_calendrier(request):
    today = date.today()
    annees = list(range(today.year - 2, today.year + 3))

    # Compteurs pour la prévisualisation
    def _compter(annee, loge_id, temple_id):
        qs_auto = Reservation.objects.filter(regle_source__isnull=False, date__year=annee)
        qs_tout = Reservation.objects.filter(date__year=annee)
        qs_regles = RegleRecurrence.objects.all()
        if loge_id:
            qs_auto  = qs_auto.filter(loge_id=loge_id)
            qs_tout  = qs_tout.filter(loge_id=loge_id)
            qs_regles = qs_regles.filter(loge_id=loge_id)
        if temple_id:
            qs_auto  = qs_auto.filter(temple_id=temple_id)
            qs_tout  = qs_tout.filter(temple_id=temple_id)
            qs_regles = qs_regles.filter(temple_id=temple_id)
        return {'auto': qs_auto.count(), 'tout': qs_tout.count(), 'regles': qs_regles.count()}

    if request.method == 'POST':
        if not request.POST.get('confirmer'):
            messages.error(request, "Cochez la case de confirmation pour valider.")
            return redirect('administration:reset_calendrier')

        action    = request.POST.get('action')
        annee     = request.POST.get('annee')
        loge_id   = request.POST.get('loge') or None
        temple_id = request.POST.get('temple') or None

        nb = 0
        if action == 'auto':
            # Supprimer réservations auto-générées pour l'année
            qs = Reservation.objects.filter(regle_source__isnull=False, date__year=int(annee))
            if loge_id:   qs = qs.filter(loge_id=loge_id)
            if temple_id: qs = qs.filter(temple_id=temple_id)
            nb, _ = qs.delete()
            messages.success(request, f"{nb} réservation(s) automatique(s) supprimée(s) pour {annee}.")

        elif action == 'tout':
            # Supprimer TOUTES les réservations temple pour l'année
            qs = Reservation.objects.filter(date__year=int(annee))
            if loge_id:   qs = qs.filter(loge_id=loge_id)
            if temple_id: qs = qs.filter(temple_id=temple_id)
            nb, _ = qs.delete()
            messages.warning(request, f"{nb} réservation(s) supprimée(s) pour {annee} (régulières + exceptionnelles).")

        elif action == 'regles':
            # Supprimer les règles de récurrence (+ réservations liées en cascade si souhaité)
            qs = RegleRecurrence.objects.all()
            if loge_id:   qs = qs.filter(loge_id=loge_id)
            if temple_id: qs = qs.filter(temple_id=temple_id)
            nb, _ = qs.delete()
            messages.warning(request, f"{nb} règle(s) de récurrence supprimée(s).")

        elif action == 'tout_absolu':
            # Tout supprimer : règles + réservations sans filtre année
            qs_r = Reservation.objects.all()
            qs_reg = RegleRecurrence.objects.all()
            if loge_id:
                qs_r   = qs_r.filter(loge_id=loge_id)
                qs_reg = qs_reg.filter(loge_id=loge_id)
            if temple_id:
                qs_r   = qs_r.filter(temple_id=temple_id)
                qs_reg = qs_reg.filter(temple_id=temple_id)
            nb_r, _ = qs_r.delete()
            nb_reg, _ = qs_reg.delete()
            messages.error(request, f"Nettoyage complet : {nb_reg} règle(s) et {nb_r} réservation(s) supprimée(s).")

        return redirect('administration:tableau_de_bord')

    # GET — afficher les compteurs
    annee_sel  = int(request.GET.get('annee', today.year))
    loge_id    = request.GET.get('loge') or None
    temple_id  = request.GET.get('temple') or None
    compteurs  = _compter(annee_sel, loge_id, temple_id)

    return render(request, 'administration/reset_calendrier.html', {
        'annees'   : annees,
        'annee_sel': annee_sel,
        'loges'    : Loge.objects.filter(actif=True).order_by('nom'),
        'temples'  : Temple.objects.all(),
        'loge_id'  : loge_id,
        'temple_id': temple_id,
        'compteurs': compteurs,
    })


# ── Gestion saison ────────────────────────────────────────────────────────────

_JOURS_FR = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']


def _dates_saison(regle, annee):
    """
    Retourne toutes les dates de la règle dans la saison annee → annee+1
    (01/09/annee → 30/06/annee+1), en respectant date_debut/date_fin de la règle.
    """
    debut_saison = date(annee, 9, 1)
    fin_saison   = date(annee + 1, 6, 30)
    dates = []
    # Sep–Déc de l'année annee
    for d in _calculer_dates_regle(regle, annee):
        if d >= debut_saison:
            dates.append(d)
    # Jan–Jun de l'année annee+1
    for d in _calculer_dates_regle(regle, annee + 1):
        if d <= fin_saison:
            dates.append(d)
    # Filtre dates_debut/fin de la règle + dates exclues (déplacées/annulées)
    exclues = set(regle.dates_exclues or [])
    return [
        d for d in dates
        if d.isoformat() not in exclues
        and not (regle.date_fin and d > regle.date_fin)
        and not (regle.date_debut and d < regle.date_debut)
    ]


def _dry_run_saison(annee):
    """
    Simule la génération d'une saison sans aucune écriture en base.
    Couvre 01/09/annee → 30/06/annee+1.
    Retourne une liste de dicts triée par date :
      statut  'ok'          → sera créée (nouvelle)
              'existe_deja' → réservation auto déjà présente, sera remplacée
              'conflit'     → conflit avec une réservation manuelle, sera ignorée
    """
    regles = RegleRecurrence.objects.filter(actif=True).select_related('loge', 'temple')
    lignes = []
    for regle in regles:
        for d in _dates_saison(regle, annee):
            cle = f"{regle.pk}:{d.isoformat()}"

            # Conflit avec réservation NON-auto sur le même créneau ?
            conflit_qs = Reservation.objects.filter(
                temple=regle.temple,
                date=d,
                statut__in=['validee', 'attente'],
                heure_debut__lt=regle.heure_fin,
                heure_fin__gt=regle.heure_debut,
            ).exclude(regle_source=regle).select_related('loge')

            if conflit_qs.exists():
                c = conflit_qs.first()
                statut = 'conflit'
                conflict_detail = (
                    f"{c.loge.nom if c.loge else c.nom_demandeur} "
                    f"({c.get_statut_display()}, "
                    f"{c.heure_debut:%H:%M}–{c.heure_fin:%H:%M})"
                )
            elif Reservation.objects.filter(regle_source=regle, date=d).exists():
                statut = 'existe_deja'
                conflict_detail = ''
            else:
                statut = 'ok'
                conflict_detail = ''

            lignes.append({
                'regle_id':       regle.pk,
                'regle_label':    str(regle),
                'loge':           regle.loge,
                'temple':         regle.temple,
                'date':           d,
                'jour':           _JOURS_FR[d.weekday()],
                'heure_debut':    regle.heure_debut,
                'heure_fin':      regle.heure_fin,
                'statut':         statut,
                'conflict_detail': conflict_detail,
                'cle':            cle,
            })

    lignes.sort(key=lambda x: x['date'])
    return lignes


@staff_required
def gestion_saison(request):
    # Statistiques par saison
    current_year = date.today().year
    saisons = []
    for annee in range(current_year - 2, current_year + 3):
        saison_debut = date(annee, 9, 1)
        saison_fin = date(annee + 1, 6, 30)

        auto = Reservation.objects.filter(
            regle_source__isnull=False,
            date__gte=saison_debut,
            date__lte=saison_fin
        ).count()

        manuel = Reservation.objects.filter(
            regle_source__isnull=True,
            date__gte=saison_debut,
            date__lte=saison_fin
        ).count()

        saisons.append({
            'annee': annee,
            'auto': auto,
            'manuel': manuel,
            'total': auto + manuel
        })

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'supprimer_saison':
            annee = int(request.POST.get('annee'))
            saison_debut = date(annee, 9, 1)
            saison_fin = date(annee + 1, 6, 30)

            # Supprimer UNIQUEMENT les réservations automatiques
            deleted = Reservation.objects.filter(
                regle_source__isnull=False,
                date__gte=saison_debut,
                date__lte=saison_fin
            ).delete()[0]

            messages.success(request, f"Saison {annee}-{annee+1} : {deleted} réservations automatiques supprimées.")
            return redirect('administration:gestion_saison')

        elif action == 'generer_saison':
            annee = int(request.POST.get('annee_cible'))

            # Utiliser la fonction de régénération intelligente existante
            regles = RegleRecurrence.objects.filter(actif=True).select_related('loge', 'temple')
            cree = conflit = 0

            for regle in regles:
                for d in _calculer_dates_regle(regle, annee):
                    if d.month in [7, 8]:  # Éviter juillet-août
                        continue
                    if regle.date_fin and d > regle.date_fin:
                        continue
                    if regle.date_debut and d < regle.date_debut:
                        continue

                    # Supprimer les anciennes réservations automatiques pour cette règle/date
                    Reservation.objects.filter(regle_source=regle, date=d).delete()

                    # Vérifier conflits avec réservations manuelles
                    if Reservation.objects.filter(
                        temple=regle.temple, date=d, statut__in=['validee','attente'],
                        heure_debut__lt=regle.heure_fin, heure_fin__gt=regle.heure_debut
                    ).exclude(regle_source=regle).exists():
                        conflit += 1
                        continue

                    # Créer la nouvelle réservation
                    Reservation.objects.create(
                        loge=regle.loge, temple=regle.temple, date=d,
                        heure_debut=regle.heure_debut, heure_fin=regle.heure_fin,
                        type_reservation='reguliere', statut='validee',
                        nom_demandeur='Generation automatique',
                        email_demandeur=regle.loge.email or settings.DEFAULT_FROM_EMAIL,
                        regle_source=regle,
                    )
                    cree += 1

            if conflit:
                messages.warning(request, f"Saison {annee} : {cree} tenues créées, {conflit} conflits ignorés.")
            else:
                messages.success(request, f"Saison {annee} : {cree} tenues créées.")
            return redirect('administration:gestion_saison')

        elif action == 'reset_complet':
            confirmation = request.POST.get('confirmation', '').strip()
            if confirmation != 'CONFIRMER':
                messages.error(request, "Veuillez saisir 'CONFIRMER' pour valider la suppression.")
                return redirect('administration:gestion_saison')

            # Supprimer TOUTES les réservations automatiques
            deleted = Reservation.objects.filter(regle_source__isnull=False).delete()[0]
            messages.success(request, f"Reset complet : {deleted} réservations automatiques supprimées.")
            return redirect('administration:gestion_saison')

        elif action == 'backup':
            return telecharger_backup(request)

        elif action == 'previsualiser_saison':
            annee_cible = int(request.POST.get('annee_cible'))
            lignes_preview = _dry_run_saison(annee_cible)
            nb_ok      = sum(1 for l in lignes_preview if l['statut'] == 'ok')
            nb_existe  = sum(1 for l in lignes_preview if l['statut'] == 'existe_deja')
            nb_conflit = sum(1 for l in lignes_preview if l['statut'] == 'conflit')
            return render(request, 'administration/gestion_saison.html', {
                'saisons':         saisons,
                'current_year':    current_year,
                'annees':          list(range(current_year - 1, current_year + 4)),
                'db_last_modified': _get_db_last_modified(),
                'preview_lignes':  lignes_preview,
                'preview_annee':   annee_cible,
                'preview_nb_ok':   nb_ok,
                'preview_nb_existe': nb_existe,
                'preview_nb_conflit': nb_conflit,
            })

        elif action == 'generer_saison_confirme':
            annee_cible   = int(request.POST.get('annee_cible'))
            selectionnees = set(request.POST.getlist('lignes_selectionnees'))
            appliquer_retours = request.POST.get('appliquer_retours') == '1'
            regles = RegleRecurrence.objects.filter(actif=True).select_related('loge', 'temple')
            cree = conflit = ignore = ignore_retour = 0

            # Pré-charger les lignes de validation marquées 'annuler' pour cette saison
            # Clé : (regle_id, date_iso) → True si la loge a demandé l'annulation
            annulations_loge: set = set()
            if appliquer_retours:
                for ligne in ValidationSaisonLigne.objects.filter(
                    validation__annee=annee_cible,
                    validation__statut__in=['soumise', 'traitee'],
                    avis='annuler',
                ).select_related('regle'):
                    if ligne.regle_id:
                        annulations_loge.add((ligne.regle_id, ligne.date.isoformat()))

            for regle in regles:
                for d in _dates_saison(regle, annee_cible):
                    cle = f"{regle.pk}:{d.isoformat()}"
                    if cle not in selectionnees:
                        ignore += 1
                        continue

                    # Retour loge : annulation demandée → on skip
                    if appliquer_retours and (regle.pk, d.isoformat()) in annulations_loge:
                        ignore_retour += 1
                        continue

                    Reservation.objects.filter(regle_source=regle, date=d).delete()

                    if Reservation.objects.filter(
                        temple=regle.temple, date=d, statut__in=['validee', 'attente'],
                        heure_debut__lt=regle.heure_fin, heure_fin__gt=regle.heure_debut,
                    ).exclude(regle_source=regle).exists():
                        conflit += 1
                        continue

                    Reservation.objects.create(
                        loge=regle.loge, temple=regle.temple, date=d,
                        heure_debut=regle.heure_debut, heure_fin=regle.heure_fin,
                        type_reservation='reguliere', statut='validee',
                        nom_demandeur='Generation automatique',
                        email_demandeur=regle.loge.email or settings.DEFAULT_FROM_EMAIL,
                        regle_source=regle,
                    )
                    cree += 1

            parts = [f"{cree} tenue(s) créée(s)"]
            if ignore:
                parts.append(f"{ignore} ignorée(s) (décochées)")
            if ignore_retour:
                parts.append(f"{ignore_retour} annulée(s) sur demande loge")
            if conflit:
                parts.append(f"{conflit} conflit(s) détecté(s)")
            messages.success(request, f"Saison {annee_cible} : {', '.join(parts)}.")
            return redirect('administration:gestion_saison')

    return render(request, 'administration/gestion_saison.html', {
        'saisons':         saisons,
        'current_year':    current_year,
        'annees':          list(range(current_year - 1, current_year + 4)),
        'db_last_modified': _get_db_last_modified(),
    })


@staff_required
def preview_saison_excel(request):
    """Export Excel du dry-run groupé par loge."""
    from collections import defaultdict
    annee  = int(request.GET.get('annee', date.today().year))
    lignes = _dry_run_saison(annee)

    saison_label  = f"{annee}-{annee + 1}"
    periode_label = f"01/09/{annee} → 30/06/{annee + 1}"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Saison {saison_label}"

    # ── Styles ──────────────────────────────────────────────────────────────────
    navy_fill  = PatternFill("solid", fgColor="0F2137")
    loge_fill  = PatternFill("solid", fgColor="1E3A5F")
    col_fill   = PatternFill("solid", fgColor="E2E8F0")
    total_fill = PatternFill("solid", fgColor="F1F5F9")
    grand_fill = PatternFill("solid", fgColor="0F2137")
    fill_ok      = PatternFill("solid", fgColor="D1FAE5")
    fill_existe  = PatternFill("solid", fgColor="FEF9C3")
    fill_conflit = PatternFill("solid", fgColor="FEE2E2")

    thin  = Border(left=Side(style='thin'), right=Side(style='thin'),
                   top=Side(style='thin'),  bottom=Side(style='thin'))
    ctr   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left  = Alignment(horizontal="left",   vertical="center", wrap_text=True)

    NCOLS = 7  # Date | Jour | Temple | Horaires | Règle | Statut | Détail
    col_widths = [13, 10, 22, 13, 34, 22, 36]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    def _cell(r, c, val='', font=None, fill=None, align=None, border=thin):
        cell = ws.cell(row=r, column=c, value=val)
        if font:   cell.font      = font
        if fill:   cell.fill      = fill
        if align:  cell.alignment = align
        if border: cell.border    = border
        return cell

    def _merge_row(r, val, font, fill, height=18):
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=NCOLS)
        _cell(r, 1, val, font=font, fill=fill, align=ctr)
        for c in range(2, NCOLS + 1):
            ws.cell(row=r, column=c).fill  = fill
            ws.cell(row=r, column=c).border = thin
        ws.row_dimensions[r].height = height

    # ── En-tête document ────────────────────────────────────────────────────────
    row = 1
    _merge_row(row, "TEMPLES KELLERMANN",
               Font(bold=True, size=14, color="C8A84B"), navy_fill, height=26)
    row += 1
    _merge_row(row, f"Prévisualisation saison {saison_label}  ·  {periode_label}",
               Font(bold=True, size=11, color="FFFFFF"), navy_fill, height=20)
    row += 1

    nb_ok      = sum(1 for l in lignes if l['statut'] == 'ok')
    nb_existe  = sum(1 for l in lignes if l['statut'] == 'existe_deja')
    nb_conflit = sum(1 for l in lignes if l['statut'] == 'conflit')
    _merge_row(row, f"✓ {nb_ok} à créer   ·   ↻ {nb_existe} remplace existantes   ·   ⚠ {nb_conflit} conflits ignorés",
               Font(size=9, color="0F2137"), PatternFill("solid", fgColor="F0F9FF"), height=16)
    row += 2  # ligne vide

    # ── Regroupement par loge ───────────────────────────────────────────────────
    groupes: dict = defaultdict(list)
    for l in lignes:
        groupes[l['loge'].nom if l['loge'] else '— Sans loge —'].append(l)
    groupes_tries = sorted(groupes.items(), key=lambda x: x[0])

    COL_HEADERS = ["Date", "Jour", "Temple", "Horaires", "Règle de récurrence", "Statut", "Détail conflit"]
    STATUT_LABELS = {'ok': '✓ À créer', 'existe_deja': '↻ Remplace', 'conflit': '⚠ Conflit'}

    for loge_nom, loge_lignes in groupes_tries:
        nb_loge = len(loge_lignes)

        # En-tête loge
        _merge_row(row, f"  {loge_nom.upper()}  —  {nb_loge} tenue{'s' if nb_loge > 1 else ''}",
                   Font(bold=True, size=10, color="FFFFFF"), loge_fill, height=18)
        row += 1

        # En-têtes colonnes
        for c, h in enumerate(COL_HEADERS, 1):
            _cell(row, c, h,
                  font=Font(bold=True, size=9, color="0F2137"),
                  fill=col_fill, align=ctr)
        ws.row_dimensions[row].height = 15
        row += 1

        # Lignes de données
        loge_lignes_sorted = sorted(loge_lignes, key=lambda x: x['date'])
        for l in loge_lignes_sorted:
            fill = {'ok': fill_ok, 'existe_deja': fill_existe, 'conflit': fill_conflit}[l['statut']]
            font_data = Font(size=9, color="991B1B" if l['statut'] == 'conflit' else "000000")
            vals = [
                l['date'].strftime('%d/%m/%Y'),
                l['jour'],
                str(l['temple']),
                f"{l['heure_debut']:%H:%M}–{l['heure_fin']:%H:%M}",
                l['regle_label'],
                STATUT_LABELS[l['statut']],
                l['conflict_detail'] or '',
            ]
            for c, v in enumerate(vals, 1):
                _cell(row, c, v, font=font_data, fill=fill,
                      align=ctr if c in (1, 2, 4, 6) else left)
            ws.row_dimensions[row].height = 14
            row += 1

        # Total loge
        nb_ok_l      = sum(1 for l in loge_lignes if l['statut'] == 'ok')
        nb_existe_l  = sum(1 for l in loge_lignes if l['statut'] == 'existe_deja')
        nb_conflit_l = sum(1 for l in loge_lignes if l['statut'] == 'conflit')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=NCOLS)
        _cell(row, 1,
              f"Total {loge_nom} : {nb_loge} tenue(s)   "
              f"[✓ {nb_ok_l}  ↻ {nb_existe_l}  ⚠ {nb_conflit_l}]",
              font=Font(bold=True, size=9, color="0F2137"),
              fill=total_fill, align=left)
        for c in range(2, NCOLS + 1):
            ws.cell(row=row, column=c).fill   = total_fill
            ws.cell(row=row, column=c).border = thin
        ws.row_dimensions[row].height = 14
        row += 2  # saut entre loges

    # ── Grand total ─────────────────────────────────────────────────────────────
    _merge_row(row,
               f"TOTAL SAISON {saison_label}  :  {len(lignes)} tenues   "
               f"[✓ {nb_ok} à créer   ↻ {nb_existe} remplace   ⚠ {nb_conflit} conflits]",
               Font(bold=True, size=11, color="C8A84B"), grand_fill, height=22)

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (
        f'attachment; filename="kellermann_saison_{saison_label}.xlsx"')
    wb.save(response)
    return response


@staff_required
def preview_saison_pdf(request):
    """Export PDF du dry-run groupé par loge."""
    from io import BytesIO
    from collections import defaultdict
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Spacer

    annee = int(request.GET.get('annee', date.today().year))
    lignes = _dry_run_saison(annee)

    saison_label  = f"{annee}-{annee + 1}"
    periode_label = f"01/09/{annee} \u2192 30/06/{annee + 1}"

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4),
                            leftMargin=1.5*cm, rightMargin=1.5*cm,
                            topMargin=1.5*cm, bottomMargin=1.5*cm)

    navy        = colors.HexColor('#0F2137')
    gold        = colors.HexColor('#C8A84B')
    loge_color  = colors.HexColor('#1E3A5F')
    col_bg      = colors.HexColor('#E2E8F0')
    total_bg    = colors.HexColor('#DBEAFE')
    fill_ok     = colors.HexColor('#D1FAE5')
    fill_existe = colors.HexColor('#FEF9C3')
    fill_conflit= colors.HexColor('#FEE2E2')
    green_dark  = colors.HexColor('#166534')
    yellow_dark = colors.HexColor('#92400E')
    red_dark    = colors.HexColor('#991B1B')
    grid_color  = colors.HexColor('#CBD5E1')

    nb_ok      = sum(1 for l in lignes if l['statut'] == 'ok')
    nb_existe  = sum(1 for l in lignes if l['statut'] == 'existe_deja')
    nb_conflit = sum(1 for l in lignes if l['statut'] == 'conflit')

    STATUT_LABELS = {'ok': '\u2713 \u00c0 cr\u00e9er', 'existe_deja': '\u21bb Remplace', 'conflit': '\u26a0 Conflit'}
    COL_HEADERS   = ["Date", "Jour", "Temple", "Horaires", "R\u00e8gle de r\u00e9currence", "Statut", "D\u00e9tail conflit"]

    # Columns: Date | Jour | Temple | Horaires | Règle | Statut | Conflit
    col_widths = [2.2*cm, 1.5*cm, 6.2*cm, 2.4*cm, 7.2*cm, 2.5*cm, 4.2*cm]
    NCOLS      = len(col_widths)
    total_w    = sum(col_widths)

    story = []

    # ── En-tête document ────────────────────────────────────────────────────────
    header_data = [
        ["TEMPLES KELLERMANN"],
        [f"Pr\u00e9visualisation saison {saison_label}  \u00b7  {periode_label}"],
        [f"\u2713 {nb_ok} \u00e0 cr\u00e9er   \u00b7   \u21bb {nb_existe} remplace existantes   \u00b7   \u26a0 {nb_conflit} conflits ignor\u00e9s"],
    ]
    header_table = Table(header_data, colWidths=[total_w])
    header_table.setStyle(TableStyle([
        ('BACKGROUND',   (0,0), (-1,0), navy),
        ('TEXTCOLOR',    (0,0), (-1,0), gold),
        ('FONTNAME',     (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE',     (0,0), (-1,0), 16),
        ('BACKGROUND',   (0,1), (-1,1), navy),
        ('TEXTCOLOR',    (0,1), (-1,1), colors.white),
        ('FONTNAME',     (0,1), (-1,1), 'Helvetica-Bold'),
        ('FONTSIZE',     (0,1), (-1,1), 11),
        ('BACKGROUND',   (0,2), (-1,2), colors.HexColor('#EFF6FF')),
        ('TEXTCOLOR',    (0,2), (-1,2), navy),
        ('FONTSIZE',     (0,2), (-1,2), 9),
        ('ALIGN',        (0,0), (-1,-1), 'CENTER'),
        ('VALIGN',       (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING',   (0,0), (-1,0), 6),
        ('BOTTOMPADDING',(0,0), (-1,0), 6),
        ('TOPPADDING',   (0,1), (-1,1), 4),
        ('BOTTOMPADDING',(0,1), (-1,1), 4),
        ('TOPPADDING',   (0,2), (-1,2), 3),
        ('BOTTOMPADDING',(0,2), (-1,2), 3),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 0.3*cm))

    # ── Regroupement par loge ───────────────────────────────────────────────────
    groupes: dict = defaultdict(list)
    for l in lignes:
        groupes[l['loge'].nom if l['loge'] else '\u2014 Sans loge \u2014'].append(l)
    groupes_tries = sorted(groupes.items(), key=lambda x: x[0])

    for loge_nom, loge_lignes in groupes_tries:
        nb_loge      = len(loge_lignes)
        nb_ok_l      = sum(1 for l in loge_lignes if l['statut'] == 'ok')
        nb_existe_l  = sum(1 for l in loge_lignes if l['statut'] == 'existe_deja')
        nb_conflit_l = sum(1 for l in loge_lignes if l['statut'] == 'conflit')

        loge_lignes_sorted = sorted(loge_lignes, key=lambda x: x['date'])
        data       = []
        style_cmds = []

        # Ligne 0 — en-tête loge
        data.append([f"  {loge_nom.upper()}  \u2014  {nb_loge} tenue{'s' if nb_loge > 1 else ''}"] + [''] * (NCOLS - 1))
        style_cmds += [
            ('SPAN',         (0,0), (NCOLS-1, 0)),
            ('BACKGROUND',   (0,0), (-1,0), loge_color),
            ('TEXTCOLOR',    (0,0), (-1,0), colors.white),
            ('FONTNAME',     (0,0), (-1,0), 'Helvetica-Bold'),
            ('FONTSIZE',     (0,0), (-1,0), 10),
            ('ALIGN',        (0,0), (-1,0), 'LEFT'),
            ('VALIGN',       (0,0), (-1,0), 'MIDDLE'),
            ('TOPPADDING',   (0,0), (-1,0), 5),
            ('BOTTOMPADDING',(0,0), (-1,0), 5),
        ]

        # Ligne 1 — en-têtes colonnes
        data.append(COL_HEADERS)
        style_cmds += [
            ('BACKGROUND',   (0,1), (-1,1), col_bg),
            ('TEXTCOLOR',    (0,1), (-1,1), navy),
            ('FONTNAME',     (0,1), (-1,1), 'Helvetica-Bold'),
            ('FONTSIZE',     (0,1), (-1,1), 8),
            ('ALIGN',        (0,1), (-1,1), 'CENTER'),
            ('VALIGN',       (0,1), (-1,1), 'MIDDLE'),
            ('TOPPADDING',   (0,1), (-1,1), 3),
            ('BOTTOMPADDING',(0,1), (-1,1), 3),
        ]

        # Lignes de données
        for i, l in enumerate(loge_lignes_sorted):
            ri = 2 + i
            data.append([
                l['date'].strftime('%d/%m/%Y'),
                l['jour'][:3],
                str(l['temple']),
                f"{l['heure_debut']:%H:%M}\u2013{l['heure_fin']:%H:%M}",
                l['regle_label'],
                STATUT_LABELS[l['statut']],
                l['conflict_detail'] or '',
            ])
            if l['statut'] == 'ok':
                style_cmds.append(('BACKGROUND', (0,ri), (-1,ri), fill_ok))
                style_cmds.append(('TEXTCOLOR',  (5,ri), (5,ri),  green_dark))
            elif l['statut'] == 'existe_deja':
                style_cmds.append(('BACKGROUND', (0,ri), (-1,ri), fill_existe))
                style_cmds.append(('TEXTCOLOR',  (5,ri), (5,ri),  yellow_dark))
            else:
                style_cmds.append(('BACKGROUND', (0,ri), (-1,ri), fill_conflit))
                style_cmds.append(('TEXTCOLOR',  (0,ri), (-1,ri), red_dark))
                style_cmds.append(('FONTNAME',   (0,ri), (-1,ri), 'Helvetica-Bold'))

        # Ligne total loge
        ti = len(data)
        data.append(
            [f"Total {loge_nom} : {nb_loge} tenue(s)   "
             f"[\u2713 {nb_ok_l}  \u21bb {nb_existe_l}  \u26a0 {nb_conflit_l}]"]
            + [''] * (NCOLS - 1)
        )
        style_cmds += [
            ('SPAN',         (0,ti), (NCOLS-1, ti)),
            ('BACKGROUND',   (0,ti), (-1,ti), total_bg),
            ('TEXTCOLOR',    (0,ti), (-1,ti), navy),
            ('FONTNAME',     (0,ti), (-1,ti), 'Helvetica-Bold'),
            ('FONTSIZE',     (0,ti), (-1,ti), 8),
            ('ALIGN',        (0,ti), (-1,ti), 'LEFT'),
            ('TOPPADDING',   (0,ti), (-1,ti), 4),
            ('BOTTOMPADDING',(0,ti), (-1,ti), 4),
        ]

        # Style global données
        style_cmds += [
            ('FONTSIZE',     (0,2), (-1,ti-1), 7.5),
            ('VALIGN',       (0,2), (-1,ti-1), 'MIDDLE'),
            ('ALIGN',        (0,2), (-1,ti-1), 'LEFT'),
            ('ALIGN',        (0,2), (0,ti-1),  'CENTER'),
            ('ALIGN',        (1,2), (1,ti-1),  'CENTER'),
            ('ALIGN',        (3,2), (3,ti-1),  'CENTER'),
            ('ALIGN',        (5,2), (5,ti-1),  'CENTER'),
            ('TOPPADDING',   (0,2), (-1,ti-1), 2),
            ('BOTTOMPADDING',(0,2), (-1,ti-1), 2),
            ('GRID',         (0,1), (-1,-1), 0.3, grid_color),
        ]

        loge_table = Table(data, colWidths=col_widths, repeatRows=2)
        loge_table.setStyle(TableStyle(style_cmds))
        story.append(loge_table)
        story.append(Spacer(1, 0.2*cm))

    # ── Grand total ─────────────────────────────────────────────────────────────
    grand_data = [
        [f"TOTAL SAISON {saison_label}  :  {len(lignes)} tenues   "
         f"[\u2713 {nb_ok} \u00e0 cr\u00e9er   \u21bb {nb_existe} remplace   \u26a0 {nb_conflit} conflits]"]
        + [''] * (NCOLS - 1)
    ]
    grand_table = Table(grand_data, colWidths=col_widths)
    grand_table.setStyle(TableStyle([
        ('SPAN',         (0,0), (NCOLS-1, 0)),
        ('BACKGROUND',   (0,0), (-1,0), navy),
        ('TEXTCOLOR',    (0,0), (-1,0), gold),
        ('FONTNAME',     (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE',     (0,0), (-1,0), 11),
        ('ALIGN',        (0,0), (-1,0), 'CENTER'),
        ('VALIGN',       (0,0), (-1,0), 'MIDDLE'),
        ('TOPPADDING',   (0,0), (-1,0), 8),
        ('BOTTOMPADDING',(0,0), (-1,0), 8),
    ]))
    story.append(grand_table)

    doc.build(story)
    buf.seek(0)
    response = HttpResponse(buf, content_type='application/pdf')
    response['Content-Disposition'] = (
        f'attachment; filename="kellermann_saison_{saison_label}.pdf"')
    return response


@staff_required
def validation_saison_admin(request):
    """Dashboard de validation de saison par les loges."""
    from django.utils import timezone

    current_year = date.today().year
    annees = list(range(current_year - 1, current_year + 4))
    annee = int(request.GET.get('annee', current_year))
    saison_label  = f"{annee}-{annee + 1}"
    periode_label = f"01/09/{annee} → 30/06/{annee + 1}"

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'ouvrir_validation':
            # ── ÉTAPE 1 : calcul + création des fiches, AUCUN email ──────────
            annee_cible = int(request.POST.get('annee_cible', annee))
            lignes_dry  = _dry_run_saison(annee_cible)

            from collections import defaultdict
            lignes_par_loge = defaultdict(list)
            for l in lignes_dry:
                if l['statut'] in ('ok', 'existe_deja') and l['loge']:
                    lignes_par_loge[l['loge']].append(l)

            nb_cree = nb_maj = nb_skip_soumise = 0
            for loge, loge_lignes in lignes_par_loge.items():
                val, created = ValidationSaison.objects.get_or_create(
                    loge=loge, annee=annee_cible,
                    defaults={'statut': 'attente'},
                )
                if not created and val.statut == 'soumise':
                    nb_skip_soumise += 1
                    continue

                # (Re)créer les lignes sans toucher au statut ni aux emails
                val.lignes.all().delete()
                ValidationSaisonLigne.objects.bulk_create([
                    ValidationSaisonLigne(
                        validation=val,
                        regle_id=l['regle_id'],
                        date=l['date'],
                        heure_debut=l['heure_debut'],
                        heure_fin=l['heure_fin'],
                        temple_nom=str(l['temple']),
                    )
                    for l in sorted(loge_lignes, key=lambda x: x['date'])
                ])

                # Statut attente uniquement si nouveau ou remis à zéro
                if created or val.statut not in ('ouverte', 'traitee'):
                    val.statut = 'attente'
                val.save()
                if created:
                    nb_cree += 1
                else:
                    nb_maj += 1

            parts = [f"{len(lignes_par_loge)} fiche(s) calculée(s)"]
            if nb_cree:
                parts.append(f"{nb_cree} nouvelle(s)")
            if nb_maj:
                parts.append(f"{nb_maj} mise(s) à jour")
            if nb_skip_soumise:
                parts.append(f"{nb_skip_soumise} déjà soumise(s) — non modifiée(s)")
            messages.info(request,
                "Récapitulatif calculé — aucun email envoyé. "
                "Vérifiez le tableau ci-dessous puis cliquez sur «\u00a0Envoyer les emails\u00a0». "
                f"({', '.join(parts)})")
            log_evenement('ouverture_validation_saison',
                f"Ouverture validation saison {annee_cible}-{annee_cible + 1} : {', '.join(parts)}",
                request=request, objet_type='systeme')
            return redirect(f"{request.path}?annee={annee_cible}")

        elif action == 'envoyer_emails':
            # ── ÉTAPE 2 : envoi des emails aux loges sélectionnées ───────────
            annee_cible  = int(request.POST.get('annee_cible', annee))
            periode_cible = f"01/09/{annee_cible} → 30/06/{annee_cible + 1}"
            pks_selectionnes = set(
                int(x) for x in request.POST.getlist('validation_pks') if x.isdigit()
            )
            if not pks_selectionnes:
                messages.warning(request, "Aucune loge sélectionnée.")
                return redirect(f"{request.path}?annee={annee_cible}")
            validations_attente = ValidationSaison.objects.filter(
                pk__in=pks_selectionnes, annee=annee_cible, statut='attente'
            ).select_related('loge')

            nb_email = nb_sans_email = nb_token_cree = 0
            for val in validations_attente:
                loge = val.loge
                nb_tenues = val.lignes.count()

                if loge.email:
                    demande = DemandeAccesPortail.objects.filter(
                        loge=loge, statut='validee'
                    ).order_by('-created_at').first()
                    if not demande:
                        # Pas d'accès portail → on le crée automatiquement pour
                        # que la loge puisse valider en ligne.
                        demande = DemandeAccesPortail.objects.create(
                            loge=loge, nom_venerable=loge.nom_contact or loge.nom,
                            email=loge.email, statut='validee',
                        )
                        nb_token_cree += 1
                    portail_url = request.build_absolute_uri(
                        f"/reservations/portail/{demande.token}/")
                    send_mail_kellermann(
                        subject=f"Validation de votre calendrier — Saison {annee_cible}-{annee_cible + 1}",
                        message=(
                            f"Bonjour,\n\n"
                            f"Nous vous invitons à valider le calendrier prévisionnel de vos tenues "
                            f"pour la saison {annee_cible}-{annee_cible + 1} ({periode_cible}).\n\n"
                            f"{nb_tenues} tenue(s) sont planifiées pour votre loge.\n\n"
                            f"Accédez à votre espace loge pour confirmer, signaler un déplacement "
                            f"ou une annulation :\n{portail_url}\n\n"
                            f"Bien fraternellement,\nLes Temples Kellermann"
                        ),
                        recipient_list=[loge.email],
                    )
                    val.statut     = 'ouverte'
                    val.date_envoi = timezone.now()
                    nb_email += 1
                else:
                    val.statut = 'ouverte'
                    nb_sans_email += 1

                val.save()

            parts = [f"{nb_email} email(s) envoyé(s)"]
            if nb_token_cree:
                parts.append(f"{nb_token_cree} accès portail créé(s)")
            if nb_sans_email:
                parts.append(f"{nb_sans_email} sans adresse email (non envoyé)")
            messages.success(request, "Emails envoyés — " + ", ".join(parts) + ".")
            log_evenement('envoi_emails_saison',
                f"Envoi emails validation saison {annee_cible}-{annee_cible + 1} : {', '.join(parts)}",
                request=request, objet_type='systeme')
            return redirect(f"{request.path}?annee={annee_cible}")

        elif action == 'marquer_traitee':
            pk = int(request.POST.get('validation_pk'))
            val = ValidationSaison.objects.get(pk=pk)
            val.statut = 'traitee'
            val.save()
            messages.success(request, f"{val.loge} — saison {val.annee}-{val.annee + 1} marquée comme traitée.")
            return redirect(f"{request.path}?annee={annee}")

        elif action == 'reinitialiser':
            pk = int(request.POST.get('validation_pk'))
            val = ValidationSaison.objects.get(pk=pk)
            val.statut = 'ouverte'
            val.commentaire_loge = ''
            val.date_reponse = None
            val.lignes.update(avis='ok', commentaire='')
            val.save()
            messages.success(request, f"Validation de {val.loge} réinitialisée.")
            return redirect(f"{request.path}?annee={annee}")

        elif action == 'annuler_tenue_validation':
            ligne_pk = request.POST.get('ligne_pk')
            ligne = get_object_or_404(ValidationSaisonLigne, pk=ligne_pk)
            annee_cible = ligne.validation.annee
            resa = Reservation.objects.filter(
                loge=ligne.validation.loge,
                date=ligne.date,
                statut__in=['validee', 'attente'],
            ).first()
            if resa:
                info = f"{ligne.validation.loge} — {ligne.date:%d/%m/%Y} ({ligne.temple_nom})"
                _exclure_date_regle(resa)
                log_evenement('modification_reservation',
                    f"Tenue annulée via validation saison : {info}", request=request, objet=resa)
                resa.delete()
                messages.success(request, f"Tenue annulée : {info}")
            else:
                messages.warning(request, "Réservation introuvable — déjà supprimée ?")
            ligne.avis = 'ok'
            ligne.commentaire = (ligne.commentaire + " [annulée par l'admin]").strip()
            ligne.save(update_fields=['avis', 'commentaire'])
            val = ligne.validation
            if not val.lignes.filter(avis__in=['deplacer', 'annuler']).exists():
                val.statut = 'traitee'
                val.save(update_fields=['statut'])
            return redirect(f"{request.path}?annee={annee_cible}")

        elif action == 'deplacer_tenue_validation':
            ligne_pk = request.POST.get('ligne_pk')
            ligne = get_object_or_404(ValidationSaisonLigne, pk=ligne_pk)
            annee_cible = ligne.validation.annee
            try:
                nd = date.fromisoformat(request.POST.get('nouvelle_date', ''))
            except ValueError:
                messages.error(request, "Date invalide.")
                return redirect(f"{request.path}?annee={annee_cible}")
            resa = Reservation.objects.filter(
                loge=ligne.validation.loge,
                date=ligne.date,
                statut__in=['validee', 'attente'],
            ).first()
            if not resa:
                messages.warning(request, "Réservation introuvable — déjà déplacée ?")
                return redirect(f"{request.path}?annee={annee_cible}")
            temple_cible = Temple.objects.filter(pk=request.POST.get('nouveau_temple')).first() or resa.temple
            conflit = Reservation.objects.filter(
                temple=temple_cible, date=nd,
                heure_debut__lt=resa.heure_fin, heure_fin__gt=resa.heure_debut,
                statut__in=['validee', 'attente'],
            ).exclude(pk=resa.pk).select_related('loge').first()
            if conflit:
                qui = conflit.loge or conflit.nom_organisation or conflit.nom_demandeur
                messages.warning(request,
                    f"{temple_cible} est déjà occupé le {nd:%d/%m/%Y} par {qui}. "
                    "Choisissez une autre date ou un autre temple.")
                return redirect(f"{request.path}?annee={annee_cible}")
            ancienne = resa.date
            note = f"Déplacée du {ancienne:%d/%m/%Y} au {nd:%d/%m/%Y} (demande loge via validation saison)"
            _exclure_date_regle(resa)
            resa.date = nd
            resa.temple = temple_cible
            resa.regle_source = None
            resa.commentaire = (resa.commentaire + "\n" if resa.commentaire else "") + note
            resa.save()
            log_evenement('modification_reservation', note + f" — {resa.loge}", request=request, objet=resa)
            messages.success(request, f"Tenue de {resa.loge} déplacée au {nd:%d/%m/%Y}.")
            ligne.avis = 'ok'
            ligne.commentaire = (ligne.commentaire + f" [déplacée au {nd:%d/%m/%Y}]").strip()
            ligne.save(update_fields=['avis', 'commentaire'])
            val = ligne.validation
            if not val.lignes.filter(avis__in=['deplacer', 'annuler']).exists():
                val.statut = 'traitee'
                val.save(update_fields=['statut'])
            return redirect(f"{request.path}?annee={annee_cible}")

        elif action == 'relancer':
            annee_cible = int(request.POST.get('annee_cible', annee))
            periode_cible = f"01/09/{annee_cible} → 30/06/{annee_cible + 1}"
            pks_selectionnes = set(
                int(x) for x in request.POST.getlist('validation_pks') if x.isdigit()
            )
            if not pks_selectionnes:
                messages.warning(request, "Aucune loge sélectionnée.")
                return redirect(f"{request.path}?annee={annee_cible}")
            validations_ouverte = ValidationSaison.objects.filter(
                pk__in=pks_selectionnes, annee=annee_cible, statut='ouverte'
            ).select_related('loge')

            nb_email = nb_sans_email = 0
            for val in validations_ouverte:
                loge = val.loge
                nb_tenues = val.lignes.count()
                if loge.email:
                    demande = DemandeAccesPortail.objects.filter(
                        loge=loge, statut='validee'
                    ).order_by('-created_at').first()
                    if not demande:
                        demande = DemandeAccesPortail.objects.create(
                            loge=loge, nom_venerable=loge.nom_contact or loge.nom,
                            email=loge.email, statut='validee',
                        )
                    portail_url = request.build_absolute_uri(
                        f"/reservations/portail/{demande.token}/")
                    send_mail_kellermann(
                        subject=f"[RAPPEL] Validation de votre calendrier — Saison {annee_cible}-{annee_cible + 1}",
                        message=(
                            f"Bonjour,\n\n"
                            f"Nous n'avons pas encore reçu votre validation concernant le calendrier "
                            f"prévisionnel de vos tenues pour la saison {annee_cible}-{annee_cible + 1} "
                            f"({periode_cible}).\n\n"
                            f"{nb_tenues} tenue(s) sont planifiées pour votre loge.\n\n"
                            f"Accédez à votre espace loge pour confirmer, signaler un déplacement "
                            f"ou une annulation :\n{portail_url}\n\n"
                            f"Bien fraternellement,\nLes Temples Kellermann"
                        ),
                        recipient_list=[loge.email],
                    )
                    nb_email += 1
                else:
                    nb_sans_email += 1

            parts = [f"{nb_email} rappel(s) envoyé(s)"]
            if nb_sans_email:
                parts.append(f"{nb_sans_email} sans adresse email (non envoyé)")
            messages.success(request, "Relance effectuée — " + ", ".join(parts) + ".")
            log_evenement('relance_validation_saison',
                f"Relance validation saison {annee_cible}-{annee_cible + 1} : {', '.join(parts)}",
                request=request, objet_type='systeme')
            return redirect(f"{request.path}?annee={annee_cible}")

    # ── GET ──────────────────────────────────────────────────────────────────────
    validations = (
        ValidationSaison.objects
        .filter(annee=annee)
        .select_related('loge')
        .prefetch_related('lignes')
        .order_by('loge__nom')
    )

    # Statistiques globales
    nb_total   = validations.count()
    nb_attente = validations.filter(statut='attente').count()
    nb_ouverte = validations.filter(statut='ouverte').count()
    nb_soumise = validations.filter(statut='soumise').count()
    nb_traitee = validations.filter(statut='traitee').count()
    nb_anomalies_total = sum(v.nb_anomalies() for v in validations)

    # Loges avec au moins une tenue projetée pour cette année
    # mais sans fiche ValidationSaison — on réutilise le dry-run
    # uniquement si des fiches existent déjà (évite le calcul à froid)
    loges_validees = set(validations.values_list('loge_id', flat=True))
    if validations.exists():
        lignes_dry = _dry_run_saison(annee)
        loges_avec_tenues = {
            l['loge'].pk
            for l in lignes_dry
            if l['statut'] in ('ok', 'existe_deja') and l['loge']
        }
        loges_manquantes = Loge.objects.filter(
            pk__in=loges_avec_tenues - loges_validees
        ).order_by('nom')
    else:
        loges_manquantes = Loge.objects.none()

    validations_attente_list = [v for v in validations if v.statut == 'attente']
    validations_ouverte_list = [v for v in validations if v.statut == 'ouverte']

    # Anomalies avec leur réservation associée
    lignes_anomalies = []
    if nb_anomalies_total > 0:
        for ligne in ValidationSaisonLigne.objects.filter(
            validation__annee=annee,
            avis__in=['deplacer', 'annuler'],
        ).select_related('validation__loge').order_by('date'):
            resa = Reservation.objects.filter(
                loge=ligne.validation.loge,
                date=ligne.date,
                statut__in=['validee', 'attente'],
            ).first()
            lignes_anomalies.append({'ligne': ligne, 'resa': resa})

    temples = Temple.objects.all().order_by('nom')

    return render(request, 'administration/validation_saison.html', {
        'annee':                   annee,
        'annees':                  annees,
        'saison_label':            saison_label,
        'periode_label':           periode_label,
        'validations':             validations,
        'validations_attente_list': validations_attente_list,
        'validations_ouverte_list': validations_ouverte_list,
        'nb_total':                nb_total,
        'nb_attente':              nb_attente,
        'nb_ouverte':              nb_ouverte,
        'nb_soumise':              nb_soumise,
        'nb_traitee':              nb_traitee,
        'nb_anomalies_total':      nb_anomalies_total,
        'loges_manquantes':        loges_manquantes,
        'lignes_anomalies':        lignes_anomalies,
        'temples':                 temples,
    })


@staff_required
def modifier_reservation(request, pk):
    """Modifier le type et/ou le tarif d'une réservation déjà validée."""
    from decimal import Decimal, InvalidOperation
    resa = get_object_or_404(Reservation, pk=pk)
    params = Parametres.get_instance()

    if request.method == 'POST':
        nouveau_type = request.POST.get('type_reservation', '').strip()
        if nouveau_type not in ('reguliere', 'exceptionnelle', 'congres'):
            messages.error(request, "Type invalide.")
            return redirect('administration:modifier_reservation', pk=pk)

        ancien_type  = resa.get_type_reservation_display()
        ancien_tarif = resa.tarif
        resa.type_reservation = nouveau_type

        # Tarif : manuel si saisi, sinon calcul automatique
        tarif_manuel_str = request.POST.get('tarif_manuel', '').strip()
        if tarif_manuel_str:
            try:
                resa.tarif = Decimal(tarif_manuel_str.replace(',', '.'))
            except InvalidOperation:
                messages.error(request, "Montant invalide.")
                return redirect('administration:modifier_reservation', pk=pk)
        else:
            resa.tarif = tarif_reservation(resa, params)

        resa.save()

        log_evenement('modification_reservation',
            f"Type : {ancien_type} → {resa.get_type_reservation_display()} | "
            f"Tarif : {ancien_tarif} € → {resa.tarif} € | "
            f"{resa.loge} — {resa.date:%d/%m/%Y} ({resa.temple})",
            request=request, objet=resa)

        messages.success(request,
            f"Réservation mise à jour — type : {resa.get_type_reservation_display()}, "
            f"tarif : {resa.tarif} €.")
        next_url = request.POST.get('next', '')
        return redirect(next_url or 'administration:tableau_de_bord')

    # Prévisualisation tarif automatique selon le type
    from copy import copy
    def _tarif_auto(t):
        sim = copy(resa)
        sim.type_reservation = t
        sim.regle_source_id = None
        return tarif_reservation(sim, params)

    return render(request, 'administration/modifier_reservation.html', {
        'reservation':             resa,
        'tarif_auto_reguliere':    _tarif_auto('reguliere'),
        'tarif_auto_exceptionnelle': _tarif_auto('exceptionnelle'),
        'params':                  params,
    })


@staff_required
def telecharger_backup(request):
    """Télécharge la base de données SQLite en tant que sauvegarde."""
    import os
    from django.conf import settings

    # Chemin vers la base de données
    db_path = settings.DATABASES['default']['NAME']

    # Vérifier que le fichier existe
    if not os.path.exists(db_path):
        messages.error(request, "Fichier de base de données introuvable.")
        return redirect('administration:gestion_saison')

    # Nom du fichier de téléchargement
    today = date.today().strftime('%Y%m%d')
    filename = f'backup_kellermann_{today}.sqlite3'

    # Lire le fichier et le retourner en réponse
    log_evenement('backup_base',
        f"Téléchargement backup base de données : {filename}",
        request=request, objet_type='systeme')
    with open(db_path, 'rb') as f:
        response = HttpResponse(f.read(), content_type='application/octet-stream')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


@staff_required
def restaurer_backup(request):
    """Permet de restaurer une sauvegarde de la base de données."""
    import os
    import sqlite3
    from django.conf import settings

    if request.method == 'POST' and request.FILES.get('backup_file'):
        backup_file = request.FILES['backup_file']

        # Vérifier l'extension du fichier
        if not backup_file.name.endswith('.sqlite3'):
            messages.error(request, "Le fichier doit avoir l'extension .sqlite3")
            return redirect('administration:restaurer_backup')

        # Vérifier que c'est bien une base SQLite valide
        try:
            # Tester la connexion à la base uploadée
            import tempfile
            with tempfile.NamedTemporaryFile(delete=False) as temp_file:
                for chunk in backup_file.chunks():
                    temp_file.write(chunk)
                temp_path = temp_file.name

            # Tester la validité du fichier SQLite
            conn = sqlite3.connect(temp_path)
            conn.execute("SELECT name FROM sqlite_master WHERE type='table';")
            conn.close()

        except Exception as e:
            os.unlink(temp_path)
            messages.error(request, f"Fichier SQLite invalide : {e}")
            return redirect('administration:restaurer_backup')

        # Chemin de la base actuelle
        db_path = settings.DATABASES['default']['NAME']

        # Créer une sauvegarde automatique de la base actuelle
        backup_path = f"{db_path}.avant_restauration"
        try:
            import shutil
            shutil.copy2(db_path, backup_path)
        except Exception as e:
            messages.warning(request, f"Impossible de créer la sauvegarde automatique : {e}")

        # Remplacer la base actuelle par le fichier uploadé
        try:
            shutil.move(temp_path, db_path)
            messages.success(request, "Sauvegarde restaurée avec succès. Une copie de l'ancienne base a été sauvegardée.")
            return redirect('administration:gestion_saison')
        except Exception as e:
            messages.error(request, f"Erreur lors de la restauration : {e}")
            return redirect('administration:restaurer_backup')

    return render(request, 'administration/restaurer_backup.html')


# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_db_last_modified():
    """Retourne la date de dernière modification de la base de données."""
    import os
    from django.conf import settings

    db_path = settings.DATABASES['default']['NAME']
    if os.path.exists(db_path):
        timestamp = os.path.getmtime(db_path)
        return date.fromtimestamp(timestamp).strftime('%d/%m/%Y %H:%M')
    return "Inconnue"


def _preview_excel(wb):
    preview = {}
    for sheet_name in wb.sheetnames[:4]:
        ws = wb[sheet_name]
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i > 6: break
            if any(v is not None for v in row):
                rows.append([str(v)[:40] if v is not None else '' for v in row[:10]])
        preview[sheet_name] = rows
    return preview


def _data_rows(ws):
    """Itère (numéro_ligne, ligne) en sautant une éventuelle ligne de titre :
    l'en-tête est la 1re ligne (parmi les 6 premières) dont la 1re cellule
    contient « abr » (Abréviation). Les données commencent juste après."""
    header = 1
    for idx, row in enumerate(ws.iter_rows(min_row=1, max_row=6, values_only=True), 1):
        first = str(row[0]).strip().lower() if row and row[0] else ''
        if 'abr' in first:
            header = idx
            break
    for idx, row in enumerate(ws.iter_rows(min_row=header + 1, values_only=True), header + 1):
        yield idx, row


def _match_loge(abrev, nom):
    """Retrouve une loge existante par abréviation, sinon par nom (insensible à la
    casse). Évite les doublons quand l'abréviation OU le nom a changé."""
    loge = None
    if abrev:
        loge = Loge.objects.filter(abreviation__iexact=abrev).first()
    if not loge and nom:
        loge = Loge.objects.filter(nom__iexact=nom).first()
    return loge


_TEMPLES_ALIAS = {
    'lafayette': 'lafayette', 'liberte': 'liberte', 'liberté': 'liberte',
    'egalite': 'egalite', 'égalité': 'egalite', 'fraternite': 'fraternite',
    'fraternité': 'fraternite',
}


def _parse_date_cell(v):
    from datetime import datetime, date as _date
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, _date):
        return v
    if v is None:
        return None
    s = str(v).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y'):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _parse_heure_cell(v, defaut=None):
    from datetime import datetime, time as _time
    if isinstance(v, _time):
        return v.strftime('%H:%M')
    if isinstance(v, datetime):
        return v.strftime('%H:%M')
    if v is None or str(v).strip() == '':
        return defaut
    s = str(v).strip().replace('h', ':').replace('H', ':')
    for fmt in ('%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(s, fmt).strftime('%H:%M')
        except ValueError:
            pass
    return defaut


def _match_temple(lieu):
    key = lieu.lower().replace('temple', '').strip()
    tk = _TEMPLES_ALIAS.get(key)
    return Temple.objects.filter(nom=tk).first() if tk else None


def _match_salle(lieu):
    if not lieu:
        return None
    l = lieu.strip()
    s = SalleReunion.objects.filter(nom__iexact=l).first()
    if s:
        return s
    if 'humide' in l.lower():
        s = SalleReunion.objects.filter(type_salle='agapes').exclude(nom__icontains='oie').first()
        if s:
            return s
    core = l.lower().replace('salle', '').strip()
    if core:
        s = SalleReunion.objects.filter(nom__icontains=core).first()
        if s:
            return s
    return SalleReunion.objects.filter(nom__icontains=l).first()


def _resoudre_lieu(lieu, type_r):
    """Renvoie ('temple', Temple) ou ('salle', SalleReunion) ou (None, None)."""
    type_r = (type_r or '').strip().lower()
    if type_r == 'temple':
        return ('temple', _match_temple(lieu))
    if type_r in ('salle_reunion', 'cabinet_reflexion', 'banquet', 'agapes', 'salle'):
        return ('salle', _match_salle(lieu))
    # Type absent : on infère depuis le lieu
    t = _match_temple(lieu)
    if t:
        return ('temple', t)
    return ('salle', _match_salle(lieu))


def _analyser_import(wb):
    """Analyse (lecture seule) pour la prévisualisation : indique pour chaque loge
    si elle est nouvelle ou mise à jour (rapprochement), et le statut des règles."""
    analyse = {'loges': [], 'regles': [], 'ponctuelles': [],
               'has_loges': False, 'has_regles': False, 'has_ponctuelles': False}
    abrevs_sheet = set()

    if 'LOGES' in wb.sheetnames:
        analyse['has_loges'] = True
        for _i, row in _data_rows(wb['LOGES']):
            if not row or not row[0]:
                continue
            abrev = str(row[0]).strip()
            nom   = str(row[1]).strip() if len(row) > 1 and row[1] else abrev
            abrevs_sheet.add(abrev.lower())
            existing = _match_loge(abrev, nom)
            if existing:
                if existing.abreviation.lower() != abrev.lower():
                    match = f"↔ {existing.abreviation} → {abrev} (abréviation modifiée)"
                elif existing.nom.lower() != nom.lower():
                    match = f"↔ nom modifié (« {existing.nom} »)"
                else:
                    match = "déjà en base"
            else:
                match = ""
            analyse['loges'].append({
                'abrev': abrev, 'nom': nom,
                'obedience': str(row[2]).strip() if len(row) > 2 and row[2] else '',
                'contact': str(row[8]).strip() if len(row) > 8 and row[8] else '',
                'statut': 'maj' if existing else 'nouvelle',
                'match': match,
            })

    regles_sheet = next((n for n in wb.sheetnames if 'GLES' in n and 'CURRENCE' in n), None)
    if regles_sheet:
        analyse['has_regles'] = True
        existing_abrevs = {a.lower() for a in Loge.objects.values_list('abreviation', flat=True) if a}
        existing_noms = {n.lower() for n in Loge.objects.values_list('nom', flat=True) if n}
        for _i, row in _data_rows(wb[regles_sheet]):
            if not row or not row[0]:
                continue
            abrev = str(row[0]).strip()
            nom   = str(row[1]).strip() if len(row) > 1 and row[1] else ''
            loge_ok = (abrev.lower() in existing_abrevs or abrev.lower() in abrevs_sheet
                       or (nom and nom.lower() in existing_noms))
            analyse['regles'].append({
                'abrev': abrev,
                'temple': str(row[4]).strip() if len(row) > 4 and row[4] else '',
                'jour': str(row[5]).strip() if len(row) > 5 and row[5] else '',
                'sem': row[6] if len(row) > 6 else '',
                'heures': (f"{row[7]}–{row[8]}" if len(row) > 8 and row[7] else ''),
                'mois': str(row[9]) if len(row) > 9 and row[9] else '',
                'statut': 'ok' if loge_ok else 'erreur',
                'detail': '' if loge_ok else f"loge « {abrev} » introuvable",
            })

    ponct_sheet = next((n for n in wb.sheetnames if 'PONCTUEL' in n.upper()), None)
    if ponct_sheet:
        analyse['has_ponctuelles'] = True
        for _i, row in _data_rows(wb[ponct_sheet]):
            if not row or not row[0] or (len(row) > 2 and not row[2]):
                continue
            abrev = str(row[0]).strip()
            nom = str(row[1]).strip() if len(row) > 1 and row[1] else ''
            loge = _match_loge(abrev, nom)
            d = _parse_date_cell(row[2] if len(row) > 2 else None)
            hd = _parse_heure_cell(row[3] if len(row) > 3 else None, '19:00')
            lieu = str(row[5]).strip() if len(row) > 5 and row[5] else ''
            type_r = str(row[6]).strip().lower() if len(row) > 6 and row[6] else ''
            kind, ressource = _resoudre_lieu(lieu, type_r)
            in_sheet = abrev.lower() in abrevs_sheet
            statut, detail = 'nouvelle', ''
            if not loge and not in_sheet:
                statut, detail = 'erreur', f"loge « {abrev} » introuvable"
            elif not d:
                statut, detail = 'erreur', "date invalide"
            elif not ressource:
                statut, detail = 'erreur', f"lieu « {lieu} » introuvable"
            elif loge:
                # Loge déjà en base : on peut vérifier le doublon
                if kind == 'temple':
                    exists = Reservation.objects.filter(loge=loge, temple=ressource, date=d, heure_debut=hd).exists()
                else:
                    exists = ReservationSalle.objects.filter(loge=loge, salle=ressource, date=d, heure_debut=hd).exists()
                if exists:
                    statut, detail = 'existante', 'déjà en base'
            analyse['ponctuelles'].append({
                'abrev': abrev, 'date': d.strftime('%d/%m/%Y') if d else str(row[2] if len(row) > 2 else ''),
                'lieu': lieu, 'type': type_r or (kind or ''),
                'objet': str(row[7]).strip() if len(row) > 7 and row[7] else '',
                'statut': statut, 'detail': detail,
            })
        analyse['nb_ponct_new'] = sum(1 for p in analyse['ponctuelles'] if p['statut'] == 'nouvelle')
        analyse['nb_ponct_exist'] = sum(1 for p in analyse['ponctuelles'] if p['statut'] == 'existante')
        analyse['nb_ponct_err'] = sum(1 for p in analyse['ponctuelles'] if p['statut'] == 'erreur')

    analyse['nb_loges_new'] = sum(1 for l in analyse['loges'] if l['statut'] == 'nouvelle')
    analyse['nb_loges_maj'] = sum(1 for l in analyse['loges'] if l['statut'] == 'maj')
    analyse['nb_regles'] = len(analyse['regles'])
    analyse['nb_regles_err'] = sum(1 for r in analyse['regles'] if r['statut'] == 'erreur')
    return analyse


def _importer_donnees(wb):
    errors = []
    stats  = {'loges': 0, 'loges_maj': 0, 'obediences': 0,
              'regles': 0, 'regles_maj': 0, 'ponctuelles': 0}

    if 'LOGES' in wb.sheetnames:
        for i, row in _data_rows(wb['LOGES']):
            try:
                if not row[0]: continue
                ob, co = Obedience.objects.get_or_create(nom=str(row[2]).strip() if row[2] else 'Non définie')
                if co: stats['obediences'] += 1
                RITES_VALIDES = ['reaa','rer','rf','rf_reaa','rem','dh','mem','rapmm','rmfr','emulation','marque','autre']
                RITE_ALIASES  = {'rf/reaa': 'rf_reaa', 'reaa/rf': 'rf_reaa'}
                def _normalise_rite(raw):
                    r = raw.strip().lower()
                    return RITE_ALIASES.get(r, r if r in RITES_VALIDES else '')
                # Nouveau format : col4=rite, col5=email, col6=effectif, col7=agapes
                # Ancien format  : col4=email, col5=effectif, col6=agapes, col7=rite
                # Détection : si col4 est dans les rites valides → nouveau format
                col4_val = str(row[4]).strip().lower() if len(row) > 4 and row[4] else ''
                col4_norm = RITE_ALIASES.get(col4_val, col4_val)
                nouveau_format = col4_norm in RITES_VALIDES or col4_val == ''
                nom_contact = ''
                telephone   = ''
                association = ''
                if nouveau_format:
                    rite     = _normalise_rite(str(row[4]) if len(row) > 4 and row[4] else '')
                    email    = str(row[5]).strip() if len(row) > 5 and row[5] else ''
                    effectif = int(row[6]) if len(row) > 6 and row[6] and str(row[6]).isdigit() else 0
                    agapes   = int(row[7]) if len(row) > 7 and row[7] and str(row[7]).isdigit() else 0
                    nom_contact = str(row[8]).strip() if len(row) > 8 and row[8] else ''
                    telephone   = str(row[9]).strip() if len(row) > 9 and row[9] else ''
                    association = str(row[10]).strip() if len(row) > 10 and row[10] else ''
                else:
                    email    = col4_val
                    effectif = int(row[5]) if len(row) > 5 and row[5] and str(row[5]).isdigit() else 0
                    agapes   = int(row[6]) if len(row) > 6 and row[6] and str(row[6]).isdigit() else 0
                    rite     = _normalise_rite(str(row[7]) if len(row) > 7 and row[7] else '')
                abrev = str(row[0]).strip()
                nom   = str(row[1]).strip() if row[1] else abrev
                vals = {
                    'nom': nom, 'abreviation': abrev, 'obedience': ob,
                    'type_loge': str(row[3]).strip() if row[3] in ('loge', 'haut_grade') else 'loge',
                    'rite': rite, 'email': email,
                    'effectif_total': effectif, 'effectif_moyen_agapes': agapes,
                    # Présente dans le fichier = a renvoyé sa fiche → réactivée
                    'statut': 'active', 'actif': True,
                }
                # Ne pas écraser le contact si les colonnes ne sont pas renseignées
                if nom_contact:
                    vals['nom_contact'] = nom_contact
                if telephone:
                    vals['telephone'] = telephone
                if association:
                    vals['association'] = association
                # Rapprochement : abréviation OU nom (évite les doublons)
                loge = _match_loge(abrev, nom)
                if loge:
                    for k, v in vals.items():
                        setattr(loge, k, v)
                    loge.save()
                    stats['loges_maj'] += 1
                else:
                    Loge.objects.create(**vals)
                    stats['loges'] += 1
            except Exception as e:
                errors.append(f"LOGES ligne {i} : {e}")

    # Accepter l'ancien nom sans accents et le nouveau avec accents
    regles_sheet = next((n for n in wb.sheetnames if 'GLES' in n and 'CURRENCE' in n), None)
    if regles_sheet:
        JOURS  = {'Lundi':0,'Mardi':1,'Mercredi':2,'Jeudi':3,'Vendredi':4,'Samedi':5,'Dimanche':6}
        TEMPLES = {'Lafayette':'lafayette','Liberte':'liberte','Egalite':'egalite','Fraternite':'fraternite',
                   'Égalité':'egalite','Fraternité':'fraternite','Liberté':'liberte'}
        for i, row in _data_rows(wb[regles_sheet]):
            try:
                if not row[0] or not row[4] or not row[5] or row[6] is None: continue
                nom_r = str(row[1]).strip() if len(row) > 1 and row[1] else ''
                loge = _match_loge(str(row[0]).strip(), nom_r)
                if not loge:
                    errors.append(f"REGLES ligne {i} : loge '{row[0]}' introuvable"); continue
                tk = TEMPLES.get(str(row[4]).strip())
                if not tk: errors.append(f"REGLES ligne {i} : temple '{row[4]}' inconnu"); continue
                try: temple = Temple.objects.get(nom=tk)
                except Temple.DoesNotExist: errors.append(f"REGLES ligne {i} : temple absent"); continue
                jn = JOURS.get(str(row[5]).strip())
                if jn is None: errors.append(f"REGLES ligne {i} : jour '{row[5]}' inconnu"); continue
                mois_raw = str(row[9]) if len(row) > 9 and row[9] is not None else ''
                mois_actifs = [int(m) for m in mois_raw.replace(' ', '').split(',')
                               if m.strip().isdigit() and 1 <= int(m) <= 12]
                defaults = {
                    'heure_debut': str(row[7]) if len(row) > 7 and row[7] else '19:30',
                    'heure_fin': str(row[8]) if len(row) > 8 and row[8] else '22:30',
                    'mois_actifs': mois_actifs, 'actif': True,
                }
                # Robuste aux doublons existants (get() planterait sur >1)
                existantes = RegleRecurrence.objects.filter(
                    loge=loge, temple=temple, jour_semaine=jn, numero_semaine=int(row[6]),
                ).order_by('pk')
                if existantes.exists():
                    regle = existantes.first()
                    existantes.exclude(pk=regle.pk).delete()   # supprime les doublons
                    for k, v in defaults.items():
                        setattr(regle, k, v)
                    regle.save()
                    stats['regles_maj'] += 1
                else:
                    RegleRecurrence.objects.create(
                        loge=loge, temple=temple, jour_semaine=jn,
                        numero_semaine=int(row[6]), **defaults)
                    stats['regles'] += 1
            except Exception as e:
                errors.append(f"REGLES ligne {i} : {e}")

    # ── Dates ponctuelles (banquets, salles, cabinets, temples exceptionnels) ──
    ponct_sheet = next((n for n in wb.sheetnames if 'PONCTUEL' in n.upper()), None)
    if ponct_sheet:
        OBJET_DEFAUT = {'temple': "Tenue exceptionnelle", 'banquet': "Banquet d'ordre",
                        'cabinet_reflexion': "Cabinet de réflexion", 'salle_reunion': "Réunion"}
        for i, row in _data_rows(wb[ponct_sheet]):
            try:
                if not row or not row[0] or (len(row) > 2 and not row[2]):
                    continue
                abrev = str(row[0]).strip()
                nom_r = str(row[1]).strip() if len(row) > 1 and row[1] else ''
                loge = _match_loge(abrev, nom_r)
                if not loge:
                    errors.append(f"PONCTUELLES ligne {i} : loge '{abrev}' introuvable"); continue
                d = _parse_date_cell(row[2] if len(row) > 2 else None)
                if not d:
                    errors.append(f"PONCTUELLES ligne {i} : date invalide"); continue
                hd = _parse_heure_cell(row[3] if len(row) > 3 else None, '19:00')
                hf = _parse_heure_cell(row[4] if len(row) > 4 else None, '22:00')
                lieu = str(row[5]).strip() if len(row) > 5 and row[5] else ''
                type_r = str(row[6]).strip().lower() if len(row) > 6 and row[6] else ''
                objet = str(row[7]).strip() if len(row) > 7 and row[7] else ''
                kind, ressource = _resoudre_lieu(lieu, type_r)
                if not ressource:
                    errors.append(f"PONCTUELLES ligne {i} : lieu '{lieu}' introuvable"); continue

                if kind == 'temple':
                    if Reservation.objects.filter(loge=loge, temple=ressource, date=d, heure_debut=hd).exists():
                        continue  # doublon
                    Reservation.objects.create(
                        loge=loge, temple=ressource, type_reservation='exceptionnelle',
                        sous_type='standard', statut='validee', date=d,
                        heure_debut=hd, heure_fin=hf,
                        nom_demandeur=loge.nom_contact or loge.nom,
                        email_demandeur=loge.email or '', commentaire=objet,
                    )
                else:
                    if ReservationSalle.objects.filter(loge=loge, salle=ressource, date=d, heure_debut=hd).exists():
                        continue  # doublon
                    ReservationSalle.objects.create(
                        loge=loge, salle=ressource, date=d, heure_debut=hd, heure_fin=hf,
                        statut='validee', nom_demandeur=loge.nom_contact or loge.nom,
                        email_demandeur=loge.email or '', organisation=loge.nom,
                        objet=objet or OBJET_DEFAUT.get(type_r, "Réservation"),
                        nombre_participants=loge.effectif_moyen_agapes or 1, commentaire=objet,
                    )
                stats['ponctuelles'] += 1
            except Exception as e:
                errors.append(f"PONCTUELLES ligne {i} : {e}")

    return stats, errors


def _calculer_dates_regle(regle, annee):
    mois_list = regle.mois_actifs if regle.mois_actifs else list(range(1, 13))
    return [d for mois in mois_list for d in [_nieme_jour_du_mois(annee, mois, regle.numero_semaine, regle.jour_semaine)] if d]


# ── Paramètres ────────────────────────────────────────────────────────────────

@staff_required
def parametres(request):
    params = Parametres.get_instance()
    if request.method == 'POST':
        params.mot_de_passe_annuel = request.POST.get('mot_de_passe_annuel', params.mot_de_passe_annuel)
        params.email_admin    = request.POST.get('email_admin',    params.email_admin)
        params.email_traiteur = request.POST.get('email_traiteur', params.email_traiteur)
        params.email_from     = request.POST.get('email_from',     params.email_from)
        params.smtp_host = request.POST.get('smtp_host', params.smtp_host)
        params.smtp_port = int(request.POST.get('smtp_port', params.smtp_port))
        params.smtp_user = request.POST.get('smtp_user', params.smtp_user)
        params.smtp_password = request.POST.get('smtp_password', params.smtp_password)
        params.smtp_tls = request.POST.get('smtp_tls') == 'on'
        params.facturation_active   = request.POST.get('facturation_active') == 'on'
        params.module_finance_actif = request.POST.get('module_finance_actif') == 'on'
        try:
            params.effectif_par_defaut = max(1, int(request.POST.get('effectif_par_defaut', 25)))
        except (ValueError, TypeError):
            pass
        # Coordonnées trésorier / RIB
        params.tresorier_nom       = request.POST.get('tresorier_nom',       params.tresorier_nom).strip()
        params.tresorier_titre     = request.POST.get('tresorier_titre',     params.tresorier_titre).strip()
        params.tresorier_email     = request.POST.get('tresorier_email',     params.tresorier_email).strip()
        params.tresorier_telephone = request.POST.get('tresorier_telephone', params.tresorier_telephone).strip()
        params.tresorier_adresse   = request.POST.get('tresorier_adresse',   params.tresorier_adresse).strip()
        params.iban                = request.POST.get('iban',                params.iban).strip()
        params.bic                 = request.POST.get('bic',                 params.bic).strip()
        params.save()
        messages.success(request, "Paramètres sauvegardés.")
        return redirect('administration:parametres')
    return render(request, 'administration/parametres.html', {'params': params})


@staff_required
def tester_smtp(request):
    if request.method != 'POST':
        return redirect('administration:parametres')
    dest = get_email_admin()
    try:
        send_mail_kellermann(
            subject="[Kellermann] Test SMTP",
            message=(
                "Cet email confirme que la configuration SMTP est fonctionnelle.\n\n"
                "Si vous recevez ce message, les paramètres SMTP sont correctement configurés."
            ),
            recipient_list=[dest],
            fail_silently=False,
        )
        messages.success(request, f"Email de test envoyé avec succès à {dest}.")
    except Exception as e:
        messages.error(request, f"Échec de l'envoi : {e}")
    return redirect('administration:parametres')


# ── Gestion des salles ────────────────────────────────────────────────────────

def planning_mensuel_global(request):
    """Planning mensuel toutes salles sur une seule feuille A4 imprimable."""
    from calendar import monthrange
    from collections import defaultdict

    today = date.today()
    try:
        annee = int(request.GET.get('annee') or today.year)
        mois  = int(request.GET.get('mois')  or today.month)
        if not (1 <= mois <= 12) or not (2010 <= annee <= 2060):
            raise ValueError
    except (ValueError, TypeError):
        annee, mois = today.year, today.month

    salles = SalleReunion.objects.filter(actif=True).order_by('nom')
    nb_jours = monthrange(annee, mois)[1]

    def _groupe_tableau(type_salle, titre):
        """Construit un tableau (lignes=dates, colonnes=salles) pour un groupe."""
        groupe_salles = list(salles.filter(type_salle=type_salle))
        if not groupe_salles:
            return None
        # Récupérer toutes les réservations du groupe en une seule requête
        resas = (ReservationSalle.objects
                 .filter(salle__in=groupe_salles, statut='validee',
                         date__year=annee, date__month=mois)
                 .select_related('loge', 'salle')
                 .order_by('date', 'heure_debut'))
        # Indexer par (date, salle_pk)
        par_date_salle = defaultdict(lambda: defaultdict(list))
        for r in resas:
            par_date_salle[r.date][r.salle_id].append(r)
        # Dates occupées (au moins une salle ce jour-là)
        dates_occupees = sorted(par_date_salle.keys())
        # Construire les lignes du tableau
        lignes = []
        for dt in dates_occupees:
            cells = [par_date_salle[dt].get(s.pk, []) for s in groupe_salles]
            lignes.append({'date': dt, 'cells': cells})
        nb_resas = sum(len(v) for d in par_date_salle.values() for v in d.values())
        return {'titre': titre, 'salles': groupe_salles, 'lignes': lignes, 'nb_resas': nb_resas}

    groupes_def = [
        ('reunion',          'Salles de réunion'),
        ('cabinet_reflexion','Cabinets de réflexion'),
        ('agapes',           'Agapes'),
    ]
    groupes = [g for g in (_groupe_tableau(t, ti) for t, ti in groupes_def) if g]

    if mois == 1:
        prev_a, prev_m = annee - 1, 12
    else:
        prev_a, prev_m = annee, mois - 1
    if mois == 12:
        next_a, next_m = annee + 1, 1
    else:
        next_a, next_m = annee, mois + 1

    MOIS_FR = ['', 'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
               'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']

    return render(request, 'administration/planning_mensuel_global.html', {
        'groupes': groupes,
        'annee': annee, 'mois': mois, 'mois_nom': MOIS_FR[mois],
        'nb_jours': nb_jours,
        'prev_a': prev_a, 'prev_m': prev_m,
        'next_a': next_a, 'next_m': next_m,
        'today': today,
    })


def planning_mensuel_salle(request, pk):
    """Planning mensuel imprimable d'une salle (format A4, à coller sur la porte)."""
    from calendar import monthrange
    from collections import defaultdict

    salle = get_object_or_404(SalleReunion, pk=pk)
    today = date.today()

    try:
        annee = int(request.GET.get('annee') or today.year)
        mois  = int(request.GET.get('mois')  or today.month)
        if not (1 <= mois <= 12) or not (2010 <= annee <= 2060):
            raise ValueError
    except (ValueError, TypeError):
        annee, mois = today.year, today.month

    salles_actives = SalleReunion.objects.filter(actif=True).order_by('nom')

    resas = (ReservationSalle.objects
             .filter(salle=salle, statut='validee',
                     date__year=annee, date__month=mois)
             .select_related('loge')
             .order_by('date', 'heure_debut'))

    par_jour = defaultdict(list)
    for r in resas:
        par_jour[r.date].append(r)

    # Jours occupés uniquement (pour tenir sur une page A4)
    jours_occupes = sorted(par_jour.items())
    nb_jours = monthrange(annee, mois)[1]

    if mois == 1:
        prev_annee, prev_mois = annee - 1, 12
    else:
        prev_annee, prev_mois = annee, mois - 1
    if mois == 12:
        next_annee, next_mois = annee + 1, 1
    else:
        next_annee, next_mois = annee, mois + 1

    MOIS_FR = ['', 'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin',
               'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']

    return render(request, 'administration/planning_mensuel_salle.html', {
        'salle': salle,
        'salles_actives': salles_actives,
        'annee': annee, 'mois': mois, 'mois_nom': MOIS_FR[mois],
        'jours_occupes': jours_occupes,
        'nb_jours': nb_jours,
        'nb_resas': sum(len(v) for _, v in jours_occupes),
        'prev_annee': prev_annee, 'prev_mois': prev_mois,
        'next_annee': next_annee, 'next_mois': next_mois,
        'today': today,
    })


@staff_required
def salles_liste(request):
    salles = SalleReunion.objects.all().order_by('nom')
    return render(request, 'administration/salles_liste.html', {
        'salles': salles,
        'nb_salles': salles.count(),
    })


@staff_required
def salle_form(request, pk=None):
    salle = get_object_or_404(SalleReunion, pk=pk) if pk else None
    if request.method == 'POST':
        try:
            data = {
                'nom': request.POST['nom'],
                'type_salle': request.POST['type_salle'],
                'capacite': int(request.POST['capacite']),
                'description': request.POST.get('description', '').strip(),
                'actif': request.POST.get('actif') == 'on',
            }
            if salle:
                for k, v in data.items():
                    setattr(salle, k, v)
                salle.save()
                messages.success(request, "Salle modifiée.")
            else:
                SalleReunion.objects.create(**data)
                messages.success(request, "Salle ajoutée.")
            return redirect('administration:salles_liste')
        except Exception as e:
            messages.error(request, f"Erreur : {e}")

    return render(request, 'administration/salle_form.html', {
        'salle': salle,
        'type_choices': SalleReunion.TYPE_CHOICES,
    })


@staff_required
def salle_supprimer(request, pk):
    salle = get_object_or_404(SalleReunion, pk=pk)
    if request.method == 'POST':
        salle.delete()
        messages.success(request, "Salle supprimée.")
        return redirect('administration:salles_liste')
    return render(request, 'administration/salle_supprimer.html', {'salle': salle})


def _couverts_admin(t):
    """(valeur_int, est_estimation)
    est_estimation=True + valeur=0  →  non renseigné (afficher '~?')
    est_estimation=True + valeur>0  →  estimation via effectif_moyen_agapes
    est_estimation=False            →  valeur confirmée
    """
    nombre = getattr(t, 'nombre_repas', 0) or 0
    if nombre > 0:
        return (nombre, False)
    loge = getattr(t, 'loge', None)
    if loge is not None:
        effectif = getattr(loge, 'effectif_moyen_agapes', 0) or 0
        if effectif > 0:
            return (effectif, True)
    # Aucune donnée disponible — signalé comme estimation inconnue
    return (0, True)


@staff_required
def agapes_traiteur(request):
    """Vue synthétique agapes + banquets pour le traiteur."""
    today = date.today()
    annee_courante = today.year if today.month >= 9 else today.year - 1
    annee_param = int(request.GET.get('annee', annee_courante))
    debut_saison = date(annee_param, 9, 1)
    fin_saison   = date(annee_param + 1, 6, 30)

    # Tenues avec agapes
    tenues = (
        Reservation.objects
        .select_related('loge', 'temple')
        .filter(
            besoin_agapes=True,
            statut='validee',
            date__gte=debut_saison,
            date__lte=fin_saison,
        )
        .order_by('date')
    )

    # Banquets (ReservationSalle type agapes)
    banquets = (
        ReservationSalle.objects
        .select_related('salle')
        .filter(
            salle__type_salle='agapes',
            statut='validee',
            date__gte=debut_saison,
            date__lte=fin_saison,
        )
        .order_by('date')
    )

    # Fusion en liste normalisée
    lignes = []
    for t in tenues:
        couverts, est_estim = _couverts_admin(t)
        lignes.append({
            'date':           t.date,
            'organisation':   t.loge.nom if t.loge else (t.nom_organisation or t.nom_demandeur),
            'type':           'Tenue + agapes',
            'couverts':       couverts,
            'est_estimation': est_estim,
            'lieu':           str(t.temple),
            'horaires':       f"{t.heure_debut:%H:%M} – {t.heure_fin:%H:%M}",
            'commentaire':    t.commentaire,
        })
    for b in banquets:
        lignes.append({
            'date':           b.date,
            'organisation':   b.organisation or b.nom_demandeur,
            'type':           "Banquet d'ordre",
            'couverts':       b.nombre_participants,
            'est_estimation': False,
            'lieu':           str(b.salle),
            'horaires':       f"{b.heure_debut:%H:%M} – {b.heure_fin:%H:%M}",
            'commentaire':    b.commentaire,
        })
    lignes.sort(key=lambda x: x['date'])

    # Totaux par mois — tous les mois de la saison, même vides
    MOIS_ORDRE = [9, 10, 11, 12, 1, 2, 3, 4, 5, 6]
    MOIS_NOMS  = {1:'Janvier',2:'Février',3:'Mars',4:'Avril',5:'Mai',6:'Juin',
                  9:'Septembre',10:'Octobre',11:'Novembre',12:'Décembre'}
    totaux_mois = {}
    for m in MOIS_ORDRE:
        sous_liste = [l for l in lignes if l['date'].month == m]
        totaux_mois[m] = {
            'nom':            MOIS_NOMS[m],
            'lignes':         sous_liste,
            'total':          sum(l['couverts'] for l in sous_liste),
            'has_estimations': any(l['est_estimation'] for l in sous_liste),
        }

    context = {
        'lignes':        lignes,
        'totaux_mois':   totaux_mois,
        'total_saison':  sum(l['couverts'] for l in lignes),
        'has_estimations': any(l['est_estimation'] for l in lignes),
        'annee':         annee_param,
        'annees':        list(range(annee_courante - 2, annee_courante + 4)),
        'saison_label':  f"{annee_param}/{annee_param + 1}",
        'mois_liste':    [(m, MOIS_NOMS[m]) for m in MOIS_ORDRE],
    }
    return render(request, 'administration/agapes_traiteur.html', context)


@staff_required
def agapes_export_excel(request):
    """Export Excel agapes/banquets — période et type filtrables."""
    from datetime import datetime as dt
    today = date.today()
    annee_courante = today.year if today.month >= 9 else today.year - 1

    # Paramètres de filtrage
    annee_param  = int(request.GET.get('annee', annee_courante))
    date_debut_s = request.GET.get('date_debut', '')
    date_fin_s   = request.GET.get('date_fin', '')
    type_export  = request.GET.get('type_export', 'tout')  # tout | agapes | banquet

    try:
        debut_saison = dt.strptime(date_debut_s, '%Y-%m-%d').date() if date_debut_s else date(annee_param, 9, 1)
        fin_saison   = dt.strptime(date_fin_s,   '%Y-%m-%d').date() if date_fin_s   else date(annee_param + 1, 6, 30)
    except ValueError:
        debut_saison = date(annee_param, 9, 1)
        fin_saison   = date(annee_param + 1, 6, 30)

    tenues = (
        Reservation.objects
        .select_related('loge', 'temple')
        .filter(besoin_agapes=True, statut='validee',
                date__gte=debut_saison, date__lte=fin_saison)
        .order_by('date')
    )
    banquets = (
        ReservationSalle.objects
        .select_related('salle')
        .filter(salle__type_salle='agapes', statut='validee',
                date__gte=debut_saison, date__lte=fin_saison)
        .order_by('date')
    )
    if type_export == 'agapes':
        banquets = banquets.none()
    elif type_export == 'banquet':
        tenues = tenues.none()

    lignes = []
    for t in tenues:
        couverts, est_estim = _couverts_admin(t)
        couverts_affiche = f"~{couverts} (estim.)" if est_estim else couverts
        lignes.append((
            t.date,
            t.loge.nom if t.loge else (t.nom_organisation or t.nom_demandeur),
            'Tenue + agapes',
            couverts_affiche,
            couverts,
            str(t.temple),
            f"{t.heure_debut:%H:%M} – {t.heure_fin:%H:%M}",
            t.commentaire,
        ))
    for b in banquets:
        lignes.append((
            b.date,
            b.organisation or b.nom_demandeur,
            "Banquet d'ordre",
            b.nombre_participants,
            b.nombre_participants,
            str(b.salle),
            f"{b.heure_debut:%H:%M} – {b.heure_fin:%H:%M}",
            b.commentaire,
        ))
    lignes.sort(key=lambda x: x[0])

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Agapes {debut_saison:%d/%m/%Y}-{fin_saison:%d/%m/%Y}"[:31]

    # Styles
    hf    = Font(bold=True, color="C8A84B")
    hfill = PatternFill("solid", fgColor="0F2137")
    ctr   = Alignment(horizontal="center", vertical="center")
    thin  = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'), bottom=Side(style='thin'),
    )
    total_fill = PatternFill("solid", fgColor="F1F5F9")
    total_font = Font(bold=True)

    headers = ["Date", "Loge / Organisation", "Type", "Couverts", "Lieu", "Horaires", "Commentaire"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = hf; cell.fill = hfill; cell.alignment = ctr; cell.border = thin
    ws.row_dimensions[1].height = 20

    col_widths = [14, 36, 20, 12, 22, 18, 40]
    for i, w in enumerate(col_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    MOIS_NOMS = {1:'Janvier',2:'Février',3:'Mars',4:'Avril',5:'Mai',6:'Juin',
                 7:'Juillet',8:'Août',9:'Septembre',10:'Octobre',11:'Novembre',12:'Décembre'}

    # Construire l'ordre des mois couverts par la période réelle
    mois_presents = sorted({l[0].month for l in lignes}, key=lambda m: (m < debut_saison.month, m))
    # Fallback saison classique si aucune donnée
    if not mois_presents:
        mois_presents = []

    # Tuple layout : (date_obj, organisation, type, couverts_affiche, couverts_num, lieu, horaires, commentaire)
    row_idx = 2
    for mois in mois_presents:
        mois_lignes = sorted([l for l in lignes if l[0].month == mois], key=lambda l: l[0])
        if not mois_lignes:
            continue
        # Séparateur de mois
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=7)
        sep = ws.cell(row=row_idx, column=1, value=MOIS_NOMS[mois].upper())
        sep.font = Font(bold=True, color="0F2137")
        sep.fill = PatternFill("solid", fgColor="E2E8F0")
        sep.alignment = ctr; sep.border = thin
        row_idx += 1
        # Lignes — 7 colonnes Excel : date, org, type, couverts, lieu, horaires, commentaire
        for l in mois_lignes:
            excel_row = [l[0].strftime('%d/%m/%Y'), l[1], l[2], l[3], l[5], l[6], l[7]]
            for col, val in enumerate(excel_row, 1):
                c = ws.cell(row=row_idx, column=col, value=val)
                c.border = thin
                if col == 4:  # Couverts
                    c.alignment = ctr
            row_idx += 1
        # Total mois (valeur numérique = index 4)
        total = sum(l[4] for l in mois_lignes)
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=3)
        ws.cell(row=row_idx, column=1, value=f"Total {MOIS_NOMS[mois]}").font = total_font
        ws.cell(row=row_idx, column=1).fill = total_fill
        ws.cell(row=row_idx, column=1).border = thin
        tc = ws.cell(row=row_idx, column=4, value=total)
        tc.font = total_font; tc.fill = total_fill
        tc.alignment = ctr; tc.border = thin
        for col in range(5, 8):
            ws.cell(row=row_idx, column=col).fill = total_fill
            ws.cell(row=row_idx, column=col).border = thin
        row_idx += 1

    # Total saison
    total_saison = sum(l[4] for l in lignes)
    row_idx += 1
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=3)
    ws.cell(row=row_idx, column=1, value=f"TOTAL  {debut_saison:%d/%m/%Y} → {fin_saison:%d/%m/%Y}").font = Font(bold=True, color="C8A84B")
    ws.cell(row=row_idx, column=1).fill = PatternFill("solid", fgColor="0F2137")
    ws.cell(row=row_idx, column=1).border = thin
    ts = ws.cell(row=row_idx, column=4, value=total_saison)
    ts.font = Font(bold=True, color="C8A84B")
    ts.fill = PatternFill("solid", fgColor="0F2137")
    ts.alignment = ctr; ts.border = thin

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    periode_label = f"{debut_saison:%d%m%Y}-{fin_saison:%d%m%Y}"
    response['Content-Disposition'] = f'attachment; filename="agapes_{periode_label}.xlsx"'
    wb.save(response)
    return response


@staff_required
def agapes_export_pdf(request):
    """Export PDF de la synthèse agapes/banquets (mensuel ou 7 jours)."""
    from io import BytesIO
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT

    today = date.today()
    annee_courante = today.year if today.month >= 9 else today.year - 1
    annee_param = int(request.GET.get('annee', annee_courante))
    periode = request.GET.get('periode', 'mensuel')
    mois_param = request.GET.get('mois')

    MOIS_NOMS = {1:'Janvier',2:'Février',3:'Mars',4:'Avril',5:'Mai',6:'Juin',
                 7:'Juillet',8:'Août',9:'Septembre',10:'Octobre',11:'Novembre',12:'Décembre'}
    JOURS_FR  = {0:'Lun',1:'Mar',2:'Mer',3:'Jeu',4:'Ven',5:'Sam',6:'Dim'}

    if periode == 'hebdo':
        date_debut = today
        date_fin   = today + timedelta(days=6)
        titre_periode = f"7 prochains jours ({date_debut.strftime('%d/%m')} – {date_fin.strftime('%d/%m/%Y')})"
        nom_fichier = f"agapes_7jours_{today.strftime('%Y%m%d')}.pdf"
    else:
        if mois_param:
            mois_int = int(mois_param)
        else:
            mois_int = today.month
        annee_mois = annee_param if mois_int >= 9 else annee_param + 1
        import calendar as _cal
        dernier_jour = _cal.monthrange(annee_mois, mois_int)[1]
        date_debut = date(annee_mois, mois_int, 1)
        date_fin   = date(annee_mois, mois_int, dernier_jour)
        titre_periode = f"{MOIS_NOMS[mois_int]} {annee_mois}"
        nom_fichier = f"agapes_{annee_mois}_{mois_int:02d}.pdf"

    # Requêtes
    tenues = (
        Reservation.objects
        .select_related('loge', 'temple')
        .filter(besoin_agapes=True, statut='validee',
                date__gte=date_debut, date__lte=date_fin)
        .order_by('date')
    )
    banquets = (
        ReservationSalle.objects
        .select_related('salle')
        .filter(salle__type_salle='agapes', statut='validee',
                date__gte=date_debut, date__lte=date_fin)
        .order_by('date')
    )

    lignes = []
    for t in tenues:
        lignes.append({
            'date':         t.date,
            'organisation': t.loge.nom if t.loge else (t.nom_organisation or t.nom_demandeur),
            'type':         'Tenue + agapes',
            'couverts':     t.nombre_repas,
            'lieu':         str(t.temple),
            'horaires':     f"{t.heure_debut:%H:%M}–{t.heure_fin:%H:%M}",
        })
    for b in banquets:
        lignes.append({
            'date':         b.date,
            'organisation': b.organisation or b.nom_demandeur,
            'type':         "Banquet d'ordre",
            'couverts':     b.nombre_participants,
            'lieu':         str(b.salle),
            'horaires':     f"{b.heure_debut:%H:%M}–{b.heure_fin:%H:%M}",
        })
    lignes.sort(key=lambda x: x['date'])

    # Couleurs
    C_NAVY  = colors.HexColor('#0F2137')
    C_GOLD  = colors.HexColor('#C8A84B')
    C_LIGHT = colors.HexColor('#F8FAFC')
    C_TOTAL = colors.HexColor('#E2E8F0')

    # Construction du PDF
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        leftMargin=1.5*cm, rightMargin=1.5*cm,
        topMargin=1.5*cm, bottomMargin=2*cm,
    )

    sty_titre = ParagraphStyle('titre', fontSize=16, textColor=C_NAVY,
                               spaceAfter=4, fontName='Helvetica-Bold')
    sty_sous  = ParagraphStyle('sous',  fontSize=11, textColor=C_GOLD,
                               spaceAfter=12, fontName='Helvetica-Bold')
    sty_pied  = ParagraphStyle('pied',  fontSize=8,  textColor=colors.grey,
                               alignment=TA_CENTER)

    story = []

    # En-tête
    story.append(Paragraph("Kellermann — Recapitulatif Agapes", sty_titre))
    story.append(Paragraph(titre_periode, sty_sous))

    if not lignes:
        story.append(Paragraph("Aucun evenement sur cette periode.", ParagraphStyle('x', fontSize=10)))
    else:
        # Tableau
        headers = ["Date", "Loge / Organisation", "Type", "Couverts", "Lieu", "Horaires"]
        col_widths = [2.5*cm, 5.5*cm, 3.2*cm, 2*cm, 3.2*cm, 2.6*cm]

        table_data = [headers]
        for l in lignes:
            jour_fr = JOURS_FR.get(l['date'].weekday(), '')
            table_data.append([
                f"{jour_fr} {l['date'].strftime('%d/%m/%Y')}",
                l['organisation'],
                l['type'],
                str(l['couverts']),
                l['lieu'],
                l['horaires'],
            ])

        # Ligne total
        total = sum(l['couverts'] for l in lignes)
        table_data.append(["", "TOTAL", "", str(total), "", ""])

        tbl = Table(table_data, colWidths=col_widths, repeatRows=1)

        n = len(table_data)
        style = TableStyle([
            # En-tête
            ('BACKGROUND',   (0,0), (-1,0),  C_NAVY),
            ('TEXTCOLOR',    (0,0), (-1,0),  C_GOLD),
            ('FONTNAME',     (0,0), (-1,0),  'Helvetica-Bold'),
            ('FONTSIZE',     (0,0), (-1,0),  8),
            ('ALIGN',        (0,0), (-1,0),  'CENTER'),
            ('BOTTOMPADDING',(0,0), (-1,0),  6),
            ('TOPPADDING',   (0,0), (-1,0),  6),
            # Corps
            ('FONTNAME',     (0,1), (-1,n-2), 'Helvetica'),
            ('FONTSIZE',     (0,1), (-1,n-2), 8),
            ('ROWBACKGROUNDS',(0,1),(-1,n-2), [colors.white, C_LIGHT]),
            ('ALIGN',        (3,1), (3,n-2),  'CENTER'),
            ('FONTNAME',     (3,1), (3,n-2),  'Helvetica-Bold'),
            # Ligne total
            ('BACKGROUND',   (0,n-1), (-1,n-1), C_TOTAL),
            ('FONTNAME',     (0,n-1), (-1,n-1), 'Helvetica-Bold'),
            ('FONTSIZE',     (0,n-1), (-1,n-1), 9),
            ('ALIGN',        (1,n-1), (1,n-1),  'RIGHT'),
            ('ALIGN',        (3,n-1), (3,n-1),  'CENTER'),
            ('TEXTCOLOR',    (0,n-1), (-1,n-1), C_NAVY),
            ('TOPPADDING',   (0,n-1), (-1,n-1), 6),
            ('BOTTOMPADDING',(0,n-1), (-1,n-1), 6),
            # Bordures
            ('GRID',         (0,0),  (-1,-1),  0.4, colors.HexColor('#CBD5E1')),
            ('BOX',          (0,0),  (-1,-1),  1,   C_NAVY),
        ])
        tbl.setStyle(style)
        story.append(tbl)
        story.append(Spacer(1, 0.5*cm))

    # Pied de page
    story.append(Spacer(1, 0.3*cm))
    story.append(Paragraph(
        f"Document genere le {today.strftime('%d/%m/%Y')} — Temples Kellermann",
        sty_pied,
    ))

    doc.build(story)
    buf.seek(0)
    response = HttpResponse(buf, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{nom_fichier}"'
    return response


def _nieme_jour_du_mois(annee, mois, n, jour):
    premier = date(annee, mois, 1)
    dernier = date(annee, mois, calendar.monthrange(annee, mois)[1])
    if n > 0:
        delta = (jour - premier.weekday()) % 7
        cible = premier + timedelta(days=delta + (n - 1) * 7)
        return cible if cible.month == mois else None
    else:
        delta = (dernier.weekday() - jour) % 7
        cible = dernier - timedelta(days=delta)
        return cible if cible.month == mois else None


# ── Réservation directe (admin) ───────────────────────────────────────────────

def _to_time(val):
    """Convertit 'HH:MM' en datetime.time (ou renvoie tel quel si déjà un time)."""
    from datetime import datetime, time as _time
    if isinstance(val, _time):
        return val
    return datetime.strptime(val, "%H:%M").time()


def _temple_occupe(temple, date_r, hd_t, hf_t):
    if Reservation.objects.filter(
        temple=temple, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
        statut__in=['attente', 'validee'],
    ).exists():
        return True
    if Indisponibilite.objects.filter(
        temples=temple, date_debut__lte=date_r, date_fin__gte=date_r,
    ).exists():
        return True
    return False


def _salle_occupee(salle, date_r, hd_t, hf_t):
    if ReservationSalle.objects.filter(
        salle=salle, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
        statut__in=['attente', 'validee'],
    ).exists():
        return True
    if BlocageCreneaux.objects.filter(
        salles=salle, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
    ).exists():
        return True
    if Indisponibilite.objects.filter(
        salles=salle, date_debut__lte=date_r, date_fin__gte=date_r,
    ).exists():
        return True
    return False


_SALLE_FIELD_IDS = {
    "reunion": "id_salle_reunion",
    "cabinet": "id_salle_cabinet",
    "agapes":  "id_salle_agapes",
}


def _cabinets_libres(date_r, hd, hf):
    """Liste des cabinets de réflexion libres sur le créneau."""
    hd_t = _to_time(hd)
    hf_t = _to_time(hf)
    libres = []
    for c in SalleReunion.objects.filter(
        type_salle='cabinet_reflexion', actif=True,
    ).order_by('nom'):
        if not _salle_occupee(c, date_r, hd_t, hf_t):
            libres.append(c)
    return libres


def _cabinets_etat(date_r, hd, hf):
    """État de chaque cabinet (libre / occupé par qui) sur le créneau, par nom."""
    hd_t = _to_time(hd)
    hf_t = _to_time(hf)
    etat = []
    for c in SalleReunion.objects.filter(
        type_salle='cabinet_reflexion', actif=True,
    ).order_by('nom'):
        occ = []
        for r in ReservationSalle.objects.filter(
            salle=c, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
            statut__in=['attente', 'validee'],
        ).select_related('loge'):
            occ.append(r.organisation or (r.loge.nom if r.loge else r.nom_demandeur))
        etat.append({'nom': c.nom, 'libre': not occ, 'detail': ', '.join(occ)})
    return etat


def _grille_congres(temples, date_debut, date_fin, hd, hf, salles=None):
    """Grille de disponibilité d'un congrès : pour chaque jour et chaque temple,
    libre ou occupé (avec détail), plus l'état des salles de réunion."""
    from datetime import timedelta
    hd_t = _to_time(hd)
    hf_t = _to_time(hf)
    fin = date_fin or date_debut
    jours_list = []
    j = date_debut
    while j <= fin:
        jours_list.append(j)
        j += timedelta(days=1)

    grille = []
    nb_conflits = 0
    for jour in jours_list:
        cells = []
        for tp in temples:
            occup = []
            for r in Reservation.objects.filter(
                temple=tp, date=jour, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
                statut__in=['attente', 'validee'],
            ).select_related('loge'):
                qui = r.loge or r.nom_organisation or r.nom_demandeur
                occup.append(f"{r.heure_debut:%H:%M}–{r.heure_fin:%H:%M} {qui}")
            for i in Indisponibilite.objects.filter(
                temples=tp, date_debut__lte=jour, date_fin__gte=jour,
            ):
                occup.append(f"indispo : {i.motif}")
            libre = not occup
            if not libre:
                nb_conflits += 1
            cells.append({'temple': str(tp), 'libre': libre, 'detail': ' ; '.join(occup)})
        grille.append({'date': jour, 'cells': cells})

    salles_etat = []
    for s in (salles or []):
        occ_days = [jour.strftime('%d/%m') for jour in jours_list
                    if _salle_occupee(s, jour, hd_t, hf_t)]
        if occ_days:
            nb_conflits += 1
        salles_etat.append({'nom': str(s), 'libre': not occ_days, 'detail': ', '.join(occ_days)})

    return {'temples': [str(t) for t in temples], 'jours': grille,
            'salles': salles_etat, 'nb_conflits': nb_conflits}


def _analyser_disponibilite(type_resa, ressource, date_r, hd, hf):
    """Renvoie (conflits, alternatives) pour la ressource et le créneau demandés."""
    conflits = []
    alternatives = []
    if not ressource:
        return conflits, alternatives
    hd_t = _to_time(hd)
    hf_t = _to_time(hf)

    if type_resa == "temple":
        temple = ressource
        for r in Reservation.objects.filter(
            temple=temple, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
            statut__in=['attente', 'validee'],
        ).select_related('loge'):
            qui = r.loge or r.nom_organisation or r.nom_demandeur
            conflits.append(f"{r.heure_debut:%H:%M}–{r.heure_fin:%H:%M} : {qui} ({r.get_statut_display()})")
        for i in Indisponibilite.objects.filter(
            temples=temple, date_debut__lte=date_r, date_fin__gte=date_r,
        ):
            conflits.append(f"Indisponibilité : {i.motif}")
        if conflits:
            for t in Temple.objects.exclude(pk=temple.pk).order_by('nom'):
                if not _temple_occupe(t, date_r, hd_t, hf_t):
                    alternatives.append({'field': 'id_temple', 'id': t.pk, 'label': str(t)})
    else:
        salle = ressource
        for r in ReservationSalle.objects.filter(
            salle=salle, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
            statut__in=['attente', 'validee'],
        ).select_related('loge'):
            qui = r.organisation or (r.loge.nom if r.loge else r.nom_demandeur)
            conflits.append(f"{r.heure_debut:%H:%M}–{r.heure_fin:%H:%M} : {qui} — {r.objet} ({r.get_statut_display()})")
        for b in BlocageCreneaux.objects.filter(
            salles=salle, date=date_r, heure_debut__lt=hf_t, heure_fin__gt=hd_t,
        ):
            conflits.append(f"Blocage {b.heure_debut:%H:%M}–{b.heure_fin:%H:%M} : {b.motif}")
        for i in Indisponibilite.objects.filter(
            salles=salle, date_debut__lte=date_r, date_fin__gte=date_r,
        ):
            conflits.append(f"Indisponibilité : {i.motif}")
        if conflits:
            champ = _SALLE_FIELD_IDS.get(type_resa, "id_salle_agapes")
            for s in SalleReunion.objects.filter(
                actif=True, type_salle=salle.type_salle,
            ).exclude(pk=salle.pk).order_by('nom'):
                if not _salle_occupee(s, date_r, hd_t, hf_t):
                    alternatives.append({'field': champ, 'id': s.pk, 'label': str(s)})
    return conflits, alternatives


@staff_required
def reservation_directe(request):
    """Créer une réservation directement validée, avec contrôle de disponibilité."""
    from temple_project.apps.traiteur.forms import ReservationDirecteForm

    form = ReservationDirecteForm(request.POST or None)
    conflits = []
    alternatives = []
    dispo_verifiee = False
    creneau = None

    if request.method == "POST" and form.is_valid():
        cd        = form.cleaned_data
        type_resa = cd["type_resa"]
        loge      = cd.get("loge")
        org       = cd.get("organisation") or ""
        nom_dem   = cd.get("nom_demandeur") or ""
        email_dem = cd.get("email_demandeur") or ""
        date_r    = cd["date"]
        hd        = cd["heure_debut"]
        hf        = cd["heure_fin"]
        couverts  = cd.get("nombre_repas") or 0
        note      = cd.get("note") or ""
        action    = request.POST.get("action", "creer")
        forcer    = request.POST.get("forcer") == "on"

        # ── Cas particulier : cabinets de réflexion (par quantité 1/2/3) ─────
        if type_resa == "cabinet":
            nb = int(cd.get("nombre_cabinets") or 1)
            libres = _cabinets_libres(date_r, hd, hf)
            etat = _cabinets_etat(date_r, hd, hf)
            nb_libres = len(libres)
            conflits = []
            if nb_libres < nb:
                conflits = [f"Seulement {nb_libres} cabinet(s) libre(s) sur ce créneau "
                            f"(vous en demandez {nb})."]
            creneau = {'date': date_r, 'hd': hd, 'hf': hf,
                       'ressource': f"{nb} cabinet(s) de réflexion"}
            ctx_cab = {
                "form": form, "conflits": conflits, "alternatives": [],
                "dispo_verifiee": True, "creneau": creneau,
                "cabinets_libres_count": nb_libres, "cabinets_etat": etat,
            }
            if action == "verifier":
                return render(request, "administration/reservation_directe.html", ctx_cab)
            if not nom_dem or not email_dem:
                messages.error(request, "Le nom et l'email du demandeur sont requis pour créer la réservation.")
                return render(request, "administration/reservation_directe.html", ctx_cab)
            if conflits and not forcer:
                messages.warning(request, "Pas assez de cabinets libres : réservation non créée. "
                                          "Réduisez le nombre ou cochez « Forcer ».")
                return render(request, "administration/reservation_directe.html",
                              {**ctx_cab, "bloque": True})
            # Choix des cabinets : libres en priorité, puis occupés si on force
            cibles = list(libres)
            if len(cibles) < nb:
                occupes = [c for c in SalleReunion.objects.filter(
                    type_salle='cabinet_reflexion', actif=True).order_by('nom')
                    if c not in libres]
                cibles = (cibles + occupes)[:nb]
            else:
                cibles = cibles[:nb]
            crees = []
            for cab in cibles:
                rs = ReservationSalle.objects.create(
                    loge=loge, salle=cab, date=date_r, heure_debut=hd, heure_fin=hf,
                    statut="validee", nom_demandeur=nom_dem, email_demandeur=email_dem,
                    organisation=loge.nom if loge else org,
                    objet=note or "Cabinet de réflexion", nombre_cabinets=1, commentaire=note,
                )
                crees.append(rs)
            noms = ', '.join(c.salle.nom for c in crees)
            messages.success(request, f"{len(crees)} cabinet(s) de réflexion réservé(s) et validé(s) : {noms}.")
            log_evenement('creation_reservation_directe',
                f"Réservation directe cabinets : {loge.nom if loge else org} — "
                f"{date_r:%d/%m/%Y} {hd}–{hf} ({len(crees)} cabinet(s))",
                request=request, objet=crees[0] if crees else None)
            return redirect("administration:tableau_de_bord")

        # ── Congrès multi-temples ────────────────────────────────────────────
        if type_resa == "congres":
            temples_c = list(cd.get("temples_congres") or [])
            date_fin_c = cd.get("date_fin")
            grille = _grille_congres(temples_c, date_r, date_fin_c, hd, hf,
                                     salles=list(cd.get("salles_reunion") or []))
            conflits_exist = grille['nb_conflits'] > 0
            creneau = {'date': date_r, 'hd': hd, 'hf': hf, 'date_fin': date_fin_c,
                       'ressource': "Congrès — " + ", ".join(str(t) for t in temples_c)}
            ctx_c = {"form": form, "alternatives": [], "dispo_verifiee": True,
                     "creneau": creneau, "grille_congres": grille}
            if action == "verifier":
                return render(request, "administration/reservation_directe.html", ctx_c)
            if not nom_dem or not email_dem:
                messages.error(request, "Le nom et l'email du demandeur sont requis pour créer la réservation.")
                return render(request, "administration/reservation_directe.html", ctx_c)
            if conflits_exist and not forcer:
                messages.warning(request, "Conflit détecté sur le congrès : réservation non créée. "
                                          "Consultez la grille de disponibilité ou cochez « Forcer ».")
                return render(request, "administration/reservation_directe.html", {**ctx_c, "bloque": True})
            premier = None
            for tp in temples_c:
                r = Reservation.objects.create(
                    loge=loge, nom_organisation=org, temple=tp,
                    type_reservation='congres', sous_type='standard', statut='validee',
                    date=date_r, date_fin=date_fin_c, heure_debut=hd, heure_fin=hf,
                    besoin_agapes=couverts > 0, nombre_repas=couverts,
                    nom_demandeur=nom_dem, email_demandeur=email_dem, commentaire=note,
                )
                r.tarif = tarif_reservation(r)
                r.save(update_fields=['tarif'])
                if premier is None:
                    premier = r
            org_nom = loge.nom if loge else org
            for salle in cd.get('salles_reunion') or []:
                ReservationSalle.objects.create(
                    loge=loge, salle=salle, date=date_r, heure_debut=hd, heure_fin=hf,
                    statut='validee', nom_demandeur=nom_dem, email_demandeur=email_dem,
                    organisation=org_nom, objet='Congrès', nombre_participants=couverts,
                    commentaire=note,
                )
            messages.success(request, f"Congrès créé et validé sur {len(temples_c)} temple(s).")
            log_evenement('creation_reservation_directe',
                f"Congrès direct : {org_nom} — {date_r:%d/%m/%Y}"
                + (f" → {date_fin_c:%d/%m/%Y}" if date_fin_c else "")
                + f" ({len(temples_c)} temple(s))",
                request=request, objet=premier)
            return redirect("administration:tableau_de_bord")

        ressource = cd.get("temple") if type_resa == "exceptionnelle" else form.salle_choisie()
        type_dispo = 'temple' if type_resa == "exceptionnelle" else type_resa

        # ── Contrôle de disponibilité ───────────────────────────────────────
        conflits, alternatives = _analyser_disponibilite(type_dispo, ressource, date_r, hd, hf)
        dispo_verifiee = True
        creneau = {'date': date_r, 'hd': hd, 'hf': hf, 'ressource': ressource}

        occupants_rec = (_occupants_recurrents(ressource, date_r, hd, hf)
                         if type_dispo == 'temple' and conflits else [])

        ctx_dispo = {
            "form": form, "conflits": conflits, "alternatives": alternatives,
            "dispo_verifiee": dispo_verifiee, "creneau": creneau,
            "occupants_recurrents": occupants_rec,
            "echange_next": "administration:reservation_directe",
        }

        # Bouton « Vérifier la disponibilité » : on affiche le résultat sans créer.
        # Aucune saisie du demandeur n'est requise à ce stade.
        if action == "verifier":
            return render(request, "administration/reservation_directe.html", ctx_dispo)

        # À partir d'ici on crée : le demandeur devient obligatoire
        if not nom_dem or not email_dem:
            messages.error(request, "Le nom et l'email du demandeur sont requis pour créer la réservation.")
            return render(request, "administration/reservation_directe.html", ctx_dispo)

        # Blocage si conflit non forcé
        if conflits and not forcer:
            messages.warning(
                request,
                "Conflit détecté : la réservation n'a pas été créée. "
                "Choisissez une alternative ou cochez « Forcer malgré le conflit »."
            )
            return render(request, "administration/reservation_directe.html",
                          {**ctx_dispo, "bloque": True})

        if type_resa == "exceptionnelle":
            temple = cd["temple"]
            resa = Reservation.objects.create(
                loge=loge,
                nom_organisation=org,
                temple=temple,
                type_reservation="exceptionnelle",
                sous_type="standard",
                statut="validee",
                date=date_r,
                heure_debut=hd,
                heure_fin=hf,
                besoin_agapes=couverts > 0,
                nombre_repas=couverts,
                nom_demandeur=nom_dem,
                email_demandeur=email_dem,
                commentaire=note,
            )
            resa.tarif = tarif_reservation(resa)
            resa.save(update_fields=['tarif'])
            messages.success(request, "Réservation temple créée et validée.")
            log_evenement('creation_reservation_directe',
                f"Réservation directe temple : {loge or org} — {date_r:%d/%m/%Y} {hd}–{hf} ({temple})",
                request=request, objet=resa)
        else:
            salle = ressource
            objet_defaut = {
                "reunion": "Réunion",
                "cabinet": "Cabinet de réflexion",
                "agapes":  "Agapes",
            }.get(type_resa, "Réservation")
            resa_salle = ReservationSalle.objects.create(
                loge=loge,
                salle=salle,
                date=date_r,
                heure_debut=hd,
                heure_fin=hf,
                statut="validee",
                nom_demandeur=nom_dem,
                email_demandeur=email_dem,
                organisation=loge.nom if loge else org,
                objet=note or objet_defaut,
                nombre_participants=couverts,
                commentaire=note,
            )
            messages.success(request, "Réservation créée et validée.")
            log_evenement('creation_reservation_directe',
                f"Réservation directe {type_resa} : {loge.nom if loge else org} — {date_r:%d/%m/%Y} {hd}–{hf} ({salle})",
                request=request, objet=resa_salle)

        return redirect("administration:tableau_de_bord")

    return render(request, "administration/reservation_directe.html", {
        "form": form, "conflits": conflits, "alternatives": alternatives,
        "dispo_verifiee": dispo_verifiee, "creneau": creneau,
    })


# ── Journal de traçabilité ────────────────────────────────────────────────────

@staff_required
def journal(request):
    """Journal de traçabilité — accès staff uniquement."""
    from django.contrib.auth import get_user_model
    from django.core.paginator import Paginator

    if not request.user.is_staff:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Accès réservé aux administrateurs.")

    User = get_user_model()

    qs = JournalEvenement.objects.select_related('utilisateur').order_by('-date_heure')

    # ── Filtres ───────────────────────────────────────────────────────────────
    f_type       = request.GET.get('type', '').strip()
    f_date_debut = request.GET.get('date_debut', '').strip()
    f_date_fin   = request.GET.get('date_fin', '').strip()
    f_loge       = request.GET.get('loge', '').strip()
    f_user       = request.GET.get('utilisateur', '').strip()

    if f_type:
        qs = qs.filter(type_evenement=f_type)
    if f_date_debut:
        try:
            from datetime import date as _date
            qs = qs.filter(date_heure__date__gte=_date.fromisoformat(f_date_debut))
        except ValueError:
            pass
    if f_date_fin:
        try:
            from datetime import date as _date
            qs = qs.filter(date_heure__date__lte=_date.fromisoformat(f_date_fin))
        except ValueError:
            pass
    if f_loge:
        qs = qs.filter(objet_type='loge', objet_id=f_loge)
    if f_user:
        qs = qs.filter(utilisateur_id=f_user)

    # ── Pagination ────────────────────────────────────────────────────────────
    paginator   = Paginator(qs, 50)
    page_number = request.GET.get('page', 1)
    page_obj    = paginator.get_page(page_number)

    # GET params sans 'page' (pour les liens de pagination)
    get_copy = request.GET.copy()
    get_copy.pop('page', None)
    get_params = get_copy.urlencode()

    # Données pour les selects de filtres
    types_choices    = JournalEvenement.TYPE_CHOICES
    loges_list       = Loge.objects.order_by('nom')
    utilisateurs_list = User.objects.filter(
        evenements_journal__isnull=False
    ).distinct().order_by('username')

    return render(request, 'administration/journal.html', {
        'page_obj':          page_obj,
        'paginator':         paginator,
        'get_params':        get_params,
        'types_choices':     types_choices,
        'loges_list':        loges_list,
        'utilisateurs_list': utilisateurs_list,
        'f_type':            f_type,
        'f_date_debut':      f_date_debut,
        'f_date_fin':        f_date_fin,
        'f_loge':            f_loge,
        'f_user':            f_user,
        'total':             qs.count(),
    })


# ── Gestion des accès portail ─────────────────────────────────────────────────

@staff_required
def portail_acces_admin(request):
    if request.method == 'POST':
        action  = request.POST.get('action')
        loge_id = request.POST.get('loge_id')
        loge    = get_object_or_404(Loge, pk=loge_id)

        if action == 'creer_acces':
            existant = DemandeAccesPortail.objects.filter(loge=loge, statut='validee').first()
            if existant:
                messages.info(request, f"Un accès actif existe déjà pour {loge.nom}.")
            else:
                DemandeAccesPortail.objects.create(
                    loge=loge,
                    nom_venerable='Administration',
                    email=loge.email or '',
                    statut='validee',
                )
                messages.success(request, f"Accès portail créé pour {loge.nom}.")
                log_evenement('creation_acces_portail',
                    f"Accès portail créé administrativement pour : {loge.nom}",
                    request=request, objet=loge)

        elif action == 'envoyer_lien':
            demande = DemandeAccesPortail.objects.filter(loge=loge, statut='validee').first()
            if not demande:
                messages.error(request, f"Aucun accès actif pour {loge.nom} — créez-le d'abord.")
            elif not loge.email:
                messages.error(request, f"La loge {loge.nom} n'a pas d'email renseigné.")
            else:
                lien = request.build_absolute_uri(f'/reservations/portail/{demande.token}/')
                send_mail_kellermann(
                    subject=f"[Kellermann] Votre lien d'accès au portail loge",
                    message=(
                        f"Bonjour,\n\n"
                        f"Vous trouverez ci-dessous le lien personnel d'accès au portail loge "
                        f"des Temples Kellermann pour la loge {loge.nom}.\n\n"
                        f"Lien d'accès :\n{lien}\n\n"
                        f"Ce lien est personnel et unique à votre loge. "
                        f"Il vous permet de consulter vos réservations, votre calendrier de saison "
                        f"et de valider vos tenues.\n\n"
                        f"En cas de problème, contactez l'administration.\n\n"
                        f"Fraternellement,\nL'administration des Temples Kellermann"
                    ),
                    recipient_list=[loge.email],
                )
                messages.success(request, f"Lien envoyé à {loge.email}.")
                log_evenement('envoi_lien_portail',
                    f"Lien portail envoyé à {loge.email} pour : {loge.nom}",
                    request=request, objet=loge)

        return redirect('administration:portail_acces_admin')

    # ── GET — liste ───────────────────────────────────────────────────────────
    from django.db.models import Prefetch

    loges = Loge.objects.filter(actif=True).order_by('nom').prefetch_related(
        Prefetch(
            'demandes_portail',
            queryset=DemandeAccesPortail.objects.filter(statut='validee').order_by('-created_at'),
            to_attr='acces_valides',
        )
    )

    all_data = []
    for loge in loges:
        demande = loge.acces_valides[0] if loge.acces_valides else None
        all_data.append({
            'loge':    loge,
            'demande': demande,
            'lien':    request.build_absolute_uri(f'/reservations/portail/{demande.token}/') if demande else None,
        })

    nb_avec      = sum(1 for d in all_data if d['demande'])
    nb_sans      = len(all_data) - nb_avec
    nb_sans_email = sum(1 for d in all_data if not d['loge'].email)

    filtre = request.GET.get('filtre', 'tous')
    if filtre == 'avec_acces':
        loges_data = [d for d in all_data if d['demande']]
    elif filtre == 'sans_acces':
        loges_data = [d for d in all_data if not d['demande']]
    elif filtre == 'sans_email':
        loges_data = [d for d in all_data if not d['loge'].email]
    else:
        loges_data = all_data

    return render(request, 'administration/portail_acces.html', {
        'loges_data':    loges_data,
        'filtre':        filtre,
        'nb_total':      len(all_data),
        'nb_avec':       nb_avec,
        'nb_sans':       nb_sans,
        'nb_sans_email': nb_sans_email,
    })


# ── Annonces / Pop-up ─────────────────────────────────────────────────────────

def _parse_dt_local(valeur):
    """Parse une valeur d'input datetime-local en datetime aware (ou None)."""
    if not valeur:
        return None
    dt = parse_datetime(valeur)
    if dt and timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


@staff_required
def annonces_liste(request):
    annonces = Annonce.objects.all()
    return render(request, 'administration/annonces_liste.html', {
        'annonces': annonces,
        'nb_annonces': annonces.count(),
    })


@staff_required
def annonce_form(request, pk=None):
    annonce = get_object_or_404(Annonce, pk=pk) if pk else None
    if request.method == 'POST':
        try:
            titre = request.POST.get('titre', '').strip()
            message = request.POST.get('message', '').strip()
            if not titre or not message:
                raise ValueError("Le titre et le message sont obligatoires.")
            data = {
                'titre': titre,
                'message': message,
                'niveau': request.POST.get('niveau', 'info'),
                'actif': request.POST.get('actif') == 'on',
                'date_debut': _parse_dt_local(request.POST.get('date_debut')),
                'date_fin': _parse_dt_local(request.POST.get('date_fin')),
                'duree_affichage': int(request.POST.get('duree_affichage') or 0),
            }
            if (data['date_debut'] and data['date_fin']
                    and data['date_fin'] < data['date_debut']):
                raise ValueError("La date de fin doit être postérieure à la date de début.")
            if annonce:
                for k, v in data.items():
                    setattr(annonce, k, v)
                annonce.save()
                messages.success(request, "Annonce modifiée.")
            else:
                Annonce.objects.create(**data)
                messages.success(request, "Annonce créée.")
            return redirect('administration:annonces_liste')
        except Exception as e:
            messages.error(request, f"Erreur : {e}")

    return render(request, 'administration/annonce_form.html', {
        'annonce': annonce,
        'niveaux': Annonce.NIVEAU_CHOICES,
    })


@staff_required
def annonce_toggle(request, pk):
    annonce = get_object_or_404(Annonce, pk=pk)
    annonce.actif = not annonce.actif
    annonce.save(update_fields=['actif', 'updated_at'])
    messages.success(
        request,
        "Annonce activée." if annonce.actif else "Annonce désactivée."
    )
    return redirect('administration:annonces_liste')


@staff_required
def annonce_supprimer(request, pk):
    annonce = get_object_or_404(Annonce, pk=pk)
    if request.method == 'POST':
        annonce.delete()
        messages.success(request, "Annonce supprimée.")
        return redirect('administration:annonces_liste')
    return render(request, 'administration/annonce_supprimer.html', {'annonce': annonce})


# ── Facturation (trésorier) ───────────────────────────────────────────────────

def _periode_facturation(request):
    """Période demandée (GET date_debut/date_fin), défaut = saison courante."""
    today = date.today()
    annee = today.year if today.month >= 9 else today.year - 1
    defaut_debut, defaut_fin = date(annee, 9, 1), date(annee + 1, 6, 30)

    def _p(val, defaut):
        try:
            return date.fromisoformat(val)
        except (ValueError, TypeError):
            return defaut
    return _p(request.GET.get('date_debut'), defaut_debut), _p(request.GET.get('date_fin'), defaut_fin)


def _facturation_data(date_debut, date_fin, params):
    """Facturation par JOURNÉE (un tarif par organisation et par jour, quel que
    soit le nombre de temples occupés), pour les occupations exceptionnelles et
    congrès validés (hors récurrentes), groupée par loge."""
    from decimal import Decimal

    def _nom(r):
        return r.loge.nom if r.loge else (r.nom_organisation or r.nom_demandeur or '—')

    base = Reservation.objects.filter(
        statut='validee',
        regle_source__isnull=True,   # jamais les réservations récurrentes
        date__gte=date_debut, date__lte=date_fin,
    ).select_related('loge', 'temple')

    items = {}   # clé -> entrée consolidée

    # Occupations exceptionnelles : consolidées par (organisation, jour)
    for r in base.filter(type_reservation='exceptionnelle').order_by('date'):
        tarif = tarif_reservation(r, params)
        if tarif <= 0:
            continue   # tenue de semaine, hors barème, ou antérieure au vote
        nom = _nom(r)
        key = ('exc', nom, r.date)
        e = items.get(key)
        if e is None:
            items[key] = {
                'nom': nom, 'date': r.date, 'date_fin': None,
                'temples': [str(r.temple)] if r.temple else [],
                'tarif': tarif, 'type': r.get_type_reservation_display(),
                'type_code': r.type_reservation, 'agapes': r.besoin_agapes,
            }
        else:
            if tarif > e['tarif']:
                e['tarif'] = tarif
            e['agapes'] = e['agapes'] or r.besoin_agapes
            if r.temple and str(r.temple) not in e['temples']:
                e['temples'].append(str(r.temple))

    # Congrès : consolidés par (organisation, date début, date fin) — un tarif
    # pour la durée, quel que soit le nombre de temples
    for r in base.filter(type_reservation='congres').order_by('date'):
        tarif = tarif_reservation(r, params)
        if tarif <= 0:
            continue   # congrès antérieur au vote des tarifs
        nom = _nom(r)
        key = ('cong', nom, r.date, r.date_fin)
        e = items.get(key)
        if e is None:
            items[key] = {
                'nom': nom, 'date': r.date, 'date_fin': r.date_fin,
                'temples': [str(r.temple)] if r.temple else [],
                'tarif': tarif, 'type': r.get_type_reservation_display(),
                'type_code': r.type_reservation, 'agapes': r.besoin_agapes,
            }
        else:
            if tarif > e['tarif']:
                e['tarif'] = tarif
            if r.temple and str(r.temple) not in e['temples']:
                e['temples'].append(str(r.temple))

    groupes = {}
    total = Decimal('0')
    nb_lignes = 0
    for e in items.values():
        g = groupes.setdefault(e['nom'], {'nom': e['nom'], 'lignes': [], 'total': Decimal('0')})
        g['lignes'].append({
            'date': e['date'], 'date_fin': e['date_fin'],
            'temple': ', '.join(e['temples']),
            'type': e['type'], 'type_code': e['type_code'],
            'agapes': e['agapes'], 'tarif': e['tarif'],
        })
        g['total'] += e['tarif']
        total += e['tarif']
        nb_lignes += 1
    for g in groupes.values():
        g['lignes'].sort(key=lambda x: x['date'])
    groupes_list = sorted(groupes.values(), key=lambda d: d['nom'].lower())
    return groupes_list, total, nb_lignes


# ─────────────────────────────────────────────────────────────────
#  BUDGET / SIMULATION
# ─────────────────────────────────────────────────────────────────

def _annee_saison_courante():
    today = date.today()
    return today.year if today.month >= 9 else today.year - 1


def _simuler_budget(saison, nb_membres_global=None, nb_membres_lb=None, nb_membres_hg=None, recettes_exc=None, params=None):
    """Moteur de simulation budgétaire.

    nb_membres_lb / nb_membres_hg : effectif TOTAL de la catégorie (pas par loge).
      → utilisé comme dénominateur du tarif d'équilibre.
      → sert aussi de fallback par loge pour les loges sans effectif_total saisi
        (on divise par le nb de loges distinctes présentes dans les resas).
    recettes_exc : recettes exceptionnelles à déduire des charges avant calcul du tarif d'équilibre.
    """
    from decimal import Decimal
    from datetime import datetime, timedelta
    from collections import defaultdict

    debut = date(saison, 9, 1)
    fin   = date(saison + 1, 8, 31)

    resas = list(
        Reservation.objects
        .filter(date__gte=debut, date__lte=fin, statut='validee')
        .select_related('loge', 'temple')
        .order_by('date', 'heure_debut')
    )
    nb_resas = len(resas)
    if nb_resas == 0:
        return {'par_loge': [], 'total_global': Decimal('0'),
                'total_fixe': Decimal('0'), 'total_mutualise': Decimal('0'),
                'total_marginal': Decimal('0'), 'nb_resas': 0,
                'cout_moyen_tenue': Decimal('0'), 'detail': []}

    # Réservations de salles validées (hors cabinets de réflexion)
    from temple_project.apps.reservations.models import ReservationSalle
    resas_salle = list(
        ReservationSalle.objects
        .filter(date__gte=debut, date__lte=fin, statut='validee')
        .exclude(salle__type_salle='cabinet_reflexion')
        .select_related('loge', 'salle')
        .order_by('date', 'heure_debut')
    )

    # ── Loges ayant une tenue temple par jour (pour dédup salle+tenue même loge)
    tenues_loge_ids_par_jour = defaultdict(set)
    for r in resas:
        if r.loge_id:
            tenues_loge_ids_par_jour[r.date].add(r.loge_id)

    # ── Nombre total d'occupants par jour (tenues temple + salles non-cabinet)
    # → sert à répartir équitablement les charges mutualisées du bâtiment
    # Une salle réservée par une loge qui a déjà une tenue ce jour-là ne compte
    # pas comme occupant supplémentaire pour les charges annuelles (elle ne paye
    # pas la part annuelle mutualisée qui est déjà couverte via la tenue).
    occupants_par_jour = defaultdict(int)
    for r in resas:
        occupants_par_jour[r.date] += 1
    for rs in resas_salle:
        if rs.loge_id and rs.loge_id in tenues_loge_ids_par_jour[rs.date]:
            continue  # déjà compté via la tenue, ne pas gonfler le dénominateur
        occupants_par_jour[rs.date] += 1

    # ── Nombre de tenues avec agapes par jour → partage coût cuisine
    agapes_par_jour = defaultdict(int)
    for r in resas:
        if r.besoin_agapes:
            agapes_par_jour[r.date] += 1

    # ── Réservations par temple (pour diluer les charges fixes par temple)
    resas_par_temple = defaultdict(list)
    for r in resas:
        resas_par_temple[r.temple_id].append(r)

    postes = list(PosteCharge.objects.filter(saison=saison, actif=True).select_related('temple'))

    # Charges fixes globales (temple=None) → divisées par le nb TOTAL de tenues temple
    fixe_global = Decimal('0')
    for p in postes:
        if p.type_charge == 'fixe' and p.temple_id is None:
            fixe_global += p.montant_annuel_normalise

    def _fixe_annuel_temple(temple_id):
        total = Decimal('0')
        for p in postes:
            if p.type_charge != 'fixe' or p.temple_id is None:
                continue
            if p.temple_id == temple_id:
                total += p.montant_annuel_normalise
        return total

    def _salle_brut(duree_h, nb_resas_salle_tot):
        total = Decimal('0')
        for p in postes:
            if p.type_charge != 'salle':
                continue
            if p.unite == 'par_evenement':
                total += p.montant
            elif p.unite == 'par_heure':
                total += p.montant * Decimal(str(round(duree_h, 4)))
            elif p.unite in ('annuel', 'mensuel'):
                total += p.montant_annuel_normalise / Decimal(str(nb_resas_salle_tot or 1))
        return total

    nb_resas_salle_tot = len(resas_salle)
    # Nombre de jours distincts où le bâtiment est ouvert (tenues + salles)
    nb_jours_ouverts = len(occupants_par_jour) or 1

    def _variable_event(type_charge, temple_id, duree_h):
        """Charges par_evenement / par_heure : coût brut à diviser par occupants du jour."""
        total = Decimal('0')
        for p in postes:
            if p.type_charge != type_charge:
                continue
            if p.temple_id is not None and p.temple_id != temple_id:
                continue
            if p.unite == 'par_evenement':
                total += p.montant
            elif p.unite == 'par_heure':
                total += p.montant * Decimal(str(round(duree_h, 4)))
        return total

    def _variable_annuel(type_charge, temple_id, nb_resas_temple_loc, nb_occupants_jour_loc):
        """Charges annuelles/mensuelles.
        Global bâtiment → coût journalier (annuel / nb_jours_ouverts) divisé
        par les occupants du jour : les jours avec beaucoup de monde sont moins chers
        par tête, et la somme annuelle est toujours exactement couverte.
        Spécifique temple → dilué sur les tenues de ce temple.
        """
        total = Decimal('0')
        for p in postes:
            if p.type_charge != type_charge:
                continue
            if p.temple_id is not None and p.temple_id != temple_id:
                continue
            if p.unite in ('annuel', 'mensuel'):
                if p.temple_id is not None:
                    total += p.montant_annuel_normalise / Decimal(str(nb_resas_temple_loc or 1))
                else:
                    # Coût journalier / occupants du jour
                    cout_jour = p.montant_annuel_normalise / Decimal(str(nb_jours_ouverts))
                    total += cout_jour / Decimal(str(nb_occupants_jour_loc or 1))
        return total

    # Nb de loges distinctes par type présentes dans les resas (pour fallback effectif par loge)
    loges_lb_set = {r.loge_id for r in resas if r.loge and r.loge.type_loge == 'loge' and r.loge_id}
    loges_hg_set = {r.loge_id for r in resas if r.loge and r.loge.type_loge == 'haut_grade' and r.loge_id}
    nb_loges_lb_resas = len(loges_lb_set) or 1
    nb_loges_hg_resas = len(loges_hg_set) or 1

    detail = []
    for r in resas:
        debut_dt = datetime.combine(r.date, r.heure_debut)
        fin_dt   = datetime.combine(r.date, r.heure_fin)
        if fin_dt <= debut_dt:
            fin_dt += timedelta(days=1)
        duree_h = (fin_dt - debut_dt).total_seconds() / 3600

        nb_resas_temple = len(resas_par_temple[r.temple_id]) or 1
        nb_occupants_jour = occupants_par_jour[r.date] or 1
        nb_agapes_jour    = agapes_par_jour[r.date] or 1

        part_fixe_global = fixe_global / Decimal(str(nb_resas or 1))
        part_fixe_temple = _fixe_annuel_temple(r.temple_id) / nb_resas_temple
        part_fixe        = part_fixe_global + part_fixe_temple

        # Mutualisé : event/heure partagé par occupants du jour + annuel/an amortie globalement
        part_mutualise = (
            _variable_event('mutualise', r.temple_id, duree_h) / nb_occupants_jour
            + _variable_annuel('mutualise', r.temple_id, nb_resas_temple, nb_occupants_jour)
        )
        part_marginal = (
            _variable_event('marginal', r.temple_id, duree_h)
            + _variable_annuel('marginal', r.temple_id, nb_resas_temple, nb_occupants_jour)
        )
        # Cuisine/agapes : partagée entre toutes les loges avec agapes ce jour
        if r.besoin_agapes:
            part_agapes = (
                _variable_event('agapes', r.temple_id, duree_h) / nb_agapes_jour
                + _variable_annuel('agapes', r.temple_id, nb_resas_temple, nb_agapes_jour)
            )
        else:
            part_agapes = Decimal('0')
        cout_total = part_fixe + part_mutualise + part_marginal + part_agapes

        # Effectif par loge : utilise loge.effectif_total en priorité ;
        # fallback = total_override / nb_loges si override fourni, sinon 20.
        if nb_membres_global:
            effectif = nb_membres_global
        elif r.loge:
            if r.loge.effectif_total > 0:
                effectif = r.loge.effectif_total
            else:
                type_loge = r.loge.type_loge
                if type_loge == 'loge' and nb_membres_lb:
                    effectif = max(1, nb_membres_lb // nb_loges_lb_resas)
                elif type_loge == 'haut_grade' and nb_membres_hg:
                    effectif = max(1, nb_membres_hg // nb_loges_hg_resas)
                else:
                    effectif = 20  # défaut si effectif non renseigné
        else:
            effectif = 20

        detail.append({
            'resa': r,
            'loge_nom': r.loge.nom if r.loge else '— Hors loge (exceptionnelle / congrès)',
            'loge': r.loge,
            'temple': str(r.temple),
            'date': r.date,
            'duree_h': round(duree_h, 1),
            'nb_occupants_jour': nb_occupants_jour,
            'seul': nb_occupants_jour == 1,
            'agapes': r.besoin_agapes,
            'part_fixe': part_fixe,
            'part_mutualise': part_mutualise,
            'part_marginal': part_marginal,
            'part_agapes': part_agapes,
            'cout_total': cout_total,
            'effectif': effectif,
            'is_reguliere': r.type_reservation == 'reguliere',
            'membre_association': r.loge.membre_association if r.loge else False,
            'cout_par_membre': cout_total / Decimal(str(effectif)),
        })

    # Agréger par loge (tenues temple)
    agg = defaultdict(lambda: {
        'loge': None, 'loge_nom': '', 'type_loge': '',
        'nb_tenues': 0, 'nb_salles': 0, 'effectif': 0,
        'has_regulier': False, 'membre_association': False,
        'total_fixe': Decimal('0'), 'total_mutualise': Decimal('0'),
        'total_marginal': Decimal('0'), 'total_agapes': Decimal('0'),
        'total_salle': Decimal('0'), 'total_cout': Decimal('0'),
    })
    for d in detail:
        k = d['loge'].pk if d['loge'] else f"anon_{d['loge_nom']}"
        a = agg[k]
        a['loge']      = d['loge']
        a['loge_nom']  = d['loge_nom']
        a['type_loge'] = d['loge'].type_loge if d['loge'] else ''
        a['nb_tenues']       += 1
        a['effectif']         = d['effectif']
        if d['is_reguliere']:
            a['has_regulier'] = True
        if d['membre_association']:
            a['membre_association'] = True
        a['total_fixe']      += d['part_fixe']
        a['total_mutualise'] += d['part_mutualise']
        a['total_marginal']  += d['part_marginal']
        a['total_agapes']    += d['part_agapes']
        a['total_cout']      += d['cout_total']

    # Salles de réunion : la loge paie sa part de mutualisé du jour
    # + les charges spécifiques salle.
    # Si la loge a déjà une tenue ce jour → annuel mutualisé déjà payé via tenue.
    for rs in resas_salle:
        if not rs.loge_id:
            continue
        debut_dt = datetime.combine(rs.date, rs.heure_debut)
        fin_dt   = datetime.combine(rs.date, rs.heure_fin)
        if fin_dt <= debut_dt:
            fin_dt += timedelta(days=1)
        duree_h = (fin_dt - debut_dt).total_seconds() / 3600
        nb_occupants_jour = occupants_par_jour[rs.date] or 1

        # Part de mutualisé du bâtiment pour cette occupation de salle
        # (event/heure divisé par occupants du jour ; annuel déjà dans total_occupants_annuel)
        cout_mutualise_salle = (
            _variable_event('mutualise', None, duree_h) / nb_occupants_jour
            + _variable_annuel('mutualise', None, 1, nb_occupants_jour)
        )
        cout_salle_specifique = _salle_brut(duree_h, nb_resas_salle_tot or 1)
        cout_s = cout_mutualise_salle + cout_salle_specifique

        # Si la loge a déjà une tenue ce jour → part annuelle mutualisé déjà comptée
        # via la tenue ; garder seulement event mutualisé (partagé) + spécifique salle
        if rs.loge_id in tenues_loge_ids_par_jour[rs.date]:
            cout_s = (
                _variable_event('mutualise', None, duree_h) / nb_occupants_jour
                + cout_salle_specifique
            )

        if cout_s == 0:
            continue
        k = rs.loge_id
        a = agg[k]
        if a['loge'] is None:
            a['loge']      = rs.loge
            a['loge_nom']  = rs.loge.nom
            a['type_loge'] = rs.loge.type_loge
        a['nb_salles']   += 1
        a['total_salle'] += cout_s
        a['total_cout']  += cout_s

    for a in agg.values():
        eff = a['effectif'] or 1
        nb_t = (a['nb_tenues'] + a['nb_salles']) or 1
        a['cout_par_tenue']  = a['total_cout'] / nb_t
        a['cout_par_membre'] = a['total_cout'] / Decimal(str(eff))

    par_loge = sorted(agg.values(), key=lambda x: -x['total_cout'])

    total_tenues     = sum(d['cout_total']     for d in detail)
    total_fixe       = sum(d['part_fixe']      for d in detail)
    total_mutualise  = sum(d['part_mutualise'] for d in detail)
    total_marginal   = sum(d['part_marginal']  for d in detail)
    total_agapes     = sum(d['part_agapes']    for d in detail)
    total_salle      = sum(a['total_salle']    for a in agg.values())
    total_global     = total_tenues + total_salle  # total réel toutes occupations
    nb_resas_salle_total = len(resas_salle)

    # ── Tarif d'équilibre ──────────────────────────────────────────
    # Exclusions du calcul de cotisation annuelle :
    #  - agapes / salle : auto-financés par les tarifs à la tenue
    #  - occasionnels (membre_association=False) : couvert par leur facturation
    #    exceptionnelle à la tenue ; traité comme recette en face des charges
    #
    # Les membres de hauts grades sont déjà adhérents d'une loge bleue : leurs
    # cotisations LB couvrent déjà les charges fixes du bâtiment.  La cotisation
    # HG ne couvre donc que les coûts VARIABLES de leurs tenues HG
    # (mutualise + marginal), pas à nouveau les frais de structure (fixe).
    charges_lb  = sum(a['total_cout']
                      for a in par_loge if a['type_loge'] == 'loge' and a['membre_association'])
    # HG : coûts variables (mutualise + marginal + salle + agapes), hors charges fixes du bâtiment
    charges_hg  = sum(a['total_mutualise'] + a['total_marginal'] + a['total_salle'] + a['total_agapes']
                      for a in par_loge if a['type_loge'] == 'haut_grade' and a['membre_association'])
    # Charges fixes HG "absorbées" par la cotisation LB des mêmes membres
    hg_fixe_absorbe = sum(a['total_fixe']
                          for a in par_loge if a['type_loge'] == 'haut_grade' and a['membre_association'])
    # Recettes des occupants occasionnels au tarif voté (congrès, exceptionnel…)
    # On utilise tarif_reservation() pour refléter exactement ce qui est facturé
    # (ex. CAALA congrès = 300 €/jour × nb_jours, indépendamment du coût réel).
    if params is None:
        params = Parametres.get_instance()
    recettes_occasionnels = sum(
        tarif_reservation(r, params)
        for r in resas
        if r.loge and not r.loge.membre_association
    )
    total_auto_finance = recettes_occasionnels

    # effectif_lb/hg = somme des effectifs des loges ADHÉRENTES uniquement
    # Les occupants occasionnels (membre_association=False) ne paient pas de cotisation annuelle
    effectif_lb  = sum(a['effectif'] for a in par_loge if a['type_loge'] == 'loge'       and a['membre_association'])
    effectif_hg  = sum(a['effectif'] for a in par_loge if a['type_loge'] == 'haut_grade' and a['membre_association'])
    effectif_tot = sum(a['effectif'] for a in par_loge) or 1

    # Pour le tarif d'équilibre, utiliser le total override (nb_membres_lb/hg) si fourni ;
    # sinon retomber sur la somme des effectifs du détail.
    eff_eq_lb = nb_membres_lb if nb_membres_lb else (effectif_lb or None)
    eff_eq_hg = nb_membres_hg if nb_membres_hg else (effectif_hg or None)

    # Recettes des tenues exceptionnelles / congrès des loges ADHÉRENTES
    # (ces tenues sont facturées séparément → réduisent la cotisation à couvrir)
    recettes_exc_adherents = sum(
        tarif_reservation(r, params)
        for r in resas
        if r.loge and r.loge.membre_association
        and r.type_reservation in ('exceptionnelle', 'congres')
    )

    # Déduction totale : recettes exceptionnelles adhérents + autres recettes manuelles
    recettes_autres = Decimal(str(recettes_exc)) if recettes_exc else Decimal('0')
    recettes_dec = recettes_exc_adherents + recettes_autres
    if recettes_dec > 0 and total_global > 0:
        net_lb = charges_lb - recettes_dec * charges_lb / (charges_lb + charges_hg or total_global)
        net_hg = charges_hg - recettes_dec * charges_hg / (charges_lb + charges_hg or total_global)
    else:
        net_lb = charges_lb
        net_hg = charges_hg

    tarif_eq_lb  = net_lb / Decimal(str(eff_eq_lb)) if eff_eq_lb else None
    # HG : tarif par TENUE (modèle B — les membres HG viennent de divers orients)
    nb_resas_hg_adherents = sum(
        a['nb_tenues'] for a in par_loge
        if a['type_loge'] == 'haut_grade' and a['membre_association']
    )
    tarif_eq_hg  = net_hg / Decimal(str(nb_resas_hg_adherents)) if nb_resas_hg_adherents else None
    # HG : tarif par MEMBRE (modèle A — par membre pour tous)
    tarif_eq_hg_per_membre = net_hg / Decimal(str(eff_eq_hg)) if eff_eq_hg else None
    eff_eq_tot   = (eff_eq_lb or 0) + sum(
        a['effectif'] for a in par_loge if a['type_loge'] not in ('loge',))
    total_pour_equilibre = total_global - total_auto_finance
    tarif_eq_global = (total_pour_equilibre - recettes_dec) / Decimal(str(eff_eq_tot or effectif_tot))

    return {
        'par_loge': par_loge,
        'total_global':    total_global,
        'total_fixe':      total_fixe,
        'total_mutualise': total_mutualise,
        'total_marginal':  total_marginal,
        'total_agapes':    total_agapes,
        'total_salle':     total_salle,
        'nb_resas':        nb_resas,
        'nb_resas_salle':  nb_resas_salle_total,
        'cout_moyen_tenue': total_tenues / nb_resas if nb_resas else Decimal('0'),
        'detail': detail,
        # équilibre
        'charges_lb':        charges_lb,
        'charges_hg':        charges_hg,
        'hg_fixe_absorbe':   hg_fixe_absorbe,
        'net_lb':            net_lb,
        'net_hg':            net_hg,
        'total_auto_finance':        total_auto_finance,
        'recettes_occasionnels':     recettes_occasionnels,
        'recettes_exc_adherents':    recettes_exc_adherents,
        'recettes_autres':           recettes_autres,
        'total_pour_equilibre':      total_pour_equilibre,
        'effectif_lb':           effectif_lb,
        'effectif_hg':           effectif_hg,
        'eff_eq_lb':             eff_eq_lb,
        'eff_eq_hg':             eff_eq_hg,
        'nb_resas_hg_adherents': nb_resas_hg_adherents,
        'recettes_exc': recettes_dec,
        'tarif_eq_lb':  tarif_eq_lb,
        'tarif_eq_hg':  tarif_eq_hg,              # par TENUE — modèle B
        'tarif_eq_hg_per_membre': tarif_eq_hg_per_membre,  # par MEMBRE — modèle A
        'tarif_eq_global': tarif_eq_global,
    }


@staff_required
def budget_simulation_pdf(request):
    """Export PDF de synthèse budgétaire — destiné au président et trésorier."""
    from io import BytesIO
    from decimal import Decimal
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer, HRFlowable, PageBreak,
                                    KeepTogether)
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
    from reportlab.graphics.shapes import Drawing, Rect, String, Line, Circle

    def _p(val, lo=1, hi=9999):
        try:
            v = int(str(val).strip())
            return v if lo <= v <= hi else None
        except (TypeError, ValueError):
            return None

    def _pd(val):
        if not val:
            return None
        try:
            v = float(str(val).replace(',', '.').strip())
            return v if v >= 0 else None
        except (TypeError, ValueError):
            return None

    saison = int(request.GET.get('saison') or _annee_saison_courante())
    nb_membres_lb = _p(request.GET.get('nb_membres_lb'))
    nb_membres_hg = _p(request.GET.get('nb_membres_hg'))
    recettes_exc  = _pd(request.GET.get('recettes_exc'))

    sim = _simuler_budget(saison, nb_membres_lb=nb_membres_lb, nb_membres_hg=nb_membres_hg,
                          recettes_exc=recettes_exc)
    params = Parametres.get_instance()

    # Palette
    BLEU     = colors.HexColor('#0F2137')
    OR       = colors.HexColor('#C8A84B')
    GRIS     = colors.HexColor('#64748B')
    FOND     = colors.HexColor('#EBF1FA')
    ROUGE_C  = colors.HexColor('#B91C1C')
    VERT_DC  = colors.HexColor('#065F46')
    BLEU_LT  = colors.HexColor('#DBEAFE')
    VERT_LT  = colors.HexColor('#DCFCE7')
    VIOL_LT  = colors.HexColor('#EDE9FE')
    ORANGE_LT= colors.HexColor('#FFEDD5')

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4),
                            topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                            leftMargin=1.8 * cm, rightMargin=1.8 * cm)
    styles = getSampleStyleSheet()
    titre    = ParagraphStyle('titre',   fontSize=20, textColor=BLEU, spaceAfter=2,  fontName='Helvetica-Bold')
    sous     = ParagraphStyle('sous',    fontSize=10, textColor=GRIS, spaceAfter=2)
    section  = ParagraphStyle('section', fontSize=11, textColor=BLEU, spaceBefore=8, spaceAfter=4, fontName='Helvetica-Bold')
    note     = ParagraphStyle('note',    fontSize=8,  textColor=GRIS, spaceAfter=2)
    centré   = ParagraphStyle('centré',  fontSize=8,  textColor=GRIS, alignment=TA_CENTER)
    note_s   = ParagraphStyle('note_s',  fontSize=8,  textColor=GRIS, spaceAfter=3, leading=11)
    intro_s  = ParagraphStyle('intro_s', fontSize=8.5, textColor=colors.HexColor('#1E293B'),
                              spaceAfter=4, leading=12)
    meth_s   = ParagraphStyle('meth_s',  fontSize=8.5, textColor=colors.HexColor('#1E293B'),
                              spaceAfter=4, leading=13)
    bullet_s = ParagraphStyle('bullet_s', parent=meth_s, leftIndent=14, firstLineIndent=-10)

    # Largeur utile en paysage A4
    _PW = landscape(A4)[0] - 3.6 * cm   # ≈ 26.1 cm

    elems = []

    # ── En-tête ──
    elems.append(Paragraph("Temples Kellermann — Simulation budgétaire", titre))
    meta_parts = [f"Saison {saison}–{saison+1}", f"Généré le {date.today():%d/%m/%Y}"]
    if nb_membres_lb:
        meta_parts.append(f"LB simulé : {nb_membres_lb} membres")
    if nb_membres_hg:
        meta_parts.append(f"HG simulé : {nb_membres_hg} membres")
    elems.append(Paragraph("  ·  ".join(meta_parts), sous))
    elems.append(HRFlowable(width='100%', thickness=2, color=OR, spaceAfter=8))

    # ── KPI synthèse ──
    elems.append(Paragraph("Synthèse", section))
    _kw = _PW / 5
    kpi_data = [
        ['Charges totales', 'dont fixes (LB)', 'dont variables', 'Tenues validées', 'Coût moyen / tenue'],
        [
            f"{sim['total_global']:,.0f} €".replace(',', '\xa0'),
            f"{sim['total_fixe']:,.0f} €".replace(',', '\xa0'),
            f"{(sim['total_mutualise'] + sim['total_marginal']):,.0f} €".replace(',', '\xa0'),
            str(sim['nb_resas']),
            f"{sim['cout_moyen_tenue']:,.0f} €".replace(',', '\xa0'),
        ],
    ]
    kpi_t = Table(kpi_data, colWidths=[_kw] * 5)
    kpi_t.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, 0), BLEU),
        ('TEXTCOLOR',     (0, 0), (-1, 0), colors.white),
        ('FONTSIZE',      (0, 0), (-1, 0), 8),
        ('FONTNAME',      (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND',    (0, 1), (-1, 1), FOND),
        ('FONTNAME',      (0, 1), (-1, 1), 'Helvetica-Bold'),
        ('FONTSIZE',      (0, 1), (-1, 1), 14),
        ('ALIGN',         (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING',    (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 9),
        ('BOX',           (0, 0), (-1, -1), 0.5, GRIS),
        ('INNERGRID',     (0, 0), (-1, -1), 0.3, colors.white),
        # Colorise colonne charges totales
        ('TEXTCOLOR',     (0, 1), (0, 1), ROUGE_C),
    ]))
    elems.append(kpi_t)
    elems.append(Spacer(1, 0.4 * cm))

    # ── Décomposition charges (2 colonnes côte à côte : tableau + barres) ──
    elems.append(Paragraph("Décomposition des charges", section))
    total_g = sim['total_global'] or Decimal('1')
    pct_f = float(sim['total_fixe']   / total_g * 100)
    pct_m = float(sim['total_mutualise'] / total_g * 100)
    pct_r = float(sim['total_marginal']  / total_g * 100)
    dec_data = [
        ['Type de charge', 'Montant annuel', '% du total'],
        ['Charges fixes (loyer, assurances…)',
         f"{sim['total_fixe']:,.0f} €".replace(',', '\xa0'), f"{pct_f:.1f} %"],
        ['Charges mutualisées (chauffage…)',
         f"{sim['total_mutualise']:,.0f} €".replace(',', '\xa0'), f"{pct_m:.1f} %"],
        ['Charges marginales (nettoyage…)',
         f"{sim['total_marginal']:,.0f} €".replace(',', '\xa0'), f"{pct_r:.1f} %"],
        ['TOTAL',
         f"{sim['total_global']:,.0f} €".replace(',', '\xa0'), '100 %'],
    ]
    dec_t = Table(dec_data, colWidths=[9 * cm, 3.5 * cm, 2.5 * cm])
    dec_t.setStyle(TableStyle([
        ('BACKGROUND',    (0, 0), (-1, 0), BLEU),
        ('TEXTCOLOR',     (0, 0), (-1, 0), colors.white),
        ('FONTNAME',      (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('BACKGROUND',    (0, -1), (-1, -1), FOND),
        ('FONTNAME',      (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('ROWBACKGROUNDS',(0, 1),  (-1, -2), [colors.white, colors.HexColor('#F8FAFC')]),
        ('FONTSIZE',      (0, 0), (-1, -1), 9),
        ('ALIGN',         (1, 0), (-1, -1), 'RIGHT'),
        ('GRID',          (0, 0), (-1, -1), 0.4, colors.HexColor('#CDD8E8')),
        ('TOPPADDING',    (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    elems.append(dec_t)
    elems.append(Spacer(1, 0.4 * cm))

    # ── Comparaison des 4 modèles de facturation ────────────────────────────────
    elems.append(Paragraph("Comparaison des modèles de facturation", section))
    elems.append(Paragraph(
        "Quatre approches pour couvrir les charges nettes d'exploitation. "
        "Le « tarif d'équilibre » est le montant minimum à voter à l'AG pour chaque composant.",
        intro_s))

    # Tarifs et effectifs
    _eff_lb_pdf = sim.get('eff_eq_lb') or 0
    _nb_t_pdf   = sim.get('nb_resas') or 0
    _nb_hg_t    = sim.get('nb_resas_hg_adherents') or 0
    _eff_hg_pdf = sim.get('eff_eq_hg') or 0
    _th_m  = sim['total_fixe'] / Decimal(str(_eff_lb_pdf)) if _eff_lb_pdf else None
    _th_t  = ((sim['total_mutualise'] + sim['total_marginal'])
              / Decimal(str(_nb_t_pdf))) if _nb_t_pdf else None
    _eq_lb   = sim.get('tarif_eq_lb')
    _eq_hg   = sim.get('tarif_eq_hg')
    _eq_hg_m = sim.get('tarif_eq_hg_per_membre')
    _c_lb  = float(params.tarif_membre_loge) if params.tarif_membre_loge else None
    _c_hg  = float(params.tarif_membre_hg)   if params.tarif_membre_hg   else None
    _ch_n  = float(sim['total_pour_equilibre'] - (sim.get('recettes_exc') or Decimal('0')))
    _c_rec = (_c_lb or 0) * _eff_lb_pdf + (_c_hg or 0) * _nb_hg_t

    # Enrichir les entrées par_loge avec les métriques manquantes
    # (cotisation_actuelle, cout_equilibre_m1, cout_equilibre, cout_hybride, cout_sogofim)
    # que _simuler_budget ne calcule pas — elles sont normalement ajoutées par la vue principale.
    SOGOFIM_LB_GODF  = Decimal('138')
    SOGOFIM_LB_AUTRE = Decimal('180')
    SOGOFIM_HG_GODF  = Decimal('7.50')
    SOGOFIM_HG_AUTRE = Decimal('10.00')

    _obe_ids_pdf = {l['loge'].obedience_id for l in sim['par_loge']
                    if l.get('loge') and l['loge'].obedience_id}
    _obe_map_pdf = ({o.pk: o.nom.upper()
                    for o in Obedience.objects.filter(pk__in=_obe_ids_pdf)}
                   if _obe_ids_pdf else {})

    for _l in sim['par_loge']:
        if not _l.get('membre_association'):
            _l.setdefault('cotisation_actuelle', None)
            _l.setdefault('cout_equilibre_m1',   None)
            _l.setdefault('cout_equilibre',       None)
            _l.setdefault('cout_hybride',         None)
            _l.setdefault('cout_sogofim',         None)
            continue
        _eff  = _l.get('effectif') or 0
        _nb_t = _l.get('nb_tenues') or 0
        _typ  = _l['type_loge']
        # Cotisation actuelle AG
        if _typ == 'loge' and _c_lb and _eff:
            _l['cotisation_actuelle'] = Decimal(str(_c_lb)) * _eff
        elif _typ == 'haut_grade' and _c_hg and _eff:
            _l['cotisation_actuelle'] = Decimal(str(_c_hg)) * _eff
        else:
            _l['cotisation_actuelle'] = None
        # Modèle A (par membre LB et HG)
        if _typ == 'loge' and _eq_lb and _eff:
            _l['cout_equilibre_m1'] = _eq_lb * _eff
        elif _typ == 'haut_grade' and _eq_hg_m and _eff:
            _l['cout_equilibre_m1'] = _eq_hg_m * _eff
        else:
            _l['cout_equilibre_m1'] = None
        # Modèle B (LB/membre + HG/tenue)
        if _typ == 'loge' and _eq_lb and _eff:
            _l['cout_equilibre'] = _eq_lb * _eff
        elif _typ == 'haut_grade' and _eq_hg and _nb_t:
            _l['cout_equilibre'] = _eq_hg * _nb_t
        else:
            _l['cout_equilibre'] = None
        # Modèle C hybride
        if _th_t and _nb_t:
            if _typ == 'haut_grade':
                _l['cout_hybride'] = _th_t * _nb_t
            elif _th_m and _eff:
                _l['cout_hybride'] = _th_m * _eff + _th_t * _nb_t
            else:
                _l['cout_hybride'] = None
        else:
            _l['cout_hybride'] = None
        # SOGOFIM
        _obe_n = (_obe_map_pdf.get(_l['loge'].obedience_id, '')
                  if _l.get('loge') and _l['loge'].obedience_id else '')
        _is_godf_l = 'GODF' in _obe_n or 'GRAND ORIENT' in _obe_n
        if _typ == 'loge' and _eff:
            _l['cout_sogofim'] = (SOGOFIM_LB_GODF if _is_godf_l else SOGOFIM_LB_AUTRE) * _eff
        elif _typ == 'haut_grade' and _eff and _nb_t:
            _l['cout_sogofim'] = (SOGOFIM_HG_GODF if _is_godf_l else SOGOFIM_HG_AUTRE) * _nb_t * _eff
        else:
            _l['cout_sogofim'] = None

    _rec_exc_pdf = sim.get('recettes_exc_adherents') or Decimal('0')
    _sogofim_total = (sum(_l['cout_sogofim'] for _l in sim['par_loge']
                          if _l.get('cout_sogofim') is not None) + _rec_exc_pdf)
    _sogofim_val = float(_sogofim_total)

    def _mf(v, dec=0):
        if v is None: return '—'
        return f"{float(v):.{dec}f} €"

    def _md(eq, curr):
        if eq is None or curr is None: return '—'
        d = float(eq) - float(curr)
        if d == 0: return '='
        return f"+{d:.0f} €" if d > 0 else f"{d:.0f} €"

    def _is_neg(v): return v is not None and str(v).startswith('-')
    def _is_pos(v): return v is not None and str(v).startswith('+')

    _rec_a = float(_eq_lb or 0) * _eff_lb_pdf + float(_eq_hg_m or 0) * _eff_hg_pdf
    _rec_b = float(_eq_lb or 0) * _eff_lb_pdf + float(_eq_hg   or 0) * _nb_hg_t
    _rec_c = float(_th_m  or 0) * _eff_lb_pdf + float(_th_t    or 0) * _nb_t_pdf

    _solde_act = f"{_c_rec - _ch_n:+,.0f} €".replace(',', '\xa0')
    _solde_sog = f"{_sogofim_val - _ch_n:+,.0f} €".replace(',', '\xa0')
    _solde_a   = f"{_rec_a - _ch_n:+,.0f} €".replace(',', '\xa0') if _eq_lb else '—'
    _solde_b   = f"{_rec_b - _ch_n:+,.0f} €".replace(',', '\xa0') if _eq_lb else '—'
    _solde_c   = f"{_rec_c - _ch_n:+,.0f} €".replace(',', '\xa0') if _th_m else '—'
    _delta_lb_a = _md(_eq_lb, _c_lb)
    _delta_lb_b = _md(_eq_lb, _c_lb)
    _delta_lb_c = _md(_th_m,  _c_lb)
    _delta_hg_b = _md(_eq_hg, _c_hg)
    _delta_hg_c = _md(_th_t, params.tarif_exc_sans_agapes)

    modeles_data = [
        ['', 'Actuel AG', 'Modèle A\npar membre', 'Modèle B\nLB/mbr + HG/t.', 'Modèle C ★\nhybride', 'SOGOFIM\n(référence nationale)'],
        ['LB — cotisation/membre',
         _mf(_c_lb),
         _mf(_eq_lb),
         _mf(_eq_lb),
         (f"{float(_th_m):.0f} € (fixe)" if _th_m else '—'),
         '138 € (GODF)\n180 € (autre)'],
        ['  Ajustement LB', '—', _delta_lb_a, _delta_lb_b, _delta_lb_c, 'Barème national'],
        ['HG — tarif applicable',
         f"{_mf(_c_hg)}/tenue",
         (f"{_mf(_eq_hg_m)}/mbr" if _eq_hg_m else '—'),
         (f"{_mf(_eq_hg)}/tenue" if _eq_hg else '—'),
         (f"{float(_th_t):.0f} €/tenue" if _th_t else '—'),
         '7,50 €/t./mbr (GODF)\n10,00 €/t./mbr (autre)'],
        ['  Ajustement HG', '—', 'unité changée', _delta_hg_b, _delta_hg_c, 'Barème national'],
        ['Solde simulé vs charges', _solde_act, _solde_a, _solde_b, _solde_c, _solde_sog],
    ]

    _lw  = 4.0 * cm
    _col = (_PW - _lw) / 5
    mod_t = Table(modeles_data, colWidths=[_lw] + [_col] * 5)

    mod_ts = [
        ('BACKGROUND',    (0, 0), (-1, 0),   BLEU),
        ('TEXTCOLOR',     (0, 0), (-1, 0),   colors.white),
        ('FONTNAME',      (0, 0), (-1, 0),   'Helvetica-Bold'),
        ('FONTSIZE',      (0, 0), (-1, 0),   7.5),
        ('ALIGN',         (0, 0), (0, -1),   'LEFT'),
        ('ALIGN',         (1, 0), (-1, -1),  'CENTER'),
        ('VALIGN',        (0, 0), (-1, -1),  'MIDDLE'),
        ('FONTSIZE',      (0, 1), (-1, -1),  8),
        ('TOPPADDING',    (0, 0), (-1, -1),  4),
        ('BOTTOMPADDING', (0, 0), (-1, -1),  4),
        ('GRID',          (0, 0), (-1, -1),  0.4, colors.HexColor('#CDD8E8')),
        # Couleurs colonnes modèles
        ('BACKGROUND',    (2, 1), (2, -1),   BLEU_LT),
        ('BACKGROUND',    (3, 1), (3, -1),   VERT_LT),
        ('BACKGROUND',    (4, 1), (4, -1),   VIOL_LT),
        ('BACKGROUND',    (5, 1), (5, -1),   ORANGE_LT),
        # Couleurs en-têtes colonnes
        ('BACKGROUND',    (2, 0), (2, 0),    colors.HexColor('#1D4ED8')),
        ('BACKGROUND',    (3, 0), (3, 0),    colors.HexColor('#15803D')),
        ('BACKGROUND',    (4, 0), (4, 0),    colors.HexColor('#5B21B6')),
        ('BACKGROUND',    (5, 0), (5, 0),    colors.HexColor('#C2410C')),
        # Lignes d'ajustement (indices 2 et 4)
        ('FONTSIZE',      (0, 2), (-1, 2),   7),
        ('FONTSIZE',      (0, 4), (-1, 4),   7),
        ('TEXTCOLOR',     (0, 2), (0, 2),    GRIS),
        ('TEXTCOLOR',     (0, 4), (0, 4),    GRIS),
        # Ligne solde
        ('BACKGROUND',    (0, 5), (-1, 5),   colors.HexColor('#F0FDF4')),
        ('FONTNAME',      (0, 5), (-1, 5),   'Helvetica-Bold'),
        ('TEXTCOLOR',     (1, 5), (1, 5),    ROUGE_C),
        ('TEXTCOLOR',     (2, 5), (4, 5),    VERT_DC),
    ]
    # Colorer solde SOGOFIM selon signe
    if _sogofim_val >= _ch_n:
        mod_ts.append(('TEXTCOLOR', (5, 5), (5, 5), VERT_DC))
    else:
        mod_ts.append(('TEXTCOLOR', (5, 5), (5, 5), ROUGE_C))
    # Coloriser les deltas LB
    for col_idx, delta_val in [(2, _delta_lb_a), (3, _delta_lb_b), (4, _delta_lb_c)]:
        if _is_pos(delta_val):
            mod_ts += [('TEXTCOLOR', (col_idx, 2), (col_idx, 2), ROUGE_C),
                       ('FONTNAME',  (col_idx, 2), (col_idx, 2), 'Helvetica-Bold')]
        elif _is_neg(delta_val):
            mod_ts += [('TEXTCOLOR', (col_idx, 2), (col_idx, 2), VERT_DC),
                       ('FONTNAME',  (col_idx, 2), (col_idx, 2), 'Helvetica-Bold')]
    # Coloriser les deltas HG
    for col_idx, delta_val in [(3, _delta_hg_b), (4, _delta_hg_c)]:
        if _is_pos(delta_val):
            mod_ts += [('TEXTCOLOR', (col_idx, 4), (col_idx, 4), ROUGE_C),
                       ('FONTNAME',  (col_idx, 4), (col_idx, 4), 'Helvetica-Bold')]
        elif _is_neg(delta_val):
            mod_ts += [('TEXTCOLOR', (col_idx, 4), (col_idx, 4), VERT_DC),
                       ('FONTNAME',  (col_idx, 4), (col_idx, 4), 'Helvetica-Bold')]

    mod_t.setStyle(TableStyle(mod_ts))
    elems.append(mod_t)
    elems.append(Spacer(1, 0.3 * cm))

    # ── Visualisation barres horizontales (recettes vs charges) ─────────────────
    if _ch_n > 0:
        _recettes_a = float(_eq_lb or 0) * _eff_lb_pdf + float(_eq_hg_m or 0) * _eff_hg_pdf + float(_rec_exc_pdf)
        _recettes_b = float(_eq_lb or 0) * _eff_lb_pdf + float(_eq_hg or 0) * _nb_hg_t + float(_rec_exc_pdf)
        _recettes_c = float(_th_m or 0) * _eff_lb_pdf + float(_th_t or 0) * _nb_t_pdf + float(_rec_exc_pdf)
        _bar_vals = [
            ('Actuelle — tarifs AG votés',     _c_rec,      colors.HexColor('#64748B')),
            ('Modèle A — par membre',           _recettes_a if _recettes_a > 0 else _ch_n, colors.HexColor('#1D4ED8')),
            ('Modèle B — LB/mbr + HG/tenue',   _recettes_b if _recettes_b > 0 else _ch_n, colors.HexColor('#166534')),
            ('Modèle C ★ hybride',             _recettes_c if _recettes_c > 0 else _ch_n, colors.HexColor('#5B21B6')),
            ('SOGOFIM — référence nationale',  _sogofim_val,  colors.HexColor('#C2410C')),
        ]
        _bar_w    = _PW
        _bar_rh   = 0.9 * cm
        _lbl_w    = 6.5 * cm
        _val_w    = _bar_w - _lbl_w - 3.5 * cm
        _max_v    = max(v for _, v, _ in _bar_vals) * 1.08
        _ch_x     = _lbl_w + _val_w * (_ch_n / _max_v)

        drw = Drawing(_bar_w, len(_bar_vals) * _bar_rh + 0.8 * cm)
        _y0 = len(_bar_vals) * _bar_rh + 0.2 * cm
        for i, (lbl, val, col) in enumerate(_bar_vals):
            y   = _y0 - (i + 1) * _bar_rh
            bw  = _val_w * (val / _max_v) if _max_v else 0
            sol = val - _ch_n
            drw.add(String(_lbl_w - 4, y + 5, lbl, fontSize=8,
                           fillColor=colors.HexColor('#1E293B')))
            drw.add(Rect(_lbl_w, y + 1, bw, 14,
                         fillColor=col, strokeColor=None, strokeWidth=0))
            sol_col = colors.HexColor('#059669') if sol >= 0 else ROUGE_C
            drw.add(String(_lbl_w + bw + 4, y + 4,
                           f"{val:,.0f} € ({'+' if sol >= 0 else ''}{sol:,.0f} €)".replace(',', '\xa0'),
                           fontSize=7.5, fillColor=sol_col))
        drw.add(Line(_ch_x, 0, _ch_x, _y0,
                     strokeColor=ROUGE_C, strokeWidth=1.5, strokeDashArray=[3, 2]))
        drw.add(String(_ch_x - 10, _y0 + 2,
                       f"Charges : {_ch_n:,.0f} €".replace(',', '\xa0'),
                       fontSize=7.5, fillColor=ROUGE_C))
        elems.append(drw)
        elems.append(Spacer(1, 0.15 * cm))

    # Note de recommandation Modèle C
    if _th_m and _th_t:
        rec_note = ParagraphStyle('rec_note', fontSize=8.5, textColor=colors.HexColor('#4C1D95'),
                                  backColor=colors.HexColor('#EDE9FE'), borderPad=6,
                                  leftIndent=6, rightIndent=6, spaceBefore=4, spaceAfter=6,
                                  leading=12)
        elems.append(Paragraph(
            f"<b>★ Recommandation — Modèle C hybride :</b> "
            f"Voter LB à <b>{float(_th_m):.0f} €/membre</b> (charges fixes) "
            f"+ <b>{float(_th_t):.0f} €/tenue</b> pour tous (charges variables). "
            f"Tarif proche de la tenue exceptionnelle actuelle "
            f"({float(params.tarif_exc_sans_agapes):.0f} € sans agapes) — transition naturelle.",
            rec_note))
    elems.append(Spacer(1, 0.4 * cm))

    # ── Tarif d'équilibre ──
    elems.append(Paragraph("Tarif d'équilibre (coût / membre)", section))
    eq_data = [['Type de loge', 'Membres imputés', 'Charges imputées', 'Tarif équilibre', 'Tarif actuel', 'Écart']]
    def _ecart(eq, actuel):
        if eq is None or actuel is None:
            return '—'
        diff = eq - actuel
        return f"+{diff:.2f} €" if diff >= 0 else f"{diff:.2f} €"

    if sim['tarif_eq_lb'] is not None:
        eq_data.append([
            'Loges bleues',
            str(sim['effectif_lb']),
            f"{sim['charges_lb']:,.0f} €".replace(',', ' '),
            f"{sim['tarif_eq_lb']:.2f} €",
            f"{params.tarif_membre_loge:.2f} €",
            _ecart(sim['tarif_eq_lb'], params.tarif_membre_loge),
        ])
    if sim['tarif_eq_hg'] is not None:
        eq_data.append([
            'Hauts grades',
            str(sim['effectif_hg']),
            f"{sim['charges_hg']:,.0f} €".replace(',', ' '),
            f"{sim['tarif_eq_hg']:.2f} €",
            f"{params.tarif_membre_hg:.2f} €",
            _ecart(sim['tarif_eq_hg'], params.tarif_membre_hg),
        ])

    if len(eq_data) > 1:
        eq_t = Table(eq_data, colWidths=[4*cm, 2.5*cm, 3.5*cm, 3.5*cm, 2.8*cm, 2.8*cm])
        eq_t.setStyle(TableStyle([
            ('BACKGROUND',  (0, 0), (-1, 0), BLEU),
            ('TEXTCOLOR',   (0, 0), (-1, 0), colors.white),
            ('FONTNAME',    (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('FONTSIZE',    (0, 0), (-1, -1), 9),
            ('ALIGN',       (1, 0), (-1, -1), 'RIGHT'),
            ('GRID',        (0, 0), (-1, -1), 0.4, colors.HexColor('#CDD8E8')),
            ('TOPPADDING',  (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        elems.append(eq_t)
    elems.append(Spacer(1, 0.5 * cm))

    # ── Impact sur les cotisations (agrégat, sans nommer les loges) ──
    elems.append(Paragraph("Impact sur les cotisations — loges bleues", section))
    elems.append(Paragraph(
        "Variation de cotisation par rapport aux tarifs AG actuels, pour chaque modèle. "
        "Les chiffres représentent l'effort annuel total par loge (effectif × écart de tarif).",
        intro_s))

    def _impact_stats(loges, cost_key):
        deltas = []
        for l in loges:
            curr = l.get('cotisation_actuelle')
            new  = l.get(cost_key)
            if curr is not None and new is not None:
                deltas.append(float(new) - float(curr))
        if not deltas:
            return None
        return {
            'max_hausse': max(deltas),
            'max_baisse': min(deltas),
            'moyenne':    sum(deltas) / len(deltas),
            'n':          len(deltas),
        }

    lb_loges = [l for l in sim['par_loge'] if l.get('type_loge') == 'loge']
    hg_loges = [l for l in sim['par_loge'] if l.get('type_loge') == 'haut_grade']

    _st_lb_a  = _impact_stats(lb_loges, 'cout_equilibre_m1')
    _st_lb_b  = _impact_stats(lb_loges, 'cout_equilibre')
    _st_lb_c  = _impact_stats(lb_loges, 'cout_hybride')
    _st_lb_s  = _impact_stats(lb_loges, 'cout_sogofim')
    _st_hg_a  = _impact_stats(hg_loges, 'cout_equilibre_m1')
    _st_hg_b  = _impact_stats(hg_loges, 'cout_equilibre')
    _st_hg_c  = _impact_stats(hg_loges, 'cout_hybride')
    _st_hg_s  = _impact_stats(hg_loges, 'cout_sogofim')

    def _fmt_d(v, always_sign=True):
        if v is None: return '—'
        sign = '+' if v >= 0 else ''
        return f"{sign}{v:,.0f} €".replace(',', '\xa0')

    def _st_row(label, st):
        if not st:
            return [label, '—', '—', '—']
        return [label,
                _fmt_d(st['max_hausse']),
                _fmt_d(st['max_baisse']),
                _fmt_d(st['moyenne'])]

    imp_hdr = ['Modèle', 'Max hausse (1 loge)', 'Max baisse (1 loge)', f"Moyenne ({len(lb_loges)} loges)"]
    imp_lb_data = [
        imp_hdr,
        _st_row('Modèle A — par membre',          _st_lb_a),
        _st_row('Modèle B — LB/mbr + HG/tenue',   _st_lb_b),
        _st_row('Modèle C ★ hybride',             _st_lb_c),
        _st_row('SOGOFIM — référence nationale',  _st_lb_s),
    ]

    _icw = [_PW * 0.32, _PW * 0.23, _PW * 0.23, _PW * 0.22]
    imp_lb_t = Table(imp_lb_data, colWidths=_icw)

    def _impact_style(data, n_rows_data):
        ts = [
            ('BACKGROUND',    (0, 0), (-1, 0),  BLEU),
            ('TEXTCOLOR',     (0, 0), (-1, 0),  colors.white),
            ('FONTNAME',      (0, 0), (-1, 0),  'Helvetica-Bold'),
            ('FONTSIZE',      (0, 0), (-1, -1), 9),
            ('ALIGN',         (0, 0), (0, -1),  'LEFT'),
            ('ALIGN',         (1, 0), (-1, -1), 'CENTER'),
            ('VALIGN',        (0, 0), (-1, -1), 'MIDDLE'),
            ('ROWBACKGROUNDS',(0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('GRID',          (0, 0), (-1, -1), 0.4, colors.HexColor('#CDD8E8')),
            ('TOPPADDING',    (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]
        # Coloriser max_hausse (col 1) et max_baisse (col 2) par signe
        for row in range(1, n_rows_data + 1):
            v_hausse = data[row][1] if row < len(data) else '—'
            v_baisse = data[row][2] if row < len(data) else '—'
            v_moy    = data[row][3] if row < len(data) else '—'
            for col, val in [(1, v_hausse), (2, v_baisse), (3, v_moy)]:
                if str(val).startswith('+') and not str(val).startswith('+0'):
                    ts.append(('TEXTCOLOR', (col, row), (col, row), ROUGE_C))
                    ts.append(('FONTNAME',  (col, row), (col, row), 'Helvetica-Bold'))
                elif str(val).startswith('-'):
                    ts.append(('TEXTCOLOR', (col, row), (col, row), VERT_DC))
                    ts.append(('FONTNAME',  (col, row), (col, row), 'Helvetica-Bold'))
        return ts

    imp_lb_t.setStyle(TableStyle(_impact_style(imp_lb_data, 4)))
    elems.append(imp_lb_t)
    elems.append(Spacer(1, 0.4 * cm))

    # Impact HG
    if hg_loges:
        elems.append(Paragraph("Impact sur les cotisations — hauts grades", section))
        elems.append(Paragraph(
            "Même lecture pour les ateliers de hauts grades. "
            "Le tarif HG actuel est une cotisation annuelle par membre pour les ateliers réguliers.",
            intro_s))
        imp_hg_hdr = ['Modèle', 'Max hausse (1 atelier)', 'Max baisse (1 atelier)', f"Moyenne ({len(hg_loges)} ateliers)"]
        imp_hg_data = [
            imp_hg_hdr,
            _st_row('Modèle A — par membre',         _st_hg_a),
            _st_row('Modèle B — LB/mbr + HG/tenue',  _st_hg_b),
            _st_row('Modèle C ★ hybride',            _st_hg_c),
            _st_row('SOGOFIM — référence nationale', _st_hg_s),
        ]
        imp_hg_t = Table(imp_hg_data, colWidths=_icw)
        imp_hg_t.setStyle(TableStyle(_impact_style(imp_hg_data, 4)))
        elems.append(imp_hg_t)
        elems.append(Spacer(1, 0.4 * cm))

    # ── Avertissement effectif ──
    avert_style = ParagraphStyle('avert', fontSize=8.5, textColor=colors.HexColor('#92400E'),
                                 backColor=colors.HexColor('#FFFBEB'), borderPad=6,
                                 leftIndent=6, rightIndent=6, spaceBefore=4, spaceAfter=4)
    effectif_note = (
        "<b>⚠ Attention — effectifs à confirmer.</b> "
        "Les effectifs indiqués proviennent des fiches loges (champ « Effectif total »). "
        "Si ce champ n'est pas renseigné, la simulation utilise 20 membres par défaut. "
        "Le tarif d'équilibre par membre est donc <b>directement fonction de l'effectif saisi</b> : "
        "un effectif sous-estimé donne un tarif sur-estimé, et inversement."
    )
    if nb_membres_lb or nb_membres_hg:
        parts = []
        if nb_membres_lb: parts.append(f"LB : {nb_membres_lb} membres")
        if nb_membres_hg: parts.append(f"HG : {nb_membres_hg} membres")
        effectif_note = (
            f"<b>ℹ Effectifs simulés ({' · '.join(parts)})</b>. "
            "Les tarifs d'équilibre sont calculés sur cette base et non sur les effectifs réels des loges."
        )
    elems.append(Paragraph(effectif_note, avert_style))

    # ── Méthodologie ──
    elems.append(Spacer(1, 0.5 * cm))
    elems.append(Paragraph("Méthodologie de calcul", section))
    elems.append(Paragraph(
        "Les charges sont réparties en trois niveaux :", meth_s))
    elems.append(Paragraph(
        "• <b>Charges fixes</b> (loyer, assurances, maintenance) : montant annuel total divisé "
        "par le nombre de tenues de la saison. Chaque tenue supporte une quote-part égale.",
        bullet_s))
    elems.append(Paragraph(
        "• <b>Charges mutualisées</b> (chauffage, électricité de base) : coût partagé entre les loges "
        "présentes le même jour dans le même temple. Une seule loge supporte 100 % du coût.",
        bullet_s))
    elems.append(Paragraph(
        "• <b>Charges marginales</b> (nettoyage, consommables) : coût fixe par tenue, "
        "quel que soit le nombre de loges présentes.",
        bullet_s))
    elems.append(Paragraph(
        "<b>Tarif d'équilibre</b> = total des charges imputées à un type de loge ÷ "
        "nombre total de membres de ce type. C'est le montant minimum à voter à l'AG "
        "pour couvrir exactement les charges simulées.",
        meth_s))

    # ── Proposition de tarifs pour l'AG ──────────────────────────────────────
    elems.append(PageBreak())
    elems.append(Paragraph(f"Proposition de tarifs — AG Saison {saison}–{saison + 1}", titre))
    elems.append(HRFlowable(width='100%', thickness=2, color=OR, spaceAfter=8))
    elems.append(Paragraph(
        "Tableau récapitulatif des tarifs à soumettre au vote de l'assemblée générale. "
        "La colonne « Équilibre simulé » est calculée depuis la simulation ci-dessus ; "
        "elle représente le montant minimum pour couvrir exactement les charges de la saison.",
        meth_s))
    elems.append(Spacer(1, 0.3 * cm))

    VERT_FONCE = colors.HexColor('#065F46')
    VERT_CLAIR = colors.HexColor('#D1FAE5')
    JAUNE      = colors.HexColor('#FEF3C7')
    JAUNE_T    = colors.HexColor('#B45309')
    GRIS_FOND  = colors.HexColor('#F3F4F6')

    def _ligne_tarif(libelle, categorie, actuel, equilibre, note=''):
        eq_str  = f"{equilibre:.2f} €" if equilibre is not None else "—"
        act_str = f"{actuel:.2f} €"
        return [libelle, categorie, act_str, eq_str, note]

    eq_lb = sim.get('tarif_eq_lb')
    eq_hg = sim.get('tarif_eq_hg')

    tarif_rows = [
        ['Type d\'occupation / loge', 'Catégorie', 'Tarif actuel', 'Équilibre simulé', 'Observations'],
        _ligne_tarif(
            'Cotisation annuelle / membre — Loge bleue', 'Récurrent par membre',
            params.tarif_membre_loge, eq_lb,
            'Multiplié par l\'effectif déclaré'),
        _ligne_tarif(
            'Cotisation annuelle / membre — Haut grade interne régulier', 'Récurrent par membre',
            params.tarif_membre_hg, eq_hg,
            'Multiplié par l\'effectif déclaré'),
        _ligne_tarif(
            'Loge externe / occasionnelle', 'À la tenue',
            params.tarif_loge_occasionnelle, None,
            'Loge invitée, de passage'),
        _ligne_tarif(
            'Haut grade externe', 'À la tenue',
            params.tarif_hg_externe, None,
            'Atelier inter-obédientiel ou de passage'),
        _ligne_tarif(
            'HG interne non régulier', 'À la tenue',
            params.tarif_hg_interne_non_regulier, None,
            '< 4 tenues/an, pas de règle récurrente'),
        _ligne_tarif(
            'Tenue exceptionnelle sans agapes', 'À la tenue',
            params.tarif_exc_sans_agapes, None,
            'Week-end / vacances scolaires'),
        _ligne_tarif(
            'Tenue exceptionnelle avec agapes', 'À la tenue',
            params.tarif_exc_avec_agapes, None,
            'Week-end / vacances, repas inclus'),
        _ligne_tarif(
            'Congrès / session régionale', 'Par jour',
            params.tarif_congres_jour, None,
            'Occupation journée complète'),
        _ligne_tarif(
            'Tenue funèbre exceptionnelle', 'À la tenue',
            params.tarif_funebre, None,
            'Week-end / vacances uniquement'),
    ]

    ag_tbl = Table(tarif_rows, colWidths=[8*cm, 3.5*cm, 2.8*cm, 2.8*cm, _PW - 17.1*cm], repeatRows=1)
    ag_tbl.setStyle(TableStyle([
        # En-tête
        ('BACKGROUND',    (0,0), (-1,0),  BLEU),
        ('TEXTCOLOR',     (0,0), (-1,0),  colors.white),
        ('FONTNAME',      (0,0), (-1,0),  'Helvetica-Bold'),
        ('FONTSIZE',      (0,0), (-1,-1), 8),
        ('ALIGN',         (0,0), (-1,-1), 'LEFT'),
        ('ALIGN',         (2,0), (3,-1),  'CENTER'),
        ('ROWBACKGROUNDS',(0,1), (-1,-1), [colors.white, GRIS_FOND]),
        ('GRID',          (0,0), (-1,-1), 0.25, colors.HexColor('#D1D5DB')),
        ('TOPPADDING',    (0,0), (-1,-1), 5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 5),
        ('VALIGN',        (0,0), (-1,-1), 'MIDDLE'),
        # Ligne cotisation LB — équilibre en vert
        ('BACKGROUND',    (3,1), (3,2),  VERT_CLAIR),
        ('TEXTCOLOR',     (3,1), (3,2),  VERT_FONCE),
        ('FONTNAME',      (3,1), (3,2),  'Helvetica-Bold'),
        # Lignes "à la tenue" : équilibre absent → colonne grisée
        ('TEXTCOLOR',     (3,3), (3,-1), colors.HexColor('#9CA3AF')),
    ]))
    elems.append(ag_tbl)
    elems.append(Spacer(1, 0.5 * cm))

    note_ag = ParagraphStyle('note_ag', fontSize=8, textColor=GRIS, spaceAfter=3, leading=12)
    elems.append(Paragraph(
        "⚠ Le « tarif d'équilibre simulé » pour les cotisations par membre est calculé sur la base "
        "des réservations validées de la saison et d'un effectif simulé. Il constitue le seuil minimum "
        "théorique pour couvrir les charges. Tout tarif voté en-dessous crée un déficit structurel ; "
        "tout tarif au-dessus constitue une réserve.",
        note_ag))
    elems.append(Paragraph(
        "Les tarifs « à la tenue » (loges occasionnelles, exceptionnelles, congrès) n'ont pas "
        "d'équilibre simulé direct : ils sont fixés librement par l'AG, sur la base du coût marginal "
        "d'une occupation + une contribution solidaire aux charges fixes.",
        note_ag))

    # ── Pied de page ──
    elems.append(Spacer(1, 0.8 * cm))
    elems.append(HRFlowable(width='100%', thickness=0.5, color=GRIS))
    elems.append(Spacer(1, 0.2 * cm))
    elems.append(Paragraph(
        "Document confidentiel — Temples Kellermann · Simulation budgétaire interne · "
        "Les tarifs d'équilibre sont indicatifs et basés sur les réservations validées de la saison.",
        centré))

    doc.build(elems)
    buf.seek(0)
    resp = HttpResponse(buf, content_type='application/pdf')
    resp['Content-Disposition'] = f'attachment; filename="Simulation_budgetaire_{saison}-{saison+1}_{date.today():%Y%m%d}.pdf"'
    return resp


@staff_required
def budget_simulation_export_tresorier(request):
    """Export Excel au format trésorier (base Synthèse N) + onglet Parametres + colonnes Cas A/B."""
    import re, unicodedata, os, warnings
    from decimal import Decimal
    from openpyxl.utils import get_column_letter

    def _pi(val):
        try: v = int(str(val).strip()); return v if 1 <= v <= 9999 else None
        except: return None
    def _pd(val):
        if not val: return None
        try: v = float(str(val).replace(',', '.').strip()); return v if v >= 0 else None
        except: return None
    def _norm(s):
        s = str(s or '').strip()
        s = re.sub(r'\s*\([^)]+\)\s*$', '', s).strip()
        s = ''.join(c for c in unicodedata.normalize('NFD', s) if unicodedata.category(c) != 'Mn')
        return s.lower()

    def _norm_tmpl(s):
        """Normalise un nom de loge : sans accents, sans (GODF), traits d'union→espaces."""
        s = str(s or '').strip()
        s = re.sub(r'\s*\([^)]+\)\s*$', '', s).strip()
        s = s.replace('-', ' ')
        s = re.sub(r'\s+', ' ', s).strip()
        s = ''.join(c for c in unicodedata.normalize('NFD', s)
                    if unicodedata.category(c) != 'Mn')
        return s.lower()

    # ── Paramètres simulation ─────────────────────────────────────────────────
    saison = int(request.GET.get('saison') or _annee_saison_courante())
    params = Parametres.get_instance()
    eff_lb = sum(l.effectif_total for l in Loge.objects.filter(actif=True, type_loge='loge'))
    eff_hg = sum(l.effectif_total for l in Loge.objects.filter(actif=True, type_loge='haut_grade'))
    nb_membres_lb  = _pi(request.GET.get('nb_membres_lb', '')) or eff_lb or None
    nb_membres_hg  = _pi(request.GET.get('nb_membres_hg', '')) or eff_hg or None
    recettes_exc   = _pd(request.GET.get('recettes_exc', ''))
    ratio_raw      = _pd(request.GET.get('ratio_hg_cas_a', ''))
    ratio_hg_cas_a = Decimal(str(ratio_raw)) if ratio_raw is not None else Decimal('0.90')

    postes_actifs = PosteCharge.objects.filter(saison=saison, actif=True).count()
    sim = (_simuler_budget(saison, nb_membres_lb=nb_membres_lb, nb_membres_hg=nb_membres_hg,
                           recettes_exc=recettes_exc, params=params)
           if postes_actifs > 0 else None)
    if not sim:
        return HttpResponse("Aucune donnée de simulation disponible pour cette saison.",
                            status=400, content_type='text/plain; charset=utf-8')

    # ── Tarifs d'équilibre ────────────────────────────────────────────────────
    tarif_eq_lb = None
    tarif_eq_hg = sim.get('tarif_eq_hg')
    if sim.get('eff_eq_lb') and sim.get('net_lb') is not None:
        tarif_eq_lb = (sim['net_lb'] + (sim.get('hg_fixe_absorbe') or Decimal('0'))
                       ) / Decimal(str(sim['eff_eq_lb']))

    charges_nettes = sim['total_pour_equilibre'] - (sim.get('recettes_exc') or Decimal('0'))
    mt_lb = sum((l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
                for l in sim['par_loge']
                if l.get('type_loge') == 'loge' and l.get('membre_association'))
    mt_hg = sum((l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
                for l in sim['par_loge']
                if l.get('type_loge') == 'haut_grade' and l.get('membre_association'))
    mt_pond = Decimal(str(mt_lb)) + Decimal(str(mt_hg)) * ratio_hg_cas_a
    tarif_cas_a_lb = tarif_cas_a_hg = None
    if charges_nettes and mt_pond:
        tarif_cas_a_lb = charges_nettes / mt_pond
        tarif_cas_a_hg = tarif_cas_a_lb * ratio_hg_cas_a

    c_lb = params.tarif_membre_loge
    c_hg = params.tarif_membre_hg

    # ── Index simulation par nom normalisé ────────────────────────────────────
    sim_index = {}
    for l in sim['par_loge']:
        if l.get('membre_association'):
            k = _norm(l.get('loge_nom', ''))
            if k:
                sim_index[k] = l

    # ── Charger le fichier trésorier comme base ───────────────────────────────
    template_path = os.path.join(
        str(settings.BASE_DIR), 'temple_project', 'fixtures', 'tresorier_base_2026.xlsx'
    )
    if not os.path.exists(template_path):
        return HttpResponse("Fichier template trésorier introuvable sur le serveur.",
                            status=500, content_type='text/plain; charset=utf-8')

    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb_src = openpyxl.load_workbook(template_path)

    # Nouveau classeur : uniquement Synthèse N + Parametres
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # ── Copier Synthèse 2026 cellule par cellule ──────────────────────────────
    _titre_syn = f'Synthèse {saison}'
    ws_src = wb_src['Synthèse 2026']
    ws_syn = wb.create_sheet(_titre_syn)
    for row in ws_src.iter_rows():
        for src_cell in row:
            dst_cell = ws_syn.cell(src_cell.row, src_cell.column)
            dst_cell.value = src_cell.value
            if src_cell.has_style:
                dst_cell.number_format = src_cell.number_format
                if src_cell.font:
                    dst_cell.font = Font(
                        bold=src_cell.font.bold, italic=src_cell.font.italic,
                        size=src_cell.font.size, color=src_cell.font.color,
                    )
                if src_cell.alignment:
                    dst_cell.alignment = Alignment(
                        horizontal=src_cell.alignment.horizontal,
                        vertical=src_cell.alignment.vertical,
                        wrap_text=src_cell.alignment.wrap_text,
                    )
    # Copier largeurs de colonnes
    for col, cdim in ws_src.column_dimensions.items():
        ws_syn.column_dimensions[col].width = cdim.width
    # Copier hauteurs de lignes
    for rnum, rdim in ws_src.row_dimensions.items():
        ws_syn.row_dimensions[rnum].height = rdim.height

    # ── Onglet Parametres (sans accent pour les formules Excel) ──────────────
    ws_p = wb.create_sheet('Parametres', 0)

    _b = Font(bold=True, size=10)
    ws_p.column_dimensions['A'].width = 34
    ws_p.column_dimensions['B'].width = 14
    ws_p.column_dimensions['C'].width = 50
    ws_p['A1'] = 'Paramètre'; ws_p['B1'] = 'Valeur'; ws_p['C1'] = 'Explication'
    for col in ['A', 'B', 'C']:
        ws_p[f'{col}1'].font = _b

    _param_rows = [
        ('Tarif LB actuel (AG voté)',
         round(float(c_lb), 4) if c_lb else 85.0,
         '€/membre/an — barème en vigueur (colonne K du fichier trésorier)'),
        ('Tarif HG actuel (AG voté)',
         round(float(c_hg), 4) if c_hg else 22.8,
         '€/tenue/an — barème en vigueur (colonne K du fichier trésorier)'),
        ('Cas B — Tarif LB équilibre',
         round(float(tarif_eq_lb), 4) if tarif_eq_lb else 0.0,
         '€/membre/an — taux d\'équilibre financier (modifiable pour simulation)'),
        ('Cas B — Tarif HG équilibre',
         round(float(tarif_eq_hg), 4) if tarif_eq_hg else 0.0,
         '€/tenue/an — taux d\'équilibre financier (modifiable pour simulation)'),
        ('Cas A — Tarif LB équilibre',
         round(float(tarif_cas_a_lb), 4) if tarif_cas_a_lb else 0.0,
         '€/membre/tenue — tarif proportionnel à l\'activité LB (modifiable)'),
        ('Cas A — Tarif HG équilibre',
         round(float(tarif_cas_a_hg), 4) if tarif_cas_a_hg else 0.0,
         '€/membre/tenue — tarif proportionnel à l\'activité HG (modifiable)'),
    ]
    edit_fill = PatternFill('solid', fgColor='FFF3CD')
    for i, (label, val, expl) in enumerate(_param_rows, 2):
        ws_p.cell(i, 1).value = label
        ws_p.cell(i, 2).value = val
        ws_p.cell(i, 3).value = expl
        ws_p.cell(i, 2).number_format = '0.0000'
        if i >= 4:  # lignes d'équilibre : surligner pour indiquer modifiables
            ws_p.cell(i, 2).fill = edit_fill

    # ── En-têtes nouvelles colonnes ligne 2 ──────────────────────────────────
    # Nouvelle disposition (+1 col effectif 2026 en M=13) :
    #   M=13 Eff.2026  N=14 NbTenues  O=15 CasB€  P=16 CasB/fr  Q=17 CasB/fr/t
    #   R=18 CasA€     S=19 CasA/fr   T=20 CasA/fr/t  U=21 ÉcartB  V=22 ÉcartA
    _hb = Font(bold=True, size=9)
    _hc = Alignment(horizontal='center', wrap_text=True)
    _new_hdrs = {
        13: f'Effectif\n{saison}',
        14: 'Nb\ntenues',  15: 'Cas B\nTotal (€)', 16: 'Cas B\n€/frère/an',
        17: 'Cas B\n€/fr/tenue', 18: 'Cas A\nTotal (€)', 19: 'Cas A\n€/frère/an',
        20: 'Cas A\n€/fr/tenue', 21: 'Écart\nCas B', 22: 'Écart\nCas A',
    }
    _eff2026_fill = PatternFill('solid', fgColor='DBEAFE')  # bleu clair pour distinguer
    for ci, hdr in _new_hdrs.items():
        cell = ws_syn.cell(2, ci)
        cell.value = hdr; cell.font = _hb; cell.alignment = _hc
        if ci == 13:
            cell.fill = _eff2026_fill

    # Pré-charger l'effectif 2026 par nom normalisé
    _eff2026_by_nom: dict = {_norm_tmpl(l.nom): l.effectif_total
                             for l in Loge.objects.filter(actif=True, membre_association=True)}

    # ── Formats ───────────────────────────────────────────────────────────────
    euro_fmt  = '_-* #,##0.00_-;\\-* #,##0.00_-;_-* "-"??_-;_-@_-'
    ecart_fmt = '#,##0.00\\ "€";[Red]-#,##0.00\\ "€"'

    # ── Lignes de données (rows 3..52) — toutes les lignes conservées ─────────
    FIRST_ROW, LAST_ROW = 3, 52
    matched_sim_keys: set = set()
    for r in range(FIRST_ROW, LAST_ROW + 1):
        nom_val = ws_syn.cell(r, 3).value   # col C
        k_val   = ws_syn.cell(r, 11).value  # col K = cot unit

        # Toujours conserver la ligne ; chercher la correspondance simulation
        loge_sim = None
        if nom_val and k_val not in (None, 0):
            nk = _norm(str(nom_val))
            loge_sim = sim_index.get(nk)
            if loge_sim:
                matched_sim_keys.add(nk)
            else:
                # Tentative sans le suffixe de degré (" 04/14", " 18", " 30")
                nk2 = re.sub(r'\s+\d{1,2}(/\d{2})?$', '', nk).strip()
                if nk2 != nk:
                    for sk, sv in sim_index.items():
                        if nk2 and sk.startswith(nk2):
                            loge_sim = sv
                            matched_sim_keys.add(sk)
                            break

        if not loge_sim:
            continue  # ligne vide, inactive ou non rapprochée : pas de formule

        nb_t = loge_sim.get('nb_tenues') or 0
        typ  = loge_sim.get('type_loge', '')

        # M (13) : Effectif 2026 déclaré (depuis portail / admin)
        eff26 = _eff2026_by_nom.get(_norm_tmpl(str(nom_val)))
        if eff26 is not None:
            c13 = ws_syn.cell(r, 13, eff26)
            c13.number_format = '#,##0'
            c13.fill = _eff2026_fill

        # N (14) : Nb tenues (toujours, même si 0)
        ws_syn.cell(r, 14).value = nb_t if nb_t else None

        if not nb_t:
            continue  # pas de tenue enregistrée : pas de formule

        # O (15) : Cas B total — utilise M (effectif 2026) pour LB, N (tenues) pour HG
        if typ == 'loge':
            ws_syn.cell(r, 15).value = f'=+M{r}*Parametres!$B$4'
        else:
            ws_syn.cell(r, 15).value = f'=+N{r}*Parametres!$B$5'

        # P (16) : Cas B €/frère/an
        ws_syn.cell(r, 16).value = f'=+O{r}/M{r}'

        # Q (17) : Cas B €/frère/tenue
        ws_syn.cell(r, 17).value = f'=+O{r}/M{r}/N{r}'

        # R (18) : Cas A total
        if typ == 'loge':
            ws_syn.cell(r, 18).value = f'=+M{r}*N{r}*Parametres!$B$6'
        else:
            ws_syn.cell(r, 18).value = f'=+M{r}*N{r}*Parametres!$B$7'

        # S (19) : Cas A €/frère/an
        ws_syn.cell(r, 19).value = f'=+R{r}/M{r}'

        # T (20) : Cas A €/frère/tenue
        ws_syn.cell(r, 20).value = f'=+R{r}/M{r}/N{r}'

        # U (21) : Écart Cas B vs cotisation actuelle (col L)
        ws_syn.cell(r, 21).value = f'=+O{r}-L{r}'

        # V (22) : Écart Cas A vs cotisation actuelle
        ws_syn.cell(r, 22).value = f'=+R{r}-L{r}'

        for ci in range(15, 21):
            ws_syn.cell(r, ci).number_format = euro_fmt
        for ci in [21, 22]:
            ws_syn.cell(r, ci).number_format = ecart_fmt

    # ── Loges actives non trouvées dans le template : ajout en fin de Synthèse ──
    unmatched = sorted(
        [(k, sv) for k, sv in sim_index.items() if k not in matched_sim_keys],
        key=lambda x: x[1].get('loge_nom', '')
    )
    nb_new = len(unmatched)
    if nb_new:
        ws_syn.insert_rows(LAST_ROW + 1, nb_new)
        for i, (_, loge_sim_new) in enumerate(unmatched):
            r = LAST_ROW + 1 + i
            nom_new = loge_sim_new.get('loge_nom', '')
            typ_new = loge_sim_new.get('type_loge', '')
            nb_t_new = loge_sim_new.get('nb_tenues') or 0

            ws_syn.cell(r, 3).value = nom_new
            ws_syn.cell(r, 3).font = Font(size=10)
            ws_syn.cell(r, 3).alignment = Alignment(horizontal='left')

            cot_new = round(float(c_lb), 4) if c_lb and typ_new == 'loge' \
                else (round(float(c_hg), 4) if c_hg else 0.0)
            ws_syn.cell(r, 11).value = cot_new
            ws_syn.cell(r, 11).number_format = '0.00'

            eff26_new = _eff2026_by_nom.get(_norm_tmpl(nom_new))
            if eff26_new:
                _c13 = ws_syn.cell(r, 13, eff26_new)
                _c13.number_format = '#,##0'
                _c13.fill = _eff2026_fill

            ws_syn.cell(r, 14).value = nb_t_new if nb_t_new else None

            if nb_t_new:
                if typ_new == 'loge':
                    ws_syn.cell(r, 15).value = f'=+M{r}*Parametres!$B$4'
                else:
                    ws_syn.cell(r, 15).value = f'=+N{r}*Parametres!$B$5'
                ws_syn.cell(r, 16).value = f'=+O{r}/M{r}'
                ws_syn.cell(r, 17).value = f'=+O{r}/M{r}/N{r}'
                if typ_new == 'loge':
                    ws_syn.cell(r, 18).value = f'=+M{r}*N{r}*Parametres!$B$6'
                else:
                    ws_syn.cell(r, 18).value = f'=+M{r}*N{r}*Parametres!$B$7'
                ws_syn.cell(r, 19).value = f'=+R{r}/M{r}'
                ws_syn.cell(r, 20).value = f'=+R{r}/M{r}/N{r}'
                ws_syn.cell(r, 21).value = f'=+O{r}-L{r}'
                ws_syn.cell(r, 22).value = f'=+R{r}-L{r}'
                for ci in range(15, 21):
                    ws_syn.cell(r, ci).number_format = euro_fmt
                for ci in [21, 22]:
                    ws_syn.cell(r, ci).number_format = ecart_fmt

    ACTUAL_LAST = LAST_ROW + nb_new
    TOTALS_ROW = ACTUAL_LAST + 1

    # ── Ligne totaux colonnes ajoutées (M-V) ─────────────────────────────────
    ws_syn.cell(TOTALS_ROW, 13).value = f'=SUM(M{FIRST_ROW}:M{ACTUAL_LAST})'
    ws_syn.cell(TOTALS_ROW, 13).fill = _eff2026_fill
    ws_syn.cell(TOTALS_ROW, 13).number_format = '#,##0'
    ws_syn.cell(TOTALS_ROW, 14).value = f'=SUM(N{FIRST_ROW}:N{ACTUAL_LAST})'
    ws_syn.cell(TOTALS_ROW, 15).value = f'=SUM(O{FIRST_ROW}:O{ACTUAL_LAST})'
    ws_syn.cell(TOTALS_ROW, 18).value = f'=SUM(R{FIRST_ROW}:R{ACTUAL_LAST})'
    ws_syn.cell(TOTALS_ROW, 21).value = f'=SUM(U{FIRST_ROW}:U{ACTUAL_LAST})'
    ws_syn.cell(TOTALS_ROW, 22).value = f'=SUM(V{FIRST_ROW}:V{ACTUAL_LAST})'
    for ci in [15, 18, 21, 22]:
        ws_syn.cell(TOTALS_ROW, ci).number_format = euro_fmt

    # ── Largeurs colonnes ajoutées ────────────────────────────────────────────
    ws_syn.column_dimensions['M'].width = 11
    ws_syn.column_dimensions['N'].width = 8
    for col in ['O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V']:
        ws_syn.column_dimensions[col].width = 13

    # ── Onglet Effectifs ──────────────────────────────────────────────────────
    # Colonnes du template : J(10)=2025, I(9)=2024, H(8)=2023, G(7)=2022, F(6)=2021, E(5)=2020, D(4)=2019
    # Construire un index depuis la feuille Synthèse 2026 du template : nom normalisé → (n1..n7)
    def _lookup_histo(nom, tmpl):
        k = _norm_tmpl(nom)
        if k in tmpl:
            return tmpl[k]
        k2 = re.sub(r'\s+\d+(?:eme?)?$', '', k).strip()
        k2 = re.sub(r'\s+\d{1,2}(/\d{2})?$', '', k2).strip()
        if k2 and k2 != k:
            if k2 in tmpl:
                return tmpl[k2]
            for tk, tv in tmpl.items():
                if tk.startswith(k2):
                    return tv
        return [None] * 7

    _tmpl_histo: dict = {}  # {nom_norm: [2025, 2024, 2023, 2022, 2021, 2020, 2019]}
    for _r in range(3, 60):
        _nom = ws_src.cell(_r, 3).value
        if not _nom:
            continue
        _vals = []
        for _ci in [10, 9, 8, 7, 6, 5, 4]:
            _v = ws_src.cell(_r, _ci).value
            try:
                _vals.append(int(_v) if _v not in (None, '') else None)
            except (ValueError, TypeError):
                _vals.append(None)
        _tmpl_histo[_norm_tmpl(str(_nom))] = _vals

    from temple_project.apps.loges.models import HistoriqueEffectif
    ws_eff = wb.create_sheet('Effectifs')
    ws_eff.column_dimensions['A'].width = 36
    ws_eff.column_dimensions['B'].width = 10
    ws_eff.column_dimensions['C'].width = 16
    ws_eff.column_dimensions['D'].width = 16
    ws_eff.column_dimensions['E'].width = 10
    ws_eff.column_dimensions['F'].width = 16
    ws_eff.column_dimensions['G'].width = 14
    ws_eff.column_dimensions['H'].width = 14
    ws_eff.column_dimensions['I'].width = 14

    hdrs_eff = ['Atelier', 'Type', 'Effectif 2026', 'N-1 (2025)', 'Évolution',
                'Date MàJ', 'N-2 (2024)', 'N-3 (2023)', 'N-4 (2022)']
    _hb10 = Font(bold=True, size=10)
    _ctr  = Alignment(horizontal='center')
    for ci, h in enumerate(hdrs_eff, 1):
        c = ws_eff.cell(1, ci, h)
        c.font = _hb10
        c.alignment = _ctr

    # Pré-charger HistoriqueEffectif pour compléter si dispo (prioritaire sur template)
    histo_eff: dict = {}
    for h in (HistoriqueEffectif.objects
              .select_related('loge')
              .order_by('loge_id', '-enregistre_le')):
        lst = histo_eff.setdefault(h.loge_id, [])
        if len(lst) < 6:
            lst.append(h)

    loges_eff = Loge.objects.filter(actif=True, membre_association=True).order_by('type_loge', 'nom')
    _int_fmt = '#,##0'
    _delta_fmt = '#,##0;[Red]-#,##0'
    _date_fmt = 'DD/MM/YYYY'
    total_lb_eff = total_hg_eff = 0

    for ri, loge in enumerate(loges_eff, 2):
        hist    = histo_eff.get(loge.pk, [])
        tmpl    = _lookup_histo(loge.nom, _tmpl_histo)
        cur     = loge.effectif_total
        # N-1 : HistoriqueEffectif si ≥2 entrées, sinon template 2025 (col J=10)
        prev    = hist[1].effectif_total if len(hist) >= 2 else tmpl[0]
        n2      = hist[2].effectif_total if len(hist) >= 3 else tmpl[1]
        n3      = hist[3].effectif_total if len(hist) >= 4 else tmpl[2]
        n4      = hist[4].effectif_total if len(hist) >= 5 else tmpl[3]
        delta   = (cur - prev) if (cur is not None and prev is not None) else None
        type_label = 'Loge bleue' if loge.type_loge == 'loge' else 'Haut grade'

        ws_eff.cell(ri, 1, loge.nom).alignment = Alignment(wrap_text=False)
        ws_eff.cell(ri, 2, type_label).alignment = _ctr
        ws_eff.cell(ri, 3, cur).number_format = _int_fmt
        if prev is not None:
            ws_eff.cell(ri, 4, prev).number_format = _int_fmt
        if delta is not None:
            c = ws_eff.cell(ri, 5, delta)
            c.number_format = _delta_fmt
            if delta > 0:
                c.font = Font(bold=True, color='006100')
            elif delta < 0:
                c.font = Font(bold=True, color='9C0006')
        if loge.date_maj_effectif:
            import datetime as _dt
            d = loge.date_maj_effectif
            if hasattr(d, 'date'):
                d = d.date()
            c = ws_eff.cell(ri, 6, d)
            c.number_format = _date_fmt
        if n2 is not None:
            ws_eff.cell(ri, 7, n2).number_format = _int_fmt
        if n3 is not None:
            ws_eff.cell(ri, 8, n3).number_format = _int_fmt
        if n4 is not None:
            ws_eff.cell(ri, 9, n4).number_format = _int_fmt

        if loge.type_loge == 'loge':
            total_lb_eff += cur
        else:
            total_hg_eff += cur

    # Ligne totaux
    last_r = len(list(loges_eff)) + 2
    ws_eff.cell(last_r, 1, 'TOTAL').font = _hb10
    ws_eff.cell(last_r, 2, f'LB : {total_lb_eff} · HG : {total_hg_eff}').font = Font(bold=True, size=9)
    ws_eff.cell(last_r, 3, total_lb_eff + total_hg_eff).font = _hb10
    ws_eff.cell(last_r, 3).number_format = _int_fmt

    # ── Réponse HTTP ──────────────────────────────────────────────────────────
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (
        f'attachment; filename="Synthese_tresorier_{saison}-{saison+1}_{date.today():%Y%m%d}.xlsx"')
    wb.save(response)
    return response


@staff_required
def budget_simulation_export_excel(request):
    """Export Excel de la simulation budgétaire : Actuel / Cas A / Cas B par loge."""
    from decimal import Decimal
    from openpyxl.utils import get_column_letter

    def _pi(val):
        try: v = int(str(val).strip()); return v if 1 <= v <= 9999 else None
        except: return None
    def _pd(val):
        if not val: return None
        try: v = float(str(val).replace(',', '.').strip()); return v if v >= 0 else None
        except: return None

    saison = int(request.GET.get('saison') or _annee_saison_courante())
    params = Parametres.get_instance()

    eff_lb = sum(l.effectif_total for l in Loge.objects.filter(actif=True, type_loge='loge'))
    eff_hg = sum(l.effectif_total for l in Loge.objects.filter(actif=True, type_loge='haut_grade'))
    nb_membres_lb = _pi(request.GET.get('nb_membres_lb', '')) or eff_lb or None
    nb_membres_hg = _pi(request.GET.get('nb_membres_hg', '')) or eff_hg or None
    recettes_exc  = _pd(request.GET.get('recettes_exc', ''))
    ratio_raw     = _pd(request.GET.get('ratio_hg_cas_a', ''))
    ratio_hg_cas_a = Decimal(str(ratio_raw)) if ratio_raw is not None else Decimal('0.90')

    postes_actifs = PosteCharge.objects.filter(saison=saison, actif=True).count()
    sim = (_simuler_budget(saison, nb_membres_lb=nb_membres_lb, nb_membres_hg=nb_membres_hg,
                           recettes_exc=recettes_exc, params=params)
           if postes_actifs > 0 else None)
    if not sim:
        return HttpResponse("Aucune donnée de simulation disponible pour cette saison.", status=400,
                            content_type='text/plain; charset=utf-8')

    # ── Tarifs d'équilibre ────────────────────────────────────────────────────
    tarif_eq_lb = None
    tarif_eq_hg = sim.get('tarif_eq_hg')
    if sim.get('eff_eq_lb') and sim.get('net_lb') is not None:
        tarif_eq_lb = (
            sim['net_lb'] + (sim.get('hg_fixe_absorbe') or Decimal('0'))
        ) / Decimal(str(sim['eff_eq_lb']))

    charges_nettes = sim['total_pour_equilibre'] - (sim.get('recettes_exc') or Decimal('0'))
    mt_lb = sum((l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
                for l in sim['par_loge']
                if l.get('type_loge') == 'loge' and l.get('membre_association'))
    mt_hg = sum((l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
                for l in sim['par_loge']
                if l.get('type_loge') == 'haut_grade' and l.get('membre_association'))
    mt_pond = Decimal(str(mt_lb)) + Decimal(str(mt_hg)) * ratio_hg_cas_a
    tarif_cas_a_lb = tarif_cas_a_hg = None
    if charges_nettes and mt_pond:
        tarif_cas_a_lb = charges_nettes / mt_pond
        tarif_cas_a_hg = tarif_cas_a_lb * ratio_hg_cas_a

    c_lb = params.tarif_membre_loge
    c_hg = params.tarif_membre_hg

    # ── Enrichissement par loge ───────────────────────────────────────────────
    for l in sim['par_loge']:
        if not l.get('membre_association'):
            l['_actuel'] = l['_cas_a'] = l['_cas_b'] = None
            continue
        eff = l.get('effectif') or 0
        nb_t = l.get('nb_tenues') or 0
        typ = l['type_loge']
        # Actuel
        tarif_act = c_lb if typ == 'loge' else c_hg
        if eff and tarif_act:
            if params.modele_cotisation == 'A' and nb_t:
                l['_actuel'] = Decimal(str(tarif_act)) * eff * nb_t
            else:
                l['_actuel'] = Decimal(str(tarif_act)) * eff
        else:
            l['_actuel'] = None
        # Cas A
        tarif_a = tarif_cas_a_lb if typ == 'loge' else tarif_cas_a_hg
        l['_cas_a'] = (tarif_a * eff * nb_t) if (tarif_a and eff and nb_t) else None
        # Cas B
        if typ == 'loge' and tarif_eq_lb and eff:
            l['_cas_b'] = tarif_eq_lb * eff
        elif typ == 'haut_grade' and tarif_eq_hg and nb_t:
            l['_cas_b'] = tarif_eq_hg * nb_t
        else:
            l['_cas_b'] = None

    # ── Build workbook ────────────────────────────────────────────────────────
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Simulation {saison}-{saison + 1}"

    euro  = '#,##0.00\\ "€"'
    euro0 = '#,##0\\ "€"'

    W = Font(bold=True, color="FFFFFF", size=10)
    D = Font(size=9)
    B = Font(bold=True)
    Bs = Font(bold=True, size=9)
    Sm = Font(size=9, italic=True)
    C  = Alignment(horizontal='center', wrap_text=True)
    R  = Alignment(horizontal='right')

    fill_info  = PatternFill("solid", fgColor="0F2137")
    fill_act   = PatternFill("solid", fgColor="475569")
    fill_cas_a = PatternFill("solid", fgColor="C2410C")
    fill_cas_b = PatternFill("solid", fgColor="166534")
    fill_ecart = PatternFill("solid", fgColor="78350F")
    sub_act    = PatternFill("solid", fgColor="E2E8F0")
    sub_a      = PatternFill("solid", fgColor="FED7AA")
    sub_b      = PatternFill("solid", fgColor="DCFCE7")
    sub_ec     = PatternFill("solid", fgColor="FEF9C3")
    sub_info   = PatternFill("solid", fgColor="DBEAFE")
    red_f      = Font(bold=True, color="B91C1C", size=10)
    grn_f      = Font(bold=True, color="166534", size=10)
    tot_fill   = PatternFill("solid", fgColor="0F2137")

    # ── Ligne 1 : titre ───────────────────────────────────────────────────────
    ws.append([f"Simulation budgétaire — Saison {saison}/{saison + 1}"] +
              [None] * 14)
    ws.merge_cells('A1:O1')
    ws['A1'].font = Font(bold=True, size=13, color="0F2137")

    # ── Ligne 2 : tarifs de référence ─────────────────────────────────────────
    _act_lbl = (f"Barème AG actuel ({params.modele_cotisation}) — "
                f"LB : {float(c_lb):.2f} €  HG : {float(c_hg):.2f} €")
    _b_lbl   = (f"Cas B équilibre — LB : {float(tarif_eq_lb):.2f} €/mbr  "
                f"HG : {float(tarif_eq_hg):.2f} €/tenue"
                if tarif_eq_lb and tarif_eq_hg else "Cas B : données insuffisantes")
    _a_lbl   = (f"Cas A équilibre — LB : {float(tarif_cas_a_lb):.3f} €/mbr/tenue  "
                f"HG : {float(tarif_cas_a_hg):.3f} €/mbr/tenue  (ratio {float(ratio_hg_cas_a):.2f})"
                if tarif_cas_a_lb else "Cas A : données insuffisantes")
    ws.append([_act_lbl, None, None, None,
               None, None, None,
               _a_lbl, None, None, None,
               _b_lbl, None, None, None])
    ws.merge_cells('A2:G2')
    ws.merge_cells('H2:K2')
    ws.merge_cells('L2:O2')
    for col_l in ['A', 'H', 'L']:
        ws[f'{col_l}2'].font = Font(size=9, italic=True, color="475569")
    ws.append([])

    # ── Ligne 4 : en-têtes de groupes ─────────────────────────────────────────
    ws.append([""] * 4 +
              ["ACTUEL — barème AG voté"] + [""] * 2 +
              ["CAS A — €/membre/tenue"] + [""] * 2 +
              ["CAS B — LB €/membre + HG €/tenue"] + [""] * 2 +
              ["ÉCARTS VS ACTUEL"] + [""])
    r4 = ws.max_row
    spans = [(1, 4, None), (5, 7, fill_act), (8, 10, fill_cas_a),
             (11, 13, fill_cas_b), (14, 15, fill_ecart)]
    for sc, ec, fill in spans:
        ws.merge_cells(start_row=r4, start_column=sc, end_row=r4, end_column=ec)
        if fill:
            cell = ws.cell(r4, sc)
            cell.fill = fill
            cell.font = W
            cell.alignment = C

    # ── Ligne 5 : en-têtes de colonnes ────────────────────────────────────────
    ws.append(["Loge", "Type", "Effectif", "Nb tenues/an",
               "Total €", "€/frère/an", "€/frère/tenue",
               "Total €", "€/frère/an", "€/frère/tenue",
               "Total €", "€/frère/an", "€/frère/tenue",
               "Cas A (€)", "Cas B (€)"])
    r5 = ws.max_row
    col_fills = [sub_info] * 4 + [sub_act] * 3 + [sub_a] * 3 + [sub_b] * 3 + [sub_ec] * 2
    for ci, cf in enumerate(col_fills, 1):
        cell = ws.cell(r5, ci)
        cell.fill = cf
        cell.font = Bs
        cell.alignment = C

    # ── Données par loge ──────────────────────────────────────────────────────
    loges_data = sorted(
        [l for l in sim['par_loge'] if l.get('membre_association')],
        key=lambda l: (0 if l['type_loge'] == 'loge' else 1, l.get('loge_nom', ''))
    )
    odd_lb = PatternFill("solid", fgColor="F0F9FF")
    odd_hg = PatternFill("solid", fgColor="FFF7ED")
    row_idx = 0
    for l in loges_data:
        eff   = l.get('effectif') or 0
        nb_t  = l.get('nb_tenues') or 0
        typ   = l['type_loge']
        label = "Haut Grade" if typ == 'haut_grade' else "Loge Bleue"
        row_fill = (odd_hg if typ == 'haut_grade' else odd_lb) if row_idx % 2 else None
        row_idx += 1

        act = l.get('_actuel')
        ca  = l.get('_cas_a')
        cb  = l.get('_cas_b')

        def _per_fr(total): return float(total) / eff if (total and eff) else None
        def _per_fr_t(total): return float(total) / eff / nb_t if (total and eff and nb_t) else None
        def _fv(v): return float(v) if v is not None else None

        ws.append([
            l.get('loge_nom', ''), label, eff, nb_t,
            _fv(act), _per_fr(act), _per_fr_t(act),
            _fv(ca),  _per_fr(ca),  _per_fr_t(ca),
            _fv(cb),  _per_fr(cb),  _per_fr_t(cb),
            _fv(ca - act) if (ca and act) else None,
            _fv(cb - act) if (cb and act) else None,
        ])
        dr = ws.max_row
        if row_fill:
            for ci in range(1, 16):
                ws.cell(dr, ci).fill = row_fill
        # Formatage monétaire
        for ci in [5, 6, 7, 8, 9, 10, 11, 12, 13]:
            ws.cell(dr, ci).number_format = euro
        # Écarts : rouge si négatif, vert si positif
        for ci in [14, 15]:
            cell = ws.cell(dr, ci)
            cell.number_format = euro
            if cell.value is not None:
                cell.font = red_f if cell.value < 0 else grn_f
        ws.cell(dr, 1).font = B
        ws.cell(dr, 3).number_format = '#,##0'
        ws.cell(dr, 4).number_format = '#,##0'

    # ── Ligne de total ────────────────────────────────────────────────────────
    ws.append([])
    tot_act = sum(float(l['_actuel']) for l in loges_data if l.get('_actuel'))
    tot_ca  = sum(float(l['_cas_a'])  for l in loges_data if l.get('_cas_a'))
    tot_cb  = sum(float(l['_cas_b'])  for l in loges_data if l.get('_cas_b'))
    ws.append(["TOTAL", None, None, None,
               tot_act, None, None,
               tot_ca,  None, None,
               tot_cb,  None, None,
               tot_ca - tot_act if (tot_ca and tot_act) else None,
               tot_cb - tot_act if (tot_cb and tot_act) else None])
    tr = ws.max_row
    ws.merge_cells(start_row=tr, start_column=1, end_row=tr, end_column=4)
    for ci in range(1, 16):
        cell = ws.cell(tr, ci)
        cell.fill = tot_fill
        cell.font = Font(bold=True, color="FFFFFF", size=10)
    for ci in [5, 8, 11, 14, 15]:
        ws.cell(tr, ci).number_format = euro0
    ws.cell(tr, 1).alignment = Alignment(horizontal='center')

    # ── Largeurs de colonnes ──────────────────────────────────────────────────
    widths = [28, 12, 10, 13,  13, 13, 14,  13, 13, 14,  13, 13, 14,  13, 13]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    # Figer les 5 premières lignes (titres + groupes + colonnes)
    ws.freeze_panes = 'A6'

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (
        f'attachment; filename="Simulation_{saison}-{saison + 1}_{date.today():%Y%m%d}.xlsx"')
    wb.save(response)
    return response


@staff_required
def budget_config(request):
    """Saisie et gestion des postes de charges par temple et saison."""
    saison = int(request.GET.get('saison') or _annee_saison_courante())

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'ajouter':
            from decimal import Decimal, InvalidOperation as DIO
            try:
                temple_id = request.POST.get('temple') or None
                PosteCharge.objects.create(
                    saison      = saison,
                    temple_id   = temple_id,
                    libelle     = request.POST['libelle'].strip(),
                    type_charge = request.POST['type_charge'],
                    montant     = Decimal(request.POST['montant']),
                    unite       = request.POST['unite'],
                )
                messages.success(request, "Poste ajouté.")
            except (KeyError, DIO, ValueError) as e:
                messages.error(request, f"Erreur : {e}")
        elif action == 'supprimer':
            PosteCharge.objects.filter(pk=request.POST.get('pk'), saison=saison).delete()
            messages.success(request, "Poste supprimé.")
        elif action == 'toggle':
            p = PosteCharge.objects.filter(pk=request.POST.get('pk'), saison=saison).first()
            if p:
                p.actif = not p.actif
                p.save(update_fields=['actif'])
        elif action == 'dupliquer_saison':
            src = int(request.POST.get('saison_source', saison - 1))
            dst = saison
            if src != dst:
                for p in PosteCharge.objects.filter(saison=src):
                    PosteCharge.objects.get_or_create(
                        saison=dst, temple=p.temple, libelle=p.libelle,
                        type_charge=p.type_charge,
                        defaults={'montant': p.montant, 'unite': p.unite, 'actif': p.actif},
                    )
                messages.success(request, f"Postes copiés de {src}-{src+1} vers {dst}-{dst+1}.")
        return redirect(f"{request.path}?saison={saison}")

    postes = PosteCharge.objects.filter(saison=saison).select_related('temple')
    temples = Temple.objects.all().order_by('nom')
    saisons_dispo = sorted(set(
        PosteCharge.objects.values_list('saison', flat=True)
    ) | {saison}, reverse=True)

    total_fixe      = sum(p.montant_annuel_normalise for p in postes if p.type_charge == 'fixe' and p.actif)
    total_mutualise = sum(p.montant for p in postes if p.type_charge == 'mutualise' and p.actif)
    total_marginal  = sum(p.montant for p in postes if p.type_charge == 'marginal' and p.actif)
    total_agapes    = sum(p.montant for p in postes if p.type_charge == 'agapes' and p.actif)
    total_salle     = sum(p.montant for p in postes if p.type_charge == 'salle' and p.actif)

    return render(request, 'administration/budget_config.html', {
        'saison': saison,
        'saisons_dispo': saisons_dispo,
        'postes': postes,
        'temples': temples,
        'total_fixe': total_fixe,
        'total_mutualise': total_mutualise,
        'total_marginal': total_marginal,
        'total_agapes': total_agapes,
        'total_salle': total_salle,
        'type_choices': PosteCharge.TYPE_CHOICES,
        'unite_choices': PosteCharge.UNITE_CHOICES,
    })


@staff_required
def budget_simulation(request):
    """Simulation de répartition des charges par loge."""
    from decimal import Decimal, InvalidOperation

    # ── Action POST : fixer un tarif validé en AG ─────────────────────────────
    if request.method == 'POST' and request.POST.get('action') == 'fixer_tarif_ag':
        _params = Parametres.get_instance()
        try:
            _lb_raw = request.POST.get('tarif_lb_ag', '').strip()
            _hg_raw = request.POST.get('tarif_hg_ag', '').strip()
            _fields = []
            if _lb_raw:
                _params.tarif_membre_loge = Decimal(_lb_raw)
                _fields.append('tarif_membre_loge')
            if _hg_raw:
                _params.tarif_membre_hg = Decimal(_hg_raw)
                _fields.append('tarif_membre_hg')
            _modele_raw = request.POST.get('modele_cotisation', '').strip()
            if _modele_raw in ('A', 'B'):
                _params.modele_cotisation = _modele_raw
                _fields.append('modele_cotisation')
            if _fields:
                _params.save(update_fields=_fields)
                _modele_label = "Cas A (€/mbr/tenue)" if _params.modele_cotisation == 'A' else "Cas B (€/membre)"
                messages.success(
                    request,
                    f"Tarifs AG mis à jour — {_modele_label} · LB : {_params.tarif_membre_loge} € · "
                    f"HG : {_params.tarif_membre_hg} €"
                )
        except InvalidOperation as e:
            messages.error(request, f"Valeur invalide : {e}")
        _qs = request.POST.get('redirect_qs', '')
        from django.shortcuts import redirect
        _url = reverse('administration:budget_simulation')
        return redirect(f"{_url}?{_qs}" if _qs else _url)

    def _parse_int_param(val, lo=1, hi=9999):
        try:
            v = int(str(val).strip())
            return v if lo <= v <= hi else None
        except (TypeError, ValueError):
            return None

    def _parse_dec_param(val):
        if not val:
            return None
        try:
            v = float(str(val).replace(',', '.').strip())
            return v if v >= 0 else None
        except (TypeError, ValueError):
            return None

    saison = int(request.GET.get('saison') or _annee_saison_courante())

    # Effectifs réels des loges (fiches)
    loges_lb = list(Loge.objects.filter(actif=True, type_loge='loge').values('nom', 'effectif_total'))
    loges_hg = list(Loge.objects.filter(actif=True, type_loge='haut_grade').values('nom', 'effectif_total'))
    effectif_reel_lb = sum(l['effectif_total'] for l in loges_lb if l['effectif_total'])
    effectif_reel_hg = sum(l['effectif_total'] for l in loges_hg if l['effectif_total'])
    nb_loges_lb = len(loges_lb)
    nb_loges_hg = len(loges_hg)

    nb_membres_lb_raw = request.GET.get('nb_membres_lb', '').strip()
    nb_membres_hg_raw = request.GET.get('nb_membres_hg', '').strip()
    recettes_exc_raw  = request.GET.get('recettes_exc', '').strip()

    # Si non spécifié, pré-remplir avec l'effectif total des fiches
    nb_membres_lb = _parse_int_param(nb_membres_lb_raw) if nb_membres_lb_raw else (effectif_reel_lb or None)
    nb_membres_hg = _parse_int_param(nb_membres_hg_raw) if nb_membres_hg_raw else (effectif_reel_hg or None)
    recettes_exc  = _parse_dec_param(recettes_exc_raw)
    pct_lb_raw    = request.GET.get('pct_lb', '').strip()
    pct_lb_custom = _parse_dec_param(pct_lb_raw)

    # Tarifs personnalisés à tester — modèle par membre
    tarif_lb_p_raw = request.GET.get('tarif_lb_p', '').strip()
    tarif_hg_p_raw = request.GET.get('tarif_hg_p', '').strip()
    tarif_lb_propose_input = _parse_dec_param(tarif_lb_p_raw)
    tarif_hg_propose_input = _parse_dec_param(tarif_hg_p_raw)
    # Tarifs personnalisés à tester — modèle hybride
    tarif_h_membre_p_raw = request.GET.get('tarif_h_membre_p', '').strip()
    tarif_h_tenue_p_raw  = request.GET.get('tarif_h_tenue_p',  '').strip()
    tarif_h_membre_propose = _parse_dec_param(tarif_h_membre_p_raw)
    tarif_h_tenue_propose  = _parse_dec_param(tarif_h_tenue_p_raw)
    # Ratio HG/LB pour le Cas A (membre×tenue) — défaut 0,90
    ratio_hg_cas_a_raw = request.GET.get('ratio_hg_cas_a', '').strip()
    _ratio_raw = _parse_dec_param(ratio_hg_cas_a_raw)
    ratio_hg_cas_a = Decimal(str(_ratio_raw)) if _ratio_raw is not None else Decimal('0.90')

    params = Parametres.get_instance()
    postes_actifs = PosteCharge.objects.filter(saison=saison, actif=True).count()
    sim = _simuler_budget(saison, nb_membres_lb=nb_membres_lb, nb_membres_hg=nb_membres_hg,
                          recettes_exc=recettes_exc, params=params) if postes_actifs > 0 else None

    temples = Temple.objects.all().order_by('nom')
    saisons_dispo = sorted(set(
        PosteCharge.objects.values_list('saison', flat=True)
    ) | {saison}, reverse=True)

    total_fixe_annuel = sum(
        p.montant_annuel_normalise
        for p in PosteCharge.objects.filter(saison=saison, actif=True, type_charge='fixe')
    )

    # Clé de répartition LB/HG par défaut (usage-based, issu de la simulation)
    pct_lb_defaut = None
    net_lb_display = sim.get('net_lb') if sim else None
    net_hg_display = sim.get('net_hg') if sim else None
    # Inclut hg_fixe_absorbe : les coûts fixes HG non couverts par les tenues HG
    # sont absorbés par la cotisation LB — sans ça le "tarif d'équilibre" affiché
    # laisse un déficit structurel de ~9 778 € (hg_fixe_absorbe).
    if sim and sim.get('eff_eq_lb') and sim.get('net_lb') is not None:
        tarif_eq_lb_display = (
            sim['net_lb'] + (sim.get('hg_fixe_absorbe') or Decimal('0'))
        ) / Decimal(str(sim['eff_eq_lb']))
    else:
        tarif_eq_lb_display = None
    tarif_eq_hg_display = sim.get('tarif_eq_hg') if sim else None          # modèle B — par tenue
    tarif_eq_hg_membre_display = sim.get('tarif_eq_hg_per_membre') if sim else None  # modèle A — par membre

    pct_hg_defaut = None
    if sim and sim.get('total_global') and sim['total_global'] > 0:
        pct_lb_defaut = round(float(sim['charges_lb'] / sim['total_global'] * 100), 1)
        pct_hg_defaut = round(100 - pct_lb_defaut, 1)

    # Si une clé manuelle est fournie, recalculer les tarifs d'équilibre sur cette base
    if sim and pct_lb_custom is not None:
        total_nettes = sim['total_global'] - (sim.get('recettes_exc') or Decimal('0'))
        pct = Decimal(str(max(0, min(100, pct_lb_custom))))
        net_lb_display = total_nettes * pct / Decimal('100')
        net_hg_display = total_nettes * (Decimal('100') - pct) / Decimal('100')
        if sim.get('eff_eq_lb'):
            tarif_eq_lb_display = net_lb_display / Decimal(str(sim['eff_eq_lb']))
        if sim.get('eff_eq_hg'):
            tarif_eq_hg_display = net_hg_display / Decimal(str(sim['nb_resas_hg_adherents'])) if sim.get('nb_resas_hg_adherents') else None
            tarif_eq_hg_membre_display = net_hg_display / Decimal(str(sim['eff_eq_hg']))

    # Calcul des recettes au tarif voté (multiplication décimale impossible en template)
    # charges_nettes_total = ce que les cotisations annuelles doivent couvrir
    # (total charges − recettes occasionnels − recettes exceptionnelles adhérents)
    # Calculé indépendamment des effectifs pour que le scénario personnalisé fonctionne
    # même quand les effectifs ne sont pas tous renseignés.
    charges_nettes_total = None
    if sim:
        charges_nettes_total = sim['total_pour_equilibre'] - (sim.get('recettes_exc') or Decimal('0'))

    recette_lb_votee = recette_hg_votee = recette_totale_votee = deficit_votee = None
    if sim and sim.get('eff_eq_lb') and params.tarif_membre_loge:
        recette_lb_votee = Decimal(str(params.tarif_membre_loge)) * sim['eff_eq_lb']
    if sim and sim.get('nb_resas_hg_adherents') and params.tarif_membre_hg:
        recette_hg_votee = Decimal(str(params.tarif_membre_hg)) * sim['nb_resas_hg_adherents']
    if recette_lb_votee is not None and recette_hg_votee is not None:
        recette_totale_votee = recette_lb_votee + recette_hg_votee
        deficit_votee = charges_nettes_total - recette_totale_votee

    # ── Comparaison des modèles économiques par loge ────────────────────────
    # Modèle hybride :
    #   • LB : cotisation fixe (charges fixes ÷ membres LB) + tarif tenue (variables ÷ tenues)
    #   • HG : tarif tenue SEULEMENT (les membres HG sont déjà LB → le composant
    #          "charges fixes par membre" est déjà couvert par leur cotisation LB)
    # Modèle SOGOFIM (référence nationale) :
    #   • LB : tarif annuel par membre (138 € GODF / 180 € autres)
    #   • HG : tarif par tenue × par membre (7,50 € GODF / 10 € autres)
    SOGOFIM_LB_GODF  = Decimal('138')
    SOGOFIM_LB_AUTRE = Decimal('180')
    SOGOFIM_HG_GODF  = Decimal('7.50')   # €/tenue/membre
    SOGOFIM_HG_AUTRE = Decimal('10.00')  # €/tenue/membre
    recettes_sogofim_total = Decimal('0')
    solde_sogofim = None

    tarif_hybride_membre = tarif_hybride_tenue = None
    if sim and sim.get('nb_resas'):
        eff_lb_eq = sim.get('eff_eq_lb') or 0
        if eff_lb_eq:
            # Charges fixes portées uniquement par les membres LB
            tarif_hybride_membre = sim['total_fixe'] / Decimal(str(eff_lb_eq))
        nb_t = sim['nb_resas']
        if nb_t:
            tarif_hybride_tenue = (sim['total_mutualise'] + sim['total_marginal']) / Decimal(str(nb_t))

        # Obédiences pour détection GODF (SOGOFIM)
        _obe_ids = {
            l['loge'].obedience_id for l in sim['par_loge']
            if l.get('loge') and l['loge'].obedience_id
        }
        _obe_map = {
            o.pk: o.nom.upper()
            for o in Obedience.objects.filter(pk__in=_obe_ids)
        } if _obe_ids else {}

        for l in sim['par_loge']:
            l['cout_usage_pur'] = l['total_cout']
            # Loges occasionnelles : pas de modèle cotisation/hybride
            if not l.get('membre_association'):
                l['cotisation_actuelle'] = None
                l['cout_equilibre_m1']   = None
                l['cout_equilibre']      = None
                l['cout_hybride']        = None
                l['cout_sogofim']        = None
                l['ecart_m1']            = None
                l['ecart_equilibre']     = None
                l['ecart_hybride']       = None
                l['ecart_sogofim']       = None
                continue
            eff = l.get('effectif') or 0
            nb_t = l.get('nb_tenues') or 0
            # Cotisation actuelle (tarif voté en AG)
            # LB : tarif_membre_loge × effectif
            # HG : tarif_membre_hg × effectif (système voté actuel, même si la cible est par tenue)
            if l['type_loge'] == 'loge' and params.tarif_membre_loge and eff:
                l['cotisation_actuelle'] = Decimal(str(params.tarif_membre_loge)) * eff
            elif l['type_loge'] == 'haut_grade' and params.tarif_membre_hg and eff:
                l['cotisation_actuelle'] = Decimal(str(params.tarif_membre_hg)) * eff
            else:
                l['cotisation_actuelle'] = None
            # Modèle A : tarif par MEMBRE pour LB et HG
            if l['type_loge'] == 'loge' and tarif_eq_lb_display and eff:
                l['cout_equilibre_m1'] = tarif_eq_lb_display * eff
            elif l['type_loge'] == 'haut_grade' and tarif_eq_hg_membre_display and eff:
                l['cout_equilibre_m1'] = tarif_eq_hg_membre_display * eff
            else:
                l['cout_equilibre_m1'] = None
            # Modèle B : LB par membre + HG par tenue
            if l['type_loge'] == 'loge' and tarif_eq_lb_display and eff:
                l['cout_equilibre'] = tarif_eq_lb_display * eff
            elif l['type_loge'] == 'haut_grade' and tarif_eq_hg_display and nb_t:
                l['cout_equilibre'] = tarif_eq_hg_display * nb_t
            else:
                l['cout_equilibre'] = None
            # Modèle hybride
            # HG : seulement le composant variable (par tenue) — les membres HG
            # sont déjà LB et ont déjà payé le composant fixe via leur cotisation LB.
            if tarif_hybride_tenue and l.get('nb_tenues'):
                if l['type_loge'] == 'haut_grade':
                    l['cout_hybride'] = tarif_hybride_tenue * l['nb_tenues']
                elif tarif_hybride_membre and eff:
                    l['cout_hybride'] = (tarif_hybride_membre * eff
                                         + tarif_hybride_tenue * l['nb_tenues'])
                else:
                    l['cout_hybride'] = None
            else:
                l['cout_hybride'] = None
            # Écarts vs cotisation actuelle
            if l['cotisation_actuelle']:
                l['ecart_m1']       = l['cout_equilibre_m1'] - l['cotisation_actuelle'] if l['cout_equilibre_m1'] else None
                l['ecart_equilibre'] = l['cout_equilibre']   - l['cotisation_actuelle'] if l['cout_equilibre']    else None
                l['ecart_hybride']   = l['cout_hybride']     - l['cotisation_actuelle'] if l['cout_hybride']      else None
            else:
                l['ecart_m1'] = l['ecart_equilibre'] = l['ecart_hybride'] = None
            # Modèle SOGOFIM
            _obe_nom = _obe_map.get(l['loge'].obedience_id, '') if l.get('loge') and l['loge'].obedience_id else ''
            _is_godf = 'GODF' in _obe_nom or 'GRAND ORIENT' in _obe_nom
            _eff_s   = l.get('effectif') or 0
            _nb_t_s  = l.get('nb_tenues') or 0
            if l['type_loge'] == 'loge' and _eff_s:
                l['cout_sogofim'] = (SOGOFIM_LB_GODF if _is_godf else SOGOFIM_LB_AUTRE) * _eff_s
                l['sogofim_godf'] = _is_godf
            elif l['type_loge'] == 'haut_grade' and _eff_s and _nb_t_s:
                l['cout_sogofim'] = (SOGOFIM_HG_GODF if _is_godf else SOGOFIM_HG_AUTRE) * _nb_t_s * _eff_s
                l['sogofim_godf'] = _is_godf
            else:
                l['cout_sogofim'] = None
                l['sogofim_godf'] = _is_godf
            if l['cout_sogofim'] is not None:
                if l.get('cotisation_actuelle'):
                    l['ecart_sogofim'] = l['cout_sogofim'] - l['cotisation_actuelle']
                else:
                    l['ecart_sogofim'] = None
            else:
                l['ecart_sogofim'] = None

    # ── Cas A : tarif membre × tenue (ratio HG/LB = ratio_hg_cas_a) ─────────────
    tarif_eq_cas_a_lb = tarif_eq_cas_a_hg = None
    total_mt_lb = total_mt_hg = 0
    if sim and sim.get('par_loge'):
        total_mt_lb = sum(
            (l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
            for l in sim['par_loge']
            if l.get('membre_association') and l.get('type_loge') == 'loge'
        )
        total_mt_hg = sum(
            (l.get('effectif') or 0) * (l.get('nb_tenues') or 0)
            for l in sim['par_loge']
            if l.get('membre_association') and l.get('type_loge') == 'haut_grade'
        )
        total_mt_pondere = (Decimal(str(total_mt_lb))
                            + Decimal(str(total_mt_hg)) * ratio_hg_cas_a)
        if charges_nettes_total and total_mt_pondere:
            tarif_eq_cas_a_lb = charges_nettes_total / total_mt_pondere
            tarif_eq_cas_a_hg = tarif_eq_cas_a_lb * ratio_hg_cas_a
        for l in sim['par_loge']:
            if not l.get('membre_association'):
                l['cout_cas_a'] = None
                l['ecart_cas_a'] = None
                continue
            eff  = l.get('effectif') or 0
            nb_t = l.get('nb_tenues') or 0
            if l.get('type_loge') == 'loge' and tarif_eq_cas_a_lb and eff and nb_t:
                l['cout_cas_a'] = tarif_eq_cas_a_lb * eff * nb_t
            elif l.get('type_loge') == 'haut_grade' and tarif_eq_cas_a_hg and eff and nb_t:
                l['cout_cas_a'] = tarif_eq_cas_a_hg * eff * nb_t
            else:
                l['cout_cas_a'] = None
            l['ecart_cas_a'] = (l['cout_cas_a'] - l['cotisation_actuelle']
                                if l.get('cout_cas_a') is not None and l.get('cotisation_actuelle')
                                else None)

    # ── Totaux modèles économiques (pour affichage dans le tableau d'équilibre) ──
    recettes_m1_total = recettes_hybride_total = recettes_eq_total = recettes_actuelles_total = None
    solde_m1 = solde_eq_b = deficit_hybride = solde_hybride = None
    if sim:
        _rec_exc_adh = sim.get('recettes_exc_adherents') or Decimal('0')
        recettes_m1_total        = sum(l['cout_equilibre_m1']   for l in sim['par_loge'] if l.get('cout_equilibre_m1')) + _rec_exc_adh
        recettes_hybride_total   = sum(l['cout_hybride']        for l in sim['par_loge'] if l.get('cout_hybride'))       + _rec_exc_adh
        recettes_eq_total        = sum(l['cout_equilibre']      for l in sim['par_loge'] if l.get('cout_equilibre'))     + _rec_exc_adh
        recettes_actuelles_total = sum(l['cotisation_actuelle'] for l in sim['par_loge'] if l.get('cotisation_actuelle'))+ _rec_exc_adh
        if charges_nettes_total is not None:
            solde_m1        = recettes_m1_total      - charges_nettes_total
            solde_eq_b      = recettes_eq_total      - charges_nettes_total
            deficit_hybride = charges_nettes_total   - recettes_hybride_total
            solde_hybride   = recettes_hybride_total - charges_nettes_total
        _rec_exc_adh_s = sim.get('recettes_exc_adherents') or Decimal('0')
        recettes_sogofim_total = sum(l['cout_sogofim'] for l in sim['par_loge'] if l.get('cout_sogofim') is not None) + _rec_exc_adh_s
        if charges_nettes_total is not None:
            solde_sogofim = recettes_sogofim_total - charges_nettes_total
        _rec_exc_adh_ca = sim.get('recettes_exc_adherents') or Decimal('0')
        recettes_cas_a_total = (sum(l['cout_cas_a'] for l in sim['par_loge']
                                    if l.get('cout_cas_a') is not None)
                                + _rec_exc_adh_ca if tarif_eq_cas_a_lb else None)
        solde_cas_a = (recettes_cas_a_total - charges_nettes_total
                       if recettes_cas_a_total is not None and charges_nettes_total is not None
                       else None)
        # Breakdown GODF vs autres pour transparence
        _sogofim_lb_godf_eff   = sum(l.get('effectif') or 0 for l in sim['par_loge'] if l.get('type_loge') == 'loge'       and l.get('sogofim_godf') and l.get('cout_sogofim') is not None)
        _sogofim_lb_autre_eff  = sum(l.get('effectif') or 0 for l in sim['par_loge'] if l.get('type_loge') == 'loge'       and not l.get('sogofim_godf') and l.get('cout_sogofim') is not None)
        _sogofim_hg_godf_eff   = sum(l.get('effectif') or 0 for l in sim['par_loge'] if l.get('type_loge') == 'haut_grade' and l.get('sogofim_godf') and l.get('cout_sogofim') is not None)
        _sogofim_hg_autre_eff  = sum(l.get('effectif') or 0 for l in sim['par_loge'] if l.get('type_loge') == 'haut_grade' and not l.get('sogofim_godf') and l.get('cout_sogofim') is not None)
        sogofim_breakdown = {
            'lb_godf_effectif':  _sogofim_lb_godf_eff,
            'lb_autre_effectif': _sogofim_lb_autre_eff,
            'hg_godf_effectif':  _sogofim_hg_godf_eff,
            'hg_autre_effectif': _sogofim_hg_autre_eff,
            'lb_godf_recettes':  Decimal('138') * _sogofim_lb_godf_eff,
            'lb_autre_recettes': Decimal('180') * _sogofim_lb_autre_eff,
        }

    # ── Scénario tarif personnalisé ─────────────────────────────────────────────
    scenario_propose = None
    if sim and charges_nettes_total is not None:
        # Utiliser le tarif saisi, sinon tarif d'équilibre comme point de départ
        tlb = Decimal(str(tarif_lb_propose_input)) if tarif_lb_propose_input is not None else tarif_eq_lb_display
        thg = Decimal(str(tarif_hg_propose_input)) if tarif_hg_propose_input is not None else tarif_eq_hg_display
        if tlb is not None and thg is not None:
            eff_lb_s  = sim.get('eff_eq_lb') or 0
            nb_t_hg_s = sim.get('nb_resas_hg_adherents') or 0
            rec_lb_s  = tlb * Decimal(str(eff_lb_s))
            rec_hg_s  = thg * Decimal(str(nb_t_hg_s))
            rec_tot_s = rec_lb_s + rec_hg_s
            solde_s   = rec_tot_s - charges_nettes_total
            scenario_propose = {
                'tarif_lb':      tlb,
                'tarif_hg':      thg,
                'recettes_lb':   rec_lb_s,
                'recettes_hg':   rec_hg_s,
                'recettes_total': rec_tot_s,
                'solde':         solde_s,
                'is_custom': tarif_lb_propose_input is not None or tarif_hg_propose_input is not None,
            }
            for l in sim['par_loge']:
                if not l.get('membre_association'):
                    l['cout_propose'] = None
                    continue
                eff   = l.get('effectif') or 0
                nb_tl = l.get('nb_tenues') or 0
                if l['type_loge'] == 'loge' and eff:
                    l['cout_propose'] = tlb * eff
                elif l['type_loge'] == 'haut_grade' and nb_tl:
                    l['cout_propose'] = thg * nb_tl
                else:
                    l['cout_propose'] = None
                if l['cout_propose'] is not None and l.get('cotisation_actuelle'):
                    l['ecart_propose'] = l['cout_propose'] - l['cotisation_actuelle']
                else:
                    l['ecart_propose'] = None

    # ── Scénario hybride personnalisé ──────────────────────────────────────────
    # Utilise tarif_h_membre_p (€/membre LB) et tarif_h_tenue_p (€/tenue tous)
    scenario_hybride_propose = None
    if sim and charges_nettes_total is not None:
        th_m = Decimal(str(tarif_h_membre_propose)) if tarif_h_membre_propose is not None else tarif_hybride_membre
        th_t = Decimal(str(tarif_h_tenue_propose))  if tarif_h_tenue_propose  is not None else tarif_hybride_tenue
        if th_m is not None and th_t is not None:
            eff_lb_s = sim.get('eff_eq_lb') or 0
            is_custom = tarif_h_membre_propose is not None or tarif_h_tenue_propose is not None
            rec_h_lb = rec_h_hg = Decimal('0')
            for l in sim['par_loge']:
                if not l.get('membre_association'):
                    l['cout_hybride_p'] = None
                    l['ecart_hybride_p'] = None
                    continue
                eff   = l.get('effectif') or 0
                nb_tl = l.get('nb_tenues') or 0
                if l['type_loge'] == 'loge' and (eff or nb_tl):
                    l['cout_hybride_p'] = (th_m * eff if eff else Decimal('0')) + th_t * nb_tl
                    rec_h_lb += l['cout_hybride_p']
                elif l['type_loge'] == 'haut_grade' and nb_tl:
                    l['cout_hybride_p'] = th_t * nb_tl
                    rec_h_hg += l['cout_hybride_p']
                else:
                    l['cout_hybride_p'] = None
                if l['cout_hybride_p'] is not None and l.get('cotisation_actuelle'):
                    l['ecart_hybride_p'] = l['cout_hybride_p'] - l['cotisation_actuelle']
                else:
                    l['ecart_hybride_p'] = None
            rec_h_tot = rec_h_lb + rec_h_hg
            scenario_hybride_propose = {
                'tarif_membre': th_m, 'tarif_tenue': th_t,
                'recettes_lb': rec_h_lb, 'recettes_hg': rec_h_hg,
                'recettes_total': rec_h_tot,
                'solde': rec_h_tot - charges_nettes_total,
                'is_custom': is_custom,
            }

    # ── Stats écarts par modèle ────────────────────────────────────────────────
    def _stats_ecarts_modele(par_loge, ecart_key):
        loges = [(l, l[ecart_key]) for l in par_loge
                 if l.get(ecart_key) is not None and l.get('membre_association')
                 and l.get('cotisation_actuelle')]
        if not loges:
            return None
        max_h = max(loges, key=lambda x: x[1])
        max_b = min(loges, key=lambda x: x[1])
        pct_changes = [float(e) / float(l['cotisation_actuelle']) * 100 for l, e in loges]
        return {
            'max_hausse_loge': max_h[0], 'max_hausse_val': max_h[1],
            'max_baisse_loge': max_b[0], 'max_baisse_val': max_b[1],
            'nb_hausse': sum(1 for _, e in loges if e > 0),
            'nb_baisse': sum(1 for _, e in loges if e < 0),
            'nb_neutre': sum(1 for _, e in loges if e == 0),
            'mean_pct': sum(pct_changes) / len(pct_changes) if pct_changes else None,
        }
    stats_cas_a = _stats_ecarts_modele(sim['par_loge'], 'ecart_cas_a') if sim else None
    stats_cas_b = _stats_ecarts_modele(sim['par_loge'], 'ecart_equilibre') if sim else None
    stats_actuel_evolution = _stats_ecarts_modele(sim['par_loge'], 'ecart_m1') if sim else None

    # ── Guide tarifaire : coût marginal d'une tenue exceptionnelle ─────────────
    # Les charges fixes sont déjà couvertes par la cotisation des adhérents.
    # Une tenue externe ne supporte que : énergie (mutualisée) + nettoyage (marginal).
    # Scénarios : seule dans le bâtiment, 2 loges, 3 loges.
    guide_tarif = None
    if sim and sim.get('nb_resas') and sim['nb_resas'] > 0:
        nb_t = Decimal(str(sim['nb_resas']))
        cout_mutualise_par_tenue = sim['total_mutualise'] / nb_t
        cout_marginal_par_tenue  = sim['total_marginal']  / nb_t
        # Agapes : coût par tenue avec agapes (nb approx. = tenues avec agapes dans le détail)
        nb_agapes = sum(1 for d in sim['detail'] if d['agapes']) or 1
        cout_agapes_par_tenue    = sim['total_agapes'] / Decimal(str(nb_agapes))

        guide_tarif = {
            'seul':        cout_mutualise_par_tenue       + cout_marginal_par_tenue,
            'deux':        cout_mutualise_par_tenue / 2   + cout_marginal_par_tenue,
            'trois':       cout_mutualise_par_tenue / 3   + cout_marginal_par_tenue,
            'supp_agapes': cout_agapes_par_tenue,
            'seul_agapes':  cout_mutualise_par_tenue       + cout_marginal_par_tenue + cout_agapes_par_tenue,
            'deux_agapes':  cout_mutualise_par_tenue / 2   + cout_marginal_par_tenue + cout_agapes_par_tenue,
            # composants pour le tableau de détail
            'energie_seul':    cout_mutualise_par_tenue,
            'nettoyage':       cout_marginal_par_tenue,
            'agapes_detail':   cout_agapes_par_tenue,
            # comparaison avec tarifs votés
            'tarif_vote_sans': params.tarif_exc_sans_agapes,
            'tarif_vote_avec': params.tarif_exc_avec_agapes,
            'ecart_sans':      (params.tarif_exc_sans_agapes or Decimal('0')) - (cout_mutualise_par_tenue + cout_marginal_par_tenue),
            'ecart_avec':      (params.tarif_exc_avec_agapes or Decimal('0')) - (cout_mutualise_par_tenue + cout_marginal_par_tenue + cout_agapes_par_tenue),
        }

    # Écarts tarifs actuels (AG) → tarifs d'équilibre (pour affichage dans les cartes modèles)
    delta_tarif_lb = delta_tarif_hg_b = delta_hybride_membre = delta_hybride_tenue = None
    if tarif_eq_lb_display and params.tarif_membre_loge:
        delta_tarif_lb = tarif_eq_lb_display - Decimal(str(params.tarif_membre_loge))
    if tarif_eq_hg_display and params.tarif_membre_hg:
        delta_tarif_hg_b = tarif_eq_hg_display - Decimal(str(params.tarif_membre_hg))
    if tarif_hybride_membre and params.tarif_membre_loge:
        delta_hybride_membre = tarif_hybride_membre - Decimal(str(params.tarif_membre_loge))
    if tarif_hybride_tenue and params.tarif_exc_sans_agapes:
        delta_hybride_tenue = tarif_hybride_tenue - Decimal(str(params.tarif_exc_sans_agapes))

    # Recettes théoriques à l'équilibre (basées sur l'effectif de simulation, pas les fiches par loge)
    # → ces valeurs atteignent exactement les charges nettes (ligne rouge du graphique)
    recettes_eq_m1_theorique = recettes_eq_b_theorique = recettes_eq_hybride_theorique = None
    if sim:
        _eff_lb_t   = sim.get('eff_eq_lb') or 0
        _eff_hg_t   = sim.get('eff_eq_hg') or 0
        _nb_resas_hg_t = sim.get('nb_resas_hg_adherents') or 0
        _nb_resas_t = sim.get('nb_resas') or 0
        _rec_exc_t  = sim.get('recettes_exc_adherents') or Decimal('0')
        if tarif_eq_lb_display and _eff_lb_t and tarif_eq_hg_membre_display and _eff_hg_t:
            recettes_eq_m1_theorique = (tarif_eq_lb_display * Decimal(str(_eff_lb_t))
                + tarif_eq_hg_membre_display * Decimal(str(_eff_hg_t)) + _rec_exc_t)
        if tarif_eq_lb_display and _eff_lb_t and tarif_eq_hg_display and _nb_resas_hg_t:
            recettes_eq_b_theorique = (tarif_eq_lb_display * Decimal(str(_eff_lb_t))
                + tarif_eq_hg_display * Decimal(str(_nb_resas_hg_t)) + _rec_exc_t)
        if tarif_hybride_membre and _eff_lb_t and tarif_hybride_tenue and _nb_resas_t:
            recettes_eq_hybride_theorique = (tarif_hybride_membre * Decimal(str(_eff_lb_t))
                + tarif_hybride_tenue * Decimal(str(_nb_resas_t)) + _rec_exc_t)

    return render(request, 'administration/budget_simulation.html', {
        'saison': saison,
        'saisons_dispo': saisons_dispo,
        'nb_membres_lb': nb_membres_lb or '',
        'nb_membres_hg': nb_membres_hg or '',
        'recettes_exc': recettes_exc_raw,
        'pct_lb': pct_lb_raw,
        'tarif_lb_p': tarif_lb_p_raw,
        'tarif_hg_p': tarif_hg_p_raw,
        'scenario_propose': scenario_propose,
        'tarif_h_membre_p': tarif_h_membre_p_raw,
        'tarif_h_tenue_p':  tarif_h_tenue_p_raw,
        'scenario_hybride_propose': scenario_hybride_propose,
        'pct_lb_defaut': pct_lb_defaut,
        'pct_hg_defaut': pct_hg_defaut,
        'sim': sim,
        'postes_actifs': postes_actifs,
        'total_fixe_annuel': total_fixe_annuel,
        'temples': temples,
        'params': params,
        'effectif_reel_lb': effectif_reel_lb,
        'effectif_reel_hg': effectif_reel_hg,
        'nb_loges_lb': nb_loges_lb,
        'nb_loges_hg': nb_loges_hg,
        'net_lb_display':             net_lb_display,
        'net_hg_display':             net_hg_display,
        'tarif_eq_lb_display':        tarif_eq_lb_display,
        'tarif_eq_hg_display':        tarif_eq_hg_display,
        'tarif_eq_hg_membre_display': tarif_eq_hg_membre_display,
        'recettes_m1_total':          recettes_m1_total,
        'solde_m1':                   solde_m1,
        'recette_lb_votee':      recette_lb_votee,
        'recette_hg_votee':      recette_hg_votee,
        'recette_totale_votee':  recette_totale_votee,
        'deficit_votee':         deficit_votee,
        'charges_nettes_total':  charges_nettes_total,
        'tarif_hybride_membre':      tarif_hybride_membre,
        'tarif_hybride_tenue':       tarif_hybride_tenue,
        'guide_tarif':               guide_tarif,
        'recettes_hybride_total':    recettes_hybride_total,
        'recettes_eq_total':         recettes_eq_total,
        'recettes_actuelles_total':  recettes_actuelles_total,
        'solde_eq_b':                solde_eq_b,
        'deficit_hybride':           deficit_hybride,
        'solde_hybride':             solde_hybride,
        'recettes_sogofim_total':    recettes_sogofim_total,
        'solde_sogofim':             solde_sogofim,
        'sogofim_lb_godf':           Decimal('138'),
        'sogofim_lb_autre':          Decimal('180'),
        'sogofim_hg_godf':           Decimal('7.50'),
        'sogofim_hg_autre':          Decimal('10.00'),
        'sogofim_breakdown':         sogofim_breakdown if sim else None,
        'delta_tarif_lb':        delta_tarif_lb,
        'delta_tarif_hg_b':      delta_tarif_hg_b,
        'delta_hybride_membre':  delta_hybride_membre,
        'delta_hybride_tenue':   delta_hybride_tenue,
        'recettes_eq_m1_theorique':      recettes_eq_m1_theorique,
        'recettes_eq_b_theorique':       recettes_eq_b_theorique,
        'recettes_eq_hybride_theorique': recettes_eq_hybride_theorique,
        'tarif_eq_cas_a_lb':   tarif_eq_cas_a_lb,
        'tarif_eq_cas_a_hg':   tarif_eq_cas_a_hg,
        'ratio_hg_cas_a':      ratio_hg_cas_a,
        'total_mt_lb':         total_mt_lb,
        'total_mt_hg':         total_mt_hg,
        'recettes_cas_a_total': recettes_cas_a_total,
        'solde_cas_a':          solde_cas_a,
        'stats_cas_a':          stats_cas_a,
        'stats_cas_b':          stats_cas_b,
        'stats_actuel_evolution': stats_actuel_evolution,
    })


@staff_required
def facturation(request):
    from decimal import Decimal, InvalidOperation
    params = Parametres.get_instance()

    if request.method == 'POST' and request.POST.get('action') == 'maj_tarifs':
        try:
            params.tarif_exc_sans_agapes = Decimal(request.POST.get('tarif_exc_sans_agapes') or '0')
            params.tarif_exc_avec_agapes = Decimal(request.POST.get('tarif_exc_avec_agapes') or '0')
            params.tarif_congres_jour    = Decimal(request.POST.get('tarif_congres_jour') or '0')
            params.tarif_funebre         = Decimal(request.POST.get('tarif_funebre') or '0')
            de = (request.POST.get('tarif_date_effet') or '').strip()
            params.tarif_date_effet = date.fromisoformat(de) if de else None
            params.facturation_active = 'facturation_active' in request.POST
            params.module_finance_actif = 'module_finance_actif' in request.POST
            params.tarif_membre_loge = Decimal(request.POST.get('tarif_membre_loge') or '0')
            params.tarif_membre_hg   = Decimal(request.POST.get('tarif_membre_hg')   or '0')
            params.tarif_loge_occasionnelle       = Decimal(request.POST.get('tarif_loge_occasionnelle')       or '0')
            params.tarif_hg_externe               = Decimal(request.POST.get('tarif_hg_externe')               or '0')
            params.tarif_hg_interne_non_regulier  = Decimal(request.POST.get('tarif_hg_interne_non_regulier')  or '0')
            params.save(update_fields=[
                'tarif_exc_sans_agapes', 'tarif_exc_avec_agapes',
                'tarif_congres_jour', 'tarif_funebre', 'tarif_date_effet',
                'facturation_active', 'module_finance_actif',
                'tarif_membre_loge', 'tarif_membre_hg',
                'tarif_loge_occasionnelle', 'tarif_hg_externe', 'tarif_hg_interne_non_regulier',
            ])
            messages.success(request, "Tarifs mis à jour. Si des brouillons de facturation annuelle ont déjà été générés, relancez la génération depuis Finance → Saison pour les recalculer avec les nouveaux tarifs.")
        except (InvalidOperation, ValueError):
            messages.error(request, "Valeurs invalides : vérifiez les montants et la date.")
        qs = request.META.get('QUERY_STRING', '')
        return redirect(f"{request.path}?{qs}" if qs else request.path)

    date_debut, date_fin = _periode_facturation(request)
    groupes, total, nb = _facturation_data(date_debut, date_fin, params)

    return render(request, 'administration/facturation.html', {
        'params': params,
        'date_debut': date_debut, 'date_fin': date_fin,
        'groupes': groupes, 'total_global': total, 'nb_jours': nb,
    })


@staff_required
def facturation_pdf(request):
    """Facture PDF : d'une loge (?nom=...) ou de toutes (une page par loge)."""
    from io import BytesIO
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer, PageBreak)
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

    params = Parametres.get_instance()
    date_debut, date_fin = _periode_facturation(request)
    groupes, total, nb = _facturation_data(date_debut, date_fin, params)
    nom_filtre = request.GET.get('nom')
    if nom_filtre:
        groupes = [g for g in groupes if g['nom'] == nom_filtre]

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=1.5 * cm,
                            bottomMargin=1.5 * cm, leftMargin=1.5 * cm, rightMargin=1.5 * cm)
    styles = getSampleStyleSheet()
    h = ParagraphStyle('h', parent=styles['Title'], fontSize=15, textColor=colors.HexColor('#0F2137'))
    lg = ParagraphStyle('lg', parent=styles['Heading2'], textColor=colors.HexColor('#0F2137'))
    sub = ParagraphStyle('sub', parent=styles['Normal'], fontSize=9, textColor=colors.grey)
    elems = []
    for gi, g in enumerate(groupes):
        if gi > 0:
            elems.append(PageBreak())
        elems.append(Paragraph("Facture — Temples Kellermann", h))
        elems.append(Paragraph(g['nom'], lg))
        elems.append(Paragraph(f"Période : {date_debut:%d/%m/%Y} → {date_fin:%d/%m/%Y}", sub))
        elems.append(Spacer(1, 0.4 * cm))
        data = [['Date', 'Type', 'Temple(s)', 'Agapes', 'Montant']]
        for l in g['lignes']:
            d = f"{l['date']:%d/%m/%Y}" + (f" → {l['date_fin']:%d/%m/%Y}" if l['date_fin'] else '')
            data.append([d, l['type'], l['temple'], 'Oui' if l['agapes'] else '—', f"{l['tarif']:.0f} €"])
        data.append(['', '', '', 'Total', f"{g['total']:.0f} €"])
        t = Table(data, colWidths=[3.4 * cm, 3.4 * cm, 5.4 * cm, 2 * cm, 2.5 * cm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#0F2137')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#DBEAFE')),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('ALIGN', (-1, 0), (-1, -1), 'RIGHT'),
        ]))
        elems.append(t)
        elems.append(Spacer(1, 0.3 * cm))
        elems.append(Paragraph("Montants hors prestations traiteur. Réf. tarifs votés en AG.", sub))
    if not groupes:
        elems.append(Paragraph("Aucune occupation facturable sur la période.", styles['Normal']))
    doc.build(elems)
    buf.seek(0)
    resp = HttpResponse(buf, content_type='application/pdf')
    fn = (nom_filtre or 'toutes').replace(' ', '_').replace('/', '-')[:40]
    resp['Content-Disposition'] = f'attachment; filename="Facture_{fn}_{date.today():%Y%m%d}.pdf"'
    return resp


@staff_required
def facturation_export_excel(request):
    params = Parametres.get_instance()
    date_debut, date_fin = _periode_facturation(request)
    groupes, total, nb = _facturation_data(date_debut, date_fin, params)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Facturation"
    navy = Font(bold=True, color="FFFFFF")
    navy_fill = PatternFill("solid", fgColor="0F2137")
    loge_fill = PatternFill("solid", fgColor="1E3A5F")
    total_fill = PatternFill("solid", fgColor="DBEAFE")
    bold = Font(bold=True)
    euro = '#,##0.00\\ €'

    ws.append([f"Récapitulatif de facturation — {date_debut:%d/%m/%Y} au {date_fin:%d/%m/%Y}"])
    ws.merge_cells('A1:E1')
    ws['A1'].font = Font(bold=True, size=13, color="0F2137")
    ws.append([])

    headers = ["Date", "Type", "Agapes", "Temple", "Tarif (€)"]
    for grp in groupes:
        ws.append([grp['nom']])
        r = ws.max_row
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=5)
        ws.cell(r, 1).font = navy
        ws.cell(r, 1).fill = loge_fill
        ws.append(headers)
        hr = ws.max_row
        for c in range(1, 6):
            ws.cell(hr, c).font = navy
            ws.cell(hr, c).fill = navy_fill
        for l in grp['lignes']:
            date_str = l['date'].strftime('%d/%m/%Y')
            if l.get('date_fin'):
                date_str += ' → ' + l['date_fin'].strftime('%d/%m/%Y')
            ws.append([
                date_str, l['type'],
                "Oui" if l['agapes'] else "Non", l['temple'], float(l['tarif']),
            ])
            ws.cell(ws.max_row, 5).number_format = euro
        ws.append(["", "", "", "Sous-total", float(grp['total'])])
        sr = ws.max_row
        ws.cell(sr, 4).font = bold
        ws.cell(sr, 5).font = bold
        ws.cell(sr, 5).number_format = euro
        ws.cell(sr, 5).fill = total_fill
        ws.append([])

    ws.append(["", "", "", "TOTAL GÉNÉRAL", float(total)])
    tr = ws.max_row
    ws.cell(tr, 4).font = Font(bold=True, size=12)
    ws.cell(tr, 5).font = Font(bold=True, size=12)
    ws.cell(tr, 5).number_format = euro
    ws.cell(tr, 5).fill = total_fill

    widths = [14, 28, 9, 20, 14]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = (
        f'attachment; filename="facturation_{date_debut}_{date_fin}.xlsx"')
    wb.save(response)
    return response


# ── Suivi des loges par saison (statut Active / À reconfirmer / Inactive) ──────

@staff_required
def loges_saison(request):
    """Écran de suivi : loges sans récurrence / à reconfirmer, avec gestion du statut."""
    from django.db.models import Count, Q as _Q

    if request.method == 'POST':
        if request.POST.get('action') == 'reset_all':
            n = Loge.objects.filter(statut='active').update(statut='a_reconfirmer')
            messages.warning(request, f"{n} loge(s) actives repassées en « À reconfirmer ». "
                                      "Importez les fiches reçues pour les réactiver.")
            return redirect(f"{request.path}?{request.GET.urlencode()}")
        loge = get_object_or_404(Loge, pk=request.POST.get('loge_id'))
        nouveau = request.POST.get('statut')
        if nouveau in ('active', 'a_reconfirmer', 'inactive'):
            loge.statut = nouveau
            loge.actif = (nouveau != 'inactive')
            loge.save(update_fields=['statut', 'actif'])
            messages.success(request, f"{loge.nom} → « {loge.get_statut_display()} ».")
        return redirect(f"{request.path}?{request.GET.urlencode()}")

    filtre = request.GET.get('filtre', 'tous')
    loges = (Loge.objects.exclude(statut='inactive')
             .select_related('obedience')
             .annotate(nb_regles=Count('regles', filter=_Q(regles__actif=True)))
             .order_by('nom'))
    if filtre == 'sans_recurrence':
        loges = loges.filter(nb_regles=0)
    elif filtre == 'a_reconfirmer':
        loges = loges.filter(statut='a_reconfirmer')
    elif filtre == 'active':
        loges = loges.filter(statut='active')

    inactives = Loge.objects.filter(statut='inactive').order_by('nom')

    # Compteurs (sur l'ensemble, hors filtre courant)
    base = Loge.objects.exclude(statut='inactive').annotate(
        nb_regles=Count('regles', filter=_Q(regles__actif=True)))
    nb_sans = base.filter(nb_regles=0).count()
    nb_a_reconfirmer = Loge.objects.filter(statut='a_reconfirmer').count()

    return render(request, 'administration/loges_saison.html', {
        'loges': loges, 'inactives': inactives, 'filtre': filtre,
        'nb_sans': nb_sans, 'nb_a_reconfirmer': nb_a_reconfirmer,
        'nb_inactives': inactives.count(),
    })


# ── Règles de récurrence — Salles ─────────────────────────────────────────────

def _regle_salle_form_class():
    """Retourne la classe Form pour une RegleRecurrenceSalle (définie ici pour éviter un forms.py séparé)."""
    from django import forms as _forms

    class RegleSalleForm(_forms.ModelForm):
        class Meta:
            model  = RegleRecurrenceSalle
            fields = [
                'loge', 'salles', 'jour_semaine', 'numero_semaine',
                'heure_debut', 'heure_fin', 'mois_actifs',
                'actif', 'date_debut', 'date_fin',
                'objet', 'nombre_participants',
            ]
            widgets = {
                'loge':           _forms.Select(attrs={'class': 'form-select'}),
                'salles':         _forms.CheckboxSelectMultiple(),
                'jour_semaine':   _forms.Select(attrs={'class': 'form-select no-select2'}),
                'numero_semaine': _forms.Select(attrs={'class': 'form-select no-select2'}),
                'heure_debut':    _forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
                'heure_fin':      _forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
                'mois_actifs':    _forms.CheckboxSelectMultiple(
                    choices=[
                        (1,'Janvier'),(2,'Février'),(3,'Mars'),(4,'Avril'),
                        (5,'Mai'),(6,'Juin'),(7,'Juillet'),(8,'Août'),
                        (9,'Septembre'),(10,'Octobre'),(11,'Novembre'),(12,'Décembre'),
                    ]
                ),
                'date_debut':     _forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
                'date_fin':       _forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
                'objet':          _forms.TextInput(attrs={'class': 'form-control'}),
                'nombre_participants': _forms.NumberInput(attrs={'class': 'form-control'}),
            }

        def clean(self):
            cleaned = super().clean()
            hd = cleaned.get('heure_debut')
            hf = cleaned.get('heure_fin')
            if hd and hf and hf <= hd:
                self.add_error('heure_fin', "L'heure de fin doit être après l'heure de début.")
            return cleaned

    return RegleSalleForm


@staff_required
def regles_salle_liste(request):
    """Liste de toutes les règles de récurrence pour les salles."""
    regles = (
        RegleRecurrenceSalle.objects
        .select_related('loge')
        .prefetch_related('salles')
        .order_by('loge__nom', 'jour_semaine', 'numero_semaine')
    )
    return render(request, 'administration/regles_salle_liste.html', {'regles': regles})


@staff_required
def regle_salle_form(request, pk=None):
    """Créer ou modifier une règle de récurrence salle."""
    RegleSalleForm = _regle_salle_form_class()
    instance = get_object_or_404(RegleRecurrenceSalle, pk=pk) if pk else None
    form = RegleSalleForm(request.POST or None, instance=instance)

    if request.method == 'POST' and form.is_valid():
        form.save()
        verb = "modifiée" if pk else "créée"
        messages.success(request, f"Règle {verb} avec succès.")
        return redirect('administration:regles_salle_liste')

    return render(request, 'administration/regle_salle_form.html', {
        'form': form, 'instance': instance,
    })


@staff_required
def regle_salle_supprimer(request, pk):
    """Supprimer une règle de récurrence salle."""
    regle = get_object_or_404(RegleRecurrenceSalle, pk=pk)
    if request.method == 'POST':
        nom = str(regle)
        regle.delete()
        messages.success(request, f"Règle supprimée : {nom}.")
        return redirect('administration:regles_salle_liste')
    return render(request, 'administration/regle_salle_supprimer.html', {'regle': regle})


@staff_required
def regenerer_salles(request):
    """Génère les ReservationSalle depuis les RegleRecurrenceSalle actives."""
    if request.method != 'POST':
        annee_def = date.today().year if date.today().month >= 9 else date.today().year - 1
        return render(request, 'administration/regenerer_salles.html', {
            'annees': list(range(annee_def - 1, annee_def + 3)),
            'annee_def': annee_def,
            'regles': RegleRecurrenceSalle.objects.filter(actif=True).select_related('loge').prefetch_related('salles'),
        })

    import uuid as uuid_module
    annee  = int(request.POST.get('annee', date.today().year))
    mode   = request.POST.get('mode', 'ajouter')  # ajouter | remplacer
    d1, d2 = date(annee, 9, 1), date(annee + 1, 6, 30)

    regles = RegleRecurrenceSalle.objects.filter(actif=True).prefetch_related('salles')

    cree = 0
    for regle in regles:
        salles_list = list(regle.salles.all())
        if not salles_list:
            continue

        dates_saison = [
            d for d in (
                _calculer_dates_regle(regle, annee) +
                _calculer_dates_regle(regle, annee + 1)
            )
            if d1 <= d <= d2 and d.month not in [7, 8]
            and not (regle.date_fin and d > regle.date_fin)
            and not (regle.date_debut and d < regle.date_debut)
        ]

        if mode == 'remplacer':
            ReservationSalle.objects.filter(
                regle_source=regle,
                date__gte=d1, date__lte=d2,
            ).delete()

        exclues = set(regle.dates_exclues or [])
        for d in dates_saison:
            if d.isoformat() in exclues:
                continue
            if ReservationSalle.objects.filter(regle_source=regle, date=d).exists():
                continue

            group_id = uuid_module.uuid4()
            nom = regle.loge.nom if regle.loge else "—"
            for salle in salles_list:
                ReservationSalle.objects.create(
                    loge=regle.loge,
                    salle=salle,
                    date=d,
                    heure_debut=regle.heure_debut,
                    heure_fin=regle.heure_fin,
                    statut='validee',
                    nom_demandeur=nom,
                    email_demandeur='admin@kellermann.local',
                    organisation=nom,
                    objet=regle.objet or 'Réunion',
                    nombre_participants=regle.nombre_participants or 0,
                    facturable=False,
                    group_uuid=group_id,
                    regle_source=regle,
                )
                cree += 1

    messages.success(request, f"{cree} réservation(s) salle créée(s) pour la saison {annee}/{annee+1}.")
    return redirect('administration:regles_salle_liste')


# ── Réservation multi-salles (depuis l'admin) ─────────────────────────────────

@staff_required
def reserver_multi_salles(request):
    """Réservation directe de plusieurs salles simultanées pour une loge (ex : temple + salles complémentaires)."""
    import uuid as uuid_module

    loges = Loge.objects.filter(actif=True).order_by('nom')
    salles_par_type = {}
    for salle in SalleReunion.objects.filter(actif=True).order_by('type_salle', 'nom'):
        label = salle.get_type_salle_display()
        salles_par_type.setdefault(label, []).append(salle)

    if request.method == 'POST':
        loge_pk  = request.POST.get('loge_pk', '').strip()
        org      = request.POST.get('organisation', '').strip()
        salle_pks = request.POST.getlist('salles')
        date_str  = request.POST.get('date', '').strip()
        hd_str    = request.POST.get('heure_debut', '').strip()
        hf_str    = request.POST.get('heure_fin', '').strip()
        objet     = request.POST.get('objet', '').strip() or 'Réservation groupée'
        participants = request.POST.get('nombre_participants', '0').strip()
        facturable_val = request.POST.get('facturable') == 'on'

        errors = []
        loge = None
        if loge_pk:
            try:
                loge = Loge.objects.get(pk=int(loge_pk))
            except (Loge.DoesNotExist, ValueError):
                errors.append("Loge introuvable.")
        if not loge and not org:
            errors.append("Indiquez une loge ou un nom d'organisation.")
        if not salle_pks:
            errors.append("Sélectionnez au moins une salle.")
        try:
            from datetime import date as date_cls, time as time_cls
            date_r = date_cls.fromisoformat(date_str)
        except (ValueError, TypeError):
            date_r = None
            errors.append("Date invalide.")
        try:
            hd = time_cls.fromisoformat(hd_str)
            hf = time_cls.fromisoformat(hf_str)
            if hf <= hd:
                errors.append("L'heure de fin doit être après l'heure de début.")
        except (ValueError, TypeError):
            hd = hf = None
            errors.append("Horaires invalides.")

        salles_sel = list(SalleReunion.objects.filter(pk__in=salle_pks, actif=True))

        if not errors and date_r and hd and hf and salles_sel:
            nom      = loge.nom if loge else org
            try:
                nb_part = int(participants)
            except ValueError:
                nb_part = 0
            group_id = uuid_module.uuid4()
            for salle in salles_sel:
                ReservationSalle.objects.create(
                    loge=loge, salle=salle, date=date_r,
                    heure_debut=hd, heure_fin=hf, statut='validee',
                    nom_demandeur=nom,
                    email_demandeur='admin@kellermann.local',
                    organisation=nom,
                    objet=objet,
                    nombre_participants=nb_part,
                    facturable=facturable_val,
                    group_uuid=group_id,
                )
            noms = ', '.join(s.nom for s in salles_sel)
            messages.success(request, f"{len(salles_sel)} salle(s) réservée(s) ({noms}) le {date_r:%d/%m/%Y}.")
            log_evenement('reservation_directe',
                f"Multi-salles : {nom} — {date_r:%d/%m/%Y} {hd:%H:%M}–{hf:%H:%M} — {noms}",
                request=request)
            return redirect('administration:tableau_de_bord')

        for err in errors:
            messages.error(request, err)

    return render(request, 'administration/reserver_multi_salles.html', {
        'loges': loges,
        'salles_par_type': salles_par_type,
    })


# ── Validation demandes récurrence salle (portail loge) ──────────────────────

@staff_required
def valider_demande_recurrence_salle(request, pk):
    """L'admin valide ou refuse une demande de règle de récurrence salle soumise depuis le portail."""
    from temple_project.apps.administration.email_utils import send_mail_kellermann, get_email_admin
    demande = get_object_or_404(DemandeRegleRecurrenceSalle, pk=pk)

    if request.method == 'POST':
        action            = request.POST.get('action')
        commentaire_admin = request.POST.get('commentaire_admin', '').strip()

        if action not in ('valider', 'refuser'):
            messages.error(request, "Action invalide.")
            return redirect('administration:tableau_de_bord')

        demande.statut           = 'validee' if action == 'valider' else 'refusee'
        demande.commentaire_admin = commentaire_admin
        demande.save()

        if action == 'valider':
            # Créer la RegleRecurrenceSalle correspondante
            regle = RegleRecurrenceSalle.objects.create(
                loge=demande.loge,
                jour_semaine=demande.jour_semaine,
                numero_semaine=demande.numero_semaine,
                heure_debut=demande.heure_debut,
                heure_fin=demande.heure_fin,
                mois_actifs=demande.mois_actifs,
                objet=demande.objet,
                nombre_participants=demande.nombre_participants,
                actif=True,
            )
            regle.salles.set(demande.salles.all())
            demande.regle_creee = regle
            demande.save(update_fields=['regle_creee'])

            noms_salles = ', '.join(s.nom for s in demande.salles.all())
            send_mail_kellermann(
                subject="[Kellermann] Votre demande de récurrence salle a été validée",
                message=(
                    f"Bonjour {demande.nom_demandeur},\n\n"
                    f"Votre demande de règle de récurrence salle a été validée.\n\n"
                    f"Salle(s)  : {noms_salles}\n"
                    f"Fréquence : {regle.get_numero_semaine_display()} {regle.get_jour_semaine_display()}\n"
                    f"Horaires  : {regle.heure_debut:%H:%M} – {regle.heure_fin:%H:%M}\n"
                    f"Objet     : {regle.objet}\n"
                    + (f"\nCommentaire : {commentaire_admin}\n" if commentaire_admin else "")
                    + f"\nLa règle sera appliquée lors de la prochaine génération des réservations.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email_demandeur],
            )
            log_evenement('validation_regle_salle',
                f"Règle récurrence salle validée : {demande.loge} — {regle.get_numero_semaine_display()} {regle.get_jour_semaine_display()} — {noms_salles}",
                request=request, objet=regle)
            messages.success(request, f"Demande validée — règle de récurrence créée pour {demande.loge}.")
        else:
            send_mail_kellermann(
                subject="[Kellermann] Votre demande de récurrence salle",
                message=(
                    f"Bonjour {demande.nom_demandeur},\n\n"
                    f"Votre demande de règle de récurrence salle n'a pas pu être accordée.\n\n"
                    + (f"Motif : {commentaire_admin}\n\n" if commentaire_admin else "")
                    + f"Pour toute question, contactez l'administration.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email_demandeur],
            )
            messages.warning(request, f"Demande refusée — email envoyé à {demande.email_demandeur}.")

        return redirect('administration:tableau_de_bord')

    return render(request, 'administration/valider_demande_recurrence_salle.html', {
        'demande': demande,
    })


@staff_required
def valider_demande_recurrence_temple(request, pk):
    """L'admin valide ou refuse une demande de règle de récurrence temple soumise depuis le portail."""
    demande = get_object_or_404(DemandeRegleRecurrence, pk=pk)

    if request.method == 'POST':
        action            = request.POST.get('action')
        commentaire_admin = request.POST.get('commentaire_admin', '').strip()

        if action not in ('valider', 'refuser'):
            messages.error(request, "Action invalide.")
            return redirect('administration:tableau_de_bord')

        demande.statut            = 'validee' if action == 'valider' else 'refusee'
        demande.commentaire_admin = commentaire_admin
        demande.save()

        if action == 'valider':
            regle = RegleRecurrence.objects.create(
                loge=demande.loge,
                temple=demande.temple,
                jour_semaine=demande.jour_semaine,
                numero_semaine=demande.numero_semaine,
                heure_debut=demande.heure_debut,
                heure_fin=demande.heure_fin,
                mois_actifs=demande.mois_actifs,
                actif=True,
            )
            demande.regle_creee = regle
            demande.save(update_fields=['regle_creee'])

            send_mail_kellermann(
                subject="[Kellermann] Votre demande de récurrence temple a été validée",
                message=(
                    f"Bonjour {demande.nom_demandeur},\n\n"
                    f"Votre demande de règle de récurrence pour le temple {demande.temple} a été validée.\n\n"
                    f"Temple    : {demande.temple}\n"
                    f"Fréquence : {regle.get_numero_semaine_display()} {regle.get_jour_semaine_display()}\n"
                    f"Horaires  : {regle.heure_debut:%H:%M} – {regle.heure_fin:%H:%M}\n"
                    + (f"\nCommentaire : {commentaire_admin}\n" if commentaire_admin else "")
                    + f"\nLa règle sera appliquée lors de la prochaine génération des réservations.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email_demandeur],
            )
            log_evenement('validation_regle_temple',
                f"Règle récurrence temple validée : {demande.loge} — {regle.get_numero_semaine_display()} {regle.get_jour_semaine_display()} — {demande.temple}",
                request=request, objet=regle)
            messages.success(request, f"Demande validée — règle de récurrence créée pour {demande.loge} au {demande.temple}.")
        else:
            send_mail_kellermann(
                subject="[Kellermann] Votre demande de récurrence temple",
                message=(
                    f"Bonjour {demande.nom_demandeur},\n\n"
                    f"Votre demande de règle de récurrence pour le temple {demande.temple} n'a pas pu être accordée.\n\n"
                    + (f"Motif : {commentaire_admin}\n\n" if commentaire_admin else "")
                    + f"Pour toute question, contactez l'administration.\n\n"
                    f"Fraternellement,\nL'administration des Temples Kellermann"
                ),
                recipient_list=[demande.email_demandeur],
            )
            messages.warning(request, f"Demande refusée — email envoyé à {demande.email_demandeur}.")

        return redirect('administration:tableau_de_bord')

    return render(request, 'administration/valider_demande_recurrence_temple.html', {
        'demande': demande,
    })


# ── FAQ ──────────────────────────────────────────────────────────────────────

def _faq_sections(qs):
    """Regroupe un queryset FAQ par section (liste de dicts {titre, items})."""
    sections = []
    current = None
    for item in qs:
        s = item.section or 'Général'
        if current is None or current['titre'] != s:
            current = {'titre': s, 'items': []}
            sections.append(current)
        current['items'].append(item)
    return sections


def faq_membres(request):
    """Page FAQ complète pour les membres connectés."""
    qs = FAQ.objects.filter(categorie='membres', actif=True)
    return render(request, 'faq/membres.html', {'sections': _faq_sections(qs)})


def faq_traiteur(request):
    """Page FAQ pour le traiteur."""
    qs = FAQ.objects.filter(categorie='traiteur', actif=True)
    return render(request, 'faq/traiteur.html', {'sections': _faq_sections(qs)})


@staff_required
def faq_admin_liste(request):
    items = FAQ.objects.all()
    return render(request, 'administration/faq_liste.html', {'items': items})


@staff_required
def faq_admin_form(request, pk=None):
    item = get_object_or_404(FAQ, pk=pk) if pk else None
    CATEGORIES = FAQ.CATEGORIE_CHOICES
    if request.method == 'POST':
        categorie = request.POST.get('categorie', '')
        section   = request.POST.get('section', '').strip()
        question  = request.POST.get('question', '').strip()
        reponse   = request.POST.get('reponse', '').strip()
        ordre     = int(request.POST.get('ordre', 0) or 0)
        actif     = request.POST.get('actif') == '1'
        if not question or not reponse or not categorie:
            messages.error(request, "Catégorie, question et réponse sont obligatoires.")
        else:
            if item:
                item.categorie = categorie
                item.section   = section
                item.question  = question
                item.reponse   = reponse
                item.ordre     = ordre
                item.actif     = actif
                item.save()
                messages.success(request, "Entrée FAQ modifiée.")
            else:
                FAQ.objects.create(
                    categorie=categorie, section=section,
                    question=question, reponse=reponse,
                    ordre=ordre, actif=actif,
                )
                messages.success(request, "Entrée FAQ ajoutée.")
            return redirect('administration:faq_liste')
    return render(request, 'administration/faq_form.html',
                  {'item': item, 'CATEGORIES': CATEGORIES})


@staff_required
def faq_admin_supprimer(request, pk):
    item = get_object_or_404(FAQ, pk=pk)
    if request.method == 'POST':
        item.delete()
        messages.success(request, "Entrée FAQ supprimée.")
        return redirect('administration:faq_liste')
    return render(request, 'administration/faq_supprimer.html', {'item': item})


# ── Panneau loge contextuel (aide à la décision sur les demandes) ─────────────

def _get_loge_panel(loge, exclude_pk=None, model='temple'):
    """Données contextuelles d'une loge pour les pages de validation."""
    if not loge:
        return None
    from datetime import date as _date
    today = _date.today()
    annee = today.year if today.month >= 9 else today.year - 1
    d1 = _date(annee, 9, 1)
    d2 = _date(annee + 1, 8, 31)
    portail = DemandeAccesPortail.objects.filter(loge=loge, statut='validee').first()
    resa_qs = Reservation.objects.filter(loge=loge, statut='validee', date__gte=today)
    if model == 'temple' and exclude_pk:
        resa_qs = resa_qs.exclude(pk=exclude_pk)
    return {
        'loge':           loge,
        'portail_token':  portail.token if portail else None,
        'prochaines':     list(resa_qs.select_related('temple').order_by('date')[:5]),
        'en_attente_t':   Reservation.objects.filter(loge=loge, statut='attente').exclude(
                              pk=exclude_pk if model == 'temple' else None).count(),
        'en_attente_s':   ReservationSalle.objects.filter(loge=loge, statut='attente').exclude(
                              pk=exclude_pk if model == 'salle' else None).count(),
        'nb_saison':      Reservation.objects.filter(loge=loge, statut='validee',
                              date__gte=d1, date__lte=d2).count(),
        'annee_saison':   annee,
    }


# ── Activité & statistiques par loge ─────────────────────────────────────────

@staff_required
def activite_loges(request):
    """Classement des loges par volume de réservations, messages et accès portail."""
    from django.db.models import Count, OuterRef, Subquery, IntegerField, Value, Q
    from django.db.models.functions import Coalesce
    from datetime import date as _date
    from temple_project.apps.reservations.models import MessageContact, AccessLog

    tri          = request.GET.get('tri', 'saison')
    filtre_portail = request.GET.get('portail', '')   # 'actif' | 'non' | ''
    filtre_attente = request.GET.get('attente', '')   # '1' | ''

    today = _date.today()
    annee = today.year if today.month >= 9 else today.year - 1
    d1 = _date(annee, 9, 1)
    d2 = _date(annee + 1, 8, 31)

    def _sq(qs):
        return Coalesce(Subquery(qs.values('loge_id').annotate(c=Count('pk')).values('c')[:1],
                                 output_field=IntegerField()), Value(0))

    loges = Loge.objects.filter(actif=True).select_related('obedience').annotate(
        nb_saison=_sq(Reservation.objects.filter(loge_id=OuterRef('pk'), statut='validee',
                                                  date__gte=d1, date__lte=d2)),
        nb_attente_t=_sq(Reservation.objects.filter(loge_id=OuterRef('pk'), statut='attente')),
        nb_salle_saison=_sq(ReservationSalle.objects.filter(loge_id=OuterRef('pk'), statut='validee',
                                                             date__gte=d1, date__lte=d2)),
        nb_salle_attente=_sq(ReservationSalle.objects.filter(loge_id=OuterRef('pk'), statut='attente')),
        nb_messages_fk=_sq(MessageContact.objects.filter(loge_id=OuterRef('pk'), emis=False)),
    )

    # Portails validés
    portail_map = {p.loge_id: p for p in DemandeAccesPortail.objects.filter(statut='validee')}
    portail_ids = set(portail_map.keys())

    # Visites portail (30 derniers jours et total)
    from django.utils import timezone as tz
    depuis_30j = tz.now() - __import__('datetime').timedelta(days=30)
    visites_total = {}
    visites_30j   = {}
    for row in AccessLog.objects.filter(type='portail', loge_id__isnull=False)\
                                .values('loge_id').annotate(c=Count('pk')):
        visites_total[row['loge_id']] = row['c']
    for row in AccessLog.objects.filter(type='portail', loge_id__isnull=False,
                                        created_at__gte=depuis_30j)\
                                .values('loge_id').annotate(c=Count('pk')):
        visites_30j[row['loge_id']] = row['c']

    # Connexions calendrier générales (total + 30j)
    nb_calendrier_total = AccessLog.objects.filter(type='calendrier').count()
    nb_calendrier_30j   = AccessLog.objects.filter(type='calendrier', created_at__gte=depuis_30j).count()

    # Messages fallback par email pour les anciens messages sans FK
    msg_by_email = {}
    for row in MessageContact.objects.filter(emis=False, loge__isnull=True)\
                                     .values('email').annotate(c=Count('pk')):
        msg_by_email[row['email'].lower()] = row['c']

    # Appliquer filtres
    if filtre_portail == 'actif':
        loges = loges.filter(pk__in=portail_ids)
    elif filtre_portail == 'non':
        loges = loges.exclude(pk__in=portail_ids)
    if filtre_attente == '1':
        loges = loges.filter(
            Q(nb_attente_t__gt=0) | Q(nb_salle_attente__gt=0)
        )

    # Tri ORM
    tri_orm = {
        'saison':   '-nb_saison',
        'salle':    '-nb_salle_saison',
        'attente':  '-nb_attente_t',
    }
    if tri in tri_orm:
        loges = loges.order_by(tri_orm[tri], 'nom')
    else:
        loges = loges.order_by('nom')

    loges_list = list(loges)
    for loge in loges_list:
        p = portail_map.get(loge.id)
        loge.portail_token = str(p.token) if p else None
        loge.portail_since = p.created_at if p else None
        # Messages : FK prioritaire, fallback email pour anciens
        email_count = msg_by_email.get(loge.email.lower(), 0) if loge.email else 0
        loge.nb_messages = loge.nb_messages_fk + email_count
        loge.nb_attente  = loge.nb_attente_t + loge.nb_salle_attente
        loge.nb_visites  = visites_total.get(loge.id, 0)
        loge.nb_visites_30j = visites_30j.get(loge.id, 0)

    # Tris post-Python
    if tri == 'messages':
        loges_list.sort(key=lambda l: (-l.nb_messages, l.nom))
    elif tri == 'visites':
        loges_list.sort(key=lambda l: (-l.nb_visites, l.nom))

    nb_portail_actif = len(portail_ids & {l.id for l in loges_list})
    nb_attente_total = sum(l.nb_attente for l in loges_list)
    nb_visites_portail_30j = sum(l.nb_visites_30j for l in loges_list)

    return render(request, 'administration/activite_loges.html', {
        'loges':                 loges_list,
        'tri':                   tri,
        'filtre_portail':        filtre_portail,
        'filtre_attente':        filtre_attente,
        'annee_saison':          annee,
        'nb_loges':              len(loges_list),
        'nb_portail_actif':      nb_portail_actif,
        'nb_attente_total':      nb_attente_total,
        'nb_calendrier_total':   nb_calendrier_total,
        'nb_calendrier_30j':     nb_calendrier_30j,
        'nb_visites_portail_30j': nb_visites_portail_30j,
    })


# ══════════════════════════════════════════════════════════════════════════════
# MODULE FINANCE — Facturation annuelle par loge
# ══════════════════════════════════════════════════════════════════════════════

def _activite_loge_saison(loge, saison):
    """Retourne le récapitulatif d'activité d'une loge pour une saison."""
    from datetime import date as ddate
    debut = ddate(saison, 9, 1)
    fin   = ddate(saison + 1, 8, 31)

    resas = list(
        Reservation.objects
        .filter(loge=loge, date__gte=debut, date__lte=fin, statut='validee')
        .select_related('temple')
        .order_by('date')
    )
    resas_salle = list(
        ReservationSalle.objects
        .filter(loge=loge, date__gte=debut, date__lte=fin, statut='validee')
        .select_related('salle')
        .order_by('date')
    )

    tenues_regulieres    = [r for r in resas if r.type_reservation == 'reguliere']
    tenues_exceptionnelles = [r for r in resas if r.type_reservation == 'exceptionnelle']
    tenues_congres       = [r for r in resas if r.type_reservation == 'congres']
    tenues_avec_agapes   = [r for r in resas if r.besoin_agapes]
    reunions_salle       = [rs for rs in resas_salle
                            if rs.salle.type_salle != 'cabinet_reflexion']
    cabinets             = [rs for rs in resas_salle
                            if rs.salle.type_salle == 'cabinet_reflexion']

    return {
        'tenues_regulieres':     tenues_regulieres,
        'tenues_exceptionnelles': tenues_exceptionnelles,
        'tenues_congres':        tenues_congres,
        'tenues_avec_agapes':    tenues_avec_agapes,
        'reunions_salle':        reunions_salle,
        'cabinets':              cabinets,
        'nb_regulieres':         len(tenues_regulieres),
        'nb_exceptionnelles':    len(tenues_exceptionnelles),
        'nb_congres':            len(tenues_congres),
        'nb_agapes':             len(tenues_avec_agapes),
        'nb_salles':             len(reunions_salle),
        'nb_cabinets':           len(cabinets),
        'nb_total':              len(resas),
    }


def _finance_guard(request):
    """Retourne None si le module est actif, sinon une HttpResponse d'erreur."""
    params = Parametres.get_instance()
    if not params.module_finance_actif:
        return render(request, 'administration/finance_inactif.html', {'params': params})
    return None


def _prochain_numero_facture(saison):
    """Génère le prochain numéro de facture pour la saison."""
    from .models import Facture
    existant = (
        Facture.objects
        .filter(saison=saison)
        .exclude(numero='')
        .order_by('numero')
        .values_list('numero', flat=True)
    )
    max_n = 0
    for num in existant:
        try:
            max_n = max(max_n, int(num.split('-')[-1]))
        except (ValueError, IndexError):
            pass
    return f"KELL-{saison}-{max_n + 1:03d}"


@staff_required
def finance_saison(request):
    """Tableau de bord du module finance : liste des factures par saison."""
    from .models import Facture
    params = Parametres.get_instance()

    saison = int(request.GET.get('saison') or _annee_saison_courante())
    saisons_dispo = sorted(set(
        Facture.objects.values_list('saison', flat=True)
    ) | {_annee_saison_courante()}, reverse=True)

    factures = (
        Facture.objects
        .filter(saison=saison)
        .select_related('loge')
        .prefetch_related('lignes')
        .order_by('loge__nom')
    ) if params.module_finance_actif else []

    total_emis      = sum(f.total_ht for f in factures if f.statut in ('emise', 'payee'))
    total_paye      = sum(f.total_ht for f in factures if f.statut == 'payee')
    total_brouillon = sum(f.total_ht for f in factures if f.statut == 'brouillon')
    nb_brouillon    = sum(1 for f in factures if f.statut == 'brouillon')
    nb_emises       = sum(1 for f in factures if f.statut == 'emise')
    nb_payees       = sum(1 for f in factures if f.statut == 'payee')

    return render(request, 'administration/finance_saison.html', {
        'saison':         saison,
        'saisons_dispo':  saisons_dispo,
        'factures':       factures,
        'total_emis':      total_emis,
        'total_paye':      total_paye,
        'total_brouillon': total_brouillon,
        'nb_brouillon':    nb_brouillon,
        'nb_emises':       nb_emises,
        'nb_payees':       nb_payees,
        'params':          params,
    })


@staff_required
def finance_export_excel(request):
    """Export Excel de toutes les factures d'une saison (une ligne par ligne de facture)."""
    from .models import Facture, LigneFacture
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    guard = _finance_guard(request)
    if guard:
        return guard

    saison = int(request.GET.get('saison') or _annee_saison_courante())
    factures = (
        Facture.objects.filter(saison=saison)
        .select_related('loge')
        .prefetch_related('lignes')
        .order_by('loge__nom')
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"Factures {saison}-{saison+1}"

    BLEU   = "0F2137"
    OR     = "C8A84B"
    HEADER = PatternFill("solid", fgColor=BLEU)
    HDR_F  = Font(color="FFFFFF", bold=True, size=10)
    ALT    = PatternFill("solid", fgColor="EBF1FA")
    BORDER = Border(
        bottom=Side(style='thin', color='CCCCCC'),
    )

    headers = [
        "Loge", "Type loge", "Statut facture", "N° facture",
        "Type ligne", "Libellé", "Qté", "Unité", "P.U. (€)", "Total (€)",
        "Incluse", "Note correction",
    ]
    ws.append(headers)
    for col_idx, _ in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill   = HEADER
        cell.font   = HDR_F
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)

    row_n = 2
    for facture in factures:
        lignes = list(facture.lignes.all())
        if not lignes:
            ws.append([
                facture.loge.nom,
                facture.loge.get_type_loge_display(),
                facture.get_statut_display(),
                facture.numero or "—",
                "", "Aucune ligne", "", "", "", "", "", "",
            ])
            row_n += 1
            continue
        fill = ALT if row_n % 2 == 0 else None
        for ligne in lignes:
            row_data = [
                facture.loge.nom,
                facture.loge.get_type_loge_display(),
                facture.get_statut_display(),
                facture.numero or "Brouillon",
                ligne.get_type_ligne_display(),
                ligne.libelle,
                float(ligne.quantite),
                ligne.unite,
                float(ligne.montant_unitaire),
                float(ligne.montant_total) if ligne.facturable else 0,
                "Oui" if ligne.facturable else "Non",
                ligne.note_override or "",
            ]
            ws.append(row_data)
            if fill:
                for col_idx in range(1, len(headers) + 1):
                    ws.cell(row=row_n, column=col_idx).fill = fill
            row_n += 1

    # ── Ligne de total par facture en bas ──────────────────────────────────
    ws.append([])
    ws.append(["", "", "", "", "", "TOTAL PAR FACTURE", "", "", "", "", "", ""])
    header_row2 = row_n + 2
    ws.cell(row=header_row2, column=1).value = "Loge"
    ws.cell(row=header_row2, column=3).value = "Statut"
    ws.cell(row=header_row2, column=4).value = "N° facture"
    ws.cell(row=header_row2, column=10).value = "Total HT (€)"
    for col_idx in range(1, len(headers) + 1):
        ws.cell(row=header_row2, column=col_idx).fill   = HEADER
        ws.cell(row=header_row2, column=col_idx).font   = HDR_F
    row_n = header_row2 + 1
    for facture in factures:
        ws.append([
            facture.loge.nom, "",
            facture.get_statut_display(),
            facture.numero or "Brouillon",
            "", "", "", "", "",
            float(facture.total_ht), "", "",
        ])
        row_n += 1

    # ── Mise en forme colonnes ─────────────────────────────────────────────
    col_widths = [32, 14, 12, 16, 22, 55, 6, 9, 10, 10, 8, 30]
    for idx, w in enumerate(col_widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = w

    ws.freeze_panes = "A2"

    from io import BytesIO
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"Factures_{saison}-{saison+1}.xlsx"
    resp = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{fname}"'
    return resp


@staff_required
def finance_generer_brouillons(request):
    """Génère (ou régénère) les brouillons de factures annuelles par loge.

    Modèle : effectif_total × tarif_membre voté en AG.
    Les tenues exceptionnelles/congrès sont ajoutées en lignes séparées.
    """
    from .models import Facture, LigneFacture
    from decimal import Decimal as D

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    saison = int(request.POST.get('saison') or _annee_saison_courante())
    params = Parametres.get_instance()

    # Toutes les loges actives qui ont eu des réservations validées cette saison
    from temple_project.apps.loges.models import Loge
    from datetime import date as ddate

    loges_actives = Loge.objects.filter(actif=True).order_by('nom')

    nb_crees = nb_maj = nb_ignores = 0
    loges_estimation = []
    date_effet = params.tarif_date_effet

    def _p(n):
        """Pluriel simple."""
        return 's' if n > 1 else ''

    def _filtre_date(lst):
        today = ddate.today()
        result = [r for r in lst if r.date <= today]
        if date_effet:
            result = [r for r in result if r.date >= date_effet]
        return result

    for loge in loges_actives:
        activite = _activite_loge_saison(loge, saison)

        # Seules les loges adhérentes ont une facture annuelle.
        # Les loges extérieures/occasionnelles sont facturées à la tenue via le module facturation.
        if not loge.membre_association:
            continue

        # Une loge sans aucune réservation cette saison n'a pas de facture
        if activite['nb_total'] == 0:
            continue

        facture, created = Facture.objects.get_or_create(
            loge=loge, saison=saison, type_facture='annuelle',
            defaults={'statut': 'brouillon'}
        )
        if facture.statut not in ('brouillon',):
            nb_ignores += 1
            continue

        facture.lignes.all().delete()
        ordre = 0
        type_loge = loge.type_loge  # 'loge' ou 'haut_grade'
        effectif_reel = loge.effectif_total
        effectif_est  = effectif_reel == 0  # estimation = pas de valeur saisie
        effectif      = effectif_reel if effectif_reel > 0 else params.effectif_par_defaut
        loge_reguliere = activite['nb_regulieres'] > 0

        # ── Ligne principale : cotisation annuelle ─────────────────────────────
        if loge_reguliere and loge.membre_association:
            tarif = params.tarif_membre_loge if type_loge == 'loge' else params.tarif_membre_hg
            if tarif > 0:
                type_l = 'cotisation_lb' if type_loge == 'loge' else 'cotisation_hg'
                cat    = 'loge bleue' if type_loge == 'loge' else 'haut grade'
                suffix = " — estimation, effectif à renseigner" if effectif_est else ""
                if params.modele_cotisation == 'A':
                    nb_t = activite['nb_regulieres']
                    quantite = D(str(effectif)) * D(str(nb_t))
                    libelle = (f"Cotisation annuelle — {cat} "
                               f"({effectif} mbr × {nb_t} tenue{_p(nb_t)} × {tarif} €){suffix}")
                    unite = 'mbr×tenue'
                else:
                    quantite = D(str(effectif))
                    libelle = f"Cotisation annuelle — {cat} ({effectif} membre{_p(effectif)} × {tarif} €){suffix}"
                    unite = 'membre'
                LigneFacture.objects.create(
                    facture=facture, type_ligne=type_l,
                    libelle=libelle,
                    quantite=quantite, unite=unite,
                    montant_unitaire=tarif,
                    montant_total=(tarif * quantite).quantize(D('0.01')),
                    ordre=ordre,
                    note_override="Effectif estimé (par défaut)" if effectif_est else "",
                )
                ordre += 1
                if effectif_est:
                    loges_estimation.append(loge.nom)

        # ── Tenues exceptionnelles (toutes loges, après date d'effet) ─────────
        t_exc_f    = _filtre_date(activite['tenues_exceptionnelles'])
        t_congres_f = _filtre_date(activite['tenues_congres'])

        # regle_source : les tenues générées par règle récurrente sont des régulières
        # et ne doivent pas gonfler les exceptionnelles si elles ont été reclassées par erreur
        exc_sans    = [r for r in t_exc_f if not r.besoin_agapes and r.sous_type != 'funebre']
        exc_agapes  = [r for r in t_exc_f if r.besoin_agapes and r.sous_type != 'funebre']
        exc_funebres = [r for r in t_exc_f if r.sous_type == 'funebre']

        if exc_sans:
            n = len(exc_sans)
            LigneFacture.objects.create(
                facture=facture, type_ligne='tenue_exc',
                libelle=f"Tenue{_p(n)} exceptionnelle{_p(n)} sans agapes ({n} tenue{_p(n)})",
                quantite=D(str(n)), unite='tenue',
                montant_unitaire=params.tarif_exc_sans_agapes,
                montant_total=(params.tarif_exc_sans_agapes * D(str(n))).quantize(D('0.01')),
                ordre=ordre,
            )
            ordre += 1

        if exc_agapes:
            n = len(exc_agapes)
            LigneFacture.objects.create(
                facture=facture, type_ligne='tenue_exc',
                libelle=f"Tenue{_p(n)} exceptionnelle{_p(n)} avec agapes ({n} tenue{_p(n)})",
                quantite=D(str(n)), unite='tenue',
                montant_unitaire=params.tarif_exc_avec_agapes,
                montant_total=(params.tarif_exc_avec_agapes * D(str(n))).quantize(D('0.01')),
                ordre=ordre,
            )
            ordre += 1

        if exc_funebres:
            n = len(exc_funebres)
            LigneFacture.objects.create(
                facture=facture, type_ligne='tenue_exc',
                libelle=f"Tenue{_p(n)} funèbre{_p(n)} ({n})",
                quantite=D(str(n)), unite='tenue',
                montant_unitaire=params.tarif_funebre,
                montant_total=(params.tarif_funebre * D(str(n))).quantize(D('0.01')),
                ordre=ordre,
            )
            ordre += 1

        if t_congres_f:
            nb_jours = sum(
                (r.date_fin - r.date).days if r.date_fin and r.date_fin > r.date else 1
                for r in t_congres_f
            )
            n = len(t_congres_f)
            LigneFacture.objects.create(
                facture=facture, type_ligne='tenue_exc',
                libelle=f"Congrès / session{_p(n)} ({n} événement{_p(n)}, {nb_jours} jour{_p(nb_jours)})",
                quantite=D(str(nb_jours)), unite='jour',
                montant_unitaire=params.tarif_congres_jour,
                montant_total=(params.tarif_congres_jour * D(str(nb_jours))).quantize(D('0.01')),
                ordre=ordre,
            )
            ordre += 1

        facture.recalculer_total()
        if created:
            nb_crees += 1
        else:
            nb_maj += 1

    parts = [f"{nb_crees} créé{'s' if nb_crees > 1 else ''}",
             f"{nb_maj} mis à jour"]
    if nb_ignores:
        parts.append(f"{nb_ignores} ignoré{'s' if nb_ignores > 1 else ''} (déjà émis/payé)")
    messages.success(request, f"Brouillons générés — {', '.join(parts)}.")
    if loges_estimation:
        noms = ', '.join(loges_estimation)
        messages.warning(
            request,
            f"Effectif estimé à {params.effectif_par_defaut} membres (valeur par défaut) pour : {noms}. "
            "Corrigez l'effectif dans chaque fiche loge et régénérez pour actualiser les montants."
        )
    from django.urls import reverse
    return redirect(reverse('administration:finance_saison') + f'?saison={saison}')


@staff_required
def finance_facture_detail(request, pk):
    """Vue détail d'une facture : lignes, notes, actions."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    facture  = get_object_or_404(Facture.objects.select_related('loge').prefetch_related('lignes'), pk=pk)
    params   = Parametres.get_instance()
    activite = _activite_loge_saison(facture.loge, facture.saison)

    # Toutes les réservations temple de la saison pour permettre le reclassement
    from datetime import date as ddate
    debut_s = ddate(facture.saison, 9, 1)
    fin_s   = ddate(facture.saison + 1, 8, 31)
    resas_saison = list(
        Reservation.objects
        .filter(loge=facture.loge, date__gte=debut_s, date__lte=fin_s, statut='validee')
        .select_related('temple')
        .order_by('date')
    )

    return render(request, 'administration/finance_facture.html', {
        'facture':      facture,
        'params':       params,
        'lignes':       facture.lignes.all(),
        'activite':     activite,
        'resas_saison': resas_saison,
    })


@staff_required
def finance_ligne_ajouter(request, pk):
    """Ajoute une ligne libre à un brouillon (remise, ajustement, poste divers…)."""
    from .models import Facture, LigneFacture
    from decimal import Decimal, InvalidOperation

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'brouillon':
        messages.error(request, "Seul un brouillon peut être modifié.")
        from django.urls import reverse
        return redirect(reverse('administration:finance_facture_detail', args=[pk]))

    libelle   = request.POST.get('libelle', '').strip()
    raw_pu    = request.POST.get('montant_unitaire', '0').strip().replace(',', '.')
    raw_qty   = request.POST.get('quantite', '1').strip().replace(',', '.')
    unite     = request.POST.get('unite', '').strip()
    motif     = request.POST.get('note_override', '').strip()

    if not libelle:
        messages.error(request, "Le libellé est obligatoire.")
        from django.urls import reverse
        return redirect(reverse('administration:finance_facture_detail', args=[pk]))
    try:
        pu  = Decimal(raw_pu)
        qty = Decimal(raw_qty)
        if qty <= 0:
            raise ValueError
    except (InvalidOperation, ValueError):
        messages.error(request, "Montant ou quantité invalide.")
        from django.urls import reverse
        return redirect(reverse('administration:finance_facture_detail', args=[pk]))

    ordre_max = facture.lignes.aggregate(m=dj_models.Max('ordre'))['m'] or 0
    LigneFacture.objects.create(
        facture=facture, type_ligne='autre',
        libelle=libelle, quantite=qty, unite=unite,
        montant_unitaire=pu,
        montant_total=(pu * qty).quantize(Decimal('0.01')),
        facturable=True, ordre=ordre_max + 1,
        note_override=motif,
    )
    facture.recalculer_total()
    messages.success(request, f"Ligne ajoutée : {libelle}.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_ligne_supprimer(request, pk, ligne_pk):
    """Supprime définitivement une ligne libre (type='autre') d'un brouillon."""
    from .models import Facture, LigneFacture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    ligne   = get_object_or_404(LigneFacture, pk=ligne_pk, facture=facture)

    if facture.statut != 'brouillon':
        messages.error(request, "Seul un brouillon peut être modifié.")
    elif ligne.type_ligne != 'autre':
        messages.error(request, "Seules les lignes ajoutées manuellement peuvent être supprimées. Utilisez le toggle pour les autres.")
    else:
        ligne.delete()
        facture.recalculer_total()
        messages.success(request, "Ligne supprimée.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_ligne_edit(request, pk, ligne_pk):
    """Modifie le prix unitaire d'une ligne de brouillon (correction manuelle avec motif)."""
    from .models import Facture, LigneFacture
    from decimal import Decimal, InvalidOperation

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    ligne   = get_object_or_404(LigneFacture, pk=ligne_pk, facture=facture)

    if facture.statut != 'brouillon':
        messages.error(request, "Seul un brouillon peut être modifié.")
    else:
        raw = request.POST.get('montant_unitaire', '').strip().replace(',', '.')
        motif = request.POST.get('note_override', '').strip()
        try:
            nouveau_pu = Decimal(raw)
            if nouveau_pu < 0:
                raise ValueError
        except (InvalidOperation, ValueError):
            messages.error(request, "Montant invalide.")
        else:
            ligne.montant_unitaire = nouveau_pu
            ligne.montant_total    = (ligne.quantite * nouveau_pu).quantize(Decimal('0.01'))
            ligne.note_override    = motif
            ligne.save(update_fields=['montant_unitaire', 'montant_total', 'note_override'])
            facture.recalculer_total()
            messages.success(request, f"Ligne mise à jour : {nouveau_pu} € / unité.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_ligne_toggle(request, pk, ligne_pk):
    """Bascule facturable/non-facturable sur une ligne, recalcule le total."""
    from .models import Facture, LigneFacture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    ligne   = get_object_or_404(LigneFacture, pk=ligne_pk, facture=facture)

    if facture.statut not in ('brouillon',):
        messages.error(request, "Seul un brouillon peut être modifié.")
    else:
        ligne.facturable = not ligne.facturable
        ligne.save(update_fields=['facturable'])
        facture.recalculer_total()

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_resa_reclasser(request, pk, resa_pk):
    """Change le type d'une réservation (reguliere/exceptionnelle/congres) depuis une facture brouillon."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_facture_detail', pk=pk)

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'brouillon':
        messages.error(request, "Le reclassement n'est possible que sur un brouillon.")
        return redirect('administration:finance_facture_detail', pk=pk)

    resa = get_object_or_404(Reservation, pk=resa_pk, loge=facture.loge)
    nouveau_type = request.POST.get('type_reservation') or request.POST.get('nouveau_type')
    types_valides = ('reguliere', 'exceptionnelle', 'congres')
    if nouveau_type not in types_valides:
        messages.error(request, "Type de réservation invalide.")
        return redirect('administration:finance_facture_detail', pk=pk)

    ancien_type = resa.type_reservation
    resa.type_reservation = nouveau_type
    resa.save(update_fields=['type_reservation'])

    # Régénère les lignes du brouillon pour refléter le changement
    from .models import LigneFacture
    from decimal import Decimal as D

    def _p(n):
        return 's' if n > 1 else ''

    params = Parametres.get_instance()
    activite = _activite_loge_saison(facture.loge, facture.saison)

    debut_params = params.tarif_date_effet
    def _filtre_date(lst):
        from datetime import date as _d
        today = _d.today()
        result = [r for r in lst if r.date <= today]
        if debut_params:
            result = [r for r in result if r.date >= debut_params]
        return result

    facture.lignes.all().delete()
    ordre = 0
    type_loge    = facture.loge.type_loge
    effectif_reel = facture.loge.effectif_total
    effectif_est  = effectif_reel == 0
    effectif      = effectif_reel if effectif_reel > 0 else params.effectif_par_defaut
    loge_reguliere = activite['nb_regulieres'] > 0

    if loge_reguliere and facture.loge.membre_association:
        tarif = params.tarif_membre_loge if type_loge == 'loge' else params.tarif_membre_hg
        if tarif > 0:
            type_l = 'cotisation_lb' if type_loge == 'loge' else 'cotisation_hg'
            cat    = 'loge bleue' if type_loge == 'loge' else 'haut grade'
            suffix = " — estimation, effectif à renseigner" if effectif_est else ""
            if params.modele_cotisation == 'A':
                nb_t = activite['nb_regulieres']
                quantite = D(str(effectif)) * D(str(nb_t))
                libelle = (f"Cotisation annuelle — {cat} "
                           f"({effectif} mbr × {nb_t} tenue{_p(nb_t)} × {tarif} €){suffix}")
                unite = 'mbr×tenue'
            else:
                quantite = D(str(effectif))
                libelle = f"Cotisation annuelle — {cat} ({effectif} membre{_p(effectif)} × {tarif} €){suffix}"
                unite = 'membre'
            LigneFacture.objects.create(
                facture=facture, type_ligne=type_l,
                libelle=libelle,
                quantite=quantite, unite=unite,
                montant_unitaire=tarif,
                montant_total=(tarif * quantite).quantize(D('0.01')),
                ordre=ordre,
                note_override="Effectif estimé (par défaut)" if effectif_est else "",
            )
            ordre += 1

    t_exc_f     = _filtre_date(activite['tenues_exceptionnelles'])
    t_congres_f = _filtre_date(activite['tenues_congres'])
    exc_sans    = [r for r in t_exc_f if not r.besoin_agapes and r.sous_type != 'funebre']
    exc_agapes  = [r for r in t_exc_f if r.besoin_agapes and r.sous_type != 'funebre']
    exc_funebres = [r for r in t_exc_f if r.sous_type == 'funebre']

    if exc_sans:
        n = len(exc_sans)
        LigneFacture.objects.create(
            facture=facture, type_ligne='tenue_exc',
            libelle=f"Tenue{_p(n)} exceptionnelle{_p(n)} sans agapes ({n} tenue{_p(n)})",
            quantite=D(str(n)), unite='tenue',
            montant_unitaire=params.tarif_exc_sans_agapes,
            montant_total=(params.tarif_exc_sans_agapes * D(str(n))).quantize(D('0.01')),
            ordre=ordre,
        )
        ordre += 1
    if exc_agapes:
        n = len(exc_agapes)
        LigneFacture.objects.create(
            facture=facture, type_ligne='tenue_exc',
            libelle=f"Tenue{_p(n)} exceptionnelle{_p(n)} avec agapes ({n} tenue{_p(n)})",
            quantite=D(str(n)), unite='tenue',
            montant_unitaire=params.tarif_exc_avec_agapes,
            montant_total=(params.tarif_exc_avec_agapes * D(str(n))).quantize(D('0.01')),
            ordre=ordre,
        )
        ordre += 1
    if exc_funebres:
        n = len(exc_funebres)
        LigneFacture.objects.create(
            facture=facture, type_ligne='tenue_exc',
            libelle=f"Tenue{_p(n)} funèbre{_p(n)} ({n})",
            quantite=D(str(n)), unite='tenue',
            montant_unitaire=params.tarif_funebre,
            montant_total=(params.tarif_funebre * D(str(n))).quantize(D('0.01')),
            ordre=ordre,
        )
        ordre += 1
    if t_congres_f:
        nb_jours = sum(
            (r.date_fin - r.date).days if r.date_fin and r.date_fin > r.date else 1
            for r in t_congres_f
        )
        n = len(t_congres_f)
        LigneFacture.objects.create(
            facture=facture, type_ligne='tenue_exc',
            libelle=f"Congrès / session{_p(n)} ({n} événement{_p(n)}, {nb_jours} jour{_p(nb_jours)})",
            quantite=D(str(nb_jours)), unite='jour',
            montant_unitaire=params.tarif_congres_jour,
            montant_total=(params.tarif_congres_jour * D(str(nb_jours))).quantize(D('0.01')),
            ordre=ordre,
        )

    facture.recalculer_total()
    messages.success(request, f"Tenue du {resa.date.strftime('%d/%m/%Y')} reclassée : {ancien_type} → {nouveau_type}. Facture recalculée.")
    return redirect('administration:finance_facture_detail', pk=pk)


@staff_required
def finance_facture_notes(request, pk):
    """Sauvegarde les notes libres d'une facture brouillon."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'brouillon':
        messages.error(request, "Seul un brouillon peut être modifié.")
    else:
        facture.notes = request.POST.get('notes', '')
        facture.save(update_fields=['notes', 'updated_at'])
        messages.success(request, "Notes enregistrées.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_facture_emettre(request, pk):
    """Émet une facture brouillon : numérotation + date."""
    from .models import Facture
    from datetime import date as ddate

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'brouillon':
        messages.error(request, "Cette facture n'est pas à l'état brouillon.")
    else:
        # Conserver le numéro existant si la facture est en correction (déjà numérotée)
        if not facture.numero:
            facture.numero = _prochain_numero_facture(facture.saison)
        facture.statut        = 'emise'
        facture.date_emission = ddate.today()
        facture.save(update_fields=['numero', 'statut', 'date_emission', 'updated_at'])
        messages.success(request, f"Facture {facture.numero} émise.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_facture_annuler(request, pk):
    """Annule une facture émise (non payée)."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut == 'payee':
        messages.error(request, "Une facture payée ne peut pas être annulée.")
    elif facture.statut == 'annulee':
        messages.error(request, "Cette facture est déjà annulée.")
    else:
        facture.statut = 'annulee'
        facture.save(update_fields=['statut', 'updated_at'])
        messages.success(request, f"Facture {facture.numero or pk} annulée.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_facture_reactiver(request, pk):
    """Remet une facture annulée en brouillon."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'annulee':
        messages.error(request, "Seules les factures annulées peuvent être réactivées.")
    else:
        facture.statut = 'brouillon'
        facture.save(update_fields=['statut', 'updated_at'])
        messages.success(request, "Facture remise en brouillon. Vous pouvez la régénérer ou l'émettre.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_facture_corriger(request, pk):
    """Remet une facture ÉMISE en brouillon pour correction (contestation).

    Exige un motif qui est consigné dans les notes avec la date.
    Le numéro de facture est conservé pour la traçabilité.
    """
    from .models import Facture
    from datetime import date as ddate

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'emise':
        messages.error(request, "Seule une facture émise peut être remise en correction.")
    else:
        motif = request.POST.get('motif', '').strip()
        if not motif:
            messages.error(request, "Un motif de correction est obligatoire.")
            from django.urls import reverse
            return redirect(reverse('administration:finance_facture_detail', args=[pk]))
        # Ajouter le motif aux notes avec date et auteur
        entry = (
            f"[{ddate.today().strftime('%d/%m/%Y')} — {request.user.get_full_name() or request.user.username}] "
            f"Remise en correction : {motif}"
        )
        facture.notes = (facture.notes + "\n\n" + entry).strip() if facture.notes else entry
        facture.statut = 'brouillon'
        facture.save(update_fields=['statut', 'notes', 'updated_at'])
        messages.success(request,
            f"Facture {facture.numero} remise en brouillon pour correction. "
            f"Le numéro est conservé et le motif est enregistré dans les notes.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_nouvelle_ponctuelle(request):
    """Crée une facture ponctuelle pour un ou plusieurs événements exceptionnels.

    GET  : affiche toutes les réservations passées non encore facturées, groupées par loge.
    POST : crée un brouillon pour la loge + réservations sélectionnées.
    """
    from .models import Facture, LigneFacture
    from decimal import Decimal as D
    from temple_project.apps.reservations.models import Reservation
    from temple_project.apps.loges.models import Loge
    import datetime

    guard = _finance_guard(request)
    if guard:
        return guard

    params = Parametres.get_instance()
    saison = _annee_saison_courante()
    today = datetime.date.today()
    debut_saison = datetime.date(saison, 9, 1)
    fin_saison   = datetime.date(saison + 1, 8, 31)

    # Réservations exceptionnelles/congrès passées cette saison, à facturer
    resas_all = Reservation.objects.filter(
        type_reservation__in=['exceptionnelle', 'congres'],
        facturable=True,
        date__gte=debut_saison,
        date__lte=today,
    ).select_related('loge').order_by('loge__nom', 'date')

    # IDs déjà couverts par une facture ponctuelle non annulée
    resas_facturees_ids = set(
        LigneFacture.objects.filter(
            facture__saison=saison,
            facture__type_facture='ponctuelle',
            facture__statut__in=['brouillon', 'emise', 'payee'],
            reservation__isnull=False,
        ).values_list('reservation_id', flat=True)
    )

    # Grouper par loge (seulement les non-facturées)
    from collections import OrderedDict
    groupes = OrderedDict()
    for r in resas_all:
        if r.pk not in resas_facturees_ids:
            groupes.setdefault(r.loge, []).append(r)

    if request.method == 'POST':
        loge_id  = request.POST.get('loge_id')
        resa_ids = request.POST.getlist('resa_ids')
        loge = get_object_or_404(Loge, pk=loge_id) if loge_id else None

        if not loge or not resa_ids:
            messages.error(request, "Sélectionnez au moins une réservation.")
            return render(request, 'administration/finance_nouvelle_ponctuelle.html', {
                'groupes': groupes, 'saison': saison, 'params': params,
            })

        resas_sel = Reservation.objects.filter(pk__in=resa_ids, loge=loge)
        facture = Facture.objects.create(
            loge=loge, saison=saison,
            type_facture='ponctuelle',
            statut='brouillon',
        )

        for ordre, resa in enumerate(resas_sel.order_by('date')):
            if resa.type_reservation == 'congres':
                nb_jours = (resa.date_fin - resa.date).days if resa.date_fin and resa.date_fin > resa.date else 1
                tarif = params.tarif_congres_jour
                libelle = f"Congrès / session — {resa.date.strftime('%d/%m/%Y')}"
                if nb_jours > 1:
                    libelle += f" au {resa.date_fin.strftime('%d/%m/%Y')} ({nb_jours} j)"
                quantite = D(str(nb_jours))
                unite = 'jour'
            elif getattr(resa, 'sous_type', None) == 'funebre':
                tarif = params.tarif_funebre
                libelle = f"Tenue funèbre — {resa.date.strftime('%d/%m/%Y')}"
                quantite = D('1')
                unite = 'tenue'
            elif resa.besoin_agapes:
                tarif = params.tarif_exc_avec_agapes
                libelle = f"Occupation exceptionnelle avec agapes — {resa.date.strftime('%d/%m/%Y')}"
                quantite = D('1')
                unite = 'tenue'
            else:
                tarif = params.tarif_exc_sans_agapes
                libelle = f"Occupation exceptionnelle — {resa.date.strftime('%d/%m/%Y')}"
                quantite = D('1')
                unite = 'tenue'

            LigneFacture.objects.create(
                facture=facture,
                type_ligne='tenue_exc',
                libelle=libelle,
                quantite=quantite,
                unite=unite,
                montant_unitaire=tarif,
                montant_total=(tarif * quantite).quantize(D('0.01')),
                ordre=ordre,
                reservation=resa,
            )

        facture.recalculer_total()
        messages.success(request, f"Facture ponctuelle créée pour {loge.nom} — {len(resa_ids)} événement(s).")
        return redirect('administration:finance_facture_detail', pk=facture.pk)

    return render(request, 'administration/finance_nouvelle_ponctuelle.html', {
        'groupes': groupes, 'saison': saison, 'params': params,
    })


@staff_required
def finance_facture_paiement(request, pk):
    """Marque une facture comme payée."""
    from .models import Facture

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture, pk=pk)
    if facture.statut != 'emise':
        messages.error(request, "Seule une facture émise peut être marquée payée.")
    else:
        facture.statut = 'payee'
        facture.save(update_fields=['statut', 'updated_at'])
        messages.success(request, f"Facture {facture.numero} marquée comme payée.")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


@staff_required
def finance_facture_pdf(request, pk):
    """Génère le PDF d'une facture au format lettre officiel Kellermann."""
    from .models import Facture
    from io import BytesIO
    from datetime import date as ddate
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer, HRFlowable, KeepTogether)
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT

    guard = _finance_guard(request)
    if guard:
        return guard

    facture = get_object_or_404(Facture.objects.select_related('loge').prefetch_related('lignes'), pk=pk)
    params  = Parametres.get_instance()
    loge    = facture.loge
    lignes  = list(facture.lignes.filter(facturable=True).order_by('ordre', 'type_ligne'))

    # ── Données trésorier / coordonnées ──────────────────────────────────────
    tresorier_nom   = params.tresorier_nom   or "— (à configurer dans Paramètres)"
    tresorier_titre = params.tresorier_titre or "Trésorier(e) Kellermann"
    tresorier_email = params.tresorier_email
    tresorier_tel   = params.tresorier_telephone
    tresorier_adr   = params.tresorier_adresse or "— (à configurer dans Paramètres)"
    iban            = params.iban or "— (à configurer dans Paramètres)"
    bic             = params.bic

    date_emission = facture.date_emission or ddate.today()
    num_facture   = facture.numero or f"(brouillon {facture.pk})"
    libelle_virt  = num_facture

    # ── ReportLab setup ───────────────────────────────────────────────────────
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=1.8*cm, bottomMargin=2.5*cm)

    BLEU  = colors.HexColor('#1e3a5f')
    GRIS  = colors.HexColor('#6B7280')
    LIGNE = colors.HexColor('#c7d2e8')
    BLANC = colors.white
    GRISC = colors.HexColor('#f4f6fb')

    s = ParagraphStyle
    nor   = s('nor',  fontName='Helvetica',      fontSize=10, leading=14, spaceAfter=2)
    bol   = s('bol',  fontName='Helvetica-Bold', fontSize=10, leading=14)
    sub   = s('sub',  fontName='Helvetica',      fontSize=8.5, textColor=GRIS, leading=12)
    ctr   = s('ctr',  fontName='Helvetica-Bold', fontSize=12, alignment=TA_CENTER,
                      textColor=BLEU, spaceBefore=4, spaceAfter=4)
    rgt   = s('rgt',  fontName='Helvetica',      fontSize=10, alignment=TA_RIGHT, leading=14)
    rgtb  = s('rgtb', fontName='Helvetica-Bold', fontSize=10, alignment=TA_RIGHT, leading=14)
    sml   = s('sml',  fontName='Helvetica',      fontSize=8,  textColor=GRIS, leading=11)
    ital  = s('ital', fontName='Helvetica-Oblique', fontSize=9, textColor=GRIS, leading=12)
    ftrs  = s('ftrs', fontName='Helvetica',      fontSize=7.5, textColor=GRIS, alignment=TA_CENTER)

    story = []

    # ── 1. En-tête : émetteur (gauche) + date / N° (droite) ──────────────────
    contact_lines = "Association François KELLERMANN<br/>9 bis, rue Devilly<br/>57070 METZ"
    if tresorier_email:
        contact_lines += f"<br/>{tresorier_email}"
    if tresorier_tel:
        contact_lines += f"<br/>{tresorier_tel}"

    date_str = date_emission.strftime('%d/%m/%Y')
    hdr_data = [[
        Paragraph(contact_lines, nor),
        Paragraph(f"Date : <b>{date_str}</b>", rgt),
    ]]
    hdr_tbl = Table(hdr_data, colWidths=[10*cm, 7*cm])
    hdr_tbl.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP')]))
    story.append(hdr_tbl)
    story.append(Spacer(1, 0.8*cm))

    # ── 2. Destinataire (justifié à droite) ───────────────────────────────────
    dest_nom   = loge.nom
    dest_assoc = getattr(loge, 'association_nom', '') or getattr(loge, 'obedience', '') or ''
    dest_lines = f"<b>{dest_nom}</b>"
    if dest_assoc:
        dest_lines += f"<br/>{dest_assoc}"

    dest_data = [['', Paragraph(dest_lines, rgtb)]]
    dest_tbl  = Table(dest_data, colWidths=[8*cm, 9*cm])
    dest_tbl.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP')]))
    story.append(dest_tbl)
    story.append(Spacer(1, 0.6*cm))
    story.append(Paragraph("Monsieur le Président,", nor))
    story.append(Spacer(1, 0.5*cm))

    # ── 3. Titre facture dans encadré ─────────────────────────────────────────
    saison_label = f"Saison {facture.saison}–{facture.saison + 1}"
    titre_label  = f"Facture n° {num_facture} — {saison_label}"
    titre_data   = [[Paragraph(titre_label, ctr)]]
    titre_tbl    = Table(titre_data, colWidths=[17*cm])
    titre_tbl.setStyle(TableStyle([
        ('BOX',         (0,0), (-1,-1), 0.8, BLEU),
        ('BACKGROUND',  (0,0), (-1,-1), GRISC),
        ('TOPPADDING',  (0,0), (-1,-1), 7),
        ('BOTTOMPADDING',(0,0),(-1,-1), 7),
    ]))
    story.append(titre_tbl)
    story.append(Spacer(1, 0.6*cm))

    # ── 4. Référence usager ───────────────────────────────────────────────────
    num_usager = getattr(loge, 'numero_usager', '') or str(loge.pk)
    ref_data = [
        [Paragraph('<b>Numéro d\'usager :</b>', bol), Paragraph(str(num_usager), nor)],
    ]
    if facture.date_echeance:
        ref_data.append([
            Paragraph('<b>Échéance :</b>', bol),
            Paragraph(facture.date_echeance.strftime('%d/%m/%Y'), nor),
        ])
    ref_tbl = Table(ref_data, colWidths=[5*cm, 12*cm])
    ref_tbl.setStyle(TableStyle([
        ('FONTSIZE', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
    ]))
    story.append(ref_tbl)
    story.append(Spacer(1, 0.4*cm))

    # ── 5. Lignes de facturation ──────────────────────────────────────────────
    if lignes:
        tbl_data = [[
            Paragraph('<b>Libellé</b>', s('th', fontName='Helvetica-Bold', fontSize=9, textColor=BLANC)),
            Paragraph('<b>Qté</b>',    s('thc', fontName='Helvetica-Bold', fontSize=9, textColor=BLANC, alignment=TA_RIGHT)),
            Paragraph('<b>Unité</b>',  s('thu', fontName='Helvetica-Bold', fontSize=9, textColor=BLANC)),
            Paragraph('<b>P.U. (€)</b>', s('thr', fontName='Helvetica-Bold', fontSize=9, textColor=BLANC, alignment=TA_RIGHT)),
            Paragraph('<b>Total (€)</b>', s('thr2', fontName='Helvetica-Bold', fontSize=9, textColor=BLANC, alignment=TA_RIGHT)),
        ]]
        for lg in lignes:
            tbl_data.append([
                Paragraph(lg.libelle, s('td', fontName='Helvetica', fontSize=9)),
                Paragraph(f"{lg.quantite:g}", s('tdn', fontName='Helvetica', fontSize=9, alignment=TA_RIGHT)),
                Paragraph(lg.unite or '', s('tdu', fontName='Helvetica', fontSize=9)),
                Paragraph(f"{lg.montant_unitaire:,.2f}", s('tdp', fontName='Helvetica', fontSize=9, alignment=TA_RIGHT)),
                Paragraph(f"{lg.montant_total:,.2f}", s('tdt', fontName='Helvetica-Bold', fontSize=9, alignment=TA_RIGHT)),
            ])
        col_w = [8.5*cm, 1.5*cm, 2*cm, 2.5*cm, 2.5*cm]
        det_tbl = Table(tbl_data, colWidths=col_w, repeatRows=1)
        det_tbl.setStyle(TableStyle([
            ('BACKGROUND',    (0,0), (-1,0),   BLEU),
            ('FONTSIZE',      (0,0), (-1,-1),  9),
            ('ROWBACKGROUNDS',(0,1), (-1,-1),  [BLANC, GRISC]),
            ('GRID',          (0,0), (-1,-1),  0.3, LIGNE),
            ('TOPPADDING',    (0,0), (-1,-1),  5),
            ('BOTTOMPADDING', (0,0), (-1,-1),  5),
        ]))
        story.append(det_tbl)
        story.append(Spacer(1, 0.3*cm))

    # ── 6. Montant total ──────────────────────────────────────────────────────
    montant_str = f"{facture.total_ht:,.2f} €".replace(',', ' ').replace('.', ',')
    mont_data = [[
        Paragraph('<b>Montant de la facture :</b>',
                  s('ml', fontName='Helvetica-Bold', fontSize=13, textColor=BLEU)),
        Paragraph(f'<b>{montant_str}</b>',
                  s('mr', fontName='Helvetica-Bold', fontSize=13, textColor=BLEU, alignment=TA_RIGHT)),
    ]]
    if lignes and len(lignes) == 1 and lignes[0].quantite and lignes[0].montant_unitaire:
        sous_detail = (f"{lignes[0].quantite:g} {lignes[0].unite or 'membres'}"
                       f" × {lignes[0].montant_unitaire:,.2f} €")
        mont_data.append([
            Paragraph(sous_detail, sub),
            Paragraph('', sub),
        ])
    mont_tbl = Table(mont_data, colWidths=[11*cm, 6*cm])
    mont_tbl.setStyle(TableStyle([
        ('VALIGN',       (0,0), (-1,-1), 'MIDDLE'),
        ('BOTTOMPADDING',(0,0), (-1,-1), 6),
        ('TOPPADDING',   (0,0), (-1,-1), 6),
    ]))
    story.append(mont_tbl)
    story.append(Spacer(1, 0.5*cm))

    # ── 7. Notes ──────────────────────────────────────────────────────────────
    if facture.notes:
        story.append(Paragraph(facture.notes.replace('\n', '<br/>'), ital))
        story.append(Spacer(1, 0.4*cm))

    # ── 8. Signature trésorier ────────────────────────────────────────────────
    sig_data = [['', Paragraph(f"<b>{tresorier_nom}</b>", rgtb)],
                ['', Paragraph(tresorier_titre, rgt)]]
    sig_tbl  = Table(sig_data, colWidths=[9*cm, 8*cm])
    sig_tbl.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP')]))
    story.append(sig_tbl)
    story.append(Spacer(1, 0.6*cm))

    # ── 9. Instructions de règlement ──────────────────────────────────────────
    story.append(Paragraph("<b>Merci de régler cette facture :</b>", bol))
    story.append(Spacer(1, 0.3*cm))

    reg_lines = [
        [Paragraph('Par virement :', nor),
         Paragraph(f"<b>{iban}</b>", bol)],
        [Paragraph('Avec le libellé :', nor),
         Paragraph(f"<b>{libelle_virt}</b>", bol)],
    ]
    if bic:
        reg_lines.append([Paragraph('BIC :', nor), Paragraph(bic, nor)])
    reg_tbl = Table(reg_lines, colWidths=[4*cm, 13*cm])
    reg_tbl.setStyle(TableStyle([
        ('FONTSIZE', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 3),
    ]))
    story.append(reg_tbl)
    story.append(Spacer(1, 0.3*cm))
    story.append(Paragraph(
        f"Par chèque libellé au nom de l'<b>Association KELLERMANN</b> à envoyer à : "
        f"<b>Association François KELLERMANN — 9 bis, rue Devilly — 57070 METZ</b>"
        f" — à l'attention de <b>{tresorier_nom}</b>",
        nor))
    story.append(Spacer(1, 0.6*cm))

    # ── 10. Coupon-réponse ────────────────────────────────────────────────────
    story.append(HRFlowable(width='100%', thickness=0.5, color=GRIS, dash=(4, 4)))
    story.append(Spacer(1, 0.3*cm))
    coupon_data = [
        [Paragraph('<b>N° de référence</b>', sml), Paragraph(f'<b>{num_facture}</b>', sml)],
        [Paragraph('<b>Atelier</b>', sml),         Paragraph(f'<b>{loge.nom}</b>', sml)],
        [Paragraph('<b>Montant</b>', sml),          Paragraph(f'<b>{montant_str}</b>', sml)],
    ]
    if dest_assoc:
        coupon_data.append([Paragraph('<b>Association profane</b>', sml),
                            Paragraph(str(dest_assoc), sml)])
    coup_tbl = Table(coupon_data, colWidths=[5*cm, 12*cm])
    coup_tbl.setStyle(TableStyle([
        ('BOX',         (0,0), (-1,-1), 0.5, GRIS),
        ('INNERGRID',   (0,0), (-1,-1), 0.3, LIGNE),
        ('BACKGROUND',  (0,0), (0,-1),  GRISC),
        ('FONTNAME',    (0,0), (0,-1),  'Helvetica-Bold'),
        ('TOPPADDING',  (0,0), (-1,-1), 5),
        ('BOTTOMPADDING',(0,0),(-1,-1), 5),
        ('FONTSIZE',    (0,0), (-1,-1), 9),
    ]))
    story.append(coup_tbl)

    doc.build(story)
    buf.seek(0)
    num_safe = (facture.numero or f'brouillon-{facture.pk}').replace('/', '-')
    fname    = f"Facture_{num_safe}_{loge.nom.replace(' ','_')}.pdf"
    resp = HttpResponse(buf.read(), content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="{fname}"'
    return resp


@staff_required
def finance_facture_envoyer(request, pk):
    """Envoie la facture PDF par email au contact de la loge."""
    from .models import Facture
    from io import BytesIO

    guard = _finance_guard(request)
    if guard:
        return guard

    if request.method != 'POST':
        return redirect('administration:finance_saison')

    facture = get_object_or_404(Facture.objects.select_related('loge').prefetch_related('lignes'), pk=pk)
    if facture.statut == 'brouillon':
        messages.error(request, "Veuillez émettre la facture avant de l'envoyer.")
        from django.urls import reverse
        return redirect(reverse('administration:finance_facture_detail', args=[pk]))

    loge   = facture.loge
    params = Parametres.get_instance()

    # Générer le PDF en mémoire via la vue existante (appel interne)
    pdf_request = request
    pdf_response = finance_facture_pdf(pdf_request, pk)
    pdf_bytes = pdf_response.content

    destinataire = loge.email
    if not destinataire:
        messages.error(request, f"Aucune adresse email pour {loge.nom}.")
        from django.urls import reverse
        return redirect(reverse('administration:finance_facture_detail', args=[pk]))

    sujet = f"Facture {facture.numero} — Saison {facture.saison}–{facture.saison + 1} — Association Kellermann"
    corps = (
        f"Bonjour,\n\n"
        f"Veuillez trouver ci-joint la facture {facture.numero} "
        f"pour la saison {facture.saison}–{facture.saison + 1}.\n\n"
        f"Montant total : {facture.total_ht} €\n\n"
        f"Cordialement,\n"
        f"Association Kellermann"
    )
    fname = f"Facture_{facture.numero}_{loge.nom.replace(' ','_')}.pdf"

    try:
        from django.core.mail import EmailMessage as DjEmailMessage
        from temple_project.apps.administration.email_utils import get_email_connection, _load_params
        p = _load_params()
        from_email = (p.email_from if p and p.email_from else settings.DEFAULT_FROM_EMAIL)
        if from_email and '<' not in from_email:
            from_email = f"Kellermann Réservations <{from_email}>"
        conn = get_email_connection()
        cc_list = []
        if p and getattr(p, 'tresorier_email', ''):
            cc_list.append(p.tresorier_email)
        mail = DjEmailMessage(
            subject=sujet, body=corps,
            from_email=from_email, to=[destinataire],
            cc=cc_list,
            connection=conn,
        )
        mail.attach(fname, pdf_bytes, 'application/pdf')
        mail.send()
        cc_info = f" (copie à {p.tresorier_email})" if cc_list else ""
        messages.success(request, f"Facture envoyée à {destinataire}{cc_info}.")
    except Exception as exc:
        messages.error(request, f"Erreur d'envoi : {exc}")

    from django.urls import reverse
    return redirect(reverse('administration:finance_facture_detail', args=[pk]))


# ── Module AG : Schémas de tarification & Décisions d'AG ──────────────────────

def _parse_decimal(val, default=None):
    from decimal import Decimal, InvalidOperation
    try:
        return Decimal(str(val).replace(',', '.'))
    except (InvalidOperation, TypeError, ValueError):
        return default


@staff_required
def ag_decisions_liste(request):
    """Liste toutes les décisions d'AG, triées par saison décroissante."""
    decisions = DecisionAG.objects.select_related('schema', 'cree_par').order_by('-saison', '-date_ag')
    return render(request, 'administration/ag_decisions_liste.html', {
        'decisions': decisions,
        'saison_courante': _annee_saison_courante(),
    })


@staff_required
def ag_decision_form(request, pk=None):
    """Crée ou modifie une décision d'AG + son schéma de tarification inline."""
    from decimal import Decimal as D
    decision = get_object_or_404(DecisionAG, pk=pk) if pk else None

    if request.method == 'POST':
        saison  = int(request.POST.get('saison') or _annee_saison_courante())
        date_ag_raw = request.POST.get('date_ag', '')
        libelle = request.POST.get('libelle_resolution', '').strip()
        notes   = request.POST.get('notes', '').strip()

        from datetime import date as ddate
        try:
            date_ag = ddate.fromisoformat(date_ag_raw)
        except (ValueError, TypeError):
            date_ag = ddate.today()

        schema_pk = request.POST.get('schema_pk')
        if schema_pk:
            schema = get_object_or_404(SchemaTarification, pk=schema_pk)
        else:
            schema = SchemaTarification()

        schema.nom    = request.POST.get('schema_nom', '').strip() or f"AG {date_ag.strftime('%d/%m/%Y')}"
        schema.saison = saison
        schema.mode   = request.POST.get('schema_mode', 'membre')
        schema.statut = 'simule'

        for champ in [
            'tarif_membre_loge', 'tarif_membre_hg',
            'tarif_tenue_lb', 'tarif_tenue_hg',
            'tarif_exc_sans_agapes', 'tarif_exc_avec_agapes',
            'tarif_congres_jour', 'tarif_funebre',
        ]:
            v = _parse_decimal(request.POST.get(champ, '0'), D('0'))
            setattr(schema, champ, v)

        schema.tarif_minimum      = _parse_decimal(request.POST.get('tarif_minimum', ''))
        schema.plafond_hausse_pct = _parse_decimal(request.POST.get('plafond_hausse_pct', ''))
        schema.notes   = request.POST.get('schema_notes', '')
        schema.cree_par = request.user
        schema.save()

        if decision is None:
            decision = DecisionAG()
        decision.saison             = saison
        decision.date_ag            = date_ag
        decision.libelle_resolution = libelle
        decision.notes              = notes
        decision.schema             = schema
        decision.cree_par           = request.user

        for champ, _ in POSTES_BUDGET:
            v = _parse_decimal(request.POST.get(champ, '0'), D('0'))
            setattr(decision, champ, v)

        if 'pv' in request.FILES:
            decision.pv = request.FILES['pv']

        decision.save()
        messages.success(request, f"Décision enregistrée : {decision.libelle_resolution[:60]}")
        from django.urls import reverse as _rev
        return redirect(_rev('administration:ag_decision_detail', args=[decision.pk]))

    params = Parametres.get_instance()
    if decision and decision.schema:
        schema_init = decision.schema
    else:
        schema_init = SchemaTarification(
            saison=_annee_saison_courante(),
            tarif_membre_loge=params.tarif_membre_loge,
            tarif_membre_hg=params.tarif_membre_hg,
            tarif_exc_sans_agapes=params.tarif_exc_sans_agapes,
            tarif_exc_avec_agapes=params.tarif_exc_avec_agapes,
            tarif_congres_jour=params.tarif_congres_jour,
            tarif_funebre=params.tarif_funebre,
        )

    budget_rows = [
        {
            'champ': champ,
            'label': label,
            'valeur': getattr(decision, champ, 0) if decision else 0,
        }
        for champ, label in POSTES_BUDGET
    ]

    return render(request, 'administration/ag_decision_form.html', {
        'decision':        decision,
        'schema':          schema_init,
        'postes':          POSTES_BUDGET,
        'budget_rows':     budget_rows,
        'saison_courante': _annee_saison_courante(),
    })


@staff_required
def ag_decision_detail(request, pk):
    """Affiche le détail d'une décision d'AG avec budget ventilé."""
    decision     = get_object_or_404(DecisionAG.objects.select_related('schema', 'cree_par'), pk=pk)
    params       = Parametres.get_instance()
    schema_actif = params.schema_actif

    budget_rows = [
        {'champ': champ, 'label': label, 'valeur': getattr(decision, champ, 0)}
        for champ, label in POSTES_BUDGET
    ]

    return render(request, 'administration/ag_decision_detail.html', {
        'decision':     decision,
        'postes':       POSTES_BUDGET,
        'budget_rows':  budget_rows,
        'schema_actif': schema_actif,
    })


@staff_required
def ag_decision_voter(request, pk):
    """Passe une décision brouillon à l'état 'votée en AG'."""
    if request.method != 'POST':
        return redirect('administration:ag_decisions_liste')

    decision = get_object_or_404(DecisionAG, pk=pk, statut='brouillon')
    decision.statut = 'votee'
    decision.save(update_fields=['statut', 'modifie_le'])
    if decision.schema:
        decision.schema.statut = 'vote'
        decision.schema.save(update_fields=['statut', 'modifie_le'])
    messages.success(request, "Décision marquée comme votée en AG.")
    from django.urls import reverse as _rev
    return redirect(_rev('administration:ag_decision_detail', args=[pk]))


@staff_required
def ag_activer_schema(request, pk):
    """Active le schéma d'une décision votée dans les Paramètres (applique les tarifs)."""
    if request.method != 'POST':
        return redirect('administration:ag_decisions_liste')

    decision = get_object_or_404(DecisionAG, pk=pk, statut='votee')
    if not decision.schema:
        messages.error(request, "Cette décision n'a pas de schéma de tarification attaché.")
        from django.urls import reverse as _rev
        return redirect(_rev('administration:ag_decision_detail', args=[pk]))

    params = Parametres.get_instance()
    params.schema_actif          = decision.schema
    params.tarif_membre_loge     = decision.schema.tarif_membre_loge
    params.tarif_membre_hg       = decision.schema.tarif_membre_hg
    params.tarif_exc_sans_agapes = decision.schema.tarif_exc_sans_agapes
    params.tarif_exc_avec_agapes = decision.schema.tarif_exc_avec_agapes
    params.tarif_congres_jour    = decision.schema.tarif_congres_jour
    params.tarif_funebre         = decision.schema.tarif_funebre
    if decision.schema.date_effet:
        params.tarif_date_effet = decision.schema.date_effet
    params.save()
    messages.success(
        request,
        f"Schéma « {decision.schema.nom} » activé — tarifs mis à jour dans les Paramètres."
    )
    from django.urls import reverse as _rev
    return redirect(_rev('administration:ag_decision_detail', args=[pk]))


# ── Campagne cotisations ───────────────────────────────────────────────────────

@staff_required
def campagne_cotisations(request):
    """Envoi personnalisé d'emails de campagne cotisations à une sélection de loges."""
    params = Parametres.get_instance()

    if request.method == 'POST':
        pks_selectionnes = [int(x) for x in request.POST.getlist('loge_pks') if x.isdigit()]
        if not pks_selectionnes:
            messages.warning(request, "Aucune loge sélectionnée.")
            return redirect('administration:campagne_cotisations')

        loges = Loge.objects.filter(pk__in=pks_selectionnes, actif=True).order_by('type_loge', 'nom')
        nb_ok = nb_sans_email = nb_token_cree = 0
        tresorier_nom   = params.tresorier_nom   if params else "Le Trésorier"
        tresorier_titre = params.tresorier_titre if params and params.tresorier_titre else "Trésorier"

        # Textes personnalisables depuis le formulaire
        subject_tpl    = request.POST.get('sujet', '').strip() or "[Kellermann] Mise à jour de votre effectif"
        intro_text     = request.POST.get('intro_text', '').strip()
        conclusion_text = request.POST.get('conclusion_text', '').strip()

        # Capture d'écran → data URI (upload manuel) ou captures intégrées
        import base64 as _base64
        capture_html = ''
        capture_file = request.FILES.get('capture_ecran')
        if capture_file:
            mime = capture_file.content_type or 'image/png'
            b64  = _base64.b64encode(capture_file.read()).decode('ascii')
            capture_html = (
                f'<div style="margin:16px 0;text-align:center;">'
                f'<img src="data:{mime};base64,{b64}" alt="Capture portail" '
                f'style="max-width:100%;border:1px solid #E2E8F0;border-radius:4px;">'
                f'</div>'
            )
        else:
            from .campagne_captures import CAPTURES_PORTAIL
            _imgs = [
                f'<img src="{src}" alt="Portail étape" '
                f'style="max-width:100%;border:1px solid #E2E8F0;border-radius:4px;display:block;">'
                for src in CAPTURES_PORTAIL
            ]
            if _imgs:
                capture_html = '<div style="margin:16px 0;">' + '<div style="margin-bottom:8px;">'.join(_imgs) + '</div>'

        for loge in loges:
            email_dest = loge.email_operationnel
            if not email_dest:
                nb_sans_email += 1
                continue

            # Accès portail — créer si absent
            demande = DemandeAccesPortail.objects.filter(
                loge=loge, statut='validee'
            ).order_by('-created_at').first()
            if not demande:
                demande = DemandeAccesPortail.objects.create(
                    loge=loge,
                    nom_venerable=loge.nom_contact_operationnel or loge.nom,
                    email=email_dest,
                    statut='validee',
                )
                nb_token_cree += 1

            portail_url = request.build_absolute_uri(f"/reservations/portail/{demande.token}/")

            # Tarifs lus depuis Parametres (mis à jour lors de l'activation d'un schéma AG)
            t_lb  = float(params.tarif_membre_loge)   if params and params.tarif_membre_loge  else 85.0
            t_hg  = float(params.tarif_membre_hg)     if params and params.tarif_membre_hg    else 22.8
            t_exc = float(params.tarif_exc_sans_agapes) if params and params.tarif_exc_sans_agapes else 100.0
            t_ag  = float(params.tarif_exc_avec_agapes) if params and params.tarif_exc_avec_agapes else 200.0

            # Date AG de la dernière décision votée
            derniere_ag = DecisionAG.objects.filter(statut='votee').order_by('-date_ag').first()
            if derniere_ag:
                ag_date_str = derniere_ag.date_ag.strftime('%-d %B %Y').lower()
                ag_date_str = ag_date_str[0].upper() + ag_date_str[1:]
            elif params and params.tarif_date_effet:
                ag_date_str = params.tarif_date_effet.strftime('%-d %B %Y')
            else:
                ag_date_str = "5 décembre 2026"

            def _fmt(v):
                s = f"{v:.2f}".replace('.', ',')
                return s.rstrip('0').rstrip(',') if ',' in s else s

            if loge.type_loge == 'haut_grade':
                tarif_ligne  = f"{_fmt(t_hg)} € par membre (hauts grades)"
                tarif_detail = "Ce tarif correspond approximativement à 10 occupations sur la saison."
                type_label   = "du haut grade"
            else:
                tarif_ligne  = f"{_fmt(t_lb)} € par membre (loges bleues)"
                tarif_detail = "Ce tarif correspond approximativement à 20 occupations sur la saison."
                type_label   = "de la loge"

            salutation = f"Mon T:.C:.F:., ma T:.C:.S:., représentant(e) {type_label} {loge.nom},"

            # Intro par défaut si non remplie
            if not intro_text:
                intro_text = (
                    "Nous vous remercions de bien vouloir mettre à jour l’effectif de votre atelier "
                    "avant le 31 décembre 2026. Cette information nous permettra d’établir votre "
                    "cotisation annuelle pour la saison en cours.\n\n"
                    "Profitez-en pour vérifier et compléter les informations de votre loge depuis "
                    "la section « Informations de la loge » de votre espace portail :\n"
                    "— Le nom, l’email et le téléphone du représentant officiel (Vénérable / Président).\n"
                    "— Le contact réservations : si une autre personne gère les réservations et les "
                    "échanges avec nos temples (secrétaire, F:. ou S:. délégué(e)...), vous pouvez "
                    "désormais renseigner ses coordonnées séparément. C’est à cette adresse que nous "
                    "ferons parvenir les liens portail et les communications opérationnelles, pour "
                    "simplifier la vie à ceux qui sont moins à l’aise avec l’outil informatique."
                )
            if not conclusion_text:
                conclusion_text = (
                    "Nous comptons sur votre honnêteté et votre sens fraternel pour nous transmettre "
                    "un effectif fidèle à la réalité. Ces cotisations nous permettent collectivement "
                    "de couvrir nos charges de fonctionnement et de maintenir nos temples en bon état "
                    "pour l’ensemble des ateliers."
                )

            intro_html = ''.join(
                f'<p>{para.strip()}</p>' for para in intro_text.split('\n\n') if para.strip()
            )
            conclusion_html = ''.join(
                f'<p style="font-style:italic;color:#374151;font-size:13px;">{para.strip()}</p>'
                for para in conclusion_text.split('\n\n') if para.strip()
            )

            message_txt = (
                f"{salutation}\n\n"
                f"{intro_text}\n\n"
                f"COMMENT METTRE À JOUR VOTRE EFFECTIF ?\n"
                f"{'─' * 40}\n"
                f"1. Connectez-vous à votre espace portail via le lien ci-dessous\n"
                f"2. Rendez-vous dans la section « Ma loge » → « Informations »\n"
                f"3. Renseignez le champ « Effectif total » avec le nombre de membres à jour\n"
                f"4. Cliquez sur « Enregistrer »\n\n"
                f"Votre lien d'accès personnel :\n{portail_url}\n\n"
                f"MOT DE PASSE DU SITE\n"
                f"{'─' * 40}\n"
                f"Le mot de passe d'accès au site est actuellement : KELLERMANN2026\n"
                f"Il reste valable jusqu'au 31 décembre 2026.\n"
                f"Un nouveau mot de passe sera communique par ce meme canal a partir du 1er janvier 2027.\n\n"
                f"{conclusion_text}\n\n"
                f"Fraternellement,\n\n"
                f"Le conseil d'administration\n"
                f"Association des utilisateurs Kellermann\n"
                f"Pour tout contact : utilisez l'onglet « Contact » du site.\n\n"
                f"{'─' * 40}\n"
                f"POUR RAPPEL — tarifs votés en AG du {ag_date_str}\n"
                f"  • {tarif_ligne}\n"
                f"  • {tarif_detail}\n"
                f"  • Occupation exceptionnelle sans agapes : {_fmt(t_exc)} € par tenue\n"
                f"  • Occupation exceptionnelle avec agapes : {_fmt(t_ag)} € par tenue\n"
                f"Ces informations nous permettront d'ajuster les tarifs pour les prochaines saisons.\n"
            )

            message_html = (
                '<div style="font-family:Arial,Helvetica,sans-serif;max-width:620px;margin:0 auto;color:#1a1a2e;">'
                '<div style="background:#0F2137;padding:20px 28px;border-radius:6px 6px 0 0;">'
                '<h1 style="color:#C8A84B;font-size:18px;margin:0;letter-spacing:.05em;">'
                'Temples François KELLERMANN</h1>'
                '<p style="color:#9CA3AF;font-size:12px;margin:4px 0 0;">'
                'Mise à jour des effectifs — Cotisations 2026-2027</p>'
                '</div>'
                '<div style="background:#ffffff;padding:28px;border:1px solid #e5e7eb;border-top:none;">'
                f'<p>{salutation}</p>'
                + intro_html +
                '<h3 style="color:#0F2137;font-size:14px;border-bottom:2px solid #C8A84B;'
                'padding-bottom:6px;margin-top:24px;">Comment mettre à jour votre effectif&nbsp;?</h3>'
                '<ol style="padding-left:18px;line-height:1.9;">'
                '<li>Connectez-vous à votre espace portail via le lien ci-dessous</li>'
                '<li>Allez dans la section <strong>« Ma loge »</strong> puis <strong>« Informations »</strong></li>'
                '<li>Renseignez le champ <strong>« Effectif total »</strong> avec le nombre de membres à jour</li>'
                '<li>Cliquez sur <strong>« Enregistrer »</strong></li>'
                '</ol>'
                + capture_html +
                '<div style="text-align:center;margin:24px 0;">'
                f'<a href="{portail_url}" style="display:inline-block;background:#0F2137;color:#C8A84B;'
                'text-decoration:none;padding:12px 28px;border-radius:4px;font-weight:bold;font-size:14px;">'
                'Accéder à votre espace portail</a>'
                f'<p style="font-size:11px;color:#9CA3AF;margin:8px 0 0;">{portail_url}</p>'
                '</div>'
                '<div style="background:#FFF8E7;border:1px solid #C8A84B;border-radius:4px;'
                'padding:14px 18px;margin:20px 0;">'
                '<p style="margin:0 0 6px;font-size:12px;font-weight:bold;color:#0F2137;">'
                '🔑 Mot de passe du site</p>'
                '<p style="margin:0;font-size:13px;color:#374151;">'
                'Le mot de passe d\'accès au site est actuellement : '
                '<strong style="font-size:15px;letter-spacing:.05em;">KELLERMANN2026</strong></p>'
                '<p style="margin:6px 0 0;font-size:12px;color:#6B7280;">'
                'Il reste valable jusqu\'au <strong>31 décembre 2026</strong>. '
                'Un nouveau mot de passe vous sera communiqué par ce même canal à partir du 1<sup>er</sup> janvier 2027.'
                '</p>'
                '</div>'
                '<div style="border-top:1px solid #E2E8F0;margin-top:24px;padding-top:16px;">'
                + conclusion_html +
                '</div>'
                '<p style="margin-top:20px;">Fraternellement,<br><br>'
                '<strong>Le conseil d\'administration</strong><br>'
                '<span style="color:#6B7280;">Association des utilisateurs Kellermann</span><br>'
                '<span style="font-size:12px;color:#9CA3AF;">Pour tout contact, utilisez l\'onglet '
                '<strong>« Contact »</strong> du site.</span></p>'
                '</div>'
                '<div style="background:#F1F5F9;border:1px solid #e5e7eb;border-top:none;'
                'padding:16px 28px;">'
                '<p style="margin:0 0 6px;font-size:11px;font-weight:bold;color:#374151;'
                'text-transform:uppercase;letter-spacing:.05em;">'
                f'Pour rappel — tarifs votés en AG du {ag_date_str}</p>'
                f'<p style="margin:0;font-size:12px;color:#374151;"><strong>{tarif_ligne}</strong></p>'
                f'<p style="margin:2px 0 4px;font-size:11px;color:#6B7280;">{tarif_detail}</p>'
                f'<p style="margin:4px 0 0;font-size:12px;color:#374151;">'
                f'Occupations exceptionnelles : <strong>{_fmt(t_exc)} € sans agapes</strong> / <strong>{_fmt(t_ag)} € avec agapes</strong></p>'
                '<p style="margin:8px 0 0;font-size:11px;color:#9CA3AF;font-style:italic;">'
                "Ces informations nous permettront d’ajuster les tarifs pour les prochaines saisons.</p>"
                '</div>'
                '<div style="background:#F1F5F9;padding:12px 28px;border-radius:0 0 6px 6px;'
                'text-align:center;font-size:11px;color:#9CA3AF;">'
                'Association François KELLERMANN — 9 bis, rue Devilly — 57070 METZ'
                '</div></div>'
            )

            send_mail_kellermann(
                subject=subject_tpl,
                message=message_txt,
                recipient_list=[email_dest],
                fail_silently=True,
                html_message=message_html,
            )
            from .models import CampagneEnvoi
            CampagneEnvoi.objects.create(
                loge=loge,
                email_dest=email_dest,
                sujet=subject_tpl,
            )
            nb_ok += 1

        log_evenement(
            'campagne_cotisations',
            f"Campagne cotisations envoyée : {nb_ok} email(s), "
            f"{nb_sans_email} sans email, {nb_token_cree} accès portail créé(s)",
            request=request, objet_type='systeme',
        )
        parts = [f"{nb_ok} email(s) envoyé(s)"]
        if nb_token_cree:
            parts.append(f"{nb_token_cree} accès portail créé(s) à la volée")
        if nb_sans_email:
            parts.append(f"{nb_sans_email} loge(s) sans email ignorée(s)")
        messages.success(request, "Campagne envoyée — " + ", ".join(parts) + ".")
        return redirect('administration:campagne_cotisations')

    # ── GET ───────────────────────────────────────────────────────────────────
    loges_bleues = Loge.objects.filter(actif=True, type_loge='loge').order_by('nom')
    hauts_grades = Loge.objects.filter(actif=True, type_loge='haut_grade').order_by('nom')

    tokens_loge_id = set(
        DemandeAccesPortail.objects.filter(statut='validee').values_list('loge_id', flat=True)
    )

    # Captures intégrées pour l'aperçu
    from .campagne_captures import CAPTURES_PORTAIL
    captures_preview = CAPTURES_PORTAIL

    return render(request, 'administration/campagne_cotisations.html', {
        'loges_bleues':    loges_bleues,
        'hauts_grades':    hauts_grades,
        'tokens_loge_id':  tokens_loge_id,
        'params':          params,
        'captures_preview': captures_preview,
    })


# ── Stats campagne cotisations ─────────────────────────────────────────────────

@staff_required
def campagne_cotisations_stats(request):
    """Tableau de suivi : emails envoyés vs effectifs mis à jour + historique."""
    import os, re, unicodedata, warnings
    from .models import CampagneEnvoi
    from temple_project.apps.loges.models import HistoriqueEffectif
    from django.utils import timezone as _tz
    from datetime import timedelta

    loges = Loge.objects.filter(actif=True).order_by('type_loge', 'nom')

    # ── Effectifs N-1 depuis le template trésorier (col J = 2025) ────────────
    def _norm_s(s):
        """Normalise un nom de loge : sans accents, sans (GODF), traits d'union→espaces."""
        s = str(s or '').strip()
        s = re.sub(r'\s*\([^)]+\)\s*$', '', s).strip()   # retire (GODF) etc.
        s = s.replace('-', ' ')                            # trait d'union → espace
        s = re.sub(r'\s+', ' ', s).strip()
        s = ''.join(c for c in unicodedata.normalize('NFD', s)
                    if unicodedata.category(c) != 'Mn')   # supprime diacritiques (è→e)
        return s.lower()

    def _lookup_tmpl(nom, tmpl):
        """Cherche la valeur dans le dict template avec fallback sur préfixe court."""
        k = _norm_s(nom)
        if k in tmpl:
            return tmpl[k]
        # Retire suffixes ordinaux et numériques ("18eme", "30", "04/14"…)
        k2 = re.sub(r'\s+\d+(?:e(?:me)?|eme)?$', '', k).strip()
        k2 = re.sub(r'\s+\d{1,2}(/\d{2})?$', '', k2).strip()
        if k2 and k2 != k:
            if k2 in tmpl:
                return tmpl[k2]
            # Préfixe : cherche la clé template qui commence par k2
            for tk, tv in tmpl.items():
                if tk.startswith(k2):
                    return tv
        return None

    _tmpl_n1: dict = {}  # {nom_norm: effectif_2025}
    try:
        _tmpl_path = os.path.join(
            str(settings.BASE_DIR), 'temple_project', 'fixtures', 'tresorier_base_2026.xlsx')
        if os.path.exists(_tmpl_path):
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                _wb = openpyxl.load_workbook(_tmpl_path, read_only=True, data_only=True)
            _ws = _wb['Synthèse 2026']
            for _r in range(3, 60):
                _nom = _ws.cell(_r, 3).value
                if not _nom:
                    continue
                _v = _ws.cell(_r, 10).value  # col J = effectif 31/12/2025
                try:
                    _tmpl_n1[_norm_s(str(_nom))] = int(_v) if _v not in (None, '') else None
                except (ValueError, TypeError):
                    _tmpl_n1[_norm_s(str(_nom))] = None
    except Exception:
        pass  # template absent ou corrompu : on continue sans N-1

    # Dernier envoi par loge
    derniers_envois = {}
    for envoi in CampagneEnvoi.objects.select_related('loge').order_by('-date_envoi'):
        if envoi.loge_id not in derniers_envois:
            derniers_envois[envoi.loge_id] = envoi

    # Historique effectifs par loge (5 derniers max)
    histo_par_loge: dict = {}
    for h in (HistoriqueEffectif.objects
              .select_related('loge')
              .order_by('loge_id', '-enregistre_le')):
        lst = histo_par_loge.setdefault(h.loge_id, [])
        if len(lst) < 5:
            lst.append(h)

    # ── Mises à jour récentes (7 derniers jours) ─────────────────────────────
    seuil_semaine = _tz.now() - timedelta(days=7)
    recentes = []
    for loge in loges.filter(date_maj_effectif__gte=seuil_semaine).order_by('-date_maj_effectif'):
        hist = histo_par_loge.get(loge.pk, [])
        apres_hist = hist[0].effectif_total if hist else loge.effectif_total
        # avant : HistoriqueEffectif si ≥2 entrées, sinon N-1 du template 2025
        if len(hist) >= 2:
            avant = hist[1].effectif_total
        else:
            avant = _lookup_tmpl(loge.nom, _tmpl_n1)
        delta = (apres_hist - avant) if (avant is not None and apres_hist is not None) else None
        recentes.append({
            'loge': loge,
            'avant': avant,
            'apres': apres_hist,
            'delta': delta,
            'date': loge.date_maj_effectif,
        })

    # Totaux LB / HG pour résumé
    total_effectif_lb = sum(l.effectif_total for l in loges if l.type_loge == 'loge')
    total_effectif_hg = sum(l.effectif_total for l in loges if l.type_loge == 'haut_grade')

    rows = []
    nb_envoye = nb_maj = 0
    for loge in loges:
        dernier = derniers_envois.get(loge.pk)
        maj_ok = False
        if dernier and loge.date_maj_effectif and loge.date_maj_effectif >= dernier.date_envoi:
            maj_ok = True
        if dernier:
            nb_envoye += 1
        if maj_ok:
            nb_maj += 1

        historique = histo_par_loge.get(loge.pk, [])
        tendance = None
        if len(historique) >= 2:
            tendance = historique[0].effectif_total - historique[1].effectif_total
        elif len(historique) == 1:
            n1 = _lookup_tmpl(loge.nom, _tmpl_n1)
            if n1 is not None:
                tendance = historique[0].effectif_total - n1

        rows.append({
            'loge': loge,
            'dernier_envoi': dernier,
            'effectif': loge.effectif_total,
            'date_maj_effectif': loge.date_maj_effectif,
            'maj_ok': maj_ok,
            'historique': historique,
            'tendance': tendance,
        })

    return render(request, 'administration/campagne_cotisations_stats.html', {
        'rows': rows,
        'nb_envoye': nb_envoye,
        'nb_maj': nb_maj,
        'nb_total': loges.count(),
        'total_effectif_lb': total_effectif_lb,
        'total_effectif_hg': total_effectif_hg,
        'recentes': recentes,
    })


# ── Messagerie libre ───────────────────────────────────────────────────────────

DEFAULT_SUJET_MDP   = "[Kellermann] Nouveau mot de passe d'accès au site — 2027"
DEFAULT_MESSAGE_MDP = (
    "Comme annoncé, le mot de passe d'accès au site des Temples Kellermann "
    "a été renouvelé à compter du 1ᵉʳ janvier 2027.\n\n"
    "Le nouveau mot de passe est :\n\n"
    "[NOUVEAU_MDP]\n\n"
    "Ce mot de passe est commun à l'ensemble des ateliers. Conservez-le "
    "précieusement et ne le diffusez qu'aux personnes habilitées au sein "
    "de votre atelier.\n\n"
    "Pour accéder au site : kellermanadmin.eu.pythonanywhere.com\n\n"
    "En cas de difficulté, utilisez l'onglet « Contact » du site."
)


@staff_required
def campagne_message_libre(request):
    """Envoi d'un message libre à une sélection de loges (ex. nouveau mot de passe)."""
    from .models import CampagneEnvoi

    if request.method == 'POST':
        pks_selectionnes = [int(x) for x in request.POST.getlist('loge_pks') if x.isdigit()]
        if not pks_selectionnes:
            messages.warning(request, "Aucune loge sélectionnée.")
            return redirect('administration:campagne_message_libre')

        loges        = Loge.objects.filter(pk__in=pks_selectionnes, actif=True).order_by('type_loge', 'nom')
        sujet        = request.POST.get('sujet', '').strip() or DEFAULT_SUJET_MDP
        corps        = request.POST.get('corps', '').strip() or DEFAULT_MESSAGE_MDP
        incl_portail = 'inclure_portail' in request.POST
        nb_ok = nb_sans_email = nb_token_cree = 0

        for loge in loges:
            email_dest = loge.email_operationnel
            if not email_dest:
                nb_sans_email += 1
                continue

            nom_dest = loge.nom_contact_operationnel or loge.nom

            # Lien portail si demandé
            portail_bloc_txt  = ''
            portail_bloc_html = ''
            if incl_portail:
                demande = DemandeAccesPortail.objects.filter(
                    loge=loge, statut='validee'
                ).order_by('-created_at').first()
                if not demande:
                    demande = DemandeAccesPortail.objects.create(
                        loge=loge,
                        nom_venerable=loge.nom_contact_operationnel or loge.nom,
                        email=email_dest,
                        statut='validee',
                    )
                    nb_token_cree += 1
                portail_url = request.build_absolute_uri(f"/reservations/portail/{demande.token}/")
                portail_bloc_txt = (
                    f"\n\nVotre lien d'accès personnel au portail :\n{portail_url}"
                )
                portail_bloc_html = (
                    '<div style="text-align:center;margin:20px 0;">'
                    f'<a href="{portail_url}" style="display:inline-block;background:#0F2137;'
                    'color:#C8A84B;text-decoration:none;padding:11px 24px;border-radius:4px;'
                    'font-weight:bold;font-size:13px;">Accéder à votre espace portail</a>'
                    f'<p style="font-size:11px;color:#9CA3AF;margin:6px 0 0;">{portail_url}</p>'
                    '</div>'
                )

            corps_html = ''.join(
                f'<p style="margin:0 0 10px;">{para.strip()}</p>'
                for para in corps.split('\n\n') if para.strip()
            )

            message_txt = (
                f"Mon T:.C:.F:., ma T:.C:.S:.,\n\n"
                f"{corps}"
                f"{portail_bloc_txt}\n\n"
                f"Fraternellement,\n\n"
                f"Le conseil d'administration\n"
                f"Association des utilisateurs Kellermann\n"
                f"Pour tout contact : utilisez l'onglet « Contact » du site.\n"
            )

            message_html = (
                '<div style="font-family:Arial,Helvetica,sans-serif;max-width:620px;'
                'margin:0 auto;color:#1a1a2e;">'
                '<div style="background:#0F2137;padding:20px 28px;border-radius:6px 6px 0 0;">'
                '<h1 style="color:#C8A84B;font-size:18px;margin:0;letter-spacing:.05em;">'
                'Temples François KELLERMANN</h1>'
                f'<p style="color:#9CA3AF;font-size:12px;margin:4px 0 0;">{sujet}</p>'
                '</div>'
                '<div style="background:#ffffff;padding:28px;border:1px solid #e5e7eb;border-top:none;">'
                '<p>Mon T:.C:.F:., ma T:.C:.S:.,</p>'
                + corps_html
                + portail_bloc_html
                + '<p style="margin-top:24px;">Fraternellement,<br><br>'
                '<strong>Le conseil d\'administration</strong><br>'
                '<span style="color:#6B7280;">Association des utilisateurs Kellermann</span><br>'
                '<span style="font-size:12px;color:#9CA3AF;">Pour tout contact, utilisez '
                'l\'onglet <strong>« Contact »</strong> du site.</span></p>'
                '</div>'
                '<div style="background:#F1F5F9;padding:12px 28px;border-radius:0 0 6px 6px;'
                'text-align:center;font-size:11px;color:#9CA3AF;border:1px solid #e5e7eb;border-top:none;">'
                'Association François KELLERMANN — 9 bis, rue Devilly — 57070 METZ'
                '</div></div>'
            )

            send_mail_kellermann(
                subject=sujet,
                message=message_txt,
                recipient_list=[email_dest],
                fail_silently=True,
                html_message=message_html,
            )
            CampagneEnvoi.objects.create(loge=loge, email_dest=email_dest, sujet=sujet)
            nb_ok += 1

        log_evenement(
            'campagne_message_libre',
            f"Message libre envoyé : {nb_ok} email(s), {nb_sans_email} sans email, "
            f"{nb_token_cree} accès portail créé(s) — sujet : {sujet[:60]}",
            request=request, objet_type='systeme',
        )
        parts = [f"{nb_ok} email(s) envoyé(s)"]
        if nb_token_cree:
            parts.append(f"{nb_token_cree} accès portail créé(s)")
        if nb_sans_email:
            parts.append(f"{nb_sans_email} sans email ignorée(s)")
        messages.success(request, "Message envoyé — " + ", ".join(parts) + ".")
        return redirect('administration:campagne_message_libre')

    # ── GET ───────────────────────────────────────────────────────────────────
    loges_bleues = Loge.objects.filter(actif=True, type_loge='loge').order_by('nom')
    hauts_grades = Loge.objects.filter(actif=True, type_loge='haut_grade').order_by('nom')

    return render(request, 'administration/campagne_message_libre.html', {
        'loges_bleues':      loges_bleues,
        'hauts_grades':      hauts_grades,
        'default_sujet':     DEFAULT_SUJET_MDP,
        'default_corps':     DEFAULT_MESSAGE_MDP,
    })


@staff_required
def campagne_message_libre_stats(request):
    """Derniers envois par loge (tous types de messages libres)."""
    from .models import CampagneEnvoi
    loges = Loge.objects.filter(actif=True).order_by('type_loge', 'nom')

    # Regrouper par loge : tous les envois de messagerie libre (exclure campagne cotisations)
    envois_par_loge: dict = {}
    for envoi in (CampagneEnvoi.objects
                  .exclude(sujet__icontains='effectif')
                  .exclude(sujet__icontains='cotisation')
                  .select_related('loge')
                  .order_by('loge_id', '-date_envoi')):
        if envoi.loge_id not in envois_par_loge:
            envois_par_loge[envoi.loge_id] = []
        envois_par_loge[envoi.loge_id].append(envoi)

    rows = []
    for loge in loges:
        envois = envois_par_loge.get(loge.pk, [])
        rows.append({'loge': loge, 'envois': envois[:3], 'nb_envois': len(envois)})

    nb_contacte = sum(1 for r in rows if r['nb_envois'] > 0)
    return render(request, 'administration/campagne_message_libre_stats.html', {
        'rows': rows,
        'nb_contacte': nb_contacte,
        'nb_total': loges.count(),
    })


def effectif_evolution(request):
    """Page d'évolution des effectifs par année, obédience et type de loge."""
    import json, os, warnings, unicodedata, re
    import openpyxl
    from datetime import date as _date
    from django.conf import settings
    from temple_project.apps.loges.models import Loge, HistoriqueEffectif

    def _norm_ev(s):
        s = str(s or '').strip()
        s = re.sub(r'\s*\([^)]+\)\s*$', '', s).strip()
        s = s.replace('-', ' ')
        s = re.sub(r'\s+', ' ', s).strip()
        s = ''.join(c for c in unicodedata.normalize('NFD', s)
                    if unicodedata.category(c) != 'Mn')
        return s.lower()

    loges_qs = Loge.objects.filter(actif=True, membre_association=True).select_related('obedience')
    loge_by_norm = {_norm_ev(l.nom): l for l in loges_qs}

    def _find_loge(nom_str):
        k = _norm_ev(nom_str)
        if k in loge_by_norm:
            return loge_by_norm[k]
        k2 = re.sub(r'\s+\d+(?:eme?)?$', '', k).strip()
        k2 = re.sub(r'\s+\d{1,2}(/\d{2})?$', '', k2).strip()
        if k2 and k2 != k:
            if k2 in loge_by_norm:
                return loge_by_norm[k2]
            for tk, tv in loge_by_norm.items():
                if tk.startswith(k2):
                    return tv
        return None

    ANNEES_TMPL = [2019, 2020, 2021, 2022, 2023, 2024, 2025]
    COL_ANNEE   = {annee: 4 + i for i, annee in enumerate(ANNEES_TMPL)}

    tmpl_data = {}  # loge_pk → {annee: effectif}
    template_path = os.path.join(
        str(settings.BASE_DIR), 'temple_project', 'fixtures', 'tresorier_base_2026.xlsx'
    )
    if os.path.exists(template_path):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                _wb = openpyxl.load_workbook(template_path, data_only=True)
            _ws = _wb['Synthèse 2026']
            for r in range(3, 53):
                nom_v = _ws.cell(r, 3).value
                if not nom_v:
                    continue
                loge_obj = _find_loge(str(nom_v))
                if not loge_obj:
                    continue
                effs = {}
                for annee, col in COL_ANNEE.items():
                    v = _ws.cell(r, col).value
                    try:
                        effs[annee] = int(v)
                    except (ValueError, TypeError):
                        pass
                tmpl_data[loge_obj.pk] = effs
        except Exception:
            pass

    # HistoriqueEffectif → {loge_pk: {saison: effectif}} (dernière valeur par saison)
    histo_data = {}
    for h in HistoriqueEffectif.objects.select_related('loge').order_by('enregistre_le'):
        if not h.loge or not h.loge.membre_association:
            continue
        m, y = h.enregistre_le.month, h.enregistre_le.year
        saison = y if m >= 9 else y - 1
        histo_data.setdefault(h.loge_id, {})[saison] = h.effectif_total

    today = _date.today()
    saison_actuelle = today.year if today.month >= 9 else today.year - 1

    all_annees_set = set(ANNEES_TMPL) | {saison_actuelle}
    loge_data = []
    for loge in loges_qs:
        tmpl = tmpl_data.get(loge.pk, {})
        histo = histo_data.get(loge.pk, {})
        annees = {}
        for a in ANNEES_TMPL:
            if a in tmpl:
                annees[str(a)] = tmpl[a]
        for saison, eff in histo.items():
            if saison > 2025:
                annees[str(saison)] = eff
                all_annees_set.add(saison)
        if str(saison_actuelle) not in annees:
            if loge.effectif_total:
                annees[str(saison_actuelle)] = loge.effectif_total
        if any(annees.values()):
            loge_data.append({
                'nom': loge.nom,
                'type': loge.type_loge,
                'type_label': 'Loges Bleues' if loge.type_loge == 'loge' else 'Hauts Grades',
                'obedience': loge.obedience.nom if loge.obedience else 'Autre',
                'annees': annees,
            })

    all_annees = sorted(all_annees_set)
    obediences = sorted({d['obedience'] for d in loge_data})

    return render(request, 'administration/effectif_evolution.html', {
        'loge_data_json': json.dumps(loge_data, ensure_ascii=False),
        'annees_json':    json.dumps(all_annees),
        'obediences':     obediences,
        'nb_loges':       len(loge_data),
        'saison_actuelle': saison_actuelle,
    })
