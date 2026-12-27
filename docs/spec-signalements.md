# Spécification — Module « Signalements » pour kellermanadmin

Version 1.0 — décembre 2026
Demandeur : Gaétan (CA Association Kellermann)
Destinataire : François-Régis (développeur kellermanadmin)

> Ce document est prévu pour être donné tel quel à un assistant de code. Il est volontairement indépendant du framework : adapter aux conventions existantes de kellermanadmin (modèles, templates, auth, envoi de mails, stockage).

---

## 1. Contexte et objectif

L'association Kellermann gère l'usage des locaux de la rue Devilly par les loges. Une affiche dans les locaux donnera :
- le contact du président pour les urgences,
- le contact du trésorier pour la facturation,
- **un QR code / lien vers une page de signalement** pour les petits travaux et les questions diverses.

Le module permet :
1. à **n'importe qui** (sans compte) de déposer un signalement depuis son téléphone, photo comprise ;
2. aux **membres du CA** de suivre, assigner, commenter et clôturer ces signalements dans kellermanadmin.

Principe directeur : **simple**. Pas de catégories, pas de priorités, pas de portail de suivi pour le déclarant.

---

## 2. Rôles

| Rôle | Accès | Authentification |
|---|---|---|
| Déclarant | Page publique de dépôt uniquement | Aucune |
| Membre CA | Back-office signalements | Mot de passe unique à créer dans kellermanadmin, partagé par les membres du CA + sélecteur « Je suis… » (voir §5.1) |

---

## 3. Page publique de dépôt

### 3.1 Accès
- URL dédiée et stable, par exemple `/signalement` : accessible **sans authentification**.
- Lien bien visible depuis la page d'accueil de kellermanadmin.
- L'URL sera encodée dans un QR code sur l'affiche : elle ne doit pas changer.
- **Mobile-first** : la page doit être parfaitement utilisable sur smartphone, à une main.

### 3.2 Champs du formulaire

| Champ | Type | Obligatoire | Contraintes |
|---|---|---|---|
| Sujet | texte court | **Oui** | 3–120 caractères |
| Lieu | texte court | Non | ≤ 100 caractères, **autocomplétion** (voir 3.3) |
| Description | texte long | **Oui** | 10–4000 caractères ; placeholder : « Décrivez le problème : quoi, depuis quand, détails utiles… » |
| Photos | fichiers image | Non | 0 à **3** photos (voir 3.4) |
| Nom | texte court | Non | ≤ 100 caractères |
| Téléphone | texte court | Non | ≤ 30 caractères, format libre |
| Mail | email | Non | format email valide si renseigné |

Texte d'aide sous le bloc contact :
> « Facultatif. Si vous laissez votre mail, vous serez prévenu quand le signalement sera traité. »

### 3.2.1 Dictée vocale pour la description
- Un bouton micro 🎤 à côté du champ Description lance la dictée. Il bascule ensuite en « ⏹ Arrêter ».
- Implémentation : Web Speech API (`SpeechRecognition`, ou `webkitSpeechRecognition` sur Safari), avec `lang = "fr-FR"`, `interimResults = true` et `continuous = true`.
- Le texte dicté s'**ajoute** au contenu existant, à la position du curseur ou en fin de champ. Il ne remplace jamais ce qui a déjà été saisi. Le texte reste ensuite modifiable au clavier.
- Pendant l'écoute, un indicateur visible est affiché (bouton rouge ou pulsation).
- **Détection de fonctionnalité** : si l'API n'existe pas dans le navigateur, le bouton **n'est pas affiché**. C'est le cas de Firefox et de certains navigateurs intégrés. Pas de message d'erreur, le champ reste utilisable au clavier.
- Gérer les erreurs `not-allowed` (micro refusé) et `no-speech` avec un message court et non bloquant.
- Prise en charge connue : Chrome et Samsung Internet sur Android, Safari sur iOS 14.5 et versions suivantes (Siri doit être activé, et la dictée ne fonctionne pas depuis une web app ajoutée à l'écran d'accueil). Firefox ne la prend pas en charge. **À tester sur les téléphones réels des membres.**
- Confidentialité : selon le navigateur, l'audio peut être traité par le service de reconnaissance de l'éditeur (Google, Apple) et non localement. Ajouter sous le bouton : « La dictée utilise le service de reconnaissance vocale de votre téléphone. »
- Rappel utile : les claviers des téléphones ont déjà un micro de dictée. Le bouton sert surtout à rendre la fonction **visible** aux utilisateurs qui ne la connaissent pas.

### 3.3 Autocomplétion du lieu
- Champ texte libre.
- Suggestions = **valeurs distinctes déjà saisies** dans les signalements précédents (les plus fréquentes en premier, ~50 au maximum).
- Implémentation simple suggérée : `<input list="lieux">` + `<datalist>` rempli côté serveur. Pas besoin de JS ni d'API.
- Optionnel : précharger quelques lieux connus (temples, Lafayette, cuisine, sanitaires, hall…) : la liste exacte est à définir avec le CA.

### 3.4 Photos
- Un seul `<input type="file" accept="image/*" multiple>`.
- **Ne pas mettre l'attribut `capture`** : sans lui, iOS et Android proposent à la fois « Prendre une photo » et « Choisir dans la galerie ». Avec `capture`, l'appareil photo s'ouvre directement et la galerie n'est plus proposée sur une partie des navigateurs.
- Maximum 3 photos : bloquer ou ignorer au-delà, avec un message clair.
- **Redimensionnement côté navigateur avant envoi** :
  - plus grand côté ≤ **1600 px**, ré-encodage JPEG qualité ~0,8 ;
  - via `canvas` ou `createImageBitmap` : le ré-encodage **supprime les métadonnées EXIF**, GPS compris. C'est voulu (vie privée) ;
  - respecter l'orientation de la photo : vérifier sur iPhone et sur Android que l'image n'arrive pas pivotée ;
  - afficher une vignette de prévisualisation avec un bouton de suppression pour chaque photo.
- **Contrôles serveur** (à faire même si le client redimensionne) : type MIME image, taille ≤ 3 Mo par fichier après redimensionnement, 3 fichiers au maximum. Idéalement, ré-encoder côté serveur (Pillow) pour neutraliser les fichiers piégés.
- Si le JS est indisponible, l'envoi direct reste accepté, avec redimensionnement côté serveur.

### 3.5 Mentions
Sous le formulaire, en petit :
> « Les informations saisies sont transmises aux membres du CA de l'association Kellermann pour traiter votre demande. Vos coordonnées sont effacées 6 mois après la clôture du signalement. Merci de ne pas photographier de personnes. »

Pour les urgences, un bandeau en haut de page :
> « Urgence (feu, fuite de gaz, blessé) : appelez le 18 ou le 112, puis le président. Ce formulaire n'est pas suivi en temps réel. »

### 3.6 Après soumission
- Écran de confirmation : « Merci, votre signalement n° **K-2026-0042** a bien été enregistré. »
- **Pas** de mail d'accusé de réception au déclarant.
- **Pas** de lien de suivi.
- Bouton « Faire un autre signalement ».

### 3.7 Anti-spam
**À décider par François-Régis.** Rien n'est imposé en v1. Suggestion légère, sans service tiers : un champ honeypot caché et une limite de débit par IP (par exemple 5 envois par heure). Si le spam devient un problème, on passera au dépôt réservé aux utilisateurs connectés.

---

## 4. Numérotation et statuts

### 4.1 Numéro
Format lisible `K-AAAA-NNNN`, séquence remise à zéro chaque année (par exemple `K-2026-0001`). Il est distinct de la clé primaire interne.

### 4.2 Statuts

| Statut | Sens |
|---|---|
| Nouveau | Créé, pas encore pris en charge (statut initial) |
| En cours | Quelqu'un s'en occupe |
| En attente | Bloqué par un tiers : devis, artisan, pièce, décision du CA… |
| Fermé | Traité ou abandonné |

- Les transitions sont libres entre Nouveau, En cours et En attente.
- **Fermer exige un message de clôture** (obligatoire, ≤ 1000 caractères).
- Réouverture possible (Fermé → En cours), sans mail au déclarant. Le message de clôture précédent reste dans l'historique.

---

## 5. Back-office CA

Il est protégé par un **mot de passe unique à créer dans kellermanadmin**, partagé par les membres du CA. Ce mot de passe doit pouvoir être changé sans redéploiement (paramètre administrable ou variable d'environnement, au choix de François-Régis), et il est stocké sous forme hachée. La session reste ouverte longtemps sur l'appareil, pour ne pas avoir à le ressaisir à chaque fois.

### 5.1 Identité « Je suis… »
Le mot de passe étant partagé, l'outil ne sait pas qui agit. Mécanisme retenu :
- Lors du premier accès au module, ou à la première action, afficher un sélecteur « Je suis… » avec la liste des membres du CA actifs.
- Choix mémorisé dans un **cookie longue durée** (par exemple 1 an), propre à chaque appareil.
- Le nom courant est affiché en haut du module, avec un lien « Ce n'est pas moi » pour le changer.
- Ce choix sert d'auteur aux commentaires, aux changements de statut et aux assignations.
- Ce n'est **pas** un mécanisme de sécurité, seulement de traçabilité. C'est accepté.

### 5.2 Liste des membres du CA
**À définir par François-Régis** : table administrable ou configuration. Données nécessaires par membre :
- nom affiché,
- mail,
- `notifie_nouveaux` (booléen) : reçoit un mail à chaque nouveau signalement. Cela concernera 2 ou 3 membres, à désigner par le CA,
- `actif` (booléen).

### 5.3 Liste des signalements
- Tableau trié par date décroissante.
- Colonnes : n°, date, sujet, lieu, statut, assigné, ancienneté (en jours), icône si photo(s).
- **Filtre par défaut : tous les statuts sauf Fermé.**
- Filtres : statut, assigné (dont « non assigné » et « moi »).
- Recherche texte sur sujet, lieu et description.
- Compteur des signalements ouverts visible, par exemple dans le menu ou sur la page d'accueil de l'outil.
- Utilisable sur mobile.

### 5.4 Fiche signalement
Elle affiche :
- n°, date de création, sujet, lieu, description ;
- photos en vignettes, cliquables en plein écran ;
- coordonnées du déclarant, avec liens `tel:` et `mailto:` (ou « anonymisé le … ») ;
- statut et assigné actuels ;
- **historique chronologique** : création, changements de statut, assignations, commentaires, clôture, avec pour chaque ligne l'auteur et la date.

Actions possibles :
- **Commenter** : commentaire **interne uniquement**, jamais envoyé au déclarant.
- **Changer le statut** (sauf Fermé, qui passe par l'action dédiée).
- **Assigner** à un membre du CA, ou retirer l'assignation. Raccourci « M'assigner ».
- **Fermer** : formulaire avec message de clôture obligatoire, puis envoi du mail (§6).
- **Rouvrir** un signalement fermé.

Le CA peut corriger le sujet et le lieu (utile pour l'autocomplétion), mais pas la description du déclarant.

---

## 6. Notifications par mail

Utiliser le mécanisme d'envoi existant de kellermanadmin. **Seuls ces trois mails existent :**

| Événement | Destinataire | Contenu |
|---|---|---|
| Nouveau signalement | Membres CA avec `notifie_nouveaux = vrai` | n°, sujet, lieu, début de la description, nombre de photos, lien direct vers la fiche |
| Assignation | Le membre assigné (sauf s'il s'est assigné lui-même) | n°, sujet, lieu, qui l'a assigné, lien vers la fiche |
| Clôture | Le déclarant, **seulement s'il a laissé un mail** | Voir modèle ci-dessous |

Aucun mail pour les commentaires, les changements de statut intermédiaires ou les réouvertures.

Modèle du mail de clôture :
```
Objet : [Kellermann] Votre signalement K-2026-0042 est traité

Bonjour {nom ou rien},

Votre signalement « {sujet} » du {date} a été clôturé.

Message du CA :
{message de clôture}

Merci de votre aide.
L'association Kellermann

(Mail automatique, merci de ne pas y répondre.)
```

Le mail de clôture ne doit contenir aucun commentaire interne.

---

## 7. Modèle de données (indicatif)

```
Signalement
  id                PK
  numero            str unique   "K-2026-0042"
  cree_le           datetime
  sujet             str(120)
  lieu              str(100) nullable
  description       text
  statut            enum(nouveau, en_cours, en_attente, ferme)
  assigne_a         FK MembreCA nullable
  contact_nom       str nullable
  contact_tel       str nullable
  contact_mail      str nullable
  ferme_le          datetime nullable
  message_cloture   text nullable
  anonymise_le      datetime nullable

Photo
  id, signalement FK, fichier (chemin), cree_le

Evenement           (historique + commentaires)
  id, signalement FK, cree_le, auteur FK MembreCA nullable (null = déclarant/système)
  type  enum(creation, commentaire, statut, assignation, cloture, reouverture, anonymisation)
  texte text nullable
  ancienne_valeur, nouvelle_valeur  str nullable

MembreCA            (si pas déjà existant, cf. §5.2)
  id, nom, mail, notifie_nouveaux bool, actif bool
```

Stockage des photos : un répertoire hors webroot public, servi via une vue authentifiée. Les noms de fichiers sont générés (UUID) et jamais repris du nom d'origine.

---

## 8. RGPD et rétention

- **Anonymisation automatique 6 mois après `ferme_le`** : mettre à NULL `contact_nom`, `contact_tel` et `contact_mail`, renseigner `anonymise_le` et tracer un événement `anonymisation`.
- Le signalement, les photos, les commentaires et le message de clôture sont conservés (historique des travaux du bâtiment).
- Exécution via une tâche planifiée quotidienne : la *scheduled task* de PythonAnywhere fait l'affaire.
- Un signalement rouvert puis refermé repart pour 6 mois à compter de la nouvelle date de clôture. S'il a déjà été anonymisé, rien n'est à restaurer.
- Les EXIF sont supprimés à l'envoi (§3.4).
- Aucune donnée n'est envoyée à des services tiers par l'application : pas de CDN de captcha, pas d'analytics. Seule exception : la dictée vocale (§3.2.1), qui passe par le service du navigateur et n'est utilisée qu'à l'initiative de l'utilisateur.

---

## 9. Non-fonctionnel

- Interface en français.
- Mobile-first pour la page publique, utilisable sur mobile pour le back-office.
- Pas de framework JS lourd : du HTML et un peu de JS natif suffisent (redimensionnement photo, aperçu).
- Vérifier le **quota disque PythonAnywhere** : à environ 3 × 500 Ko par signalement, quelques centaines de signalements tiennent dans quelques centaines de Mo. À confirmer selon le plan utilisé.
- Les URLs des fiches doivent être stables, pour les liens dans les mails.

---

## 10. Hors périmètre v1

- Comptes individuels pour les membres du CA.
- Catégories et priorités.
- Accusé de réception et lien de suivi pour le déclarant.
- Commentaires visibles par le déclarant.
- Export et statistiques.
- Pièces jointes autres que des images.

---

## 11. Critères d'acceptation

- [ ] Depuis un iPhone et un Android, le QR code ouvre la page. On peut prendre une photo **ou** en choisir une dans la galerie, et envoyer un signalement avec 3 photos en moins de 10 s en 4G.
- [ ] Sujet ou description vides : le formulaire est refusé avec un message clair, et les champs saisis ainsi que les photos sont conservés.
- [ ] Une 4ᵉ photo est refusée proprement.
- [ ] Sur Chrome Android et Safari iOS, le bouton micro dicte en français et ajoute le texte sans écraser la saisie existante. Sur Firefox, le bouton n'apparaît pas.
- [ ] Les photos reçues font ≤ 1600 px, n'ont pas d'EXIF GPS et sont orientées correctement.
- [ ] L'autocomplétion du lieu propose les lieux déjà saisis.
- [ ] L'écran de confirmation affiche le n° `K-AAAA-NNNN`.
- [ ] Les membres CA `notifie_nouveaux` reçoivent le mail, avec un lien qui ouvre la fiche après connexion.
- [ ] Le sélecteur « Je suis… » est demandé une seule fois par appareil, et l'auteur apparaît dans l'historique.
- [ ] Une assignation à quelqu'un d'autre lui envoie un mail. S'assigner soi-même n'en envoie pas.
- [ ] Fermer sans message de clôture est impossible. Fermer avec un message envoie le mail au déclarant s'il a laissé un mail, sans aucun commentaire interne.
- [ ] Les commentaires ne déclenchent aucun mail.
- [ ] La liste exclut les signalements fermés par défaut, et les filtres et la recherche fonctionnent.
- [ ] Un signalement fermé depuis plus de 6 mois a ses coordonnées effacées après passage de la tâche planifiée.
- [ ] Les photos ne sont pas accessibles sans être connecté.

---

## 12. Points laissés à l'appréciation de François-Régis

1. Gestion de la liste des membres du CA : table administrable ou configuration.
2. Anti-spam en v1 : rien, ou honeypot et limite de débit.
3. Mise en place du mot de passe CA (§5) et intégration au stockage et à l'envoi de mails existants.
4. Emplacement du stockage des photos et contrôle du quota.
