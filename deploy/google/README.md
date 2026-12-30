# L'équipe IA dans Google Workspace

Ce guide s'adresse à la personne qui exploite le site et veut relier le support à son compte Google Workspace. C'est facultatif et éteint par défaut.

L'équipe IA du support y lit vos notes et votre agenda, y tient un registre des demandes et y inscrit les rendez-vous que les visiteurs prennent avec vous. Ce qu'elle en fait, et ce que Google lui interdit : [docs/support.md](../../docs/support.md#google-workspace). La boîte mail se règle à part, dans le [guide du lanceur](../home/README.md#la-boîte-chez-google-workspace).

`setup.py` se lance **sur votre ordinateur**, jamais sur le serveur. Il ouvre la page d'accord de Google, crée l'agenda, le dossier et la feuille, puis écrit `google.key`, le seul fichier que le serveur reçoit.

## Mise en service

**Une fois la version 2.94 déployée et saine** : une image plus ancienne refuse le réglage de l'étape 5 et éteindrait l'équipe.

1. **Le projet.** Avec un compte de votre domaine, ouvrez [console.cloud.google.com](https://console.cloud.google.com), et créez un projet. Dans « API et services » → « Bibliothèque », activez **Google Calendar API**, **Google Drive API** et **Google Sheets API**. C'est gratuit à cet usage : ne reliez pas de carte bancaire.
2. **L'application.** « API et services » → « Écran de consentement OAuth » : donnez un nom, et choisissez le type **Interne**. *Pourquoi :* une application interne ne demande aucune vérification de Google. Une application externe « en test » perd son accès après sept jours. Si « Interne » n'est pas proposé, le projet n'est pas dans l'organisation de votre domaine.
3. **Le client.** « Identifiants » → « Créer » → « ID client OAuth » → **Application de bureau**. Téléchargez le fichier JSON.
4. **L'accord.** Dans une copie du dépôt, sur votre ordinateur :

   ```sh
   python3 deploy/google/setup.py --client ~/Téléchargements/client_secret_….json --key ~/cles/google.key
   ```

   Choisissez dans le navigateur le compte de l'équipe, et cochez les cases. Les trois premières sont pour l'équipe : l'agenda qu'elle crée, vos heures occupées, les fichiers qu'elle crée. La quatrième, sur les événements des agendas dont vous êtes propriétaire, n'est utile qu'à votre [secrétariat](#votre-agenda-principal-pour-le-secrétariat) : sans lui, laissez-la vide.

   **C'est l'agenda principal de ce compte qui dit quand vous êtes occupé** : si vos rendez-vous personnels sont ailleurs, bloquez vos absences dans celui-ci et réglez-les sur « Occupé ». Google met un événement d'une journée entière sur « Disponible », et l'équipe proposerait alors ces heures.

   Le programme essaie ensuite chaque partie, dont un appel vidéo qu'il supprime, et finit par « Prêt ». Sinon, il dit ce qui manque : relancez la même commande, elle reprend où elle s'est arrêtée.
5. **Le serveur.** Copiez `google.key` à côté de `mail.key`, dans `~/.local/share/brumesh-home` sur le VPS, et donnez-lui le même propriétaire ([la commande](../vps/README.md#mot-de-passe-de-la-boîte-mail)). S'il y a une [seconde machine](../vps/README.md#deux-machines), copiez-l'y aussi. Dans la section `team` de `config.json`, avec vos heures :

   ```json
   "google": { "enabled": true, "hours": { "tue": "18:00-20:00", "sat": "10:00-12:00" }, "minutes": 30 }
   ```

   Les jours sont `mon`, `tue`, `wed`, `thu`, `fri`, `sat` et `sun`, l'heure est belge. `"hours": {}` garde les notes et le registre, sans rendez-vous. Recréez le conteneur avec `start.sh` : un `docker restart` n'ajoute pas le montage.
6. **L'essai.** Attendez que la page Vie privée ait sa partie « Agenda et registre chez Google », au redémarrage. Dans `/admin`, la ligne « Google Workspace » doit dire « Lu il y a … ». Écrivez dans le document de notes une phrase inventée, posez la question cinq minutes plus tard sur `/support`. Demandez ensuite un rendez-vous, choisissez une heure, ouvrez le lien, déplacez-le, annulez-le, et regardez l'agenda à chaque étape. Supprimez enfin la demande : sa ligne quitte la feuille en cinq minutes.

Supprimez le fichier JSON de l'étape 3 après l'essai, et gardez `google.key` dans votre gestionnaire de mots de passe : aucune sauvegarde ne le contient.

## Votre agenda principal, pour le secrétariat

Le [secrétariat](../../docs/support.md#le-secrétariat) de Telegram peut lire et changer votre agenda principal. Il lui faut un droit que les clés d'avant la 2.99 n'ont pas. Une ancienne clé marche comme avant : il sait alors quand vous êtes occupé, sans savoir à quoi.

1. Sur votre ordinateur, dans une copie du dépôt à jour (2.99 ou plus) :

   ```sh
   python3 deploy/google/setup.py --key ~/cles/google.key
   ```

2. Choisissez le même compte, et cochez **toutes** les cases. L'agenda de l'équipe, les notes et la feuille sont repris. La vérification doit dire « ✓ agenda principal ».
3. Remplacez `google.key` sur le serveur (et sur la machine de secours, s'il y en a une), avec le même propriétaire, puis recréez le conteneur avec `start.sh`.

Google appelle ce droit [`calendar.events.owned`](https://developers.google.com/workspace/calendar/api/auth) : les événements des agendas dont le compte est propriétaire, sans les agendas partagés par d'autres, ni les réglages. Google n'a pas de droit plus étroit pour lire et changer l'agenda principal. Le serveur ne s'en sert que si `support.secretary` est à `true`.

## Chaque jour

- **Un document de notes de plus** : `python3 deploy/google/setup.py --key ~/cles/google.key --doc "Atelier de Gand"`. Un document créé à la main dans le dossier reste invisible pour l'équipe.
- **Vérifier** : `python3 deploy/google/setup.py --key ~/cles/google.key --check`, sans `--doc`, qui créerait un document de plus.
- Ne partagez ni l'agenda, ni le dossier avec qui ne doit pas parler au nom de l'équipe : ce qu'on y écrit, les agents le disent.

## Quand cela ne marche plus

Une panne de Google n'arrête pas l'équipe. Elle répond avec les dernières notes lues, et ne propose plus de rendez-vous après une demi-heure.

| `/admin` ou le journal | Ce que cela veut dire |
|---|---|
| `Support Google disabled: no Google key can be read in …` | Le fichier manque, ou n'appartient pas à l'UID 10001. Aucune ligne « Google Workspace » n'est alors dans `/admin`. |
| `Support Google: … (key …)`, « accès refusé » | L'accord est retiré, le compte suspendu, ou l'application encore « en test ». Lancez `python3 deploy/google/setup.py --key ~/cles/google.key`, puis refaites l'étape 5 : l'agenda, les notes et la feuille sont repris. Si vous aviez retiré l'accès dans votre compte Google, Drive peut cacher à l'équipe les anciens fichiers (0 document, ou erreur 404) : mettez `"folder"`, `"notes"` et `"register"` à `""` dans `google.key`, relancez, et recopiez vos notes. |
| `Support Google: … (network …)`, `(busy …)` | Google ne répond pas, ou demande d'aller moins vite. Nouvel essai toutes les cinq minutes. |
| `Support Google: … (error 404)` | L'agenda ou la feuille n'existe plus. Un agenda supprimé ne se restaure pas : mettez `"calendar"` à `""` dans `google.key` (pour la feuille, `"register"`), puis lancez la commande de la ligne « accès refusé ». |
| « 0 document de notes » | Le dossier ou ses documents sont à la corbeille de Drive : restaurez-les. S'ils n'y sont plus, mettez `"folder"`, `"notes"` et `"register"` à `""`, et lancez la même commande. |
| `Support team: appointment: …` | Un rendez-vous n'a pas pu être pris. La demande est à vous. |

## Arrêter

1. `"enabled": false`, puis recréez le conteneur. Les rendez-vous déjà pris restent dans l'agenda : tenez-les, ou prévenez les personnes. L'équipe ne peut plus les retirer.
2. Pour de bon : retirez l'accès de l'application dans [votre compte Google](https://myaccount.google.com/connections), supprimez `google.key`, la feuille et l'agenda. *Pourquoi :* la page Vie privée promet que la ligne d'une demande supprimée part avec elle, et plus rien ne le ferait.
3. Retirez `google` de la section `team` avant de remettre une image d'avant la 2.94.
