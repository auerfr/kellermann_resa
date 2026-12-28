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

Téléphone(s) utilisé(s) : iPhone 12 et Chrome sur PC (Gaétan) ; Android : pas encore testé.

Première passe : Gaétan, 27/12/2026 (K-TEST-0002 à 0007) ; tests administrateur : François-Régis, 27/12/2026.
Une nouvelle version a été déployée le 27/12/2026 au soir : les lignes marquées **à refaire**, **à vérifier** ou **à faire** restent à tester.

## Checklist

### A. Accès et page publique

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| A1 | Sur la page d'accueil du site, cherchez un lien « Signaler un problème ». | **Absent** tant qu'on est en mode test. | OK (Gaétan) : aucun lien sur l'accueil |
| A2 | Ouvrez `…/signalement/` **sans** le lien de test. | « Module en cours de mise en place », pas de formulaire. | OK (Gaétan, PC non connecté). « /signalement » sans « / » final menait à la connexion : corrigé le 27/12 au soir, à revérifier |
| A3 | Scannez le **QR code de TEST** avec l'appareil photo de l'iPhone, puis d'un Android. | La page s'ouvre avec le formulaire et un bandeau orange **MODE TEST**. | OK sur iPhone 12 et Android (Pixel 9a) (Gaétan) |
| A4 | Lisez le haut de la page. | Bandeau rouge d'urgence (18 / 112 / président) bien visible. | Numéros cliquables OK (Gaétan, 3ᵉ recette), mais l'ancien texte restait affiché sur le site : à remplacer dans Paramètres. **À vérifier** |
| A5 | Tenez le téléphone d'une main et remplissez le formulaire avec le pouce. | Tout est lisible et cliquable sans zoomer. | OK (Gaétan, iPhone 12) |

### B. Formulaire et photos

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| B1 | Touchez « Photos » : **prenez une photo** avec l'appareil photo. | Le téléphone propose « Prendre une photo » **et** « Photothèque / Galerie ». La vignette apparaît. | OK (Gaétan, iPhone 12) |
| B2 | Ajoutez une 2ᵉ photo **choisie dans la galerie**. | Vignette ajoutée. | OK (Gaétan, iPhone 12) |
| B3 | Choisissez **6 photos d'un coup**, retirez-en une pendant qu'elle affiche « préparation… », puis rajoutez-en une. | Message « 3 photos maximum … » ; une photo retirée ne réapparaît jamais ; 3 vignettes au final. | OK (Gaétan, iPhone, 2ᵉ recette) : 4 photos, une retirée aussitôt puis une autre ajoutée, la photo retirée n'est pas revenue |
| B3 bis | (Android) Touchez « 📷 Prendre une photo », photographiez, puis ajoutez 2 photos avec « 🖼️ Choisir dans la galerie ». | L'appareil photo s'ouvre directement ; 3 vignettes ; les deux boutons se grisent une fois le maximum atteint. | Galerie seule sur Pixel 9a avec l'ancien bouton (Gaétan) ; bouton appareil photo ajouté le 28/12 : **à faire** |
| B4 | Supprimez une vignette avec la croix rouge, puis rajoutez-en une. | La photo disparaît, on peut en remettre une. | OK (Gaétan, iPhone 12) |
| B5 | Laissez le **Sujet vide** et touchez « Envoyer ». | Le téléphone signale le champ manquant ; **rien n'est envoyé** ; le texte déjà saisi **et les photos** sont toujours là. | OK (Gaétan, iPhone 12). Souhait : revenir automatiquement sur le Sujet → voir B8 bis |
| B6 | Mettez une description de moins de 10 caractères et envoyez. | Même chose : refus clair, rien n'est perdu. | OK (Gaétan, iPhone 12) |
| B7 | Sous « Description », vérifiez l'encadré bleu 🎤, puis **dictez** une phrase avec le micro du clavier. | Encadré bleu 🎤 « Pas envie d'écrire ? … le micro de votre clavier, et parlez. » La dictée du clavier fonctionne. | Dictée OK (Gaétan, K-TEST-0003). Encadré 🎤 ajouté ensuite : **à vérifier** |
| B8 | Touchez une zone (« 1er étage »), puis choisissez un lieu dans la liste (si elle n'est pas vide) ; recommencez avec « Autre / je ne sais pas » et un lieu en texte libre. | La liste ne montre que les lieux de la zone ; le champ texte devient « Précision » quand un lieu est choisi ; la fiche affiche « zone — lieu — précision ». | OK (Gaétan, iPhone, 2ᵉ recette) : zone puis lieu |
| B8 bis | Laissez le **Sujet vide** et touchez « Envoyer ». | La page revient sur le champ Sujet, avec un message dessous. | OK (Gaétan, iPhone, 2ᵉ recette) : retour sur le champ Sujet ; idem avec la description vide |
| B9 | Remplissez correctement, avec **3 photos**, en **4G** (Wi-Fi coupé), et chronométrez l'envoi. | Envoi en **moins de 10 s**. | OK (Gaétan, iPhone, 2ᵉ recette) : 3 photos en 4G avec une seule barre de réseau, environ 10 s ; progression puis « Enregistrement… » fluides |
| B10 | Regardez l'écran de confirmation. | « Merci, votre signalement n° **K-TEST-NNNN** a bien été enregistré. » + bouton « Faire un autre signalement ». | OK (Gaétan, iPhone 12) |
| B11 | Déposez un signalement **en laissant votre mail** (pour tester le mail de clôture), et un autre **sans aucune coordonnée**. | Les deux sont acceptés. | OK (Gaétan) : avec mail K-TEST-0003, 0004, 0005 ; sans coordonnées K-TEST-0002 |
| B12 | Touchez une pastille de sujet (« Éclairage »), complétez le sujet, puis touchez une autre pastille. | Le sujet se remplit (sans écraser un sujet déjà tapé) ; le curseur reste dans Sujet, juste après le texte, pour le compléter. | OK (Gaétan, Chrome PC et Android, 3ᵉ recette). Détail corrigé le 28/12 : seule la pastille qui a rempli le sujet apparaît sélectionnée |
| B13 | Commencez un signalement, fermez la page, rouvrez le lien. | La saisie revient avec « Votre saisie précédente a été restaurée » ; « Tout effacer » vide le formulaire. Après un envoi réussi, plus rien n'est restauré. | **À faire** |
| B14 | Cochez « Mémoriser mes coordonnées sur ce téléphone », envoyez, puis rouvrez le formulaire ; décochez ensuite. | Coordonnées préremplies au retour ; plus rien une fois décoché. | **À faire** |

### C. Mails et back-office

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| C1 | Vérifiez la boîte des adresses de recette après un dépôt. | Mail `[TEST] [Kellermann] Nouveau signalement …` avec n°, sujet, lieu, début de description, nombre de photos et lien ; 1ʳᵉ ligne « Destinataire réel en production : … » (seulement les membres cochés « Reçoit les nouveaux signalements »). | OK (Gaétan) : mails reçus pour K-TEST-0002 à 0007, contenu conforme |
| C2 | Touchez le lien du mail **sans être connecté**. | Page de connexion, puis **ouverture directe de la fiche** après connexion. | OK (Gaétan, navigation privée) |
| C3 | Dans la fiche, ouvrez une photo, puis touchez-la. | Elle s'affiche en grand **dans la page**, dans le bon sens ; un toucher (ou la croix) la referme. | OK (Gaétan, iPhone et Chrome PC, 2ᵉ recette) |
| C3 bis | Dans la fiche, changez le statut puis l'assigné dans les listes. | Enregistré dès le choix, sans bouton. | OK (Gaétan, iPhone et Chrome PC, 2ᵉ recette) ; OK (François-Régis) |
| C4 | Téléchargez la photo et regardez ses informations (iPhone : « Infos » ; Android : « Détails »). | **Aucune position GPS** ni informations de l'appareil. | OK (Gaétan, iPhone 12) : ni lieu ni appareil, 1200 × 1600 px, 221 Ko |
| C5 | Copiez l'adresse d'une photo, ouvrez-la dans une **fenêtre de navigation privée**. | Pas de photo : redirection vers la connexion. | OK (Gaétan, PC non connecté) |
| C6 | Ajoutez un **commentaire**. | Il apparaît dans l'historique avec **votre nom (fonction)** et l'heure ; **aucun mail** n'est envoyé. | OK (Gaétan, K-TEST-0002) |
| C7 | Changez le statut en « En attente », puis « En cours ». | Historique mis à jour, aucun mail. | OK (Gaétan) : K-TEST-0002 et 0004, aucun mail |
| C8 | Touchez **« M'assigner »**. | Vous êtes assigné, **aucun mail**. | OK (Gaétan) : K-TEST-0002, 0003, 0004, aucun mail |
| C9 | **Assignez le signalement à l'autre testeur.** | Il reçoit (via les adresses de recette) un mail `[TEST] … assigné` indiquant qui l'a assigné. | OK : mail « assigné » de K-TEST-0007 envoyé à 17 h 30 et reçu par François-Régis ; non reçu par Gaétan → filtré par sa messagerie, pas par le site. Les échecs d'envoi sont désormais affichés et journalisés |
| C10 | **Fermez le signalement sans message.** | Impossible : le message de clôture est obligatoire. | OK (Gaétan) |
| C11 | Ajoutez d'abord un commentaire « INTERNE-NE-PAS-ENVOYER », puis **fermez avec un message**. | Mail de clôture (via les adresses de recette) avec **uniquement** le message de clôture : le commentaire interne n'y figure **pas**. | OK (Gaétan, K-TEST-0010) : le mail de clôture ne contient pas le commentaire « INTERNE-NE-PAS-ENVOYER » |
| C12 | Fermez le signalement déposé **sans mail**. | Fermeture OK, aucun mail. | OK (Gaétan, K-TEST-0002) : fermeture sans mail du déclarant, aucun mail reçu |
| C13 | **Rouvrez** un signalement fermé. | Statut « En cours », aucun mail, l'ancien message de clôture reste dans l'historique. | OK (François-Régis, K-TEST-0001) |
| C14 | Corrigez le sujet et le lieu (« Corriger le sujet ou le lieu »). | Modifiés, tracés dans l'historique ; la description n'est pas modifiable. | OK (Gaétan) : seuls le sujet, la zone et le lieu sont modifiables, pas la description |
| C15 | Dans la liste : vérifiez que les signalements **fermés n'apparaissent pas** par défaut, puis testez les filtres (statut, « Non assigné », « Moi ») et la recherche (un mot de la description). | Filtres et recherche corrects ; compteur d'ouverts affiché. | OK (Gaétan, 3ᵉ recette) : « fuite d'eau » trouve K-TEST-0008, « étage » et « etage lafayette », « gaetan » trouve « Gaétan » |
| C16 | Sur téléphone, parcourez la liste et une fiche. | Utilisable sans zoomer. | OK (Gaétan, iPhone 12) |
| C17 | (Membre, iPhone) Depuis la liste, Partager → « Sur l'écran d'accueil », puis ouvrez l'icône « Signalements ». | La liste s'ouvre en plein écran comme une application (se reconnecter une fois si demandé). | **À faire** |

### D. Comptes et profils

| # | Action à faire | Résultat attendu | OK / KO / remarque |
|---|---|---|---|
| D1 | Ouvrez le mail d'invitation et touchez « Définir mon mot de passe ». | Page de choix du mot de passe ; connexion possible ensuite avec votre adresse mail. | OK (Gaétan et François-Régis) |
| D2 | Déconnectez-vous, utilisez « Mot de passe oublié ». | Mail reçu **directement** (pas de `[TEST]`), lien valable 7 jours. | OK (Gaétan) : reçu directement, sans [TEST] |
| D3 | Fermez le navigateur, revenez le lendemain. | Toujours connecté sur ce téléphone. | OK (Gaétan) : toujours connecté le lendemain |
| D4 | Avec un **compte membre**, ouvrez `/ca/signalements/parametres/`. | « Accès refusé ». | OK (Gaétan) : 403 « Accès refusé » |
| D5 | Avec le **compte administrateur**, ouvrez une fiche. | Consultation possible, mais **aucun bouton de traitement** (commenter, assigner, fermer). | OK (François-Régis) : consultation seule, aucun bouton de traitement |
| D6 | (Administrateur) Dans « Membres », décochez « Actif » pour un membre de test, puis essayez de vous connecter avec lui. | Connexion refusée ; il n'apparaît plus dans la liste d'assignation ; son nom reste dans l'historique. Recochez ensuite. | OK (François-Régis) |
| D7 | (Administrateur) Dans une fiche de test, « Supprimer ce signalement… », tapez un mauvais numéro, puis le bon. | Mauvais numéro : rien n'est supprimé. Bon numéro : signalement, photos et historique supprimés. Un membre du CA ne voit pas le bouton. | OK (François-Régis) |
| D8 | (Membre ou administrateur) Page « Lieux » : ajoutez un lieu ; depuis une fiche au lieu saisi librement, « l'ajouter » à la liste. | Le lieu apparaît ensuite dans la liste de la page de dépôt. | OK (François-Régis) |
| D9 | (Administrateur) Page « Membres » → « Ajouter un membre » avec une adresse de test, invitation cochée ; puis avec l'adresse d'un compte existant. | Membre créé et invitation reçue ; adresse déjà utilisée : refus avec explication, rien n'est créé. | **À faire** |
| D10 | (Administrateur, sur PC) Dans la liste, cochez deux signalements de test, « Supprimer la sélection… », tapez d'abord un mauvais mot, puis `SUPPRIMER`. | Page de confirmation listant les signalements ; mauvais mot : rien n'est supprimé ; `SUPPRIMER` : les deux disparaissent. Les membres non administrateurs ne voient pas les cases. | **À faire** |
| D11 | (Administrateur) Page « Membres » : changez l'adresse d'un membre de test, puis connectez-vous avec la nouvelle adresse et le même mot de passe. | Adresse et identifiant changés, mot de passe inchangé ; une adresse déjà utilisée par un autre compte est refusée. | **À faire** |

### E. Points vérifiés par les tests automatiques (rien à faire sur téléphone)

- Anonymisation : un signalement fermé depuis plus de 6 mois perd les coordonnées du déclarant après la
  tâche quotidienne (`anonymiser_signalements`). Contrôle possible sur PythonAnywhere :
  `python manage.py anonymiser_signalements --dry-run`.
- Limite de 5 envois par heure depuis une même connexion, champ anti-robot invisible.

## Remarques générales

Retours de la première passe (Gaétan, 27/12/2026) et suites données :

| Retour | Suite |
|---|---|
| « Ça fonctionne bien. » | — |
| Envoi de 3 photos en 4G : environ 20 s (B9) | Photos allégées (1280 px), barre de progression, durée serveur journalisée au-delà de 5 s. À refaire. |
| Mail « assigné » de K-TEST-0007 non reçu (C9) | Envoyé et reçu par François-Régis : filtré par la messagerie de Gaétan. Les échecs d'envoi sont désormais affichés et journalisés. |
| Anciennes photos réapparues une fois (B3) | Cause probable corrigée (photo retirée pendant sa préparation). À refaire. |
| Statut et assigné à enregistrer dès le choix | Fait (C3 bis). |
| Revenir sur le champ Sujet quand il est vide | Fait (B8 bis). |
| Photo ouverte dans un nouvel onglet, sans retour | Affichage dans la page (C3). |
| Sujet et lieu en double sur K-TEST-0002 | Pas reproduit ; le site ne peut pas dupliquer un texte : probablement la dictée ou la saisie prédictive de l'iPhone. À surveiller. |

Retours de la deuxième passe (Gaétan, 28/12/2026) et suites données :

| Retour | Suite |
|---|---|
| « Nettement mieux. » 4G : 3 photos en une dizaine de secondes avec une seule barre (B9) | — |
| Bandeau d'urgence à reformuler, numéros à appeler d'un toucher (A4) | Texte proposé par Gaétan repris ; 112, 18 et téléphone du président cliquables. Le numéro du président se saisit dans Paramètres (il n'est pas inscrit dans le code). |
| Pastilles de sujet : le curseur partait aussitôt dans la Description (B12) | Le curseur reste dans Sujet, juste après le texte inséré. |
| Icône micro trompeuse sous Description | Encadré et icône retirés ; reste une astuce discrète sous le champ. |
| Recherche : apostrophe courbe, accents, zone (C15) | Recherche sans accents ni casse, apostrophes unifiées, zone incluse, plusieurs mots possibles. |
| Mail « assigné » de K-TEST-0007 | Fausse alerte : bien reçu (boîte de réception de Gaétan). |

Retours de la troisième passe (Gaétan, Chrome PC et Android Pixel 9a, 28/12/2026) et suites données :

| Retour | Suite |
|---|---|
| Android : dépôt complet en 4G avec 3 photos en environ 5 s ; photo retirée qui ne revient pas | — |
| Site en mode DEBUG : page d'erreur détaillée sur une fiche supprimée | Réglage du serveur (variable DJANGO_DEBUG dans le fichier WSGI de PythonAnywhere), à faire avant la mise en production. |
| Android 14+ : le bouton photos ne propose que la galerie | Bouton « Prendre une photo » ajouté (appareil photo direct), à côté de « Choisir dans la galerie » (B3 bis). |
| Bandeau : ancien texte toujours affiché | Le texte enregistré dans les paramètres n'a pas été remplacé automatiquement : à remplacer dans Paramètres. |
| Pastilles : la 2ᵉ pastille apparaît sélectionnée sans avoir changé le sujet | Corrigé. |
| Changement de l'adresse de Gaétan | Adresse modifiable dans la page Membres (D11) ; le mot de passe ne change pas. |

Version suivante : sujets en un toucher, brouillon conservé 24 h et coordonnées mémorisables (B12 à B14), ajout d'un membre depuis la page Membres (D9), affichage mobile retravaillé (liste en cartes, historique replié, bouton d'envoi toujours visible, icône d'écran d'accueil C17).

Ajouts de la version du 27/12 au soir : choix zone / lieu et page « Lieux » (B8, D8), suppression par un administrateur (D7), encadré de dictée (B7).

