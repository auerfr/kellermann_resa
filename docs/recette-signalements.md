# Recette du module « Signalements » (mode TEST)

> Le module est déployé mais **invisible du public** : sans le lien de test, `/signalement/`
> affiche « Module en cours de mise en place ». Tout ce qui est créé pendant la recette porte
> un numéro `K-TEST-NNNN` et sera **supprimé** au passage en production.

## Lien et comptes

- **Lien de test (page publique) :** `https://kellermanadmin.eu.pythonanywhere.com/signalement/?recette=<JETON_RECETTE>`
  (le jeton est affiché dans `/ca/signalements/parametres/`, avec le QR code de TEST).
- **Back-office (suivi) :** `https://kellermanadmin.eu.pythonanywhere.com/ca/signalements/`
  — connexion avec **votre compte de membre du CA** (identifiant = votre adresse mail, mot de passe
  défini via le lien reçu par mail).
- **Pages de gestion** (paramètres, membres, QR codes) : réservées aux comptes **administrateur**
  existants du site (`/auth/admin/`). Un compte membre du CA y reçoit « Accès refusé » : c'est voulu.
- En mode test, les mails « nouveau signalement », « assignation » et « clôture » ne partent pas à leur
  vrai destinataire : ils arrivent aux **adresses de recette** (objet préfixé `[TEST]`, avec en première
  ligne « Destinataire réel en production : … »). Les mails d'invitation et de mot de passe, eux,
  arrivent directement à la personne.

## Mode d'emploi

Pour chaque ligne : faites l'action, puis notez **OK**, **KO** ou une remarque.
Indiquez le téléphone utilisé (modèle, iPhone / Android, navigateur).

Téléphone(s) utilisé(s) : ……………………………………………

## Checklist

### A. Accès et page publique

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| A1 | Sur la page d'accueil du site, cherchez un lien « Signaler un problème ». | **Absent** tant qu'on est en mode test. | |
| A2 | Ouvrez `…/signalement/` **sans** le lien de test. | « Module en cours de mise en place », pas de formulaire. | |
| A3 | Scannez le **QR code de TEST** avec l'appareil photo de l'iPhone, puis d'un Android. | La page s'ouvre avec le formulaire et un bandeau orange **MODE TEST**. | |
| A4 | Lisez le haut de la page. | Bandeau rouge d'urgence (18 / 112 / président) bien visible. | |
| A5 | Tenez le téléphone d'une main et remplissez le formulaire avec le pouce. | Tout est lisible et cliquable sans zoomer. | |

### B. Formulaire et photos

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| B1 | Touchez « Photos » : **prenez une photo** avec l'appareil photo. | Le téléphone propose « Prendre une photo » **et** « Photothèque / Galerie ». La vignette apparaît. | |
| B2 | Ajoutez une 2ᵉ photo **choisie dans la galerie**. | Vignette ajoutée. | |
| B3 | Choisissez **6 photos d'un coup**, retirez-en une pendant qu'elle affiche « préparation… », puis rajoutez-en une. | Message « 3 photos maximum … » ; une photo retirée ne réapparaît jamais ; 3 vignettes au final. | |
| B4 | Supprimez une vignette avec la croix rouge, puis rajoutez-en une. | La photo disparaît, on peut en remettre une. | |
| B5 | Laissez le **Sujet vide** et touchez « Envoyer ». | Le téléphone signale le champ manquant ; **rien n'est envoyé** ; le texte déjà saisi **et les photos** sont toujours là. | |
| B6 | Mettez une description de moins de 10 caractères et envoyez. | Même chose : refus clair, rien n'est perdu. | |
| B7 | Sous « Description », vérifiez la ligne d'astuce, puis **dictez** une phrase avec le micro du clavier. | « Astuce : vous pouvez dicter avec le micro de votre clavier. » La dictée du clavier fonctionne. | |
| B8 | Touchez une zone (« 1er étage »), puis choisissez un lieu dans la liste (si elle n'est pas vide) ; recommencez avec « Autre / je ne sais pas » et un lieu en texte libre. | La liste ne montre que les lieux de la zone ; le champ texte devient « Précision » quand un lieu est choisi ; la fiche affiche « zone — lieu — précision ». | |
| B8 bis | Laissez le **Sujet vide** et touchez « Envoyer ». | La page revient sur le champ Sujet, avec un message dessous. | |
| B9 | Remplissez correctement, avec **3 photos**, en **4G** (Wi-Fi coupé), et chronométrez l'envoi. | Envoi en **moins de 10 s**. | Durée : …… s |
| B10 | Regardez l'écran de confirmation. | « Merci, votre signalement n° **K-TEST-NNNN** a bien été enregistré. » + bouton « Faire un autre signalement ». | |
| B11 | Déposez un signalement **en laissant votre mail** (pour tester le mail de clôture), et un autre **sans aucune coordonnée**. | Les deux sont acceptés. | |

### C. Mails et back-office

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| C1 | Vérifiez la boîte des adresses de recette après un dépôt. | Mail `[TEST] [Kellermann] Nouveau signalement …` avec n°, sujet, lieu, début de description, nombre de photos et lien ; 1ʳᵉ ligne « Destinataire réel en production : … » (seulement les membres cochés « Reçoit les nouveaux signalements »). | |
| C2 | Touchez le lien du mail **sans être connecté**. | Page de connexion, puis **ouverture directe de la fiche** après connexion. | |
| C3 | Dans la fiche, ouvrez une photo, puis touchez-la. | Elle s'affiche en grand **dans la page**, dans le bon sens ; un toucher (ou la croix) la referme. | |
| C3 bis | Dans la fiche, changez le statut puis l'assigné dans les listes. | Enregistré dès le choix, sans bouton. | |
| C4 | Téléchargez la photo et regardez ses informations (iPhone : « Infos » ; Android : « Détails »). | **Aucune position GPS** ni informations de l'appareil. | |
| C5 | Copiez l'adresse d'une photo, ouvrez-la dans une **fenêtre de navigation privée**. | Pas de photo : redirection vers la connexion. | |
| C6 | Ajoutez un **commentaire**. | Il apparaît dans l'historique avec **votre nom (fonction)** et l'heure ; **aucun mail** n'est envoyé. | |
| C7 | Changez le statut en « En attente », puis « En cours ». | Historique mis à jour, aucun mail. | |
| C8 | Touchez **« M'assigner »**. | Vous êtes assigné, **aucun mail**. | |
| C9 | **Assignez le signalement à l'autre testeur.** | Il reçoit (via les adresses de recette) un mail `[TEST] … assigné` indiquant qui l'a assigné. | |
| C10 | **Fermez le signalement sans message.** | Impossible : le message de clôture est obligatoire. | |
| C11 | Ajoutez d'abord un commentaire « INTERNE-NE-PAS-ENVOYER », puis **fermez avec un message**. | Mail de clôture (via les adresses de recette) avec **uniquement** le message de clôture : le commentaire interne n'y figure **pas**. | |
| C12 | Fermez le signalement déposé **sans mail**. | Fermeture OK, aucun mail. | |
| C13 | **Rouvrez** un signalement fermé. | Statut « En cours », aucun mail, l'ancien message de clôture reste dans l'historique. | |
| C14 | Corrigez le sujet et le lieu (« Corriger le sujet ou le lieu »). | Modifiés, tracés dans l'historique ; la description n'est pas modifiable. | |
| C15 | Dans la liste : vérifiez que les signalements **fermés n'apparaissent pas** par défaut, puis testez les filtres (statut, « Non assigné », « Moi ») et la recherche (un mot de la description). | Filtres et recherche corrects ; compteur d'ouverts affiché. | |
| C16 | Sur téléphone, parcourez la liste et une fiche. | Utilisable sans zoomer. | |

### D. Comptes et profils

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| D1 | Ouvrez le mail d'invitation et touchez « Définir mon mot de passe ». | Page de choix du mot de passe ; connexion possible ensuite avec votre adresse mail. | |
| D2 | Déconnectez-vous, utilisez « Mot de passe oublié ». | Mail reçu **directement** (pas de `[TEST]`), lien valable 7 jours. | |
| D3 | Fermez le navigateur, revenez le lendemain. | Toujours connecté sur ce téléphone. | |
| D4 | Avec un **compte membre**, ouvrez `/ca/signalements/parametres/`. | « Accès refusé ». | |
| D5 | Avec le **compte administrateur**, ouvrez une fiche. | Consultation possible, mais **aucun bouton de traitement** (commenter, assigner, fermer). | |
| D6 | (Administrateur) Dans « Membres », décochez « Actif » pour un membre de test, puis essayez de vous connecter avec lui. | Connexion refusée ; il n'apparaît plus dans la liste d'assignation ; son nom reste dans l'historique. Recochez ensuite. | |
| D7 | (Administrateur) Dans une fiche de test, « Supprimer ce signalement… », tapez un mauvais numéro, puis le bon. | Mauvais numéro : rien n'est supprimé. Bon numéro : signalement, photos et historique supprimés. Un membre du CA ne voit pas le bouton. | |
| D8 | (Membre ou administrateur) Page « Lieux » : ajoutez un lieu ; depuis une fiche au lieu saisi librement, « l'ajouter » à la liste. | Le lieu apparaît ensuite dans la liste de la page de dépôt. | |

### E. Points vérifiés par les tests automatiques (rien à faire sur téléphone)

- Anonymisation : un signalement fermé depuis plus de 6 mois perd les coordonnées du déclarant après la
  tâche quotidienne (`anonymiser_signalements`). Contrôle possible sur PythonAnywhere :
  `python manage.py anonymiser_signalements --dry-run`.
- Limite de 5 envois par heure depuis une même connexion, champ anti-robot invisible.

## Remarques générales

……………………………………………………………………………………………………
