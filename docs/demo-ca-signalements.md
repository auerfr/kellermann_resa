# Démonstration du module « Signalements » au CA

Durée : **15 minutes** de démonstration, puis 5 à 10 minutes de questions et de décisions.
Le module reste en **mode TEST** pendant la démonstration : tout ce qui est créé porte un numéro
`K-TEST-…` et sera supprimé au passage en production.

Rôles :
- **Présentateur**, à l'ordinateur relié au vidéoprojecteur ;
- **Responsable sécurité**, qui commente le traitement d'un signalement ;
- **Un volontaire du CA**, qui dépose un signalement avec son propre téléphone.

## Préparation

### Deux jours avant
- [ ] Recette terminée : voir `docs/recette-signalements.md`, en particulier B3 bis sur Android et A4 pour le bandeau.
- [ ] **Paramètres** :
  - bandeau d'urgence à jour et téléphone du président saisi ;
  - adresses de recette contenant **la boîte mail du présentateur**, pour montrer les mails en direct.
- [ ] **Membres** : le présentateur et le responsable sécurité sont actifs et connaissent leur mot de passe.
- [ ] **Lieux** : la liste contient les principales salles. Sinon, la compléter avec le responsable sécurité : temples, cuisine, sanitaires, parking…
- [ ] **Liste** : supprimer en bloc les essais devenus inutiles (case à cocher puis « Supprimer la sélection… »). Garder 3 ou 4 signalements variés, dont un ancien de plus de 14 jours (surligné) et un avec photo.

### La veille
- [ ] Imprimer le **QR code de TEST** depuis Paramètres, sur une feuille marquée en gros **« TEST – démonstration »**. Ne jamais imprimer l'affiche définitive avant le passage en production.
- [ ] Préparer, sur le téléphone du présentateur, l'icône **« Signalements » sur l'écran d'accueil**. Sur iPhone : ouvrir la liste, puis Partager → « Sur l'écran d'accueil ».
- [ ] Choisir un **scénario réaliste**. Exemple : fuite sous l'évier de la cuisine, au rez-de-chaussée, avec une photo du siphon.

### Le jour même, 15 minutes avant
- [ ] Ordinateur relié au vidéoprojecteur : un onglet sur la **liste** (`/ca/signalements/`), connecté avec un **compte de membre du CA** et non avec le compte administrateur, plus un onglet sur la **boîte mail** du présentateur.
- [ ] Vérifier le réseau de la salle, Wi-Fi ou 4G, avec un dépôt d'essai, puis le supprimer.
- [ ] Le volontaire a un téléphone chargé, avec l'appareil photo autorisé pour le navigateur.
- [ ] **Plan B si le réseau fait défaut** : avoir sur l'ordinateur les deux vidéos de démonstration
  (`demo-signalements-mobile.mp4`, 48 s, et `demo-signalements-ordinateur.mp4`, 43 s, avec données fictives).
  Elles déroulent le même scénario avec des légendes. Elles ne sont pas dans le dépôt : les demander au développeur.

## Déroulé

| Minute | Étape | Ce qu'on montre | Points à souligner |
|---|---|---|---|
| 0–2 | **Pourquoi** | Aujourd'hui, les problèmes arrivent par téléphone, par mail ou de vive voix, et se perdent. Le module donne **un seul point d'entrée**, un **suivi visible** du CA et un **retour** au déclarant. | Pas d'application à installer, pas de compte pour le déclarant. |
| 2–3 | **L'affiche et le QR code** | La feuille TEST. Montrer le **bandeau rouge** : en cas d'urgence, on n'utilise pas le formulaire, on appelle le 112, le 18 ou le président d'un simple toucher. | Le formulaire n'est pas suivi en temps réel : il sert aux petits travaux, pannes et questions. |
| 3–6 | **Dépôt par le volontaire** | Il scanne le QR code, touche une **pastille de sujet** (« Fuite d'eau ») et complète le sujet, choisit la **zone** puis le **lieu**, et **dicte** la description avec le micro du clavier. Il touche **« 📷 Prendre une photo »**, laisse son mail et envoie. Écran de confirmation avec le numéro. | Utilisable d'une main, en 1 minute environ. Photos allégées automatiquement : quelques secondes en 4G. Si on ferme la page par erreur, la saisie est conservée. Le déclarant peut rester anonyme. |
| 6–7 | **Réception** | À l'écran, le mail « Nouveau signalement » arrive dans la boîte du présentateur, marqué [TEST]. Clic sur le lien : la fiche s'ouvre. | En production, il arrive aux membres qui ont choisi de recevoir les nouveaux signalements. |
| 7–9 | **La fiche** | Sujet, emplacement (« Rez-de-chaussée — Cuisine »), description, **photo en grand** dans la page, coordonnées du déclarant, historique. | Les photos et les coordonnées ne sont visibles que des membres du CA connectés. |
| 9–10 | **Prise en charge** | Le responsable sécurité choisit un **statut** (« En cours ») et un **assigné** dans les listes : c'est enregistré **dès le choix**, et l'assigné reçoit un mail. Montrer aussi « M'assigner ». | Tout est tracé dans l'historique : qui, quoi, quand. |
| 10–11 | **Commentaire interne** | « Devis demandé au plombier », puis passage en « En attente ». | Un commentaire n'est **jamais** envoyé au déclarant. |
| 11–12 | **Clôture** | Message de clôture obligatoire si le déclarant a laissé son mail : « Le siphon a été remplacé, merci de l'avoir signalé ! ». Puis fermeture. | Le déclarant reçoit **uniquement** ce message, sans les commentaires internes. |
| 12–13 | **Mail au déclarant** | Montrer le mail de clôture reçu. | Le déclarant sait que son signalement a été traité : c'est ce qui donne envie de signaler la fois suivante. |
| 13–15 | **Au quotidien** | Sur le **téléphone** du présentateur : l'icône « Signalements » ouvre la liste en cartes. Sur l'ordinateur : les **filtres** (fermés masqués par défaut, « Moi », zone), la **recherche** (« etage » trouve « 1er étage »), les signalements **anciens surlignés**, la page **Lieux**. | Chacun a son propre compte, et on reste connecté sur son téléphone. Une suppression demande toujours une confirmation. |

## Questions probables et réponses

| Question | Réponse |
|---|---|
| Et en cas d'urgence ? | Le bandeau rouge le dit en premier : pas de formulaire, on appelle le 112, le 18 ou le président, d'un toucher. |
| Qui voit les signalements ? | Seuls les membres du CA ayant un compte actif, et les administrateurs du site. Le public ne voit que le formulaire. |
| Données personnelles (RGPD) ? | Les coordonnées sont facultatives. Elles sont **effacées automatiquement 6 mois après la clôture** par une tâche de nuit. Le texte d'information figure sous le formulaire. |
| Et si un membre quitte le CA ? | Un administrateur le rend inactif en un clic : il ne peut plus se connecter, mais son historique est conservé. Ajouter un membre ou changer son adresse se fait aussi depuis la page Membres. |
| Que se passe-t-il pour les blagues ou le spam ? | Il y a une limite d'envois par connexion et un piège anti-robot invisible. Un administrateur peut supprimer un signalement, avec confirmation. |
| Les données sont-elles sauvegardées ? | Oui : la base chaque nuit (14 jours conservés) et les photos chaque semaine. |
| Combien ça coûte ? | Rien de plus : le module fait partie du site existant, chez le même hébergeur. |
| Et si personne ne traite un signalement ? | Il reste visible et devient surligné après 14 jours. Plusieurs membres reçoivent les nouveaux signalements, pour couvrir les absences. |

## Décisions à demander au CA

1. **Qui reçoit les nouveaux signalements** ? Au moins 2 ou 3 membres.
2. **Qui a un compte** ? La liste des membres du CA à créer : nom, fonction, adresse mail. Utiliser de préférence une adresse personnelle ou un alias dédié.
3. **Où placer l'affiche** ? Par exemple : entrée, cuisine, sanitaires, vestiaires.
4. Validation du **texte du bandeau d'urgence** et des **mentions** sous le formulaire.
5. **Feu vert et date** du passage en production.

## Après la démonstration : passage en production

1. Créer les comptes décidés : page **Membres → Ajouter un membre**, invitation envoyée automatiquement.
2. Régler les destinataires des nouveaux signalements.
3. **Paramètres → passer en production** : les signalements de TEST sont supprimés, et le QR code **définitif** apparaît.
4. Imprimer l'**affiche définitive** et retirer toutes les feuilles TEST.
5. Faire un premier vrai signalement de contrôle, puis le fermer.
