# Journal des modifications

Les changements notables de BeMeshLink (paquet Python `meshinsight`) sont consignés ici, du plus récent au plus ancien. Le format s'inspire de [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/). Les numéros de version sont expliqués dans [CONTRIBUTING.md](CONTRIBUTING.md#versions).

Chaque entrée nomme le domaine touché, comme le titre du commit. Le détail (motivation, mesures avant/après) se trouve dans le message du commit correspondant.

## 2.105.0 — La ligne téléphonique passe une personne à qui le demande

Qui demandait une personne ne pouvait que laisser un mot. La ligne essaie maintenant d’abord de la joindre.

- **Transfert.** À des heures choisies (`team.phone.person`, éteint sans ce réglage), l’IA quitte l’appel et le téléphone de l’éditeur sonne 25 secondes. S’il décroche et tape 1, les deux se parlent, sans enregistrement ni mise par écrit. Sinon, l’agent reprend l’appelant, sait ce qu’il avait dit, et propose de laisser un mot ([guide](docs/support.md#prendre-un-appel-vous-même)).
- **Limites.** Une sonnerie par appel, jamais pour quelqu’un que la ligne vient d’envoyer vers le 112. L’éditeur voit le numéro de la ligne, pas celui de l’appelant. La passerelle ne peut appeler qu’un numéro, qu’elle est seule à connaître.
- **Demander une personne.** L’agent le comprend aussi quand les mots exacts manquent, et plus seulement le code.
- **Vie privée.** La page le dit dans les trois langues.
- **Mise à jour.** Le site, la passerelle, puis ElevenLabs, dans cet ordre ([guide](deploy/phone/README.md#entretenir-la-passerelle)).

## 2.104.1 — La ligne téléphonique répond plus vite

Aux premiers appels d’essai, la réponse d’un agent arrivait après 4 à 11 secondes de silence.

- **Mots d’attente.** « Voyons... » partait à temps, mais ElevenLabs garde les mots trop courts jusqu’à la suite : on ne l’entendait qu’avec la réponse. Mesuré : 41 caractères attendent, 50 partent en 0,3 s. Les phrases d’attente en ont maintenant 54 au moins, dans les trois langues. Un agent qui cherche le dit dès qu’il commence ; sinon, une phrase part après 2,5 s sans réponse, car elle en dure trois.
- **Urgences.** Après « au secours », la consigne d’appeler le 112 est répétée : seule, elle était trop courte et attendait la réponse de l’agent.
- **Base de données.** Le budget de l’équipe et de Merle ouvrait une connexion à chaque question, 0,15 s d’ordinaire et jusqu’à 0,8 s, six fois avant chaque réponse au téléphone. Il garde maintenant les siennes, comme le support : 0,006 s.
- **Mesure.** Le journal donne pour chaque réponse le temps avant l’appel au modèle, avant les premiers mots et jusqu’à la fin, sans rien de ce qui est dit ([guide](deploy/phone/README.md#appels-dessai)).

## 2.104.0 — La ligne téléphonique passe par OVH

Toujours fermée, elle devait passer par Telnyx. Elle passe par une ligne SIP d’OVH et par une passerelle à nous, à installer à part ([guide](deploy/phone/README.md)).

- **Passerelle.** Un Asterisk dans son propre conteneur (`deploy/phone/`) décroche, joue le menu et les messages, et appelle ElevenLabs après la touche 1. Le site lui dit quoi faire ; chaque échange est signé avec la clé de la ligne.
- **Le numéro de l’appelant reste chez nous.** La passerelle n’en donne au site qu’une empreinte. ElevenLabs ne voit que le numéro de la ligne, et le son lui arrive chiffré.
- **Réponses lues.** La voix qui lit une réponse à qui rappelle avec son numéro de dossier tourne sur notre serveur. Le texte ne va plus à un fournisseur de voix.
- **Messages enregistrés.** Ils sont dans la passerelle et plus dans les fichiers publics du site. Celui des droits et la page Vie privée nomment OVH, et l’adresse donnée est celle que l’équipe lit, support@bemeshlink.app.
- **Réglages.** `telnyx_key` disparaît de `team.phone` ; s’il y est encore, il est ignoré. Avant de revenir à une version plus ancienne, retirez `phone` : la page Vie privée y nomme Telnyx.

## 2.103.1 — La clé d’ON8AR dans l’en-tête attendu

- **Clé.** La clé d’une source CoreScope (`api_key_env`) part dans `Authorization: Bearer`, comme le demande l’opérateur d’ON8AR, et non plus dans `X-API-Key`. Rien à changer dans la configuration.

## 2.103.0 — ON8AR : quinze fois moins de requêtes, une clé et une mention

Les paquets viennent d’[analyzer.on8ar.eu](https://analyzer.on8ar.eu), dont l’opérateur paie seul le serveur. La collecte l’interrogeait toutes les 10 secondes : en une semaine, 31 034 relevés, et chaque paquet téléchargé 7 fois (1 218 765 paquets lus pour 175 606 nouveaux). Elle suit maintenant ses conditions ([installation](docs/installation.md#les-conditions-don8ar)).

- **Rythme.** Un relevé toutes les 5 minutes : environ 2 000 requêtes par semaine. Une minute de repos sépare toujours deux requêtes, nouvelles tentatives, pages suivantes et redémarrages compris (`gap_s`). Un long rattrapage avance par tranches de 6 h et ne recommence plus au début s’il est coupé.
- **Seulement les nouveaux paquets.** Les listes d’observateurs et de nœuds d’ON8AR ne sont plus lues (`observers`, `seed_nodes`). Les paquets donnent le nom des observateurs, les annonces signées celui des nœuds. Le micrologiciel, le modèle et le bruit de fond des observateurs restent donc ceux du dernier relevé de l’annuaire.
- **Clé.** `api_key_env` nomme la variable qui contient la clé de l’opérateur, `MESHINSIGHT_ON8AR_KEY` pour ON8AR. **Sans clé, rien n’est demandé** : une nouvelle installation doit d’abord l’obtenir, ou utiliser une autre source.
- **Imposé.** Ces conditions s’appliquent à ON8AR même si `config.json` garde son ancienne entrée.
- **Refus.** Après une réponse 401 ou 403, plus aucune requête pendant une heure, et un `Retry-After` est respecté en entier. Avant, la collecte insistait plus de deux fois par minute.
- **Mention.** L’accueil et la carte affichent « Données : ON8AR », avec le lien.
- **Ce qui change à l’écran.** Le flux en direct avance toutes les 5 minutes. « Suis-je entendu ? » écoute donc 10 minutes au lieu de 3. L’intégration Home Assistant (1.0.1) garde son compte de réceptions entre deux relevés.

## 2.102.1 — Un lien vers l’état des services

- **Pied de page.** L’accueil et les pages du site mènent à [status.bemeshlink.app](https://status.bemeshlink.app), qui dit si les services de BeMeshLink fonctionnent. « État du réseau » reste la page des répéteurs.

## 2.102.0 — Des réponses MCP courtes

Un assistant relié au serveur MCP recevait jusqu’à 960 Ko pour une seule question. Claude Code refuse au-delà de 25 000 jetons. Les chiffres et l’API HTTP ne changent pas.

- **Taille.** Le résultat d’un outil compte 40 Ko au plus, 60 Ko pour un paquet. Les longues listes d’une section sont coupées, et `shortened` dit lesquelles et leur longueur complète. `get_mesh_section` accepte `path` et `offset` pour lire l’une d’elles page par page.
- **Listes.** Une page de répéteurs, de pannes ou de paquets peut contenir moins d’éléments que `limit` : `next_offset` donne la suite.
- **Outils.** Seules les sections présentes dans la dernière analyse sont annoncées. Les outils se déclarent non destructifs, et deux descriptions qui dictaient une conduite au modèle décrivent maintenant le résultat.
- **Page API.** Des exemples de questions à poser et un dépannage de la connexion.
- **Vie privée.** Cloudflare n’ajoute plus son script de détection des robots aux pages : le réglage est coupé, et la page le dit.

## 2.101.0 — Le site se trouve par une recherche

Les moteurs de recherche ne voyaient de l’accueil qu’une soixantaine de mots, sans un seul lien, et les vues du tableau de bord n’ont pas d’adresse à elles. Aucun chiffre publié ne change.

- **Rejoindre le réseau** (`/rejoindre`, `/meedoen`, `/join`) : une page pour qui débute, avec la fréquence et les réglages mesurés par la dernière analyse, la façon de vérifier qu’on est entendu, les commandes d’un répéteur et la règle belge des 10 % de temps d’émission.
- **Accueil.** Il dit ce qu’est le site et mène à ses pages par de vrais liens, lisibles sans exécuter l’application. Son titre commence par ce que l’on cherche : « Carte MeshCore de Belgique ».
- **État du réseau** (`/statut`). La page nomme MeshCore dans son titre, et le tableau par province donne aussi la probabilité moyenne qu’un habitant joigne le réseau dans la rue, y compris là où aucun répéteur n’est suivi.
- **Résultats de recherche.** Les pages tropo, soleil, API et T-Deck ont un titre plus précis. Le plan du site passe de 27 à 36 adresses.
- **Noms de nœuds.** Les noms des répéteurs en panne ne sont plus repris dans les extraits des moteurs, et les données brutes (`report.json`, API) demandent à ne pas être indexées.
- **Corrections.** « Rejoindre » disait qu’un taux de codage différent rend une radio sourde : seuls la fréquence, la largeur de bande et le facteur d’étalement doivent être identiques. Merle le dit aussi. Une adresse inconnue répond par sa page dès le redémarrage du site, et une adresse tapée avec une barre finale garde ses paramètres (`/workers/?lang=nl`).

## 2.100.1 — Modal retiré, licences publiées, `--config` vérifié

Les chiffres du site ne changent pas.

- **Calcul.** Modal ne sert plus : le code qui l’appelait, son application, son extra Python (`remote`) et ses réglages (`BRUMESH_MODAL_APP`, `BRUMESH_HOME_MODAL_APP`) sont retirés. L’entraînement, le planificateur et les étapes de l’analyse partent toujours vers les workers de confiance, ou se font sur place. Une configuration restée à `"worker,modal"` continue avec les workers et le signale dans le journal ; `"modal"` seul calcule sur place.
- **Configuration.** Un fichier `--config` introuvable arrête la commande avec son chemin, au lieu d’appliquer les valeurs par défaut sans rien dire. L’origine refuse de même de démarrer sans `config.json`.
- **Licences.** Les notices des bibliothèques compilées dans le tableau de bord (React, Radix, TanStack, Motion, Lucide…) sont écrites par la construction dans `meshinsight/web/app/licenses.txt` et publiées dans `vendor/licenses.txt`. Celles de MapLibre, PMTiles, esptool-js et des polices sont publiées à côté. La page Vie privée y mène.
- **Vie privée.** La page attribue la population à Kontur Population (CC BY 4.0) et non plus à Statbel, qui fournit les limites administratives. Modal ne figure plus parmi les prestataires.

## 2.100.0 — Le site se présente aux agents IA

Un agent qui arrive sur le site trouve seul l’API, le serveur MCP et la façon de s’en servir. Rien ne change pour les visiteurs ni dans les chiffres.

- L’accueil (`/`, `/nl`, `/en`) envoie un en-tête `Link` vers le catalogue d’API (`/.well-known/api-catalog`, RFC 9727), le catalogue IA (`/.well-known/ai-catalog.json`), la spécification OpenAPI et la page API.
- Le serveur MCP a sa fiche (`/api/v1/mcp/server-card`), et un guide pour agents est publié sous `/.well-known/agent-skills/`, avec son empreinte. Ces documents sont écrits à partir des constantes de l’API et du MCP (`meshinsight/discovery.py`), et seul le site national les sert.
- `robots.txt` dit ce que les IA peuvent faire du site : chercher et répondre, oui ; entraîner un modèle, non. Le rapport nomme et situe des nœuds, et un modèle entraîné ne pourrait pas en oublier un.
- Dans un navigateur qui a WebMCP, le tableau de bord offre quatre outils à l’agent du visiteur : l’état du réseau, la recherche d’un répéteur ou des pannes, la couverture d’un point et l’ouverture d’une vue. La couverture se calcule dans le navigateur, comme sur la carte : la position n’est pas envoyée.
- Les enregistrements DNS à publier (DNS-AID) sont dans [deploy/home/README.md](deploy/home/README.md#être-trouvé-par-les-agents-dns).

## 2.99.0 — Un secrétariat pour l’éditeur, dans Telegram

L’éditeur du site peut écrire à son bot Telegram en dehors d’une demande. Son secrétariat, un agent IA, lui répond là, sur le réseau, les demandes, son agenda, ses lettres et ses rappels. Le secrétariat est éteint par défaut (`support.secretary`), et le site n’en dit alors rien.

- Le secrétariat ne fait rien sur la parole du modèle. Une lettre, un événement ou un classement est montré en entier avec deux boutons, et c’est le code qui l’exécute, une fois, tel qu’il a été montré. Le bouton vaut 30 minutes. Une coupure au mauvais moment donne « vérifiez », jamais un second envoi. Aucune lettre n’est effacée : au plus, elle va à la corbeille. Seul un nouveau rappel se note sans bouton, sauf si le secrétariat vient de lire autre chose, qui aurait pu le dicter.
- Ce que lit le secrétariat est écrit par des inconnus : il ne cherche donc pas sur internet, ses réponses ne portent pas de lien venu d’une lettre, et une adresse que l’éditeur n’a pas écrite lui-même est signalée. Le texte d’une demande sensible n’y va pas, ni celui de ses lettres.
- Les agents qui répondent aux visiteurs n’ont aucun de ces outils et ne voient rien de cette conversation, gardée 7 jours. `/oublie` l’efface.
- Le secrétariat ne dépense pas plus de 30 % du budget de l’équipe.
- `deploy/google/setup.py` demande un quatrième droit, facultatif, pour l’agenda principal. Un ancien `google.key` marche comme avant : le secrétariat dit alors quand l’éditeur est occupé, et la commande à lancer.
- La page Vie privée décrit le secrétariat dans les trois langues quand il est en service. Guide et mise en service : [docs/support.md](docs/support.md#le-secrétariat).

## 2.98.0 — L’analyse partagée entre les machines

Le site travaille pendant que les autres machines calculent, au lieu de les attendre. Le rapport est le même, quelles que soient les machines qui le calculent.

- La vérification des positions est coupée en parts égales, une par worker CPU de confiance et une pour le site. Une machine ne prend qu’une part à la fois. Le site calcule lui-même une part perdue ; `meta.compute.stages.localization` donne leur nombre (`parts`) et celui des perdues (`lost`).
- La carte de couverture se calcule pendant que le planificateur tourne sur un worker GPU ou sur Modal.
- Les diagnostics d’observateurs se font pendant que la vérification du wardriving tourne sur un worker. Sans worker, ils se font après la carte de couverture.
- Sur PostgreSQL, l’historique de disponibilité se calcule dans un processus à part dès que les positions sont connues, sur une connexion de plus.
- Le planificateur distant calcule à la fréquence du réseau (869,618 MHz) comme celui du site, et non plus à 868 MHz : quelques chiffres des emplacements proposés et de la carte bougent à la dernière décimale (0,01 dB au plus par liaison).
- Une étape confiée à un worker n’est plus proposée à un autre après un échec : le site la fait aussitôt.

## 2.97.0 — Des VPS loués pour soulager le site

Un serveur loué sans carte graphique peut prendre trois étapes de l’analyse : la vérification des positions, le modèle radio et celle du wardriving. Aucun chiffre publié ne change.

- Le site les confie à un worker CPU que l’éditeur a marqué de confiance, avec au moins 5 120 Mio et 4 cœurs (`analysis-stage-v1`). Un bénévole ne les reçoit jamais. Sans worker, après un échec ou une réponse mal formée, le site les calcule lui-même, avec le même résultat.
- `MESHINSIGHT_STAGES_REMOTE=worker` les active ; le lanceur de production le met, et `BRUMESH_HOME_STAGES_REMOTE=` les garde sur le serveur. `meta.compute.stages` nomme les étapes faites ailleurs.
- `BEMESH_WORKER_DEDICATED=1` à l’installation prête un serveur loué en entier : toute sa mémoire sauf 1 Gio, tous ses cœurs pour une tâche privée, une mise à jour cherchée toutes les 5 minutes. Guide : [deploy/compute/README.md](deploy/compute/README.md#louer-un-vps-pour-soulager-le-site).
- Un worker garde de la mémoire pour une tâche privée : il n’accepte plus à côté une tuile qui l’aurait fait tuer. Une tâche privée n’attend plus un worker trop petit pour elle.
- Le partage de la carte nationale compte aussi les workers sans carte graphique, dans le seuil `BEMESH_COMPUTE_MIN_SHARE` et le délai des tuiles, une fois leur vitesse mesurée.
- L’entraînement de la couche apprise sur un worker est abandonné après 20 minutes au lieu d’une heure, pour tenir dans les 45 minutes de l’analyse.
- La page Vie privée dit, dans les trois langues, ce que ces machines reçoivent, et nomme Contabo parmi les hébergeurs.

## 2.96.0 — Un calage de la couche apprise quatre fois plus rapide

- Le calage du niveau des liaisons de rue de la couche apprise se mesure sur des points espacés de 4 km au lieu de 2 pour la Belgique, soit environ 4 500 points. Une petite région garde 2 km.
- Mesuré sur des données proches de la production : le décalage passe de 2,392 à 2,393 dB, et la vérification du wardriving de 119 à 40 secondes. De tous ses chiffres, un seul bouge : le score de Brier de la couche apprise, de 0,1854 à 0,1853.

## 2.94.0 — L’équipe IA dans Google Workspace

L’équipe IA lit les notes et l’agenda que vous lui écrivez dans Google Workspace, et peut prendre un rendez-vous avec l’éditeur. Éteint par défaut : le site n’en dit alors pas un mot. Aucun chiffre publié ne change.

- **Rendez-vous avec l’éditeur**, par appel vidéo Google Meet, aux heures de `team.google.hours`. Un agent propose des heures libres. Le code ne réserve que l’heure que la personne a choisie, écrit lui-même le jour et le lien sous la réponse, et retire le rendez-vous si la réponse ne part pas. La personne le déplace ou l’annule en répondant.
- **Notes** : l’équipe connaît le contenu des Google Docs d’un dossier, et peut le répéter à tout visiteur. De même pour les événements de son agenda.
- **Registre** : une feuille Google Sheets donne une ligne par demande (numéro, dates, sujet, état), sans un mot de la demande ni de son auteur. Une demande supprimée en sort.
- Google borne lui-même l’accès : le serveur n’a que trois droits étroits, sur ce que ce programme a créé et sur les heures où vous êtes occupé. Il ne peut ouvrir ni vos autres fichiers, ni vos autres agendas. Aucun agent n’appelle Google : ils lisent, et le code agit.
- `/admin` montre ce qui est lu, les rendez-vous à venir et les pannes. Une panne de Google n’arrête pas l’équipe.
- La page Vie privée dit, dans les trois langues, ce que Google reçoit, dès que le réglage est à `true`.
- `serve --support-google`, `"team": {"google": {"enabled": true}}` et le fichier `google.key`, que `deploy/google/setup.py` fabrique. Mise en service : [deploy/google/README.md](deploy/google/README.md).
- Pour revenir à une version d’avant la 2.94, retirez d’abord `google` de la section `team` : elle ne connaît pas ce réglage et éteindrait l’équipe.

## 2.93.0 — La boîte du support chez Google Workspace

L’équipe IA peut relever une boîte Gmail de Google Workspace, comme celle de Hostinger. Aucun chiffre publié ne change.

- `"imap": "imap.gmail.com"` et `"smtp": "smtp.gmail.com"` dans `team.mail`, avec un mot de passe d’application dans `mail.key`. Sans ces réglages, la boîte reste chez Hostinger, et rien ne change.
- Les versions d’avant ne croient que les serveurs de Hostinger sur l’identité d’un expéditeur : chez Google, elles laissaient toutes les lettres sans réponse. Celle-ci lit ce que Google a vérifié, et seulement ce que Google a reçu lui-même : une vieille lettre copiée dans la boîte n’est pas prise pour une nouvelle.
- Une demande supprimée efface ses lettres de Gmail aussi, en passant par la corbeille : ailleurs, Gmail ne fait que retirer le libellé et garde la lettre dans « Tous les messages ». Si la corbeille ou « Tous les messages » est caché des clients de messagerie, l’équipe refuse la boîte plutôt que de promettre un effacement qu’elle ne peut pas faire.
- La page Vie privée nomme Google Cloud EMEA Limited à la place de Hostinger, dans les trois langues, dès que la boîte est chez Google.
- Mise en service, et ordre à suivre pour venir de Hostinger : [deploy/home/README.md](deploy/home/README.md#la-boîte-chez-google-workspace).

## 2.92.0 — Les demandes pour l’éditeur, sur Telegram

Quand une demande au support a besoin d’une personne, un bot Telegram l’écrit à l’éditeur, qui répond de là. Éteint par défaut : le site n’en dit alors pas un mot. Aucun chiffre publié ne change.

- Le bot donne le numéro, le sujet, la raison, un résumé de deux phrases par Lotte et le texte de la personne. Sur Telegram, une réponse à ce message part au visiteur comme une réponse de `/admin`, sur sa page ou par e-mail. Un bouton rend la demande à l’équipe. `/absent` coupe le son, `/dispo` le remet.
- Vie privée, droit, sécurité, propriété à prouver, signalement, détresse, danger, mineur : Telegram n’en reçoit que le numéro, le sujet, la raison et un lien vers `/admin`, et la réponse de l’éditeur s’il l’écrit là. Si la demande ne se révèle sensible qu’après, le bot retire le texte de ses messages.
- Le moyen de joindre la personne, les notes et la conversation avec Merle ne partent jamais sur Telegram ; Lotte ne les a pas pour son résumé. Le code retire du texte les adresses e-mail, numéros, mots de passe et clés qu’il reconnaît ; il ne voit pas un nom écrit dans une phrase.
- Une demande supprimée vide aussi les messages du bot sur elle, dans Telegram. Une panne de Telegram ne perd aucune demande : le bot dit à son retour ce qui attend encore, une fois, et une réponse ne part jamais deux fois. Telegram jette après 24 heures ce que notre serveur n’a pas lu : une réponse écrite pendant une panne plus longue est à refaire.
- Ce que l’éditeur écrit au bot et qui ne part pas (une photo, un message hors d’une demande) reçoit une phrase qui dit pourquoi, et s’efface de la conversation après un jour.
- `/admin` : « Relier Telegram » donne un lien valable dix minutes, une fois. La ligne dit ensuite si Telegram répond, si le son est coupé, et quoi faire en cas de panne. « Délier » oublie le compte et vide les messages du bot.
- Le serveur interroge Telegram : aucune adresse nouvelle n’est ouverte. La clé du bot ne paraît dans aucune erreur, et le bot n’obéit qu’au compte relié.
- La page Vie privée nomme Telegram, dans les trois langues, dès que le réglage est à `true` : ce qu’il reçoit, ce qu’il ne reçoit pas, et pour combien de temps.
- `serve --support-telegram`, `"support": {"telegram": true}` dans `config.json` et le fichier `telegram.key` (`MESHINSIGHT_TELEGRAM_KEY_FILE`) mettent Telegram en service. Le lanceur de `deploy/home/` passe l’option sauf en répétition. Mise en service : [deploy/home/README.md](deploy/home/README.md#le-bot-telegram). Guide de l’éditeur : [docs/support.md](docs/support.md#telegram).
- Pour revenir à une version d’avant la 2.92, retirez d’abord `telegram` de la section `support` : elle ne connaît pas ce réglage, fermerait le support et ne publierait plus le site.

## 2.91.1 — Le filtre du support reste rapide

Aucun chiffre publié ne change.

- Support : le filtre qui cherche les mots de passe et les clés dans une demande pouvait mettre un temps sans fin sur certains textes, et bloquer tout le serveur pendant ce temps. Il lit maintenant n’importe quel texte en quelques millièmes de seconde, et reconnaît les mêmes choses qu’avant. Les versions 2.89 à 2.91 sont concernées.

## 2.91.0 — Une ligne téléphonique d’aide MeshCore

Les agents du support répondent aussi au téléphone, en français, en néerlandais et en anglais. Fermée par défaut : sans numéro, le site n’en dit pas un mot. Aucun chiffre publié ne change.

- Lotte décroche et passe l’appel à Bram (réseau et radio), Inès (site et appli) ou Victor (vie privée et accès). Ils cherchent dans les mêmes documents et les mêmes chiffres que l’équipe écrite, et le code contrôle chaque phrase avant qu’elle soit dite. Aucune personne ne prend l’appel, et la ligne ne rappelle jamais.
- Rien n’est écouté avant l’accord de l’appelant : un message enregistré dit que des IA répondent et ce que devient l’appel, puis attend la touche 1. La touche 0 donne les droits et un autre moyen.
- Ce que les agents ne peuvent pas régler devient une demande : ils la relisent, l’appelant dit oui, et l’équipe la traite par écrit. Il entend la réponse en rappelant avec son numéro de dossier, ou la lit sur la page Support s’il y a pris un code à 6 chiffres. Cette page montre alors l’appel en direct.
- Quand elle reconnaît un danger ou une détresse, la ligne donne le bon numéro (112, 0800 32 123 ou 1813) avant toute autre phrase, même quand elle ferme pendant l’appel, et ne propose pas de noter une demande. Tout ce qu’elle dit parce qu’aucune IA n’a répondu commence par le 112, et les messages « fermé » et « occupé » le donnent. Elle ne peut pas appeler les secours elle-même.
- Aucun son n’est gardé, et le numéro de l’appelant n’est pas écrit chez nous : seulement une empreinte, 35 jours. Ses paroles sont effacées à la fin de l’appel. On efface un appel en le disant, puis en répondant oui, et une demande d’avant avec son numéro de dossier et la touche 9, même quand le budget a fermé la ligne.
- Limites : un appel à la fois, 6 minutes par appel, 200 minutes par mois pour la ligne ; 8 appels par jour et 40 minutes en 30 jours par personne. Le téléphone prend au plus 40 % du budget de l’équipe : au-delà, il ferme seul.
- Fournisseurs : Telnyx pour le numéro et les appels, ElevenLabs pour entendre et parler, Anthropic pour répondre. La page Vie privée les nomme dès qu’un numéro est réglé. `node erase` couvre l’appel en cours.
- `/admin` : l’état de la ligne, ses minutes, et les demandes venues par téléphone.
- API : `/api/v1/support` gagne `team.phone` (absent sans ligne), `POST /api/v1/support/phone` donne un code, `GET /api/v1/support/thread` répond `waiting` (404) tant que ce code attend, et un parcours peut contenir les étapes `ring`, `talk` et `hangup`.
- `serve --support-phone`, `team.phone` dans `config.json` et le fichier `phone.key` (`MESHINSIGHT_PHONE_KEY_FILE`) la mettent en service. Le lanceur de `deploy/home/` passe l’option sauf en répétition. Ce qu’il faut faire avant de l’ouvrir, essais et coûts : [deploy/phone/README.md](deploy/phone/README.md). Guide de l’éditeur : [docs/support.md](docs/support.md#le-téléphone).
- Pour revenir à une version d’avant la 2.91, retirez d’abord `phone` de la section `team` : elle ne connaît pas ce réglage et éteindrait toute l’équipe.

## 2.90.0 — Les photos d’un scan 3D préparées par une machine du site

Préparer les photos d’un scan prenait un quart d’heure au serveur. Une autre machine de l’éditeur peut maintenant le faire, plus vite. Aucun chiffre publié ne change.

- Le site confie les photos à un worker **de confiance et équipé pour cela** (`BEMESH_WORKER_PHOTOS=1` à l’installation). S’il est éteint ou échoue, le site les prépare lui-même, comme avant.
- Les bénévoles ne reçoivent toujours que des silhouettes en noir et blanc. La page « Vie privée » dit maintenant que les photos peuvent passer par un autre ordinateur du site.
- Rien ne reste d’une photo sur cette machine : elle travaille en mémoire, sans fichier d’échange. Le site supprime les photos du stockage de calcul dès qu’il a la réponse, que le propriétaire efface son scan ou qu’un déploiement l’arrête, et dans l’heure s’il s’arrête sans prévenir.
- Workers : une tâche privée dont le bail est perdu n’envoie plus son résultat, et un résultat déjà envoyé survit à un redémarrage du site. Un déploiement pendant un entraînement ou une recherche d’emplacements ferme la tâche au lieu de la laisser tourner pour rien.
- Installateur : relancé à la main après une mise à jour faite par `root`, il reprend le jeton du worker au lieu d’en demander un nouveau, qui perdait son classement et sa confiance.
- Stockage : un gros envoi n’est plus coupé après 20 secondes tant qu’il avance.
- Mise en service : [deploy/compute/README.md](deploy/compute/README.md#préparer-les-photos-des-scans).

## 2.89.0 — Une équipe de support IA, dans un bureau en 3D

Cinq agents IA répondent aux demandes des visiteurs, sur le site et par e-mail. Chacun peut suivre la sienne, de bureau en bureau, sur la nouvelle page « Support ». Aucun chiffre publié ne change.

- **Dès cette version, l’équipe répond seule sur un serveur lancé par `deploy/home/`, si `/admin` est configuré et si Merle a sa clé** : aucune réponse n’est relue avant de partir. Ailleurs, il faut `serve --support-team`. Pour garder les demandes pour vous, mettez `"team": {"enabled": false}` avant de déployer. L’interrupteur de `/admin` l’arrête aussi, en dix secondes au plus : la page dit alors que les demandes attendent son retour, sauf si vous répondez avant.
- **Les demandes déjà reçues restent à vous**, comme celles écrites pendant que l’équipe est éteinte ou depuis une page d’avant cette version : leur auteur a lu qu’une personne répondrait. « Rendre à l’équipe » en confie une aux agents.
- Lotte trie, Bram (réseau et radio), Inès (site et appli) ou Victor (vie privée et accès) cherche et écrit, Nora vérifie et envoie. Merle leur donne les chiffres du réseau. Aucun ne peut agir sur un nœud, un compte ou une autre demande.
- Merle et l’équipe lisent aussi la documentation de MeshCore : la FAQ, les commandes d’un répéteur et celles d’une radio compagnon, livrées avec le site (licence MIT). Ils répondent donc sur l’application, le firmware et les radios. Pour les réglages belges, les textes du site l’emportent.
- Quand aucun document ne répond, Bram et Inès peuvent poser une question technique à internet, par Anthropic. Elle part seule, sans la lettre, et le code la refuse s’il y reconnaît une adresse, un numéro ou une clé. La réponse dit que cela vient d’internet et nomme le site. `"team": {"web": false}` l’empêche.
- Une question juridique, une faille de sécurité, une propriété à prouver, une réponse incertaine ou quelqu’un qui veut une personne : la demande est pour l’éditeur, en tête de `/admin`, avec une notification.
- Chaque réponse dit d’abord qu’une IA l’a écrite et envoyée sans relecture, au nom de qui, et comment joindre une personne.
- Page « Support » (`/support`, en trois langues), liée depuis le menu, la recherche, la carte et Merle. Elle remplace le formulaire et les demandes du tableau de bord ; les anciens liens privés et les anciennes notifications y mènent. Tout y est en texte : les étapes, la réponse, un message de plus, fermer, supprimer, revoir le trajet. Le navigateur garde les clés de 30 demandes au lieu de 5. Le sujet est facultatif : sans lui, la demande porte ses premiers mots. Le lien d’un e-mail ouvre la page dans la langue de la lettre.
- Le bureau est une scène en 3D, de jour en thème clair et le soir en thème sombre : cinq personnes à leur table, une boîte aux lettres, un merle sur son perchoir. La lettre jaune passe de main en main au fil des vraies étapes. Elle ne se charge que sur cette page, avec WebGL 2, et attend qu’on la demande en économie de données ; sinon une image fixe la remplace. Avec la réduction des animations, elle change de plan sans bouger. three.js (MIT) arrive pour elle seule.
- La boîte mail est facultative (`team.mail.address` et un fichier `mail.key`) et reste celle de l’éditeur : l’équipe ne prend que les lettres qu’un expéditeur authentifié lui adresse directement, les range dans le dossier `Support` et laisse tout le reste non lu. Une lettre part une seule fois, même après une coupure.
- Budget à part de celui de Merle : 5 $ par jour et 30 $ par mois par défaut, 1 $ au plus par passage d’une demande. Une même personne n’en prend pas plus de 15 % par jour, et le courrier pas plus de la moitié : personne ne peut arrêter l’équipe pour tous les autres. La part est vérifiée avant chaque passage : le dernier peut la dépasser de son propre coût.
- `/admin` : ce qui est pour vous et ce qui est chez l’équipe, le parcours de chaque demande, « Rendre à l’équipe » et « Reprendre », la dépense, l’état de la boîte, les lettres non remises ou à vérifier.
- API : `/api/v1/support` gagne `team`, `/api/v1/support/thread` gagne `title`, `steps` et `stage`, un message peut venir de `agent`, et `/api/v1/support/thread/live` donne les étapes en direct.
- Vie privée : les trois pages disent qui lit et qui répond selon ce qui est en service, et nomment Anthropic et Hostinger. `node erase` couvre les étapes et les lettres. Une demande supprimée retire aussi ses lettres de la boîte.
- Guide de l’éditeur : [docs/support.md](docs/support.md). Mise en service : [deploy/home/README.md](deploy/home/README.md#léquipe-ia-et-la-boîte-mail).

## 2.88.1 — Le premier vrai scan passe

Le premier répéteur scanné sur le terrain était refusé deux fois malgré de bonnes photos. Aucun chiffre publié ne change.

- Scan 3D : quelques gros plans où le détourage oublie l’antenne ou la fixation ne les effacent plus du modèle. Le site compare d’abord toutes les découpes, rend à chacune ce qu’elle a oublié et lui retire ce que les autres ne montrent pas : hauban, câble, pied. Les photos prises du même côté partagent une voix.
- Le mât s’arrête sous l’équipement même quand l’antenne est plus fine que lui.
- Sur ce scan, la ressemblance des contours passe de 0,45 à 0,85 (0,75 exigé), et reste au-dessus de 0,80 sans un quart des photos. Les deux scans d’essai gagnent un point. Les workers ne changent pas.

## 2.88.0 — Son vrai répéteur en 3D sur la carte

Le propriétaire d’un répéteur peut le scanner avec son téléphone. Son modèle remplace l’équipement commun sur la carte 3D. Aucun chiffre publié ne change.

- Scanner dans la page « Mon répéteur » : la caméra guide tout autour, montre les côtés qui manquent, écarte les photos floues et déclenche seule. On peut aussi importer des photos ou une vidéo. Les photos restent sur le téléphone jusqu’à ce que le site les ait : une coupure ou une page fermée n’en perd aucune.
- Tout est automatique. Le site place les photos et découpe le répéteur ; l’ordinateur d’un bénévole cherche la forme ; le site la vérifie, la lisse et la peint, la compare à des photos mises de côté, puis la publie. Sinon, la page dit quoi reprendre, avec les photos des deux côtés du trou.
- Les bénévoles ne reçoivent que des silhouettes en noir et blanc : aucune photo, ni nom, clé ou lieu. Les photos sont effacées une fois le modèle publié, ou après 48 heures (sept jours au plus si un calcul reste bloqué).
- Carte 3D : l’équipement scanné est posé sur le mât, qui montre toujours le trafic. Sur la page du répéteur, on tourne le modèle à la main.
- `/api/v1/repeaters/<clé>` gagne `model` (adresse et date), et `/api/v1/repeaters/models` donne la liste. Signaler une description masque aussi le modèle ; masquer, effacer ou abandonner le répéteur l’efface.
- Workers communautaires : nouveau travail `repeater-mesh-v1`, sur le processeur, y compris sur un Raspberry Pi 4 ou 5 de 4 Go. L’installateur lui prête les 1,5 Go de mémoire nécessaires à partir de quatre cœurs et de 2,5 Go de mémoire vive. Le site recalcule tout ce qui touche à la surface et refuse une réponse qui en diffère, même d’une seule case : un bénévole ne peut rien écrire sur le répéteur d’un autre.
- Désactivé par défaut : `"repeaters": {"enabled": true, "scans": true}` et un bucket privé l’activent (voir [deploy/home/README.md](deploy/home/README.md#scans-3d)). Installez d’abord le nouveau `deploy/vps/backup.sh`, qui ne copie plus ce que les bénévoles reçoivent. L’image de l’origine grossit de 0,4 Go.

## 2.87.0 — Revendiquer et décrire son répéteur

Le propriétaire d’un répéteur peut prouver qu’il est à lui, sans compte, et dire de quoi il est fait. Aucun chiffre publié ne change.

- Page « Mon répéteur » (`/mon-repeteur`, `/mijn-repeater`, `/my-repeater`), liée depuis le menu, la fiche et la page de chaque répéteur, et « Mon nœud ». On cherche son répéteur, on lui donne quelques minutes un code comme nom, on envoie une annonce : sa signature fait la preuve. On remet ensuite le nom habituel et on décrit : matériel, antenne, gain, hauteur, puissance, alimentation, remarques.
- Un lien privé rouvre la page sur un autre appareil. La dernière preuve l’emporte : qui tient la radio aujourd’hui tient la description.
- La description paraît dans la fiche du tableau de bord, sur la page du répéteur et sous `/api/v1/repeaters/<clé>`. Elle n’entre ni dans `report.json`, ni dans l’analyse, ni dans la note de santé.
- « Signaler cette description » la masque tout de suite, jusqu’à la vérification de l’éditeur. Masquer ou effacer un nœud efface aussi sa description.
- « Mon nœud » met en garde contre un lien reçu de quelqu’un, plus seulement contre un code.
- « Mon nœud » : un code est reconnu en minuscules, avec une espace devant ou à côté de l’ancien nom, et n’est jamais publié comme nom, même ainsi. Les nouveaux codes contiennent au moins un chiffre ; un code sans chiffre, demandé avant la mise à jour, est à redemander.
- Export et effacement (`/noeud`, commande `node`) comprennent la preuve et la description. Les trois pages Vie privée les décrivent là où la page est activée, et Merle sait expliquer comment faire.
- Désactivé par défaut : `"repeaters": {"enabled": true}` l’active, avec `serve --repeaters-db` (voir [deploy/home/README.md](deploy/home/README.md#page--mon-répéteur-)).

## 2.86.0 — Le pilote « Scan de rue » est retiré

Le pilote qui photographiait la rue en marchant disparaît en entier. Des scans de répéteurs, faits par leurs propriétaires, le remplaceront. Aucun chiffre publié ne change.

- Retirés : les pages `scan.html`, `scan.en.html` et `scan-viewer.html`, l’API `/api/v1/scan`, les commandes `scan-*`, les options `--scan-db`, `--scan-admin` et `--region-code` de `serve`, la reconstruction 3D, le floutage et leur image de worker. Les anciennes adresses répondent 404.
- `report.json` et `/api/v1/wardrive` perdent le champ facultatif `wardrive.candidates`, qui n’a jamais été activé par défaut. `schema_version` ne change pas.
- Une configuration qui contient encore un bloc `street_scan` peut le garder : il est ignoré.
- Le menu du site national renvoie vers « Réseaux belges », comme les autres sites.
- Vie privée : les trois pages ne parlent plus du scan ni des zones candidates.
- L’image de l’origine n’embarque plus PyTorch ni OpenCV, et la sauvegarde ne copie plus le bucket des photos. Les données du pilote ont été effacées de la production le 28 décembre 2026.

## 2.85.0 — Une carte vivante

La carte en 3D devient un paysage, à l’heure et au temps qu’il fait. Aucun chiffre publié ne change, et le plan à plat non plus.

- Le soleil est à sa vraie place : sa hauteur donne la couleur de la lumière et la longueur des ombres. La nuit, les villes et les fenêtres s’allument.
- La météo est celle du moment (Open-Meteo) : nuages poussés par le vrai vent, pluie, neige qui reste au sol, brouillard, orages. De près, c’est celle de l’endroit affiché, avec le nom de la ville. Les avions sont les vrais (adsb.lol), à leur place et à leur altitude ; survoler un vol de ligne donne son numéro.
- Des bois là où il y a des bois, des champs, de l’eau qui brille, des maisons ; de près, chaque bâtiment a sa place et sa taille (OpenStreetMap). Églises, beffrois, moulins, phares et éoliennes sont les vrais, l’Atomium et la butte du Lion aussi.
- Ça bouge : trains, voitures, péniches et cyclistes sur leurs vraies lignes, oiseaux qui battent des ailes, montgolfières par temps calme. Ils sont là pour la vie du paysage et ne mesurent aucun trafic.
- Les saisons : vergers en fleur, feuilles qui jaunissent et tombent, arbres nus en hiver, cultures qui changent de couleur.
- Les fêtes : Saint-Nicolas, Noël, Nouvel An avec un feu d’artifice toute la nuit, Pâques, fête nationale avec le sien le soir du 21 juillet, et Halloween.
- Les répéteurs restent devant, dans une clairière, et la couverture radio se dessine par-dessus le sol peint. Le décor s’efface quand la carte montre un incident, une fiche, les provinces ou une heure passée. Le bouton « Décor vivant » l’éteint et le choix est retenu ; « Suspendre l’animation » et la réduction des animations le figent. Une machine trop lente dessine moins de choses.
- Le navigateur ne parle qu’au site : `/api/v1/sky` garde en mémoire une réponse pour le pays et une par endroit regardé de près (à 10 km près), les mêmes pour tout le monde, demandées seulement quand quelqu’un regarde. Sans lui, le soleil, les saisons et les fêtes restent. Désactivé par défaut : `"sky": {"enabled": true}` l’active.
- Les modèles sont faits dans Blender (`scripts/blender/` : `scenery.py`, `movers.py` et `festive.py`) et ne se chargent qu’avec la 3D.

## 2.84.0 — Le voyage d’un message, et de vrais répéteurs sur la carte

Aucun chiffre publié ne change.

- Rejoindre : un film de douze secondes, « Le voyage d’un message », montre comment un message va d’une petite radio à un toit, à une colline, puis à son destinataire. En boucle, muet jusqu’à ce qu’on demande le son (forêt, cloche, relais, et une note par trait de lumière, placés autour de la tête au casque), avec un bouton pause ; les quatre étapes sont écrites dessous. Il ne se charge qu’à l’approche de l’écran, et pas du tout avec la réduction des animations, où une image fixe le remplace.
- Carte en 3D : de près, chaque colonne devient un répéteur solaire. Le mât suit toujours les relais des 24 dernières heures, une bague porte la couleur de l’état et le symbole reste au sommet. De loin rien ne change, et les colonnes restent si le modèle ne se charge pas.
- Carte en 3D : le sol était décalé d’une demi-cellule (environ 100 m), ce qui enterrait ou soulevait le pied des répéteurs vus de près.
- Le moteur 3D de la carte n’est plus dans l’application : il se charge quand la carte se soulève. S’il ne vient pas, le choix revient sur « Plan ».
- Serveur : les fichiers de `vendor/` se lisent par morceaux (`Range`), ce que Safari exige pour une vidéo, et la politique de sécurité admet les vidéos du site lui-même.

## 2.83.0 — Lire les canaux MeshCore

Une page permet de lire les canaux publics et de suivre ses canaux privés. Elle ne fait que lire. Aucun chiffre publié ne change.

- Page « Canaux » (`/canaux`, `/kanalen`, `/channels`), liée depuis le menu : le canal Public, les canaux `#nom`, et un canal privé avec sa clé (hexadécimal, base64 ou lien `meshcore://`). Rien n'est lu avant d'avoir choisi un canal, et les moteurs de recherche sont priés de ne pas l'indexer.
- Le serveur ne déchiffre rien : il donne à tout le monde les messages de canal des 7 derniers jours, chiffrés. La clé d'un canal privé ne quitte pas l'appareil ; « Oublier ce canal » l'efface avec les messages gardés.
- Pas de notification quand la page est fermée : elle rattrape son retard à l'ouverture.
- `channel withdraw <référence>` retire un message et efface son contenu de la base ; `channels.hidden_names` écarte un nom des canaux publics. Masquer un nœud ne retire pas ses messages : rien ne les rattache à une clé publique.
- Vie privée : les trois pages décrivent les canaux là où ils sont activés, et gardent l'ancienne promesse ailleurs.
- Désactivé par défaut : `"channels": {"enabled": true}` l'active.

## 2.82.0 — Où passe le soleil à l'endroit d'un nœud solaire

Un nœud solaire manque d'énergie en décembre, quand le soleil reste bas et qu'un toit ou un arbre suffit à le cacher. Une page montre où il passe, et le téléphone le vérifie sur place. Aucun chiffre publié ne change.

- Page « Soleil d'un nœud solaire » (`solar.html`, `solar.nl.html`, `solar.en.html`), liée depuis le menu : choix du lieu (ville, position ou coordonnées) et du jour, lever, coucher, durée du jour, diagramme de la course du soleil et tableau heure par heure.
- Sur un téléphone, la course du soleil se dessine sur l'image de la caméra. On vise le sommet d'un obstacle avec la croix et la page dit s'il cache le soleil ce jour-là, entre quelles heures, ou si c'est trop juste pour le dire.
- Le nord vient de la boussole, corrigée de la déclinaison magnétique, avec son incertitude affichée. On le règle en visant le soleil ou un repère de direction connue.
- Position calculée selon les équations de la NOAA : 0,011° d'écart au plus avec JPL Horizons sur 1 913 instants de jour (Bruxelles 2026, Arlon 2027, Ostende 2030), et les mêmes levers et couchers que l'US Naval Observatory, à la minute.
- L'image, la position et les capteurs restent sur le téléphone. La page « Vie privée » le dit.

## 2.81.0 — Partager une image par un lien

Une photo envoyée à un groupe porte souvent la position de la maison. Le site peut maintenant la partager sans cela, pour un temps choisi. Aucun chiffre publié ne change.

- Page « Partager une image » (`/partage`, `/delen`, `/share`) : une image JPEG, PNG ou WebP de 15 Mo au plus, gardée 1 heure, 1 jour, 7 jours ou 30 jours, et un lien `/i/…` impossible à deviner. Sans compte. Le navigateur qui l'a envoyée peut la supprimer plus tôt.
- Le serveur retire les métadonnées avant d'enregistrer (`imageclean.py`) : EXIF et position GPS, XMP, IPTC, commentaires, vignettes, noms dans le profil de couleurs, et ce qui suit la fin de l'image (vidéo d'une photo animée, image d'avant le recadrage). Il ne garde que ce qui sert à l'affichage, dont l'orientation ; les pixels ne sont pas recompressés. Un format qu'il ne sait pas nettoyer (HEIC, GIF, AVIF, SVG) est refusé.
- À l'heure dite, le lien cesse aussitôt et l'objet est effacé du bucket R2 privé, normalement dans la minute. Aucun cache ne garde l'image.
- Chacun peut signaler une image : elle est masquée tout de suite, et le propriétaire reçoit une demande dans `/admin`.
- La page vie privée décrit ces images quand la page est en service.
- Désactivé par défaut : `BEMESH_IMAGES=1` et un bucket l'activent (voir [deploy/home/README.md](deploy/home/README.md#page--partager-une-image-)).

## 2.79.0 — Merle connaît la tropo

- Assistant : nouvel outil `tropo`. Merle donne la prévision à trois jours pour la Belgique ou une commune, le moment le plus fort, l'indice de chaque jour de la dernière semaine et les liens inhabituels de plus de 60 km. Il cherche aussi dans le texte de la page tropo, là où elle est activée.
- `tropo.json` publie en plus la dernière semaine de l'archive (`past` : indice belge et liens inhabituels, heure par heure), sans nommer de nœud.
- La part fixe de chaque question grandit d'environ 180 jetons.

## 2.78.0 — L'historique tropo est conservé

La prévision tropo ne gardait que son dernier état, et les réceptions brutes sont effacées après une semaine. Tout est maintenant archivé. Aucun chiffre publié ne change.

- L'indice de chaque heure, pour la Belgique et les 120 points de la grille, et le nombre de liens inhabituels de plus de 60 km entendus à chaque heure entrent dans la table `hourly` (portée `tropo`), sans migration et sans nommer de nœud. Chaque renouvellement redemande les deux derniers jours pour combler une panne.
- Le modèle radio et la couverture ne lisent pas l'indice : essayé sur 27 jours, il n'a pas d'effet net à moins de 60 km et son gain au-delà n'est pas prouvé. Mesures dans [docs/etude-modele-radio.md](docs/etude-modele-radio.md), section 11.

## 2.77.0 — Une prévision de la propagation tropo

Certains jours, l'air courbe les ondes vers le sol et des nœuds s'entendent bien plus loin que d'habitude. Une page le prévoit à trois jours. Aucun chiffre publié ne change : ni la couverture ni le modèle radio ne lisent cette prévision.

- Page « Prévision tropo » (`tropo.html`, `tropo.nl.html`, `tropo.en.html`), liée depuis le menu : une carte de la Belgique et de ses voisins, un curseur par pas de trois heures, le moment le plus fort, et le nombre de liens inhabituels de plus de 60 km entendus dans la fenêtre d'analyse, sans nommer les nœuds.
- `tropo.py` calcule l'indice (plus forte baisse de la réfractivité, UIT-R P.453, dans les 1 600 premiers mètres) avec les données d'Open-Meteo (CC BY 4.0), renouvelées toutes les six heures. Si le service ne répond pas, la dernière prévision reste affichée avec son heure.
- Mesure du 20 novembre au 18 décembre 2026 : 0,4 lien inhabituel par heure quand l'indice belge est sous 80, 2,6 à partir de 100. Peu d'épisodes portent cet écart.
- Désactivé par défaut : `"tropo": {"enabled": true}` l'active.

## 2.76.3 — La production passe sur un VPS

Le site tourne sur un VPS en France, la base de données chez PlanetScale à Francfort, les fichiers et les sauvegardes dans R2 (Union européenne). Aucun chiffre publié ne change. Voir [deploy/vps/README.md](deploy/vps/README.md).

- Vie privée et mentions légales : les trois pages nomment les nouveaux prestataires (Contabo, PlanetScale) et disent où sont les données et les sauvegardes.
- Installateur des workers : une mise à jour oublie les anciens hôtes de stockage (`s3.bemeshlink.app` et DigitalOcean) et demande l'actuel. Relancez `worker-install` sur un worker déjà en place si ses tâches échouent.
- Installateur des workers : `BEMESH_WORKER_GPU_CPUS` et `BEMESH_WORKER_GPU_MEMORY_MB` fixent la taille du worker GPU, qui n'avait pas assez de mémoire pour l'apprentissage.
- Installateur des workers : le cache d'un nouveau worker GPU appartenait au mauvais utilisateur (Docker recopie le propriétaire de l'image tant que le volume est vide), et le worker calculait sur le processeur. Relancez `worker-install` si son journal affiche `GPU unavailable (PermissionError)`.
- Localisation : les calculs passent par des processus et non plus par des fils, qui s'attendaient les uns les autres. Mêmes résultats, environ trois fois plus vite sur 8 cœurs.
- Image : `--build-arg GPU=0` laisse de côté CuPy et ses bibliothèques CUDA.

## 2.76.2 — Le vert de la couverture commence à une chance sur deux

La carte de couverture peignait ses trois classes (20, 50 et 80 %) avec la même encre verte. Le 24 décembre 2026, 66 % de la surface verte était dans la classe 20–50 %, où un portable échoue plus souvent qu'il ne passe. Aucun chiffre publié ne change.

- Carte et accueil : le vert commence à 50 %. La classe 20–50 % est grise. La légende dit ce que chaque classe veut dire dans la rue, avec des mots qui tiennent face aux essais de terrain (71, 58 et 47 % de réponses pour les trois classes, de la meilleure à la moins bonne).
- Les essais de terrain s'affichent avec la couverture : carré plein où au moins la moitié des essais ont reçu une réponse, carré vide sinon. Sans carré, la couverture est seulement calculée. L'interrupteur « Mesures de terrain » les masque toujours.
- Planificateur : mêmes classes et mêmes couleurs. Il peignait en vert dès 2 % de chance.
- Wardriving : un carré où moins d'un essai sur deux a reçu une réponse est gris, et non plus vert pâle.
- « Puis-je me connecter ici ? » : la barre n'est verte qu'à partir de 50 %. La note ne dit plus que le calcul est plutôt trop bas : les chances élevées se sont révélées trop hautes.
- La légende et les cartes lisent les mêmes seuils et les mêmes encres (`atlas.js: coverageClasses`).

## 2.76.1 — Merle nomme les vues comme le menu

- En français et en néerlandais, Merle appelle les vues par le nom que montre le menu (« Suis-je entendu ? », « Word ik gehoord? ») et non par leur nom anglais. Les noms sont lus dans les traductions du site, donc ils ne peuvent pas s'en écarter.
- `assistant eval` ne refuse plus trois réponses justes : des milliers écrits avec une virgule ou un point, « (SF) : 8 », et le compte du Hainaut, qui est celui des répéteurs suivis comme sur le site.

## 2.76.0 — Le nouveau visage de Merle

Merle garde son nom et change de visage et de voix. Le modèle, les outils, le budget, l'API et la disposition du panneau ne changent pas, ni aucun chiffre publié.

- Visage : la dalle noire du logo est coupée par sa diagonale, et l'on y reconnaît un merle, noir sur jaune, au bec jaune. Tête levée quand il cherche, bec grand ouvert quand il répond, œil fermé et pastille quand une personne suit la demande, tête basse et grise quand il est indisponible.
- Voix : il parle à la première personne pendant l'attente (« Je regarde les pannes… » au lieu de « Lecture des pannes »), et son accueil dit ce qu'il fait, en français, néerlandais et anglais.
- Indisponible, il dit aussi que le reste du site fonctionne.
- Consignes du modèle : seules la phrase d'identité et la partie « Who you are » changent. Quand il ne sait pas, il le dit d'abord, puis pourquoi, puis ce que l'on peut vérifier.

## 2.75.0 — Localisation des répéteurs par leurs liens

`placement.py` estime où se trouve un répéteur à partir des liens lus dans les chemins de flood, des réceptions des observateurs et du wardriving, avec une zone à 50 % et une zone à 80 %. C'est un **diagnostic** : aucune position publiée ni aucun modèle ne change, et les coordonnées estimées ne quittent pas le terminal de l'opérateur.

- `nodes[].location_estimate` couvre 1 206 nœuds du rapport au lieu de 15 (export national du 23 décembre 2026 ; 1 124 ont des zones). Champs ajoutés : `sources`, `anchors`, `radius50_km`, `radius80_km`, `modes`, `declared_rank`. Un répéteur qui n'annonce pas de position est compté (`undeclared`), jamais placé.
- Test sur des répéteurs dont la position était cachée, pli final ouvert une seule fois (279 localisés sur 413, dont 281 actifs) : erreur médiane 2,31 km, P75 4,23, P90 10,44. La zone à 80 % contient la position annoncée dans 80 % des cas. Sur les 31 répéteurs entendus par un observateur, 1,51 km contre 5,09 km pour l'observateur au meilleur SNR et pour le centroïde pondéré par le SNR.
- Limite : sur les deux répéteurs de ce pli que `localization.py` sait placer, il reste plus précis (0,18 km contre 0,51). Son verdict garde donc la priorité, et `localization.links_apply` vaut `false`.
- Une correction de l'ancien estimateur est refusée quand la zone à 80 % des liens contient la position annoncée.
- Commande `locate` : estimations dans le terminal de l'opérateur, sans coordonnées pour un répéteur `undeclared`.
- Les longueurs de liens et de paires de préfixes publiées partent de la position annoncée, même quand une position corrigée sert en interne : elles auraient permis de la retrouver.
- `scripts/bench_placement.py` rejoue la validation. L'étape `localization` passe de 0,8 à 43 s ; sans NumPy, les liens sont ignorés au-delà de 200 ancres.

## 2.74.0 — Carte en 3D, chargement plus rapide et chiffres recomptés

Suite d'un nouvel audit de tout le site : chaque chiffre affiché a été recalculé depuis le rapport de production, chaque vue parcourue en trois langues, du téléphone au grand écran.

**Ce qui change sur le site**

- Carte en 3D, sur l'accueil, Incidents et Carte : la même carte se soulève et s'incline. Le sol est l'altitude mesurée ; la hauteur d'une colonne suit les relais du répéteur en 24 heures ; les paquets relayés courent de l'un à l'autre. Elle remplace l'ancienne vue Relief, et s'arrête quand on demande moins d'animations.
- Chargement : l'application, les polices et les deux grandes grilles sortent de la page vers `vendor/`, sous un nom qui suit leur contenu ; le navigateur et Cloudflare les gardent. La page reste lisible hors ligne et depuis un fichier.
- Une analyse dont les règles ont changé n'est plus comparée à la semaine d'avant dans la bande des 7 jours.
- Une portée qu'aucune distance n'atteint s'affiche « jamais 50 % » au lieu de « < 0,1 km ». Un biais de wardriving qui n'est qu'une limite s'affiche comme une limite, sans marge d'erreur.
- Téléphone et tablette : plus aucun débordement de 320 à 1 440 px, cibles tactiles de 44 px, focus rendu à l'endroit attendu quand une fiche se ferme, thème à fort contraste pris en charge.
- Merle cherche maintenant dans tout le site, par le sens : une base vectorielle couvre les textes de chaque vue et page, et une fiche par répéteur, observateur, province et constat. Il répond ainsi sur les observateurs, le modèle radio, la fiabilité des prévisions, les paquets ou les horloges, qu'il ignorait. Le vecteur sert à trouver ; les chiffres viennent toujours de l'analyse en cours. Deux questions suivantes sont proposées sous sa réponse.
- Une adresse courte tapée avec une barre finale (`/statut/`) mène à la page.

**Chiffres publiés qui changent**

Rapport de production du 23 décembre 2026.

| Chiffre | Avant | Après |
|---|---:|---:|
| Identités tirées de leurs propres annonces | 111 % | 98 % |
| Répéteurs plus entendus, pilier Vivacité | 102 | 18 |
| Répéteurs suspendus à un seul autre, Planificateur | 59 | 18 |
| Trafic de Flandre orientale, accueil | 42 % | 44 % |
| Retour en service | moyenne des seules pannes finies : 12,3 h | médiane, pannes en cours comprises |

- Wardriving : le modèle avant correction est noté sur les mêmes pings de portables que le modèle corrigé. Un ping auquel seuls des répéteurs disparus depuis ont répondu compte comme un échec de la carte d'aujourd'hui (17 pings sur 900 ; log loss hors pli 0,647 → 0,588). C'est la mesure qui se corrige, pas la prévision : en rue, la carte ne classe toujours pas mieux que le hasard les pings suivants.
- Prévision à 24 h : elle tient aussi compte de la part des jours passés où le répéteur a été entendu. Sur 24 883 prévisions du 8 au 18 décembre, hors apprentissage : log loss 0,2439 → 0,2399, écart [0,0024 ; 0,0057].
- Relais d'un paquet : un lien lu entre deux sauts à candidat unique pèse plus, dans la mémoire du réseau, qu'un lien déduit. Sauts de 2 et 3 octets tronqués à 1 octet puis résolus de nouveau, 14 jours hors réglage (176 036 sauts) : exactitude 96,6 % → 98,8 %, écart [0,8 ; 4,9] points ; parmi les réponses données comme sûres, 1,15 % → 0,15 % d'erreurs. Ce test est favorable, la mémoire connaissant déjà la plupart de ces liens. Mesure prudente, hashs longs cachés pour la moitié des répéteurs : 90,7 % → 91,6 %, et les répéteurs cachés n'y gagnent rien.
- Livraisons : la part habituelle d'un lien suit ce que font les liens déjà comptés. Liens du lendemain (284 427) : log loss 0,1286 → 0,1264, erreur de calibration 0,010 → 0,002. La carte et le Planificateur ne changent pas.
- Marges de liaison : comptées depuis le seuil de décodage ajusté, celui de la vue Radio, au lieu du seuil théorique.

**Mesures de chargement** (téléphone de 390 px, processeur ralenti 4 fois, 4G lente)

| Mesure | Avant | Après |
|---|---:|---:|
| Plus grand élément affiché | 4,9 s | 0,4 s |
| Prête à l'usage, première visite | 5,2 s | 5,1 s |
| Prête à l'usage, visite suivante | 5,0 s | 2,2 s |
| Décalage de mise en page | 0,101 | 0,003 |
| Téléchargé à la visite suivante | 1 672 Ko | 807 Ko |

**Rapport** : `uptime.mttr_median_h` et `uptime.open`, `incidents.areas_closed`, `bound` sur les biais de wardriving, `n` sur ses scores ; `null` au lieu de 0 pour une portée inexistante.

## 2.73.0 — Vivacité : un répéteur en panne ne reste plus « en service » à cause de sauts ambigus

- Vivacité : un saut d'un octet désigne une dizaine de répéteurs, et l'attribuer au plus probable gardait « en service » des répéteurs muets depuis des jours (BE-BRU-ARB02 : plus aucun relais certain depuis le 16 décembre, affiché à 100 %). Un répéteur déjà identifié par des sauts de 2 octets ou plus n'est désormais jugé que sur ces relais-là et sur ses annonces. Ceux qu'on n'entend que sur 1 octet restent jugés comme avant.
- Clé remplacée : l'ancienne clé d'un répéteur réinstallé (même nom, même rôle, moins de 1 km) est retirée au lieu de compter comme une panne ou un second répéteur.
- Sept jours sans signe de vie : le nœud disparaît du site, de l'API et des fichiers publiés. La base garde tout, et il revient avec son historique dès qu'il est entendu. Un relais qui sert encore d'observateur reste affiché. La durée avant retrait passe de 30 à 7 jours, y compris pour le score.
- Un répéteur en panne n'affiche plus de relais reçus après son dernier signe de vie.
- Stockage : nouvelle métrique `sure` dans `hourly`, relais certains et, pour un répéteur identifié, ses propres paquets ; recomptée une fois au premier `analyze` depuis les observations gardées. Les règles de vivacité passent à la version 4 : la comparaison de deux semaines et la prévision à 24 h se taisent le temps de réunir des exécutions comparables.

**Chiffres publiés qui changent** (données de production du 23 décembre, sans planificateur ni couverture) : 506 répéteurs en service → 489, 103 en panne → 71, 54 retirés → 102, dont 83 quittent le site. À cinq dates passées, 82 % des répéteurs que la nouvelle règle retire du service n'ont donné aucun signe certain dans les 24 h suivantes.

## 2.72.0 — Incidents, relecture de 7 jours, Merle, droits sur un nœud et modèles revus

Suite d'un audit complet du site. Tout ce qui efface une donnée reste désactivé tant que le propriétaire ne le règle pas.

**Ce qui change sur le site**

- Accueil : la première phrase dit si le réseau va bien et pourquoi. Le verdict devient « sauf par endroits » dès qu'un répéteur important est en panne, avec leur nombre et un lien vers ces pannes. Viennent ensuite les derniers répéteurs tombés, les provinces touchées et les 7 derniers jours heure par heure. En Expert, le score se lit d'abord en deux chiffres : aujourd'hui et structure.
- Incidents, nouvelle vue : les pannes en cours et celles des 7 derniers jours, ce qui a été observé, l'effet sur le réseau et ce qu'il faut vérifier ; les goulots d'étranglement ; la part des messages d'une province entendus dans chaque autre. Une cause non observée est dite inconnue, une panne pas encore confirmée est rangée à part.
- Relecture : la carte et les chiffres de n'importe quelle heure des 7 derniers jours. Une heure sans collecte est « inconnue », jamais zéro.
- Un seul compte partout : « en panne » veut dire un répéteur suivi (entendu assez souvent pour qu'une panne se voie en un jour) dont la panne a été constatée par deux analyses de suite. L'accueil, Incidents, la carte, Provinces, Répéteurs, `/statut`, les constats, l'API et Merle comptent pareil.
- Merle, l'assistant du site : il répond en français, néerlandais ou anglais à partir des chiffres publiés, aide à se servir du site et dit toujours qu'il est une IA. Il écrit aussi un résumé du jour et une analyse d'incident, dont chaque nombre est vérifié. Voir `docs/assistant.md`.
- Écrire à une personne : une demande sans compte ni e-mail, dont la réponse revient sur le site. Voir `docs/support.md`.
- Mon nœud (`/noeud`, `/mijn-node`, `/node`) : on y masque, montre, exporte ou efface un nœud, la radio prouvant sa clé par une annonce signée. Un nœud masqué n'est plus collecté et quitte tout ce qui est publié.
- Alertes : une par panne d'un répéteur important, au lieu d'une liste renvoyée à chaque changement ; une autre quand le trafic d'une province s'effondre ou quand l'état du jour baisse. L'alerte « silence inhabituel » (2.67) n'est plus envoyée ; le constat reste sur le site.
- Pages à partager en trois langues : un répéteur (`/relais/<clé>`) et l'état du réseau (`/statut`), avec aperçu, badge et flux Atom.
- Tableau de bord : premier affichage immédiat, barre de navigation sur téléphone, couleurs et formes d'état distinctes, une phrase chiffrée en tête de chaque vue Expert, direct qui se reconnecte seul. Régions s'appelle Provinces. La recherche trouve chaque mot tapé, « Mon nœud » et la vie privée. Un point hors de portée mène au meilleur site de sa province.
- Toutes les pages du site partagent le même bandeau et existent en français, néerlandais et anglais, vues et constats compris.

**Vie privée**

- Aucune coordonnée estimée n'est publiée. La position d'une radio compagnon ou d'un capteur est arrondie à environ 1 km, et ses longueurs de liaison sont mesurées depuis cette position arrondie : les longueurs exactes permettaient de la retrouver à quelques dizaines de mètres.
- Les pings de wardriving paraissent le lendemain, dix au plus par case. Chaque contributeur peut télécharger ou effacer ses mesures et quitter les classements.
- La clé d'une radio qui se connecte à un nœud n'est plus stockée. Caddy n'écrit plus l'adresse IP, l'URL ni les en-têtes d'un visiteur dans ses avertissements. Une adresse comptée par une limite sort de la mémoire dans les deux minutes.
- Un réseau garde au plus dix demandes non prouvées sur « Mon nœud » et ne peut ni remplir la file, ni annuler la demande d'un autre réseau.

**Collecte et modèles**

- Vivacité : la probabilité d'être en service ne remonte plus pendant un même silence. Une panne compte depuis le dernier signe de vie et ne se termine que si le répéteur a été entendu ; les heures où le collecteur ne recevait rien ne comptent pas. Nouvelle prévision « chance d'être entendu dans les 24 h », notée le lendemain.
- Résilience : un point de coupure doit l'être dans le graphe du jour et dans celui de la semaine, et une liaison de plus de 160 km n'est pas un saut radio.
- Radio : l'ajustement converge, les liens entre répéteurs ont leur propre niveau de blocage, et un répéteur mobile ou à la position douteuse sort du modèle. La carte de couverture est tracée à 0,5 km au lieu de 2 km sur CPU. Le planificateur donne le meilleur site de chaque province. En rue, les chiffres restent souvent trop bas là où personne n'a mesuré ; la page le dit.
- Observateurs privés : sur PostgreSQL, chaque paquet du firmware observateur MQTT était refusé par une erreur de syntaxe (`IS ?`) ; il est de nouveau enregistré.
- Sources : une réception que deux sources apportent n'est stockée qu'une fois, sous le nom de la première arrivée. La collecte sait aussi lire des brokers MQTT et la carte publique MeshCore. ON8AR reste la seule source active par défaut.

**Chiffres publiés qui changent**

Mêmes paquets, ancien et nouveau code : base de production du 9 au 18 décembre 2026.

| Chiffre | Avant | Après |
|---|---:|---:|
| Remontées de la probabilité dans un même silence, en 8 jours | 634 | 14 |
| Pannes comptées en 7 jours | 443 | 159 |
| Disponibilité moyenne sur 7 jours | 87,3 % (602 répéteurs) | 94,5 % (431 suivis) |
| Temps moyen entre pannes ; durée moyenne d'une panne | 197 h ; 17,4 h | 420 h ; 15,0 h |
| Répéteurs importants signalés en panne | 1 | 6 |
| Points de coupure | 41 | 13 |
| Notifications envoyées en 8 jours | 187 | 31 |
| Pilier Vivacité ; Fiabilité | 92,3 ; 89,3 | 90,0 ; 95,3 |
| Pilier Radio ; Congestion | 58,9 ; 77,4 | 59,5 ; 80,6 |
| Exposant de distance | 1,95 (non convergé) | 2,11 |
| Portée médiane d'un portable | 0,6 km | 0,69 km |
| Habitants couverts à 50 % ou plus | 10,8 % | 10,9 % |
| `report.json` | 8,8 Mo | 6,8 Mo |

Au 18 décembre, le site compte 431 répéteurs suivis : 390 en service, 22 en panne et 19 incertains ; 174 autres sont entendus trop rarement pour en juger. La formule du score composite ne change pas, et il bouge de moins d'un point : 63,3 puis 63,7 avec les nouveaux modèles radio, 87,4 puis 87,9 avec les nouvelles règles de panne (rejeu sans le pilier Couverture).

Les chiffres de disponibilité d'avant et d'après ne se comparent pas ; `uptime.breaks` donne la date du changement.

**Rapport, API et MCP**

- `report.json` : `nodes[].location_estimate` perd `lat`, `lon` et `reported`. `delivery.links` ne garde que les paires qui ont livré un paquet ou auraient dû le faire. `insights[]` de type `single_points` : `nodes` liste les points de coupure et `cut_off` les nœuds isolés par le pire. `wardrive.cells` est plafonné et `wardrive.last_ts` arrondi au jour. Le reste est ajouté.
- `alerts.json` : l'identifiant d'une panne devient `down:<clé>` (avant, `repeaters:<liste>`), et `names` donne le nom des répéteurs en panne.
- API : `/api/v1/incidents`, `/api/v1/area_reach`, `/api/v1/bottlenecks`, `/api/v1/hours`, `/api/v1/ask`, `/api/v1/support`, `/api/v1/wardrive/mine`. `/api/v1/reach` répond dans tout le pays au lieu de 60 km autour du centre. Un lot MCP compte vingt requêtes au plus, et les calculs lourds ont leur propre limite. MCP : nouvel outil `list_incidents`.
- `dashboard.v2.json`, deux fois plus léger, remplace `dashboard.json`, qui reste publié pour les onglets déjà ouverts.

**Pour l'exploitant**

- Après la mise en ligne, mettez à jour les workers de confiance et, si elle sert, l'application Modal : d'ici là, l'origine refuse leurs calculs d'une autre version et entraîne et planifie sur place. L'empreinte des tuiles change : les calculateurs bénévoles doivent aussi se mettre à jour.
- Merle est allumé par défaut mais ne fait rien sans le fichier de clé sur le serveur. Sa dépense est bornée à 3 $ par jour et 40 $ par mois, et la recherche dans la documentation prend environ 720 Mo de mémoire en plus.
- Écrire à une personne est actif là où `/admin` est configuré. Les demandes y arrivent, avec celles de « Mon nœud » ; une demande fermée est supprimée après 90 jours.
- `privacy.erase_queue` est faux par défaut : un effacement demandé masque le nœud tout de suite, mais c'est à vous de lancer `node erase … --yes` dans le mois.
- Durées de conservation réglables, toutes désactivées par défaut : `ciphertext_days`, `wardrive.retention_days`, `feedback.*_days`, `compute.retention_days`, `private_observers.retention_days`, `street_scan.positions_retention_days`.
- Si `config.json` fixe `radio_model.sigma_tx_db` à 4, retirez la clé : la nouvelle valeur (8) ne s'appliquerait pas.
- Réinstallez `deploy/home/storage/backup.sh` à la main : il sauvegarde la liste des nœuds masqués.
- L'arrêt d'un collecteur n'arrête plus le site, chaque tâche a une durée maximale, et un déploiement dont le contrôle échoue remet l'image précédente. `/healthz` ajoute `reception`, à surveiller car `status` reste `ok` quand les réceptions s'arrêtent, et `hidden_nodes` (`failed` quand un fichier publié n'a pas pu être nettoyé d'un nœud masqué).
- Un ancien rapport, servi jusqu'à la première analyse de cette version, est lu selon l'état de chaque répéteur.

## 2.71.0 — Vie privée et mentions légales

- Site : nouvelle page `privacy.html` (`privacy.nl.html`, `privacy.en.html`), servie aussi à l'adresse `/privacy` que donnent l'application Android et sa fiche Google Play. Elle décrit, traitement par traitement, les données, la finalité, la base légale, la durée de conservation et les destinataires : données radio MeshCore (ce que l'observatoire garde et publie, comment demander le retrait d'un nœud), visite du site et de l'API, stockage dans le navigateur (aucun cookie), application Android, alertes, wardriving, observateurs et calculateurs, idées et bugs, scan de rue, BBS, prestataires et transferts hors de l'UE (Cloudflare, Modal, Hugging Face, GitHub), sauvegardes, droits et plainte auprès de l'Autorité de protection des données. Les mentions légales (éditeur, hébergement, licence MIT, absence de lien avec MeshCore) sont en bas de la même page.
- Configuration : ce que seul le propriétaire sait (responsable, adresse électronique, adresse postale, durée des journaux, garanties des transferts) se remplit une fois dans la clé `legal` ; une valeur absente s'affiche comme un repère « à compléter », jamais inventé. Le numéro d'entreprise (`company_number`, BCE/KBO) ne s'affiche que s'il est rempli. Les durées de conservation des réceptions, des annonces (au moins `Store.ADVERT_KEEP_DAYS`, 60 jours) et du scan de rue sont lues dans `retention_days`, le code et `street_scan` ; une durée de 0 s'affiche « 0 jour », pas « sans limite ».
- Liens : « Vie privée et mentions légales » dans le menu du tableau de bord, et un pied de page discret sur les pages API, installateur T-Deck, idées et bugs, scan de rue, contributions et l'annuaire.
- La page ne promet que ce que le code fait : radios compagnon et capteurs publiées quand elles prennent part à des liaisons mesurées, script de détection des robots et cookies de sécurité de Cloudflare, nom d'un répéteur suivi demandé au serveur par les notifications de l'application, journal des connexions MQTT, firmware T-Deck et sous-domaines dans le périmètre. Faute de liste de clés bloquées, elle dit qu'un nœud retiré réapparaît à sa prochaine annonce.
- Déploiement : le contrôle après déploiement (`smoke.py`) vérifie `/privacy`. La page porte un lien canonique (`/privacy` pour le français, l'adresse du plan du site).
- La page est autonome (thème Chirp, police intégrée, aucune ressource externe) et se lit sans JavaScript.

## 2.70.0 — Installer BeMeshLink sur un T-Deck depuis le navigateur

- Firmware : nouvelle page `flash.html` (`flash.en.html` en anglais), liée depuis le menu du tableau de bord. Elle lit le manifeste `stable` de `/firmware/`, télécharge l'image d'usine (chargeur, table des partitions et application fusionnés, champ `factory` publié par `release.py` du dépôt `bemeshlink-tdeck`), vérifie sa taille et son SHA-256, puis l'écrit par USB avec esptool-js 0.7.1 (Web Serial, Chrome, Edge ou Opera sur ordinateur). Une case permet de tout effacer avant, pour un T-Deck venu de Meshtastic ou de MeshCore.
- Sûreté : l'image est écrite en contournant la partition `nvs` (0x9000 à 0xE000), donc les réglages restent sauf si l'on coche « Tout effacer » ; chaque bloc écrit est relu et comparé par MD5 ; le redémarrage final envoie une impulsion EN que l'USB-Serial/JTAG de l'ESP32-S3 comprend, et si le port USB réapparaît après le passage en mode téléchargement, la page s'y reconnecte seule. Testé sur un T-Deck Plus réel, depuis l'app et depuis le mode téléchargement.
- Déploiement : les pages et esptool-js sont aussi écrits au redémarrage de l'origine (`deploy/doks/runtime.py`), pour que le lien du menu ne mène pas à un 404 avant la prochaine analyse.
- esptool-js est copié tel quel dans `web/vendor/` (licence Apache 2.0) et servi par le site, comme MapLibre : aucune ressource externe.

## 2.69.0 — Tableau de bord réécrit en React

- Pile : la page principale (FR, NL, EN) est une application React 19 en TypeScript strict, stylée avec Tailwind CSS 4 à partir des jetons Chirp et compilée par Vite en un seul fichier HTML (`meshinsight/web/app/index.html`, versionné : pip et les tests Python n'ont pas besoin de Node.js). Les composants s'appuient sur Radix, TanStack Table et Virtual, visx, cmdk et Motion. Les calculs partagés avec Python restent en JavaScript pur (`frontend/src/lib/logic/`) et les tests Python les exécutent toujours sous Node. L'ancienne page (`web/index.html`, `web/js/`, `web/style.css`) est supprimée.
- Vues : les quinze vues sont portées à parité (accueil, carte et topologie, régions, répéteurs, rejoindre, « Suis-je entendu ? », aide, mesurer, et en Expert vue d'ensemble, radio et signal, planificateur, trafic, paquets, validation, observateurs, qualité), avec la fiche d'un relais, la recherche Ctrl/Cmd+K et les modes Simple et Expert. Les adresses (`#vue?clé=valeur`, `#node=<clé>`, anciennes ancres `#signal`, `#method`) ne changent pas.
- Design : les règles de `DESIGN.md` vivent maintenant dans des composants partagés (`frontend/src/design/`) : rayon 4 px, filets d'encre sans ombre, six tailles de texte, états dont la forme double la couleur. Toutes les cartes passent sur MapLibre ; Leaflet n'est plus chargé par la page principale.
- Pour les lecteurs :
  - en Expert, les vues se rangent en quatre familles dans une colonne latérale ; sur téléphone, elles défilent dans une bande qui garde la vue ouverte visible ;
  - la fiche d'un relais s'ouvre par-dessus la vue en cours, depuis sa ligne ou son marqueur, et se ferme par Retour ; le bouton « Me prévenir en cas de panne » y revient, et « Mes alertes » liste les relais surveillés ;
  - quand le direct apporte un nouveau rapport, les chiffres de l'accueil glissent vers leur nouvelle valeur au lieu de recharger la page ; la carte des paquets en direct revient dans Paquets, et « Suis-je entendu ? » écoute le flux, avec une interrogation toutes les 15 s seulement s'il est coupé ;
  - l'en-tête indique l'heure du dernier paquet reçu et un bandeau prévient quand les données sont en retard ;
  - les longs tableaux (paquets, répéteurs) sont virtualisés et triables au clavier ; après une navigation, le focus passe au titre de la vue ; la réduction des animations met tout au repos.
- Poids : 314,7 Ko gzip pour le JavaScript et le CSS de l'application, sous le budget de 320 Ko (`npm --prefix frontend run size`), soit à peu près le poids de l'ancienne page avec Leaflet.

## 2.68.0 — Accessibilité, page néerlandaise, référencement, documentation et déploiement

- Accessibilité :
  - le focus ne passe plus sous l'en-tête collant ni sous la barre d'onglets du téléphone ; les lignes cliquables des tableaux s'ouvrent par un vrai bouton (le nom du répéteur) ;
  - le flux en direct n'annonce plus que les changements d'état ; les termes du glossaire annoncent leur définition et indiquent s'ils sont ouverts (aria-expanded) ;
  - le titre h1 et les bandeaux d'état passent dans `<main>`, la carte n'est plus déclarée deux fois comme région et le logo garde un nom accessible sur téléphone ;
  - sans WebGL, la carte de secours ne met plus ~700 marqueurs dans l'ordre de tabulation, et le cadrage laisse de la place à la légende (Bastogne et Arlon ne sont plus cachés) ;
  - les tableaux défilants de la page Assurance sont atteignables au clavier, les répéteurs retirés sont plus contrastés et le raccourci « / » est supprimé (Ctrl/Cmd+K reste). Le nom accessible des liens de langue contient le code affiché.
- Page néerlandaise :
  - le titre, la description et l'en-tête affichent « België », et les régions et provinces portent leur nom néerlandais (`name_nl` dans report.json) ;
  - les problèmes signalés et les actions conseillées de l'accueil sont traduits (`simple_title_nl`, `action_nl`) dès le premier affichage ;
  - un abonnement aux alertes push depuis la page NL reçoit les messages en néerlandais (repli sur l'anglais) et un clic ouvre index.nl.html ;
  - le service worker ne précharge plus les trois pages de langue (environ 4,4 Mo de moins à la première visite) et garde la page ouverte dès son activation ;
  - constats experts en français : accords sans « (s) », virgule décimale, « en service à 3 % » ; le taux de codage s'écrit CR5 sur l'accueil.
- Référencement : hreflang absolus (/, /nl, /en, x-default), og:url, balises Open Graph et twitter:card, titres et descriptions réécrits par langue. robots.txt et sitemap.xml sont générés à côté du Caddyfile. Une page 404 à l'image du site (FR, NL, EN) remplace la réponse vide ; le 404 générique de `mesh.caddy` devient une erreur pour que `handle_errors` la serve.
- Tableau de bord :
  - « Perturbé » a sa propre couleur, distincte de « Critique », et la carte des régions n'atténue plus les zones selon les preuves ;
  - l'accueil explique en une phrase ce que sont BeMeshLink et MeshCore ; sur téléphone, le point « live » sans libellé est masqué ;
  - en mode Simple, l'onglet Mesurer ne montre plus la calibration, les scores, l'historique, l'écart de rue ni la log loss ;
  - « Suis-je entendu ? » ignore les nœuds retirés, signale quand plusieurs nœuds correspondent et n'affiche plus son titre deux fois ;
  - le planificateur affiche la couverture des habitants de l'accueil ; le compte #BEmesh exclut l'horloge et flood_max, comme le verdict ;
  - « Puis-je me connecter ici ? » et la carte de wardriving utilisent la frontière de la région au lieu d'un cercle de 152 km.
- Pages secondaires : la page API retrouve le style Chirp (marges, thème clair ou sombre, méta description, canonique et hreflang absolus, aussi sur la page servie par l'API). Les pages communautaires (/workers, classements) reprennent le thème BeMeshLink ; « Workers » devient « Calculateurs bénévoles ». Les liens et le focus suivent la couleur du texte au lieu du vert des états. Un client qui se déconnecte ne produit plus de faux 503 dans les journaux.
- API : la section `bemesh` (contrôle #BEmesh) est servie sous `/api/v1/bemesh` et exposée au MCP.
- Documentation : pages de méthode à jour de la 2.66 (congestion `exp(−2 × charge)`, fourchettes, analyses toutes les 30 minutes) ; README sans instances régionales ni DOKS, avec les langues, « Suis-je entendu ? », #BEmesh et « Idées et bugs » ; carte des modules complétée ; CONTRIBUTING, SECURITY et les guides décrivent l'origine maison ; deploy/digitalocean et deploy/doks portent un avertissement « Historique ».
- Déploiement :
  - image Docker : les dépendances sont installées avant le code, un commit ne reconstruit plus que la couche de code (environ 7 Go de moins par déploiement) ; le projet tourne depuis /app via PYTHONPATH ;
  - deploy.yml supprime les anciennes images `bemeshlink-home` après le contrôle du site et garde les trois plus récentes ;
  - les journaux de l'origine passent par journald et survivent aux déploiements (`journalctl CONTAINER_TAG=brumesh-origin`) ; `start.sh` exige `BRUMESH_HOME_IMAGE` ;
  - Caddy : `{args.N}` devient `{args[N]}` ;
  - sauvegardes : dumps PostgreSQL en mode 600, copié vers le NAS ; le miroir Garage garde 14 jours d'objets supprimés ou remplacés.

## 2.67.1 — Score : la fourchette de la couverture tient compte des pings qui confirment l'écart de rue

- Constat en production le 18 décembre, au premier calcul de la 2.66 : score 65,7 [52,9 ; 73,2], couverture 15,0 [4,7 ; 25,3]. La correction tirée des pings n'était pas appliquée ce soir-là (elle ne prédisait pas mieux les carrés mis à part), et le pilier retombait sur les ± 4 dB d'un écart de rue que personne n'aurait vérifié. Or les pings le situaient : +1,3 dB ± 1,6 par rapport à l'écart supposé.
- Une correction ajustée puis laissée de côté compte maintenant (`street_offset_error`, `coverage.street_offset_basis` = `checked`) : l'écart supposé est faux de ce décalage, lui-même connu à son erreur près, soit ± 2,1 dB ce soir-là. Sans ajustement, ou si l'ajustement en dit moins que l'hypothèse, les ± 4 dB restent (`assumed`) ; une correction appliquée garde sa propre erreur (`fitted`).
- Le texte du pilier dit lequel des trois cas s'applique.

## 2.67.0 — Vivacité : tout l'historique de chaque répéteur, alerte à 1 % pour les répéteurs clés

- Vivacité : le statut en service n'apprend plus seulement sur la fenêtre de 24 h. Les silences de chaque répéteur sont relus dans tout son historique stocké (`hourly`, une ligne par heure suivie, jamais purgée) ; la probabilité d'un silence aussi long retient la plus grande des deux estimations, fenêtre et historique. Un répéteur qui se tait chaque nuit reste en service la nuit ; un répéteur toujours actif reste signalé.
- Un répéteur silencieux pendant toute la fenêtre reste jugé sur ses relais passés (statut en panne, silence réel affiché) au lieu de passer « idle » ou « retired » et de sortir des alertes de panne au bout d'un jour. Il n'est retiré qu'après 30 jours sans relais ni annonce.
- Alertes : « Silence inhabituel sur répéteur clé » pour le quart le plus important des répéteurs dès que P(en service) ≤ 0,99, après au moins 15 minutes de silence (push et tableau de bord).

## 2.66.0 — Score : moins dépendant des observateurs, congestion mesurée sur le canal ; wardriving : où mesurer en priorité

- Contrôle de représentativité : le même réseau est rescoré avec six moitiés aléatoires des observateurs (magasin national, carte de couverture et fiabilité exclues). Un pilier représentatif ne doit pas bouger. Avant : la vivacité tenait (± 0,6 point), la résilience perdait 4,5 points, le pilier RF allait de 58,6 à 72,8 pour une fourchette publiée de ± 2,5, et la congestion valait 100 partout.
- Résilience (`topology`) :
  - un relais qui a relayé a au moins une liaison. Vu trop rarement pour atteindre le seuil de deux paquets (1,4 relais vu par jour en médiane, contre 74 pour les autres), il comptait pour zéro chemin. Il entre dans le calcul des chemins comme une feuille sur sa liaison brute la plus lourde (`placed_by_best_link`) ;
  - le calcul des chemins reprend les liaisons vues depuis moins de sept jours entre deux relais actifs (`links_from_past_week`, mémoire du résolveur). 81 % des liaisons d'un jour sont revues le lendemain, 80 % deux jours après, et deux tiers des absentes sont vues sous le seuil : la fenêtre d'un jour ne contient que les liaisons dont le trafic est passé devant un observateur. `Store.add_link_evidence` garde pour cela la date de dernière vue de chaque liaison au lieu de réécrire toutes les lignes ;
  - la carte, les points de coupure et le planificateur gardent les liaisons de la fenêtre et leur seuil ;
  - paires reliées 76,9 % → 99,2 %, paires à deux chemins 60 % → 81 % ; résilience nationale 68,4 → 90,0. Avec la moitié des observateurs : −4,5 points avant, +1,0 maintenant.
- Pilier RF :
  - la fourchette inclut le récepteur de référence, moyenne des observateurs mesurés : l'erreur type de cette moyenne (`reference_se_db`) prend l'écart-type de leurs effets de réception (7,6 dB, contre les 6 dB d'a priori du modèle), soit 1,5 dB sur 26 observateurs : 58,6 [56,2 ; 61,1] → 58,6 [46,9 ; 70,4] ;
  - le terrain derrière la probabilité (niveau, pente, part de trajets masqués, dispersion du modèle radio) ne change pas d'une exécution à l'autre ; son ajustement, lui, suivait les observateurs en service. Le pilier garde maintenant celui des exécutions passées, avec une demi-vie d'une semaine (`Analyzer.rf_past`, état `rf_environment`). Les effets d'émission des répéteurs, eux, restent ceux de la fenêtre : avec l'environnement du réseau complet, le pilier ne bouge que de 0,5, 1,3 et 0,7 point quand on retire 25, 50 et 75 % des observateurs, contre 6,0, 11,4 et 23,4 avec l'ajustement de la fenêtre. Un changement de tout le parc à la fois apparaît en quelques semaines ; celui d'un répéteur, tout de suite ;
  - le poids suit la part du parc en service dont la marge est mesurée (`measured_share`) : 15 → 6,8 au national.
- Congestion : le pilier comparait le temps d'émission observé de chaque répéteur à la limite légale de 10 %. Il valait 100 à chaque exécution depuis la 2.58 et baissait quand une zone gagnait des observateurs (Limbourg : 82,6 avec tous, 95 à 100 avec la moitié). Il mesure maintenant le canal :
  - les 19 observateurs qui notent chaque copie entendent le canal occupé 9,1 % du temps au site médian et 24 % au plus chargé (`Analyzer.channel_load`) ; les autres observateurs ne gardent qu'une copie par paquet (1,6 %) et ne comptent pas ;
  - la charge au récepteur de chaque répéteur vient d'un modèle (`Analyzer.channel_model`) : le temps d'antenne de chaque émetteur multiplié par la probabilité que ce récepteur l'entende, mis à l'échelle des sites mesurés. Corrélation entre prédiction et mesure : 0,92 sur les 19 sites, 0,88 à 0,94 sur six moitiés des observateurs (7 à 12 sites) ; 0,69 seulement avec un récepteur moyen à la place de celui du site. Sous trois sites, ou si le modèle ne suit pas les mesures (corrélation sous 0,7), chaque répéteur prend l'observateur le plus proche à moins de 15 km ;
  - une émission passe si rien d'autre n'est en l'air pendant sa durée ni juste avant, `exp(−2 × charge)` ;
  - le pilier couvre tout le parc localisé, Wallonie comprise, et suit Fay–Herriot comme les autres. Sa fourchette ajoute deux erreurs du modèle : celle de son échelle, commune à toutes les zones et estimée en retirant chaque site à son tour, et celle de la charge de chaque province, indépendante d'une province à l'autre : la moitié (`CHANNEL_LOCAL_SHARE`) de l'erreur que le modèle commet sur un site qu'il n'a pas vu, réestimée à chaque exécution (`model.local` : 0,4 en rapport logarithmique le 18 décembre, soit 20 % de la charge). Sans la seconde, la congestion d'une province bougeait entre moitiés d'observateurs de 1,76 fois son erreur publiée (Limbourg 3,4 fois, Bruxelles 2,9, Liège 2,6) ; avec, de 0,85 fois (Bruxelles 5,0 publié pour 4,9 mesuré, Limbourg 6,2 pour 7,4, Liège 6,0 pour 10,5). 100 → 77,4 [73,7 ; 81,2] ; Limbourg 63, Bruxelles 72, Flandre-Occidentale 95. Avec la moitié des observateurs : 79,0 ± 1,6 ;
  - `duty_cycle_limit` disparaît de la configuration ; le duty par répéteur reste publié et alerté.
- Couverture : le pilier reçoit une fourchette, ce que change l'erreur de l'écart d'un portable dans la rue (`street_offset_se_db` : l'erreur d'ajustement sur les pings, 4 dB sans ping). Chaque cellule de la carte est déplacée sur l'échelle logit (`coverage.shift_grid`) : 19,6 → 19,6 [17,2 ; 22,0] avec les pings nationaux (± 1,2 dB). Sans ping, la même carte aurait [11,8 ; 27,4].
- Erreurs communes (`health.evaluate(systematic=…)`) : le récepteur de référence et l'écart de rue ne se réduisent pas avec le nombre de répéteurs et sont les mêmes d'une exécution à l'autre. Ils élargissent la fourchette publiée ; une baisse de zone reste jugée contre la seule dispersion des répéteurs (`ci_sampling`).
- Flux : inchangé. C'est une alarme : 100 sur 80 % des exécutions de l'historique de production, moins de 90 sur 7 %.
- Rejeu du score complet (carte de couverture, calibrage et historique de fiabilité repris du rapport de production du 18 décembre) : national 66,5 [65,5 ; 67,6] → 68,5 [65,1 ; 71,6] ; Bruxelles 75,9 → 78,2, Flandre 64,1 → 65,8, Wallonie 49,5 → 50,6. Le Luxembourg baisse (37,1 → 34,8) : la marge radio n'y est presque pas mesurée, son poids revient à la couverture des habitants, qui y est faible.
- Résultat du contrôle : écart-type du score national entre moitiés 1,74 → 0,81 point ; la fourchette du score complet contient 5 moitiés sur 6 (4 avant). L'écart moyen d'une zone entre une moitié et le tout reste à 2,4 points : la congestion, constante jusque-là, est devenue une mesure.
- Calibrage des fourchettes : une moitié des observateurs est un sous-ensemble du tout, donc l'écart entre une moitié et le tout mesure l'erreur que le tout devrait publier. Cet écart se décompose en une dispersion aléatoire, que les fourchettes couvrent (erreur publiée / dispersion : score 1,8 / 0,9 ; vivacité 0,8 / 0,6 ; résilience 0,7 / 0,7 ; congestion 2,3 / 1,7 ; RF 7,1 / 6,2), et un décalage commun aux six moitiés (score +1,7 ; RF +6,1 ; congestion +1,6 ; résilience +1,0 ; vivacité −0,8).
- Convergence : le même réseau vu par 25, 50, 75 et 90 % des observateurs (trois tirages chacun) puis par tous. Le décalage s'éteint avant 100 % : avec 90 % des observateurs le score vaut 86,8 ± 0,4 contre 86,5 avec tous (hors couverture et fiabilité), la RF 59,4 contre 58,6, la résilience 89,8 contre 90,0, la congestion 77,7 contre 77,4, la vivacité 94,1 contre 94,0. Les moyennes du score à 25, 50, 75 et 90 % (87,8 ; 88,3 ; 87,9 ; 86,8) tombent toutes dans la fourchette publiée [83,3 ; 89,3] (mesurée avant l'ajout de l'erreur par province, qui l'élargit).
- Observateurs en panne depuis un jour (même rejeu, le magasin se souvenant du réseau complet de la veille) : RF 58,6 ± 1,4 avec 90 % des observateurs, 59,9 ± 1,1 avec 75 %, 61,1 ± 2,5 avec la moitié, 59,2 ± 2,9 avec un quart, pour 58,6 avec tous ; sans cette mémoire, 59,4, 66,0, 69,4 et de 29 à 90. Score : 86,7, 87,0, 87,3 et 88,6 pour 86,5.
- **Rupture de série** : la méthode devient `hierarchical-evidence`. Les alertes par zone redémarrent sur la nouvelle série.
- **Au déploiement** : lancer une fois `memory-rebuild --days 7`. Les lignes existantes de la mémoire portent la date de la dernière exécution, pas celle de la dernière vue : sans recomptage, toutes les liaisons anciennes comptent pendant sept jours puis disparaissent le même jour.
- Wardriving, où mesurer en priorité (`wardrive.survey`, onglet Mesurer) : part des habitants vivant dans un carré de 1 km déjà mesuré (5,1 % sur le rapport national du 18 décembre : 107 carrés habités sur 27 572) et trente carrés non mesurés classés par habitants × p (1 − p), espacés de 3 km, entourés sur la carte ; un clic sur une ligne y amène la carte. Publié dès qu'une instance reçoit des envois, sans donnée de contributeur. Le pilier de couverture cite la part mesurée (`field_measured_share`) et l'erreur de l'écart de rue, que les pings réduisent.
- Limites connues :
  - RF : la mémoire du terrain amortit une panne d'observateurs, pas leur absence durable. Un réseau qui n'aurait jamais eu que la moitié de ses observateurs lirait 69,4 au lieu de 58,6 ; la fourchette [46,9 ; 70,4] couvre cet écart. Le niveau lui-même n'est pas séparable des récepteurs : un parc entier qui émettrait 3 dB de moins et des observateurs qui recevraient 3 dB de moins donnent les mêmes mesures ;
  - sous une quinzaine d'observateurs (un quart du parc actuel), le score reste dans sa fourchette mais la congestion ne l'était plus (85,4 contre 77,4 : le modèle de charge s'ajuste sur 4 à 7 sites). L'erreur locale est maintenant réestimée sur les sites présents ; son effet avec si peu de sites n'a pas été rejoué ;
  - congestion : la fourchette de Liège reste trop étroite (6,0 publié, 10,5 mesuré sur six moitiés). En Wallonie, aucun observateur ne note chaque copie ; la charge y repose sur le modèle seul et sur des émetteurs moins bien observés (entre moitiés, Liège va de 71 à 91). `exp(−2 × charge)` ignore l'effet de capture et les émissions perdues ne sont pas entendues ;
  - la fourchette de la couverture suppose une pente logistique : les évaluations ponctuelles donnent un cinquième de plus.
## 2.65.0 — L'outil des utilisateurs MeshCore belges : néerlandais, « Suis-je entendu ? », contrôle #BEmesh

- Langues : le tableau de bord existe en néerlandais (`index.nl.html`, `web/nl.json`, `manifest.nl.webmanifest`, servi sur `/nl`). L'en-tête et le menu proposent les deux autres langues ; `test_i18n` exige que `nl.json` couvre chaque clé de `fr.json`. La méthode, l'API, le scan, les idées et les notifications push restent en anglais sur la page néerlandaise.
- « Suis-je entendu ? » (`#heard`, `54-heard.js`) : on choisit son nœud (nom ou préfixe de clé), on envoie une annonce et on voit en direct quels observateurs l'entendent, par quels répéteurs et avec quel SNR, plus les réceptions des 7 derniers jours. Nouvel appel en lecture seule `GET /api/v1/heard?node=<8 à 64 hex>` (200 réceptions au plus) ; le flux en direct porte l'émetteur des annonces.
- Répéteurs : bouton « Près de moi » (distance et chance de joindre chaque répéteur depuis sa position, d'après le modèle radio ; la position reste dans le navigateur).
- Contrôle #BEmesh (`bemesh.py`, section `bemesh` du rapport) : pour chaque répéteur belge, ce que ses paquets montrent des réglages convenus par la communauté (hash de chemin de 2 octets, intervalle des annonces en flood, annonces zéro saut, portée `be`, position, préfixe partagé), avec la commande à taper. Horloge et limite des floods sans portée sont affichées sans compter dans le verdict. L'onglet Rejoindre donne les commandes recommandées à copier et les liens de la communauté (Radio-Actief, NodeNet, meshpot, ON8AR).
- Alertes : un répéteur suivi envoie aussi « de nouveau en service » une fois par panne ; tout répéteur mesuré peut être suivi, plus seulement ceux de la région ; « Mes alertes » liste et retire les suivis. Sur iPhone et iPad, une aide explique l'ajout à l'écran d'accueil. Les manifestes parlent du réseau belge.
- Poids : la page n'embarque plus que ce que le tableau de bord lit (`render.dashboard_view`, publié aussi en `dashboard.json` que le direct recharge). Sur le rapport du 18 décembre, la page passe de 9,2 à 5,4 Mo (2,1 à 1,6 Mo compressés) ; `report.json` reste complet.

## 2.63.0 — Idées et bugs : une page pour proposer, voter et suivre

- Nouvelle page publique `/idees` (français) et `/ideas` (anglais), désactivée par défaut (`serve --feedback-db`, `meshinsight/feedback.py`). Chacun y propose une idée ou signale un bug sans compte, vote et commente.
- Un seul champ cherche et crée : ce qu'on écrit filtre d'abord les messages existants, toutes étapes confondues, pour qu'un doublon devienne un vote. S'il n'y a rien de semblable, le même texte devient le titre du nouveau message.
- Chaque message suit un trajet en quatre étapes (Reçu, Prévu, En cours, Livré) ou est écarté avec une raison. La fiche montre ce trajet et la chronologie complète : commentaires, réponses du propriétaire, changements d'étape et leur note. Les cinq étapes servent à la fois de compteurs et de filtre.
- Propriétaire : un jeton (`BEMESH_FEEDBACK_ADMIN_TOKEN`, à défaut `BEMESH_COMPUTE_ADMIN_SECRET`) déverrouille, sur la même page, la réponse officielle, le changement d'étape, le reclassement idée/bug et le masquage d'un message ou d'un commentaire. Le masquage est réversible ; rien n'est supprimé.
- Abus : un vote par visiteur, 6 envois par minute et 30 par jour par adresse, 400 par jour pour toute la page, champ piège pour les robots, texte brut uniquement (les liens portent `nofollow`). Le visiteur est reconnu par une empreinte chiffrée de son adresse, jamais par l'adresse.
- Stockage : SQLite (`feedback.db`) ou le schéma PostgreSQL `feedback`, créé au démarrage. Sur l'origine, `BEMESH_FEEDBACK=1` active la page et ajoute son lien au menu du tableau de bord ; Caddy relaie `/idees` et `/ideas` vers l'API.
- Identité « Chirp » : bandeau et dalle noirs, votes et action principale en jaune, une seule famille de caractères. Vérifié à 1 440 px et 390 px, thèmes clair et sombre.

## 2.62.0 — Modèle radio : liens entre répéteurs lus dans les arbres de diffusion

- Liens de relais (`radio.tree_attempts`, `Analyzer.radio_links`) :
  - un répéteur relaie la première copie qu'il décode : le saut qui le précède dans son chemin est une transmission décodée, chaque saut plus haut une transmission manquée. Le modèle radio reçoit ainsi les tentatives et les décodages de toutes les paires de répéteurs que les diffusions traversent, et non des seules paires qui ont un observateur au bout ;
  - seuls comptent les sauts à un seul candidat et les transmissions attestées ailleurs que par la branche du récepteur (sans cette règle, 30 % des décodages ne sont connus que parce qu'ils ont réussi) ; une paire compte à partir de 10 transmissions dans la fenêtre, décodées ou non, et les paires muettes s'arrêtent à `max_pair_km` ;
  - contrôle sur 27 répéteurs-observateurs qui journalisent chaque copie : quand l'arbre dit « manqué », le récepteur avait reçu la copie dans 0,1 % des cas (946 000 tentatives) ; quand il dit « décodé », dans 86 % ;
  - sur la fenêtre nationale d'un jour, le modèle passe de 6 172 à 11 970 liens et de 255 à 529 récepteurs avec un effet de réception ; `relay_links: false` (`radio_model`) revient aux seuls observateurs.
- Blocage par classe : les liens de relais ont leur propre niveau de blocage (`block_relay`, estimé à −5,3 en logit). Presque aucune paire de répéteurs n'est masquée au-delà de ce que la distance et le relief expliquent, contre 44 % des paires vers un observateur à la distance moyenne. `p_open(model, d, relay=True)` donne ce niveau ; la carte et le planificateur gardent celui des observateurs.
- Historique des liens : les jours de relais gardent leurs tentatives et leurs décodages entiers (`merge_days`), et la couche apprise s'entraîne aussi sur les liens entre répéteurs. L'historique déjà stocké n'a pas ces lignes : elles s'accumulent à partir du déploiement.
- Mesures, entraînement sur 21 jours et prévision des 7 suivants (magasin national, chemin de production) :
  - liens d'observateurs jamais vus : log-perte par jour 0,083 → 0,069, score de Brier 0,0223 → 0,0179, AUC 0,935 → 0,953 ; modèle physique seul 0,094 → 0,082 ;
  - liens entre répéteurs à moins de 60 km, sans la mémoire de la paire : AUC « le lien fonctionne » 0,880 → 0,967, log-perte 0,334 → 0,169 ; paires jamais vues 0,879 → 0,926 ;
  - liens entre répéteurs déjà vus, avec la mémoire de la paire : AUC 0,924 → 0,979, score de Brier 0,051 → 0,022 ;
  - les effets de réception des répéteurs suivent ce que le wardriving mesure dans la rue, données que le modèle ne voit pas : corrélation de rang 0,31 → 0,62 sur 25 répéteurs.
- Coût : avec les moteurs à tableaux, l'ajustement du modèle radio national passe de 11 à 26 s et l'entraînement de la couche apprise de 107 à 145 s (21 jours d'historique). En Python pur, l'analyse du magasin bruxellois passe de 74 à 152 s, et de 108 à 274 s quand la couche apprise se réentraîne.
- Limite connue : au-delà de 60 km, les arbres n'ont vu que des paires qui ont décodé et ajoutent environ 6 dB aux liens entre répéteurs ; l'artefact existait déjà en 2.60. Détail et essais écartés dans `docs/etude-modele-radio.md`, section 10.
## 2.61.0 — Identité : marque « Chirp », zinc, noir et jaune

- Marque : le logo est un symbole LoRa tel qu'on le voit sur un spectrogramme, une diagonale montante qui reboucle en haut de la bande. Sous le nom, une trame complète écrit « BeMeshLink » : huit chirps de préambule, deux chirps de synchronisation, puis un symbole par lettre. Nouvelles icônes d'application (`favicon.svg`, `app-192.png`, `app-512.png`).
- Couleurs : le tricolore belge sur le zinc des toits qui portent les répéteurs. La colonne de marque est noire dans les deux thèmes, le jaune marque la vue ouverte et l'action principale (toujours sous du texte noir ou sur le noir, jamais sur le zinc), le rouge reste réservé aux pannes. Vert, brun et bleu gardent leur sens ; tous les textes dépassent 4,5:1.
- Typographie : une seule famille, Archivo (OFL, graisse et largeur variables), remplace Source Serif 4 et Geologica sur le tableau de bord, l'API, l'annuaire et le scan. La largeur fait le travail d'une seconde police : élargie pour le nom du lieu et la marque, semi-élargie pour les titres. Les chiffres passent dans la même famille, en chiffres tabulaires ; B612 Mono ne sert plus qu'aux clés publiques et au code.
- Structure, sur ordinateur :
  - un bandeau noir en haut remplace la colonne de gauche (et son bouton de repli) : marque, vues, fraîcheur des données, outils. La carte et les pages gagnent 216 px de large ;
  - en Expert, les treize vues sont rangées en quatre familles (Réseau, Trafic, Modèles, Données) ; le bandeau nomme les familles et une bande dessous liste les vues de la famille ouverte. Les flèches du clavier parcourent toujours les treize vues ;
  - l'accueil se lit en deux temps : un cartouche sur la carte (état, « À surveiller », actions) et une bande de chiffres sous la carte (répéteurs en service, habitants couverts, relais de l'heure, régions, paramètres radio) ;
  - les pages Expert gardent une largeur de lecture (1 400 px au plus) au lieu de s'étirer sur tout l'écran.
- Sous 1 024 px, la navigation ne change pas (onglets, barre du bas en Simple sur téléphone). Les symboles d'état et la carte ne changent pas. L'administration du calcul garde son habillage.
## 2.60.3 — Tableau de bord : la carte principale s'affiche de nouveau

- Le fond PMTiles déclarait ses polices avec une adresse où `{fontstack}` et `{range}` étaient encodés (`%7B…%7D`). MapLibre refusait tout le style et la carte restait vide sur l'accueil, la vue « Carte » et la vue « Répéteurs ».

## 2.60.2 — Modèle radio : sondes « succès seulement » écartées, filtre de plausibilité complété

- Wardriving : certaines installations de MeshMapper n'envoient jamais les découvertes restées sans réponse. Leur journée se lit alors comme 100 % de réussite, avec des pauses de deux ou trois périodes à la place des échecs. `wardrive.success_only` repère ces journées (aucun échec envoyé et plus de 10 % de pauses anormales) et `wardrive.probes` les écarte des résultats : validation prospective, décalage des portables, champ de correction et liens de rue de la couche apprise. Sur l'instance nationale au 18 décembre : 475 découvertes sur 1 530, et un taux de réussite réel de 50 % au lieu de 72 %. Le rapport les compte dans `wardrive.counts.success_only`.
- Validation prospective : les lignes déjà notées sont recalculées à partir des cartes figées conservées (état en version 4). Sur l'instance nationale, les scores publiés (Brier 0,39, AUC 0,36) venaient de 66 sondes dont 58 de ces journées ; il reste 8 sondes (Brier 0,06). La comparaison prospective physique/couche apprise repart de zéro.
- Couche apprise : version 9, réentraînée à la première analyse sur les liens de rue corrigés.
- Modèle physique : un lien qui n'a que des lectures saturées (bornes inférieures) passe désormais le filtre de plausibilité de `radio.fit`, comme dans `learn.history_baseline`. Un lien à 60 dB pour 21,7 km restait dans l'ajustement de la fenêtre.

## 2.60.1 — Tableau de bord : corrections sur téléphone

- La vue « Régions » et l’aperçu Expert repassent sur une colonne sous 680 px : la carte des zones et le détail des piliers ne sont plus côte à côte, le texte n’est plus coupé et la page ne défile plus de côté (553 px de large sur un écran de 390 px).
- Ouvrir une fiche ou filtrer le tableau pendant le chargement de la carte ne lève plus d’erreur ; sur téléphone, la vue « Répéteurs » charge la carte cachée et la fiche s’interrompait à mi-chemin.
- Sur la vue « Carte », les boutons de zoom ne recouvrent plus le crédit OpenStreetMap.

## 2.60.0 — Tableau de bord : atlas cartographique, carte MapLibre en plein écran et tableau des répéteurs

- Carte :
  - l'accueil, la vue « Carte » et la vue « Répéteurs » partagent une seule carte en plein écran, MapLibre GL 5.24.2 (WebGL) chargée seulement sur ces vues ; Leaflet reste le repli sans WebGL ou en `file:` (et donc pour `meshinsight serve` tant que Caddy ne sert pas `/vendor/`) ;
  - fond de carte PMTiles belge auto-hébergé (`tiles/belgium.pmtiles`, construit par `scripts/build_basemap.sh`, non versionné) ; à défaut, tuiles OpenStreetMap désaturées ;
  - chaque répéteur a un symbole par état (rond plein, losange, triangle, croix, cercle vide) ; une onde dont la cadence suit ses relais de la dernière heure (échelle logarithmique) ; rien ne bouge en mouvement réduit, onglet masqué ou bouton pause ;
  - ouvrir une fiche centre la carte sur le nœud, assombrit le reste et trace ses liaisons ; survoler une ligne du tableau désigne le répéteur sur la carte, et les filtres du tableau filtrent la carte ;
  - la couverture prédite est dessinée en trois classes (80, 50 et 20 %) au lieu d'un dégradé ; le cercle de 152 km disparaît.
- Accueil :
  - un cartouche donne l'état, les répéteurs en service, les habitants couverts, les relais de l'heure avec leurs 24 dernières heures, l'état par région, les paramètres radio et « À surveiller », sans répéter les mêmes chiffres ;
  - les chiffres et les titres « À surveiller » sont écrits par `render.py` : ils s'affichent avant la lecture du rapport (LCP mesuré à 0,36 s en 4G simulée, contre 2,96 s).
- Répéteurs :
  - un tableau de précision, problèmes en tête : état (symbole et libellé), dernier relais, relais 24 h en barres horaires, disponibilité 7 jours ; le mode Expert ajoute le rythme habituel, la dernière heure et les colonnes du modèle ;
  - les puces de filtre donnent le compte de chaque état ; sur téléphone, chaque ligne tient sur deux rangs.
- Fiche d'un nœud : elle ne bloque plus la page (`dialog.show()`), se ferme avec Échap et rend le focus ; la hauteur des barres de disponibilité donne la part du jour en service, avec une classe « 50 à 99 % » ; les heures ont un repère toutes les 3 heures.
- Présentation :
  - une couche de jetons documentée en tête de `style.css` (papier, encre, vert, brun, bleu, signal ; échelle typographique ; espacements ; mouvement), en clair et en sombre, contrastes AA mesurés ;
  - polices auto-hébergées et intégrées à la page : Source Serif 4 (texte et titres, OFL) et B612 Mono (données, OFL, espaces fines resserrées pour les nombres français) ;
  - filets plutôt que cartes, sans ombres ni dégradés ; sur téléphone, une barre d'onglets en bas en mode Simple et un en-tête d'une ligne.
- Service : Caddy sert `/vendor/` et `/tiles/`, et la CSP autorise les scripts du site et les tuiles OSM ; `cli.py` copie MapLibre et PMTiles à côté de la page.

## 2.59.0 — Score : résilience mesurée sur les chemins observés, fiabilité pondérée par l'historique connu

- Résilience :
  - pour chaque relais actif, on mesure la part des autres relais actifs joignables par au moins un chemin observé, puis la part joignable par deux chemins sans relais intermédiaire commun (blocs biconnexes, `graph.peer_connectivity`). Le pilier est la moyenne de ces deux parts ;
  - ce calcul remplace les critères « au moins deux voisins », « point d'articulation » et « composant principal » ;
  - les trajets peuvent passer par des relais actifs à l'étranger. Un compagnon qui écoute ou un répéteur jugé en panne ne relie plus deux îlots ;
  - un point de coupure ne compte plus les nœuds qui étaient déjà hors du maillage principal.
- Fiabilité :
  - chaque répéteur compte selon son importance et ses heures connues sur 7 jours (`known7_h`, désormais dans `report.nodes`) ;
  - le poids du pilier est multiplié par la part de la semaine documentée (`history_share`) ;
  - les heures inconnues ne comptent ni comme service ni comme panne.
- RF : les répéteurs retirés (sans activité depuis 72 h) sortent des marges, pour le score comme pour le diagnostic des observateurs.
- Flux :
  - la part relayée ne porte plus que sur les 3 dernières heures complètes, et une diffusion compte si un relais de la région l'a relayée ;
  - sans diffusion, seul le volume compte ;
  - une heure complète sans aucun paquet capté rend le pilier indisponible : une coupure du flux n'est plus prise pour une panne régionale ;
  - les références horaires ignorent ces heures.
- Tableau de bord :
  - la vue « Régions » a son onglet en mode Simple (elle n'était accessible qu'en mode Expert ou depuis l'accueil) ;
  - les poids sont affichés après renormalisation ;
  - les intervalles deviennent une « fourchette indicative à 90 % » ;
  - le détail d'un pilier donne l'effectif efficace et la part d'historique ;
  - « Sans score » remplace « Pas de réseau » ;
  - les tendances régionales n'utilisent que les runs de même méthode ;
  - cache du service worker v8.
- **Rupture de série** : la méthode devient `hierarchical-paths`. Sur le rejeu du magasin local, le score national passe de 60,7 à 54,6 et la résilience de 78,3 à 69,3. Les alertes par zone redémarrent environ 30 h après le déploiement.

## 2.58.1 — Compute : les workers de confiance suivent les versions

- Le coordinateur annonce aussi ses noyaux privés (entraînement de la couche apprise, planificateur, reconstruction de rue). Un worker de confiance resté sur une version antérieure demande sa mise à jour, au lieu de ne plus recevoir aucune tâche privée pendant que le site se rabat sur Modal.
- Le site journalise quand aucun worker de confiance n’annonce le noyau d’une tâche privée.
- Déploiement maison : le planificateur n’appelle plus Modal par défaut (`worker`, puis le serveur).

## 2.58.0 — Score : un score de santé par région et par province

- Nouveau module `health.py` : le même score est calculé pour le réseau entier et pour chaque zone belge en dessous (Bruxelles, Flandre, Wallonie et les 10 provinces), publié dans `report.areas` (section API `areas`, ressource MCP).
- Estimation pour petits domaines de type Fay–Herriot :
  - une province emprunte à sa région d'autant plus qu'elle mesure peu ;
  - la variance entre provinces résout l'équation des moments de Fay–Herriot ;
  - la variance d'une province est la dispersion de sa région divisée par son effectif efficace (Kish) ;
  - chaque zone publie son niveau de preuve (`solid`, `partial`, `weak`, `none`) et, pour chaque pilier, la valeur mesurée sur place (`direct`) et la part retenue (`gamma`) ;
  - une zone sans répéteur en service n'a pas de score mais garde sa couverture.
- Deux piliers nouveaux :
  - fiabilité : part des 7 derniers jours en service (`up7`), pondérée par l'importance ;
  - couverture des habitants : probabilité moyenne qu'un habitant joigne le maillage dans la rue, carte de couverture × grille de population, sur le contour de chaque zone.
- La congestion perd le terme des sauts médians, constant à l'échelle nationale (il bloquait le pilier à 75). La continuité du trafic n'est notée que pour le réseau entier : le compte de relais d'une zone n'est pas corrigé de l'écoute des observateurs.
- Nouveaux poids par défaut : vivacité 20, fiabilité 15, résilience 15, RF 15, couverture 15, congestion 10, flux 10. Une configuration qui fixe encore les anciens poids les garde : retirez la clé `weights` pour prendre les nouveaux.
- Le composite devient une moyenne géométrique pondérée (méthode de l'IDH des Nations unies), chaque pilier compté au moins 1 : un pilier effondré n'est plus compensé par les autres.
- Les intervalles viennent de la dispersion des répéteurs rapportée à leur effectif efficace, pour la vivacité, la fiabilité, la résilience et la RF. Les deux bootstraps de 300 tirages disparaissent. Vivacité, résilience et RF nationales gardent exactement leurs valeurs.
- **Rupture de série** : la méthode du score devient `hierarchical`. Le chiffre national baisse surtout parce que la couverture des habitants entre dans le score : environ 70 au lieu de 80 sur les données de production du 17 décembre, 61 au lieu de 77 sur un magasin plus ancien. La variation « par rapport au précédent » repart du deuxième run.
- Chaque run enregistre le score de chaque zone (`runs.summary_json`, `score.history[].areas`).
- Alerte de baisse par zone (`area:<code>`, push et `alerts.json`) : elle demande deux runs de suite sous la médiane des runs vieux d'au moins 24 h, d'un écart supérieur à 3 × MAD, à la demi-largeur de l'intervalle et à 5 points. Elle n'est possible qu'une trentaine d'heures après le déploiement.
- Tableau de bord :
  - vue experte « Régions » : carte des provinces colorée par score, avec une opacité selon le niveau de preuve ;
  - classement avec intervalle, preuve, répéteurs en service, tendance et alerte ;
  - détail des piliers d'une zone, avec la part empruntée ;
  - le tableau des régions de l'accueil affiche le score et ouvre la vue.

## 2.57.0 — Couverture des portables

- Les mesures sans antenne externe décident de l’activation de la couche apprise et de la correction locale. Chaque modèle est évalué avec le décalage qu’il peut appliquer. Un groupe géographique sans modèle de validation empêche l’activation de l’étage rue.
- Les répétitions au même endroit comptent ensemble dans les effectifs et l’incertitude du verdict prospectif. Le calcul de la correction locale exclut le groupe testé de l’ajustement des niveaux. Les mesures datées dans le futur attendent leur heure.
- Chaque répéteur a sa propre portée pour déduire les échecs des pings TX. Les modèles précédents sont réentraînés à la prochaine analyse.

## 2.56.1 — Déploiement : stockage auto-hébergé, fin de DigitalOcean

- La production ne dépend plus de DigitalOcean : PostgreSQL 17 et Garage (S3) tournent sur le serveur maison (`deploy/home/storage/`), sur un miroir de SSD, avec une sauvegarde nocturne sur un disque dédié et sur le NAS.
- Compute : `BEMESH_COMPUTE_S3_ADDRESSING=path` adresse un bucket servi sous un seul nom d’hôte, et le relais de sortie des workers accepte un hôte S3 hors `digitaloceanspaces.com`.
- Le workflow DOKS (registre et Kubernetes DigitalOcean) est retiré.

## 2.56.0 — Tableau de bord

- Le relief radio interactif permet de zoomer, de retrouver le cadrage initial et de suspendre l’animation. Les indicateurs montrent la disponibilité, la couverture et l’évolution horaire des messages relayés. Les deux modes partagent la nouvelle palette jour et nuit.

## 2.55.1 — Tableau de bord

- En mode simple, les trois chiffres clés précèdent la carte. Sur grand écran, le bilan régional accompagne le résumé en vue Plan. Sur mobile, la dernière réception dispose de sa propre ligne. L’onglet actif est surligné dans les deux modes.

## 2.55.0 — BBS : tableau d'affichage MeshCore, web et radio

- Nouveau service séparé `bbs/` : un BBS en texte, lisible sur le web (terminal rétro en français, clavier et mobile) et par message direct MeshCore via une Heltec V3 en Companion USB (`meshcore_py`). Commandes radio `MENU`, `NEWS`, `READ`, `POST` avec confirmation explicite puis modération. L'écriture radio est ouverte à tous avec `BBS_RADIO_WRITERS=*` ou réservée à une liste de clés ; la modération se règle avec `BBS_MODERATION` (sans elle, publication dès le `OUI`, 10 messages par contact et 100 en tout par 24 h ; avec elle, 3 en attente par contact et 50 en tout). Commandes `METEO [ville]` (Open-Meteo, 13 villes belges) et `RSS [source] [page]` (titres MeshCore, RTBF Info, VRT NWS, filtrables par source), avec les onglets Météo et Flux sur le web. Réponses en message direct seulement, coupées à 150 octets, avec limites de débit, anti-doublons persistant et reconnexion sans rejeu.
- Déploiement dans son propre conteneur Docker (`deploy/bbs/`) : base SQLite, secrets et sauvegardes vérifiées à part, limites CPU et mémoire, santé distincte du web (`/healthz`) et de la radio (`/healthz/radio`), interrupteur des réponses radio, restauration et retour arrière qui ne touchent qu'au BBS.
- Tableau de bord : la clé de configuration `bbs_url` ajoute un lien « BBS » au menu. Sans elle, rien ne change.

## 2.54.0 — Couche apprise : modèle de production centré sur le wardriving

- Les pings `TX` de MeshMapper entraînent l'étage rue, à côté des discoveries : chaque écho est attribué à son répéteur par le préfixe et la probabilité de lien du modèle physique (`wardrive.resolve_echo`), et un répéteur proche qui n'a pas répété le ping compte comme un échec. Un écho ambigu n'est compté pour aucun candidat. Clés `wardrive.street_tx` et `wardrive.tx_ambiguity`.
- Effet de rue par répéteur (`learn.street_levels`) : un niveau propre à chaque répéteur, rétréci vers 0 tant qu'il est peu mesuré, avec un a priori choisi sur les carrés mis de côté (`learned.street_effect_grid`, 3, 6 ou 10 dB). Servi seulement aux récepteurs de moins de 3,25 m, à l'identique en Python, sur tableaux et dans le tableau de bord. Publié dans `learned.street_effects`.
- Les liens rue lisent 90 jours de relevés (`wardrive.street_days`) avec un poids de récence de demi-vie 30 jours (`wardrive.street_half_life_days`).
- Réentraînement sur dérive : la couche note à l'entraînement le niveau que la physique donne à chaque répéteur mesuré en rue (`street_anchor`) et se réentraîne quand ce niveau a bougé de plus de 3 dB (`learned.retrain_drift_db`, au plus toutes les 6 h). En production, la couche basculait entre appliquée et non appliquée sans réentraînement, au gré du modèle physique réajusté chaque run sur les observateurs. Publié dans `learned.drift` et `learned.retrain`.
- Verdict prospectif : chaque ping handheld postérieur à l'entraînement est enregistré une fois avec ce que prédisaient la physique et la couche apprise, puis les deux sont comparées en appariant les pings (`wardrive.prospective`). Un verdict en faveur de la physique retire la couche des handhelds (`prospective-regression`) sans toucher à la configuration.
- Registre des entraînements dans le magasin (`model_registry`, 90 fiches) et dans `learned.registry` (30 dernières) : volumes, sources, gains hors échantillon, sans arbre ni position.
- Pondération des liens observateurs par confiance de position (`learned.position_sd_km`), désactivée par défaut : sur données simulées, elle ne bat pas les poids égaux.
- `learn.VERSION` passe à 7 : la couche est réentraînée au premier run. Détails dans [docs/modele-production.md](docs/modele-production.md).

## 2.53.3 — Workers Vast : dépendances installées à chaque démarrage

- `onstart.sh` installe ses dépendances à chaque démarrage et après chaque mise à jour du code, pas seulement dans un environnement neuf : une instance existante reçoit XGBoost par un simple redémarrage. Le README explique comment repointer une ancienne instance sur `main`.

## 2.53.2 — Calcul : XGBoost dans les images des workers

- Les images `cpu` et `gpu` (et l'installation Vast) embarquent `xgboost-cpu`. Un worker n'annonce plus le training (`learned-fit-v1`) sans XGBoost : les arbres en Python pur dépasseraient l'heure de la tâche. Les workers existants doivent être mis à jour pour recevoir le training.

## 2.53.1 — Serveur maison : planner sur les workers de confiance

- `deploy/home/start.sh` lance le planner avec `worker,modal` par défaut : un worker GPU de confiance le calcule s'il y en a un, sinon Modal comme avant. Sans worker de confiance, rien ne change (aucune attente).

## 2.53.0 — Calcul : scans de rue sur GPU de confiance, workers de confiance dans `/admin`

- Administration : un worker se marque « de confiance » (ou repasse en bénévole) depuis sa ligne dans `/admin`, avec confirmation et trace dans le journal. Seuls les workers de confiance reçoivent les tâches privées (training, planner, scans de rue) ; jusqu'ici aucune route ne permettait d'en créer. Repasser en bénévole renvoie ses tâches privées en cours dans la file.
- Scans de rue : `recon.py --remote` accepte `worker`, `modal` ou `worker,modal`. Le flou reste à la maison ; les copies floutées partent vers un worker GPU de confiance qui a gsplat et pycolmap (image `worker-recon`, 20 Go de mémoire GPU pour le profil `hd`), puis Modal, puis la carte maison. Le site passe par `python -m meshinsight.compute offload`, lancé par l'interpréteur du site (`--offload-python`) : celui de la reconstruction n'a pas accès à la file. Un échec côté worker autre qu'une SfM impossible (carte trop petite, image cassée) passe à Modal. Avec `worker,modal`, relever `reconstruct_timeout_s` à 9000. L'image lit sa carte par CuPy ou, à défaut, par torch.
- Les tâches privées vont jusqu'à 512 Mo (une marche de 90 photos), et une charge plus grosse est refusée avant tout dépôt.

## 2.52.0 — Calcul : training et planner sur les workers de confiance

- L'entraînement du learned layer (`learned.remote`) et le planner (`MESHINSIGHT_PLANNER_REMOTE`) acceptent `worker` et une chaîne de fournisseurs, par exemple `worker,modal` : un worker de confiance d'abord, puis Modal, puis la machine du site comme avant. `modal` seul ne change rien.
- Le site dépose la même charge que celle envoyée à Modal dans le Space privé du calcul ; seuls les workers de confiance la reçoivent (`learned-fit-v1`, toute machine avec NumPy ; `plan-sites-v1`, GPU). Le worker vérifie l'empreinte de l'entrée, téléverse son résultat par une URL présignée et n'annonce que son SHA-256 ; le site relit le résultat, le refuse si l'empreinte diffère, et supprime les deux objets. Sans preneur en 60 s, la tâche est fermée et le fournisseur suivant prend le relais.
- Ces tâches ne comptent pas dans le débit des tuiles et rapportent des points selon leur durée (1 point par 10 s).

## 2.51.0 — Calcul : dispatch par profil

- Les tâches déclarent leurs exigences (mémoire, mémoire GPU, cœurs) et une priorité ; chaque worker GPU déclare sa carte (nom, mémoire, capacité CUDA), visible dans `/admin`. Un worker reçoit la tâche la plus prioritaire qu'il peut tenir parmi les 20 premières en file. Les tâches réservées aux workers de confiance ne vont jamais aux bénévoles.
- Les tuiles de la carte portent une échéance : l'heure où le site, avec les GPU de la communauté, aura fini la carte. Un worker ne prend une tuile que si son débit, mesuré sur ses dernières tuiles validées et gardé sur sa fiche, la rend avant. Cette règle, appliquée dans la requête, remplace celle de la 2.50.2 (« les CPU ne prennent que les copies de contrôle ») : les copies de contrôle restent sans échéance et toujours accessibles, et les tuiles d'une analyse interrompue ne bloquent plus la file. Le seuil de partage ne compte toujours que les GPU : un CPU ne reçoit des tuiles de carte que s'il est assez rapide pour la carte en cours.
- Préparation des tâches de calcul suivantes (training, planner, street scan sur workers de confiance), voir `docs/superpowers/specs/2026-12-12-compute-dispatch-design.md`.

## 2.50.2 — Calcul : les workers CPU vérifient, les GPU calculent la carte

- Les workers CPU ne prennent plus les tuiles de la carte nationale : une tuile leur demande ~300 s alors que la carte se termine en ~250 s avec les GPU, et le coordinateur reprenait toutes leurs tuiles (« bail perdu » à chaque carte, le 12/12). Ils recalculent les tuiles tirées pour la validation croisée, qui ne dépendent pas de la fin de la carte.
- La copie du second worker survit à la fin de la carte et se règle à sa réception : un accord avec le premier résultat publie les deux tuiles, un désaccord les écarte toutes deux sans faute (on ne sait pas lequel se trompe). Une copie jamais rendue est fermée par `compute maintain` après une heure. Avant, toutes les copies étaient fermées avec la carte (18 sur 18 en production).
- Le seuil de partage de la carte ne compte plus les workers CPU.

## 2.50.1 — API : clients lents et flux en direct

- Les connexions de l'API (`serve`) expirent après 30 s d'inactivité. Un client qui n'envoie pas son corps ou ne lit pas la réponse ne garde plus un thread indéfiniment.
- Le flux en direct (`/api/v1/live`) partage une connexion à la base et une requête par sondage entre tous les spectateurs (tampon de 1000 paquets), au lieu d'une connexion et d'une requête par seconde pour chacun. Un flux en retard sur le tampon relit directement la base.

## 2.50.0 — Salle de contrôle

- Administration : la page `/admin` devient une salle de contrôle. Une ligne de synthèse dit si tout fonctionne ou liste les points à vérifier (service en retard, worker silencieux depuis plus de 3 min, tâches en échec ou en quarantaine). Chaque worker est une unité de rack avec ses slots allumés tant qu'une tâche y tourne, sa machine, ses tuiles vérifiées et ses fautes ; les révoqués sont repliés à part.
- Les services du site portent une LED et un âge (rapport en alerte après 45 min, collecte après 10 min), les files CPU/GPU et les inscriptions se pilotent par interrupteurs (fermer les inscriptions demande confirmation), les tâches s'affichent en bande proportionnelle par état qui filtre le tableau, et le journal est groupé par jour avec des libellés lisibles.
- Police Geologica servie par `/admin/geologica.woff2` (CSP `font-src 'self'`), mode sombre, mise en page qui suit la largeur du rack jusqu'au mobile, mouvement réduit respecté.

## 2.49.0 — La carte nationale calculée par la communauté

- Calcul : les workers calculent pour de bon une partie de la carte de couverture nationale (`coverage-tile-v1`), l'étape la plus lourde de l'analyse, au lieu des histogrammes que le coordinateur recalculait lui-même. Avec `BEMESH_COMPUTE_COVERAGE=1`, l'analyse publie ses entrées en blobs gzip adressés par SHA-256 (terrain et clutter gardés en cache par les workers, ~270 Ko de modèle par passe), découpe la carte en tuiles de lignes entières, laisse le nord aux workers et calcule le sud au GPU ; en fin de carte, il recalcule ce qui manque encore, d'abord les tuiles abandonnées. La carte est identique au calcul monolithique (mêmes octets) et n'est jamais plus tardive.
- Vérification : chaque tuile reçue est recalculée sur 24 cellules tirées en secret après réception (toutes celles des trois premières tuiles d'un worker), à 0,005 près. Une tuile fausse est mise en quarantaine et compte une faute ; trois fautes suspendent le worker. Un incident (base, Space) laisse l'analyse finir seule et ferme les tuiles ; `compute maintain` remplace `compute cycle` en production.
- Points : un point par centaine de cellules d'une tuile validée, comme sur Folding@home.
- Moteur : `forestfast.py` parcourt la forêt de la couche apprise en code compilé sur CPU (Numba, extra `radio-fast`), avec les sommes de Python bit pour bit. Sur une tuile nationale et un cœur, de 7 à 74 cellules par seconde ; la prédiction des arbres prenait 97 % du temps.
- Worker : plusieurs slots par processus (un par cœur dans la mémoire disponible, 4 cellules évaluées à la fois : ~300 Mo par slot sur la carte nationale au lieu de ~1 Go par tuile), cache disque des blobs, déclaration des capacités (slots, moteur, architecture, cœurs, mémoire, empreinte du noyau), priorité CPU minimale (`SCHED_IDLE`), signal de mise à jour quand le coordinateur change de noyau. Un coordinateur 2.47 reste servi en tâches de contrôle.
- Installateur : réglage automatique de la machine (cœurs, 65 % de la mémoire, GPU NVIDIA détecté et passé à un second worker), Raspberry Pi 3, 4, 5 et Zero 2 W en 64 bits, refus motivé d'un système 32 bits, image avec NumPy et Numba sur amd64 et arm64, vérification horaire des mises à jour (systemd ou cron).
- Administration : la page `/admin` montre la machine de chaque worker et ses tuiles vérifiées et fautes ; la file accepte 512 baux CPU et 64 GPU simultanés, 32 slots par worker et 6 000 prises par heure et par bénévole.

## 2.48.0 — Supervision privée du site

- La page `/admin` actualise toutes les cinq secondes la collecte mesh, la publication, l’état du modèle radio, les relevés de wardriving, les scans de rue et les files CPU/GPU.

## 2.47.0 — Workers prêts pour la production, classements obligatoires

- Calcul : le serveur maison alimente lui-même la file toutes les 15 min (`python -m meshinsight.compute cycle`) avec la grille nationale publiée, attend les workers, vérifie la parité et retire les tuiles des grilles remplacées. Un échec laisse le rapport en service.
- Classements : le classement calcul et le classement wardriving sont obligatoires. Chaque worker, chaque clé d'ingestion individuelle et chaque radio envoyant avec une clé partagée (champ `contact`) y figurent automatiquement, sous un alias aléatoire (`worker-…`, `wardriver-…`) ou un pseudo choisi ; le retrait est refusé et le classement calcul suit le pilote (`BEMESH_COMPUTE_RANKING` disparaît). La page Workers liste tous les workers non révoqués et les découvertes antérieures des clés individuelles sont rattachées au classement au démarrage de l'API.
- Worker : User-Agent versionné, attente exponentielle avec gigue et respect de `Retry-After`, nouvel essai lent d'un jeton suspendu au lieu d'une boucle de redémarrage, journal horodaté et contrôle de santé Docker.
- Plus d'invitation : la route `/admin/invite` et son formulaire disparaissent. L'inscription (`/api/compute/v1/enroll`, CPU ou GPU) est le seul moyen de rejoindre ; les workers inscrits sont publics sous leur alias et le quota bénévole passe à 600 prises par heure et la flotte peut tenir 16 baux CPU et 4 GPU simultanés (2 et 1 auparavant).
- Le site sert l'installateur : `curl -fsSL https://bemeshlink.app/worker-install | sh` installe Docker si besoin (Linux), inscrit et lance le worker sur Linux, macOS ou WSL. Il n'a plus besoin de Compose, se relance pour mettre à jour, n'exécute jamais le worker en root et borne les CPU. `deploy/compute/digitalocean-workers.sh` crée des Droplets qui s'inscrivent seuls, sans secret propriétaire.

## 2.46.0 — Installation des workers en une commande

- `deploy/compute/install-worker.sh` installe un worker bénévole avec `curl … | sh` : il lit le domaine et l'hôte du Space sur `/api/compute/v1/bootstrap`, s'inscrit seul et lance le conteneur isolé. Le mode `--fleet` le déploie sur plusieurs machines par SSH.
- `POST /api/compute/v1/enroll` délivre un jeton bénévole CPU uniquement quand le propriétaire a ouvert le mode communautaire, avec limites par IP et par heure. Les workers GPU et de confiance restent sur invitation.

## 2.45.0 — Workers et classements communautaires

- Page Workers par alias avec états décalés et compteurs agrégés.
- Classements facultatifs distincts pour le calcul et le wardriving, avec opt-in, retrait et périodes UTC. Le wardriving privilégie les mailles peu documentées et les découvertes directes avec ou sans réponse.

## 2.44.0 — Pilote de calcul distribué

- File CPU/GPU persistante, baux renouvelés et reprises bornées. Deux workers de confiance peuvent contrôler une grille nationale versionnée. Le serveur maison vérifie les résultats dans Spaces et conserve le chemin de publication local.
- Administration privée des invitations, des workers et des files. Les workers bénévoles sont limités aux entrées publiques et le pilote sur invitation est fermé par défaut.
- Ajoute les conteneurs workers et un banc de parité du découpage de la couverture.

## 2.43.0 — Rail repliable et alertes individuelles par répéteur

- Sur bureau, une flèche en haut du menu latéral le replie aux seules icônes pour élargir la zone utile ; les intitulés restent en infobulle et le choix est conservé entre les visites. La vue Validation a désormais sa propre icône pour rester identifiable une fois repliée.
- La fiche d’un répéteur propose « Me prévenir en cas de panne » : chaque nouvelle panne de ce répéteur envoie sa propre notification, qui ouvre sa fiche au toucher. Sur hébergement statique, la vérification tourne tant que le tableau de bord est ouvert ; avec Web Push, le serveur pousse aussi l’alerte application fermée.
- `alerts.json` expose l’état compact des répéteurs régionaux et les abonnements Web Push mémorisent les répéteurs suivis (migration automatique des bases existantes, SQLite comme PostgreSQL).

## 2.42.0 — Journal des paquets en direct

- Affiche les réceptions récentes dès la connexion, reprend le flux après une coupure et conserve le journal lors de la publication d’une analyse.
- Ajoute la pause, les filtres par type, observateur, chemin et empreinte, ainsi que les mesures SNR et RSSI.
- Prépare `wss://mqtt.bemeshlink.app/mqtt` pour Cloudflare Tunnel. Sur le serveur maison, un compte MQTT de lecture permet d’alimenter le journal public sans compter deux fois les mêmes réceptions dans les analyses.

## 2.41.0 — Dataset de wardriving

- Ajoute `wardrive-export` pour exporter les pings `TX` et `DISC`, y compris les pings sans réponse, en JSON Lines compressé pour l’entraînement privé.

## 2.40.0 — Validation versionnée du modèle radio

- Conserve une carte de référence par jour sur la fenêtre de validation et rattache les pings synchronisés tardivement à une carte antérieure à leur émission.
- Ajoute un Hugging Face Space pour comparer les scores, tester les prédictions à des coordonnées et télécharger les instantanés publics versionnés.

## 2.39.0 — Flux direct en temps réel

- Nouvelle commande `live` : la source CoreScope est interrogée toutes les 10 secondes et chaque paquet est stocké dès son arrivée. Les analyses lourdes gardent leurs cycles (Bruxelles toutes les 15 minutes, carte nationale toutes les 30 minutes) et la boucle continue assure l’élagage horaire, pour qu’aucun second collecteur ne partage son curseur.
- Le serveur API expose `GET /api/v1/live` en Server-Sent Events : un événement `hello` à la connexion, des lots `packets` à chaque nouveau paquet reçu, et un événement `report` quand une analyse est publiée.
- Le tableau de bord affiche un badge « En direct », met à jour l’heure de dernière réception à chaque paquet et liste les paquets reçus depuis l’analyse dans la vue Paquets. Une nouvelle analyse est appliquée sans rechargement : route, défilement et fiche répéteur ouverte sont conservés.
- Déploiement : conteneur `live` dans le pod DOKS, unités systemd `meshinsight-live` et `brumesh-live`, et `flush_interval -1` pour le proxy API sous Caddy. Sans `--live-db`, ou sur un hébergeur statique, le tableau de bord reste un instantané comme avant.

## 2.38.0 — Serveur MCP durci

- Le serveur MCP expose quatre prompts guidés (diagnostic du réseau et d’un répéteur, vérification de portée, planification d’un nouveau relais), un `outputSchema` par outil, des instructions d’initialisation, la pagination par curseur des listes et `logging/setLevel`.
- Une ligne défectueuse du rapport ne tue plus le serveur stdio : l’erreur devient une réponse JSON-RPC `-32603` et la lecture continue ; les lignes vides sont ignorées, les constantes `NaN`/`Infinity` rejetées à l’analyse, et les lots JSON-RPC (2024-11-05) sont acceptés.
- Les arguments des outils sont validés contre le schéma déclaré, avec la tolérance que les hôtes exercent en pratique (entiers en flottant entier ou en chaîne, booléens « true »/« false ») ; les coordonnées restent des nombres.
- Les résultats d’outils et les ressources sont plafonnés à 1 Mo avec un message qui invite à resserrer la requête, plutôt que de noyer le contexte du client.
- Transport HTTP : la version 2024-11-05 est acceptée comme en stdio, un en-tête de version future sur `initialize` ne bloque plus la négociation vers le bas, la réponse porte `Mcp-Session-Id` et `MCP-Protocol-Version`, `Accept` sans JSON ni flux d’événements reçoit un 406, et les POST MCP sont limités par client (`MESHINSIGHT_MCP_RATE_PER_MINUTE`, 180 par défaut).

## 2.37.0 — Calcul national accéléré

- L’ajustement du modèle radio compile et répartit les calculs indépendants des liaisons sur les cœurs du serveur.
- Le conteneur maison utilise le GPU pour le relief, le wardriving et la couverture. Modal exécute le planificateur pendant les diagnostics des observateurs, avec repli local en cas d’échec.
- La validation des observateurs traite les intervalles en tableaux et le wardriving réutilise ses recherches de relais voisins.
- La publication convertit les compteurs agrégés de PostgreSQL en entiers JSON.

## 2.36.1 — Publication du rapport PostgreSQL

- Les compteurs de collecte du rapport national sont sérialisés comme entiers après leur agrégation dans PostgreSQL.

## 2.36.0 — BeMeshLink sur le serveur maison

- Origine maison à `bemeshlink.app` derrière Cloudflare Tunnel. Le calcul et les services tournent sur le serveur maison. PostgreSQL géré chez DigitalOcean conserve les données applicatives et Spaces conserve les rapports et les fichiers de scan.
- Import de l’état DOKS vers PostgreSQL avec conservation des identifiants, des historiques, des sessions et des abonnements Web Push.

## 2.35.3 — BeMeshLink, nouveau nom du produit

- BruMesh Insight devient BeMeshLink (nouveau domaine bemeshlink.app) ; titres,
  manifestes PWA, notifications, documentation API et serveur MCP adoptent le
  nouveau nom ; aucun changement aux chiffres publiés ni au format du rapport ;
  les noms des instances régionales (VlgMesh, WalMesh, …) sont inchangés.

## 2.35.2 — Provenance des mailles mesurées

- La collection mesurée exporte uniquement les comptages de terrain, sans les
  colonnes de prédiction du tableau de comparaison historique du wardriving.

## 2.35.1 — Coupure temporelle conservatrice

- Un ping déjà présent avec une horloge en avance ne valide jamais le modèle
  qui l’a utilisé : la coupure de la carte figée inclut toutes les mesures reçues.

## 2.35.0 — Validation et preuves réseau

- Validation prospective publique (`#validation`) : carte figée avant les mesures,
  Brier, log-loss, AUC, ECE, fiabilité et effectifs par jour UTC, posture et distance.
  Les postures fenêtre/toit restent sans score faute de campagnes identifiées.
- PDR conditionnel par liaison et agrégats par émetteur, intervalles à 95 % ;
  aucune conversion de simples réceptions en taux de livraison absolu.
- Marge médiane et décile bas par liaison ; coût des floods avec tous les relais
  observés, part du surcoût, duty-cycle par répéteur et bande configurée.
- Couches de carte et API explicites : déclaré, mesuré, prédit.

## [Non publié]

### Ajouté

- Licence MIT (`LICENSE`, `pyproject.toml`) et attribution des éléments tiers embarqués dans le README.
- `main` protégée (pull request et CI obligatoires), branches supprimées après fusion.
- Conventions du dépôt : `CONTRIBUTING.md`, code de conduite, politique de sécurité, carte d'architecture (`docs/architecture.md`), modèles d'issues et de pull requests, CI des pull requests sur Python 3.10 à 3.13, Dependabot pour les actions GitHub, `.editorconfig`.

### Corrigé

- **Collecte bruxelloise interrompue.** Depuis le 9 décembre vers 12 h 19, chaque collecte dépassait sa limite de 14 minutes (l’analyse du modèle radio a doublé) et s’arrêtait sans publier. Elle dispose désormais d’un cœur réservé et de 29 minutes. Le calcul national réserve deux cœurs, un par processus d’analyse.
- **Carte nationale toutes les demi-heures.** Le calcul national démarre aux minutes 18 et 48 au lieu d’une fois par heure.
- **Carte nationale figée.** Depuis le 9 décembre à 05 h 48, le calcul national dépassait sa limite de 55 minutes et s’arrêtait sans publier : la carte restait sur le rapport de 05 h 13. Le job dispose désormais d’un cœur réservé, de près de deux heures et de 5 Gio, et ses journaux ne sont plus mis en tampon.

## 2.34 — 2026-12-09

### Ajouté

- **Analyse multicœur.** Les deux passes de résolution radio, l’évaluation des emplacements du planificateur et la grille de couverture CPU se répartissent dans des processus Python indépendants. Le nombre de processus se règle avec `--workers`, `workers` dans la configuration ou `MESHINSIGHT_WORKERS` (`0` automatique, plafonné à quatre ; `1` séquentiel). Les petits lots restent séquentiels, le GPU garde son exécution existante et les écritures SQLite restent dans le processus principal. Le job national DOKS utilise deux processus. Les modèles et le format du rapport restent identiques.

## 2.33 — 2026-12-09

### Modifié

- **Accueil à l’échelle du pays.** Le relief se cadre sur le contour de la zone suivie : pour la Belgique, seules les crêtes à l’intérieur des frontières sont tracées et les limites des provinces s’y posent. Les cercles de distance (38 au niveau national, avec leurs étiquettes empilées) laissent place à une échelle. Mâts plus courts, têtes plus petites et 420 liens les plus chargés seulement quand le réseau est dense, pour éviter le voile blanc de 4 700 arcs. La phrase d’état est suivie des répéteurs en service par région (Bruxelles, Flandre, Wallonie).
- **Couverture estimée.** Pour une zone belge, la part couverte se mesure dans ses frontières (`coverage.inside`, `summary.coverage_scope`) et non plus sur le disque de 152 km qui débordait sur les pays voisins : 7 % du territoire au lieu de 4 % du disque. Le rapport publie le contour simplifié (`meta.region.outline`) et `summary.areas`.
- **Habitants couverts.** L’accueil met en avant la part des habitants qui vivent là où un portable dans la rue atteint le réseau (grille de population Kontur) : 24 % des 11,6 millions d’habitants comptés, pour 7 % du territoire. `coverage.inside` gagne `people_50`, `people_80`, `people_expected` et `residents` ; le résumé publie `coverage_people`.
- Le nom long « Mesh Belgique Insight » passe sur deux lignes dans le rail au lieu d’en déborder ; le relief reste à droite de la phrase d’état tant qu’elle le recouvre ; les libellés « de la région » deviennent « du réseau ».

## 2.32.1 — 2026-12-09

- La palette indigo, les accents turquoise et ambre et la police Geologica s’affichent sur le tableau de bord, les pages d’API et le scan. Le déploiement republie l’interface avec les données existantes dès le démarrage.
- Le contrôle de déploiement vérifie les redirections régionales sans exiger de contenu HTML.

## 2.32 — 2026-12-09

- **Carte Belgique.** `mesh.bemeshlink.app` présente la carte nationale, recalculée toutes les heures avec la résolution existante. Les anciens domaines régionaux redirigent vers cette carte. `brumesh.bemeshlink.app` affiche les mêmes données cartographiques et conserve ses API, le wardriving, les scans, les abonnements Web Push et l’accès des observateurs privés. Les données région par région restent archivées.

## 2.31 — 2026-12-09

### Modifié

- **Interface BruMesh Insight.** Nouvelle identité « nuit radio » : fond indigo, turquoise pour ce que le réseau porte et modélise (couverture, séries), ambre pour la sélection et les actions, police Geologica intégrée (SIL OFL, `web/vendor`). L’accueil s’ouvre sur un relief radio en 3D, dessiné en Canvas à partir de la grille de couverture : une crête par ligne de la grille, les répéteurs en mâts colorés par état, les liens actifs en arcs et des impulsions dont le rythme suit les relais de la dernière heure. On le fait tourner au glisser et un mât ouvre sa fiche. La vue Plan (Leaflet) reste accessible au clavier et le réglage de réduction des animations donne une image fixe. Le rail latéral porte la marque et un repère qui glisse vers la vue choisie. Les vues Expert, les fiches relais, le répertoire belge, la référence API/MCP et le scan de rue partagent les mêmes jetons. Détails dans [DESIGN.md](DESIGN.md).

## 2.30.1 — 2026-12-09

- DOKS recalcule les rapports régionaux toutes les deux heures en gardant la résolution des cartes. Les API régionales publient l’âge du calcul et deviennent périmées après trois heures.

## 2.30 — 2026-12-08

- Déploiement DigitalOcean Kubernetes avec Terraform, Helm et images publiées par GitHub Actions.
- Le worker de scan floute sur CPU dans DOKS, puis reconstruit sur Modal à partir des copies floutées.
- Sauvegarde et restauration des bases d’abonnements Web Push, de scans et d’observations privées.

## 2.29 — 2026-12-08

### Ajouté

- **Scan de rue : reconstruction 3D sur une carte Modal** (`docs/scan-de-rue.md`). `recon.py --remote modal` floute toujours à la maison, puis envoie seulement les copies floutées et leurs positions à l’application `brumesh-scan` (`deploy/digitalocean/modal_scan.py`, L40S de 48 Go). La scène y est entraînée au profil `hd` : photos à leur taille, 30 000 pas, jusqu’à 3 M gaussiennes, au lieu de 960 px, 15 000 pas et 1,5 M sur la carte de 8 Go. Si l’appel échoue, la marche est reconstruite sur place, au profil `local`. Avec `reconstruct_locks_gpu`, le verrou GPU n’est tenu que pendant le travail local, et les cartes de couverture gardent le GPU pendant le calcul distant. Sur la première marche réelle : 295 s, 2,17 M gaussiennes et un arrière-plan nettement plus net, pour environ 0,20 $ (le profil `local` prend 94 s sur Modal, contre 6 min à la maison). `install.sh` déploie l’application à chaque version quand le pilote et le jeton Modal sont présents.

### Modifié

- **Capture du scan en 2 560 px.** La page demande une vidéo 4K et garde `capture_max_side` px (2 560, contre 1 600). Les plafonds passent à 4 Mo par photo, 300 Mo par scan et 4 Go par jour.

## 2.28 — 2026-12-08

### Modifié

- **Interface BruMesh Insight.** L’accueil regroupe les indicateurs en une seule bande et donne la priorité à la carte, au diagnostic et aux vérifications de couverture. Les vues Expert, les fiches relais, le répertoire belge, la référence API/MCP et le scan de rue partagent la nouvelle identité visuelle. Les relais de la carte régionale peuvent aussi être ouverts au clavier. Le benchmark et les choix d’interface figurent dans [DESIGN.md](DESIGN.md).

## 2.27 — 2026-12-08

### Ajouté

- **Observateurs privés sur le firmware observateur MQTT** ([docs/observateurs-prives.md](docs/observateurs-prives.md)). Une carte sur ce firmware (build compagnon : aucune répétition) publie elle-même par WiFi vers le broker du pilote, sous `brumesh/private/<clé publique>/packets` et `/status`, sans ordinateur branché. L’observateur se déclare avec `pubkey` et `status_interval_s`. Le firmware horodate au moment de la publication (`ts_source: "publish"`) : un paquet mis en file pendant une coupure qui suit une émission ON8AR identique de moins de 120 s reste ambigu (`late_publish`) au lieu de compter comme une nouvelle émission. Une republication (mêmes octets, SNR et RSSI à moins de 30 s) reste une seule réception. Les émissions propres de la carte sont ignorées. Le statut devient le heartbeat : `online`, profil radio attendu, compteur `packets_received` qui bouge, redémarrage repéré par `uptime_secs`.
- **Broker du pilote en production** : `deploy/digitalocean/private-broker.sh` installe Mosquitto sur la boucle locale du serveur d’origine, avec un compte par observateur limité à sa clé publique. Les observateurs passent par `wss://brumesh.bemeshlink.app/mqtt` (bloc Caddy `mesh-private-mqtt`), sans nouveau port. `brumesh-private-ingest.service` est installé sans être activé et ne démarre que si `/etc/brumesh/private.env` existe. La collecte ON8AR, `mesh.db` et les chiffres publiés ne changent pas.

## 2.26 — 2026-12-08

### Ajouté

- **Pilote « Observateurs privés »**, désactivé par défaut (`private_observers.enabled`, `meshinsight/privobs.py`, [docs/observateurs-prives.md](docs/observateurs-prives.md)). Le collecteur Companion publie vers un broker MQTT privé (`companion --publish`) sans changer le firmware. Chaque message porte l’identifiant stable de l’observateur, la session et un numéro d’ordre, l’heure côté collecteur (la trame RX n’a pas d’heure radio), le paquet brut, le SNR et le RSSI. Un heartbeat retenu dit si la radio écoute vraiment : lien, réponse à `GET_STATS`, profil radio, compteur de réception qui bouge. `private-ingest` range les messages dans `private.db`, à part de `mesh.db`, et compte une relivraison MQTT sans créer de nouvelle réception. `private-compare` sépare paquet, émission et réception : il rapproche une réception privée d’une émission ON8AR seulement si les octets sur l’air, le profil radio et les heures corrigées du décalage d’horloge concordent, et garde brutes les réceptions ambiguës. Il compare « ON8AR seul » et « ON8AR + observateurs privés » sur des blocs de 24 h mis de côté par un hash salé. Un capteur hors ligne ne compte jamais comme un échec de réception. Le gain sur le modèle n’est rapporté qu’avec des prédictions sur ces blocs, indépendantes des observateurs privés. La collecte ON8AR, MeshMapper, `mesh.db` et les chiffres publiés ne changent pas. Exemple de configuration sans secret : `private-observers.example.json`.

## 2.25 — 2026-12-08

### Ajouté

- **Entraînement de la couche apprise sur Modal** (`"learned": {"remote": "modal"}`, `meshinsight/remote.py`, application `deploy/digitalocean/modal_learned.py`). Chaque entraînement part dans un conteneur facturé à la seconde (8 cœurs par défaut), et le serveur garde le GPU pour les cartes. Les arguments de `learn.fit`, environ 3 Mo compressés, sont envoyés à la fonction, et le résultat revient en JSON. Si le paquet `modal` ou le jeton manque, si l’appel échoue ou si la fonction porte une autre version, l’entraînement se fait sur place. Sur 17 jours bruxellois : 69 s sur 8 cœurs, avec les nombres du calcul local, contre 80 s sur un T4 ; environ 0,0075 $ par entraînement. `install.sh` installe `modal` et redéploie la fonction à chaque version quand `/etc/brumesh/modal.env` existe, et les unités de collecte et des régions chargent ce fichier. Le rapport indique la durée et le moteur distant (`learned.remote`).

## 2.24.2 — 2026-12-08

### Modifié

- **Contrôle par le wardriving 45 fois plus rapide avec NumPy ou CuPy, à résultats identiques.** Pour chaque relevé, l’étape calculait en Python un profil de relief et un passage de tous les arbres de la couche apprise vers chaque répéteur à portée. Avec les 900 arbres des réglages XGBoost, c’était 90 % du temps : 140 s pour une instance régionale seule, jusqu’à 620 s quand douze instances tournaient ensemble. Les pertes de lien de tous les relevés sont désormais calculées d’un coup par `fastgrid.ArrayReach`, avec le relief en double précision, avant de noter les relevés. Sur la Flandre-Orientale (1 236 relevés), la section est identique au bit près à celle du Python pur : 108 s → 2,4 s sur le GPU. GitHub Pages, en Python pur, ne change pas.

## 2.24.1 — 2026-12-08

### Corrigé

- **Grille paysage : la base hors LiDAR vient de Copernicus EU-DEM v1.1 via Open Topo Data, et le rapport la nomme.** Open-Meteo (GLO-90) répondait 429 dès les premiers lots des 66 000 points de la base : la première construction n’avait jamais abouti. Open Topo Data accepte 100 points par appel, à un appel par seconde, soit 11 minutes. La grille enregistre sa base (`base`), et la section relief du rapport la cite au lieu d’annoncer GLO-90 dans tous les cas. Une grille plus ancienne est nommée d’après ses sources.

## 2.24 — 2026-12-07

### Ajouté

- **Localisation des répéteurs avec le wardriving.** Les découvertes et les réceptions passives identifiées complètent les stations fixes et peuvent renseigner les coordonnées d’un répéteur connu lorsque les relevés couvrent suffisamment de secteurs autour de lui. Le rapport indique la méthode et le nombre de mesures agrégées. Les zones utilisées pour les positions appliquées sont écartées de l’évaluation de la couverture.

## 2.23.1 — 2026-12-07

### Corrigé

- **La couche apprise utilise enfin les réglages XGBoost sur le chemin NumPy/GPU.** L’analyse passait à `learn.fit` tous les réglages par défaut du Python pur (150 tours, pas 0,08, profondeur 3), qui écrasaient `learnfast.XGB_DEFAULTS` (jusqu’à 1 500 tours, pas 0,03, profondeur 4) : la production entraînait donc les arbres courts. Seuls les réglages nommés dans `"learned"` de la configuration sont désormais transmis. Sur 17 jours bruxellois, en validation croisée par paire : gain 0,0508 → 0,0538 nat par lien, AUC entendu/muet 0,983 → 0,985. En contrepartie, le premier étage passe d’environ 80 à 350 arbres : l’entraînement prend 3 fois plus longtemps (14 s → 45 s sur CPU), et `coverage.learned` grossit d’environ 240 kB dans le rapport et la page. GitHub Pages, en Python pur, ne change pas.
- Couche apprise version 6 : réentraînée à la première analyse.

## 2.23 — 2026-12-07

### Ajouté

- **Localisation radio des répéteurs.** Les réceptions de stations géolocalisées permettent de proposer des coordonnées même quand une annonce n’en fournit pas. Les estimations retenues alimentent la résolution des sauts, les modèles radio, la couverture et le planificateur. Le rapport indique le rayon de stabilité et l’erreur mesurée sur les stations mises de côté. Une correction des coordonnées annoncées exige un gain mesurable sur ces stations.

## 2.22 — 2026-12-07

### Modifié

- **Couche apprise : l’ombrage d’un lien entendu suit une Student-t (ν = 4), comme dans le modèle radio.** Des sauts mal attribués et des positions fausses donnent des liens entendus 40 à 100 dB au-dessus de ce que permet leur distance (99ᵉ centile du résidu à +78 dB). Sous l’a priori gaussien, ces liens fixaient l’écart d’ombrage (14 à 15 dB hors échantillon au lieu de 8) et tiraient les arbres de toute leur force. La t est un mélange de 8 échelles gaussiennes (`learn.scale_nodes`) : le gradient d’un aberrant est borné et la courbure reste positive. Les paires muettes et le niveau moyen des portables restent gaussiens. Sur 17 jours bruxellois, en validation croisée par paire : gain 0,0422 → 0,0484 nat par lien en t, 0,0596 → 0,0645 en gaussien, AUC entendu/muet 0,982 → 0,985, RMSE des liens entendus 19,0 → 18,7 dB. En backtest jour J−1 → J, le log loss des paquets baisse de 11 % (0,0200 → 0,0179) et de 39 % sur les paires jamais vues (0,0441 → 0,0269), pour une RMSE des liens entendus en hausse de 1 dB (18,1 → 19,1). `"learned": {"shadow_nu": null}` rétablit l’a priori gaussien.
- **L’historique de la couche apprise passe le filtre de plausibilité de la fenêtre** (plafond de l’espace libre + 6 dB ; neuf paires écartées sur 17 jours, `learned.history.implausible`), et les effets des nœuds absents de la fenêtre sont estimés avec les poids t de `radio.fit`.
- **Couche apprise 2,5 à 4 fois plus rapide sur le chemin NumPy** (90 s → 35 s sur 17 jours bruxellois avec la t, 24 s en gaussien), à résultats identiques. Newton ne traite plus que les liens qui bougent encore, les termes censurés ne sont calculés que pour les liens qui en ont, et toutes les échelles de la t passent en une seule quadrature. En Python pur, la boucle de quadrature va 2,6 fois plus vite, avec les mêmes nombres au bit près.
- Couche apprise version 5 : réentraînée à la première analyse.

### Ajouté

- AUC hors échantillon de la couche apprise (`learned.cv.auc_physical`, `auc_learned`) : paires entendues classées avant les paires muettes parmi les paires aux tentatives comptées. Elle est indépendante de l’écart d’ombrage et affichée dans l’onglet Radio.
- `docs/etude-modele-radio.md` : état de l’art des modèles de propagation pour un maillage LoRa, diagnostics du modèle de production, huit expériences hors échantillon (relief, géométrie multi-arêtes et MNS, mélange de contamination, Student-t, champ tomographique, mémoire par paire, réglages), modèle retenu et feuille de route.

## 2.21 — 2026-12-07

### Modifié

- **Wardrive : la couche apprise des portables est jugée sur des pings qu’elle n’a pas vus.** Depuis 2.17, les arbres de rue s’entraînent sur les discoveries, puis la porte comparait les pings… de ces mêmes discoveries : 0,79 → 0,54 de log loss, un gain qu’un jour jamais vu n’a pas confirmé (test du 6 → 7 décembre : 0,567 → 0,591 sur les pings, mais +0,06 nat par lien sur les liens rue). Les liens rue sont maintenant répartis dans les mêmes carrés de 1,5 km que les pings (`wardrive.fold_of`), l’étage rue garde les arbres ajustés sans chaque carré (`street_folds`), et chaque ping est prédit par les arbres qui n’ont pas vu sa discovery. Sur les données de production : 0,790 → **0,620** hors échantillon (0,569 en échantillon, affiché pour référence). Les écarts et la correction locale sont ajustés sur ces prédictions hors échantillon.
- Quand l’étage rue est rejeté sur ses carrés mis de côté, la couche redevient celle des répéteurs, centrée sur la région comme avant 2.17 (`device.street_applied`).
- Couche apprise version 4 : réentraînée à la première analyse.

### Ajouté

- **Historique des scores du wardriving** (`wardrive.history`, onglet Wardriving « Dans le temps ») : log loss hors échantillon avec la physique et avec la couche apprise, gain des arbres de rue, nombre de pings, écart du portable, un point par heure gardé un an dans la base (le rapport porte 7 jours horaires puis un point par jour).
- `learned.street_bags` : moyenne de l’étage rue sur plusieurs graines (1 par défaut ; 3 et 5 n’apportaient rien sur le test du 7 décembre).

## 2.20 — 2026-12-07

### Ajouté

- **Scan de rue : reconstruction 3D et visualiseur privé.** Chaque marche est floutée par EgoBlur Gen2 (visages et plaques, `blur.py`), reconstruite par COLMAP puis en Gaussian splats (gsplat) à partir des seules copies floutées (`recon.py`), et recalée sur le GPS dans un repère local en mètres. Une photo sur huit, gardée hors de l’entraînement, mesure la fidélité ; `reliable` reste faux pour une marche refusée par le contrôle qualité. Le worker ne publie que des copies floutées et la scène, couvertes par le rapport de floutage, sous `view/` (180 jours).
- `scan-viewer.html` sur brumesh (`serve --scan-admin`, jeton `MESHINSIGHT_SCAN_ADMIN_TOKEN`) : carte des marches, puis vue 3D (moteur WebGL2 sans dépendance) où l’on passe d’une capture à l’autre comme dans Street View, avec la photo floutée en vignette. Liens signés de 15 minutes, lecture CORS depuis brumesh seulement. `scan-requeue` et « Retraiter » relancent une marche tant que ses originaux existent.
- `deploy/digitalocean/scan-recon-setup.sh` installe les deux environnements GPU (versions figées).

## 2.19 — 2026-12-07

### Ajouté

- **Scan de rue** (pilote, désactivé par défaut avec `street_scan.enabled`). Page mobile FR/EN `scan.html` : consentement, caméra et GPS, puis Démarrer → marcher → Arrêter, par courts lots de photos espacées avec position, heure et précision. Aucun ping. Les photos partent du téléphone vers un Space privé par des URL présignées de 5 minutes (`s3.py`, SigV4 en bibliothèque standard), qui signent la taille, le type, le `Content-MD5` et l’ACL privée (Spaces refuse alors un autre contenu, essai réel ; il ignore `x-amz-checksum-sha256`). `finalize` vérifie la taille et l’ETag de chaque objet avant de mettre le scan en file, une seule fois même en cas d’appels concurrents.
- File SQLite distincte (`scan.db`, `scan.py`) avec les états reçu, en attente, en traitement, terminé, à rescanner et échec. Réservation atomique, baux, reprise après redémarrage, tentatives limitées, journal. Worker (`scanwork.py`, sous-commande `scan-worker`) : un scan à la fois, SHA-256 revérifiés, photos inutilisables écartées, géométrie de référence tirée du LiDAR à 1 m, correspondance avec les pings MeshMapper, `qc.json` dans le Space, dossier temporaire plafonné et toujours nettoyé. Rétention configurable (`scan-cleanup`, 7 jours par défaut pour les originaux).
- **Wardrive** : tronçons candidats (`wardrive.candidates`) quand le pilote est actif, publiés seulement avec au moins deux contributeurs et deux jours.
- Après le premier essai sur iPhone : « Démarrer » attend un GPS précis à 10 m au plus (15 m avant), la page ne photographie plus au-delà, et un scan dont la précision GPS ne bouge jamais est « à rescanner » (`gps-frozen`). Les scans de brumesh portent le code `be-bru`.
- La page de scan est servie par les 14 tableaux de bord (`serve --region-code`) : chaque instance vérifie que les photos sont dans sa région, toutes partagent une file (`/srv/brumesh/scan/scan.db`), et le CORS du bucket liste les 14 origines. L’obstruction vers la cible n’est calculée qu’à moins de 5 km d’elle.
- `scan-plan` (points dégagés et masqués autour d’un répéteur, LiDAR à 1 m), `scan-holdout` (porte avant toute correction du modèle) et `scan-status`.

### Modifié

- **Déploiement** : Caddy n’ajoute plus sa Content-Security-Policy aux pages de scan, qui envoient la leur pour autoriser leur bucket (matcher compatible avec Caddy 2.6.2). `brumesh-api.service` lit `/etc/brumesh/scan.env` s’il existe. Unités `brumesh-scan-worker` et `brumesh-scan-cleanup` livrées, jamais activées par `install.sh`.

## 2.18 — 2026-12-06

### Modifié

- **Tableau de bord**. Nouvelle présentation centrée sur la carte, avec trois chiffres clés et des alertes dépliables. La carte d’accueil permet de zoomer, de se recentrer et d’ouvrir la fiche d’un répéteur au clavier ou à la souris. Navigation latérale sur ordinateur, barre inférieure en mode Simple sur mobile et thème sombre par défaut.

## 2.17 — 2026-12-06

### Ajouté

- **Couche apprise** : les discoveries MeshMapper (DISC) deviennent des liens mesurés depuis la rue. Chaque réponse nomme le répéteur par sa clé complète et donne son SNR ; un répéteur qui répond aux discoveries mais se tait compte comme un échec. Ces liens entraînent un second étage d'arbres, conditionné à la hauteur du récepteur : les liens répéteurs gardent exactement leur score. Validation par carrés de 1,5 km (`cv.device`), niveau propre à chaque classe d'appareil (portable, antenne externe), réentraînement anticipé dès que ces liens augmentent de 20 %.
- **Dashboard** : l'onglet Mesure et la carte de la couche apprise montrent les liens rue, leur gain hors-pli et le niveau mesuré du portable et de l'antenne externe. Le guide MeshMapper recommande les pings de découverte.

### Modifié

- **Wardrive** : les plis de validation sont des carrés de 1,5 km, plus des couples contributeur × jour. Avec trois contributeurs sur deux jours, presque tous les pings portables tombaient dans un seul pli et l'offset était ajusté sur sept pings.
- **Wardrive** : les pings à antenne externe ont leur propre offset et servent à décider de la couche apprise et de la correction locale ; seuil de l'offset portable à 50 pings effectifs (portables seuls), de la couche apprise à 150 (toutes classes).
- **Couche apprise** : le shadowing restant suit le rapport mesuré sur les liens mis de côté (`cv.tau_ratio`), au lieu de la dispersion des arbres sur leurs propres liens. Celle-ci divisait τ par deux alors que, hors-pli, le meilleur τ ne bougeait pas : les cartes avec la couche apprise étaient trop sûres d'elles.
- **Couverture** : entraînée sur des liens rue, la couche n'est plus recentrée sur la région (son niveau est identifié).
- **Calcul GPU** : le résidu appris des cartes est calculé par tranches de 500 000 paires (la carte belge saturait les 8 Go de la carte graphique une fois la couche appliquée aux portables).
- **Calcul GPU** : les arbres de la couche apprise sont évalués par un noyau CUDA (un thread par lien, additions dans l'ordre de Python, résultat identique au bit près) : 1,82 → 0,22 s par million de liens avec 300 arbres. Les cartes régionales avec la couche appliquée aux portables dépassaient le délai de 25 min.

## 2.14.2 — 2026-12-06

### Modifié

- **Wardrive** : ping intelligent dans le client du navigateur. Un ping automatique attend quand le carré de 100 m a déjà été mesuré aujourd'hui par ce téléphone, ou quand la cellule publiée contient déjà 10 pings sur 30 jours. « Ping maintenant » envoie toujours.

## 2.14.1 — 2026-12-06

### Corrigé

- **Couche apprise** : l'historique des liens est noté avec la physique de la fenêtre courante, au lieu d'un modèle radio réajusté sur des jours fusionnés (ajustement dégénéré, exposant de perte jusqu'à sa borne).

## 2.14 — 2026-12-06

### Ajouté

- **Couche apprise** : entraînement sur tous les jours de liens conservés (nouvelle table `link_days`, sous-commande `learn-history`).
- `landscape.py` : grille de 250 m sur toute la Belgique (sol, hauteur des obstacles, couverture), à partir du LiDAR flamand, bruxellois et wallon, et de Copernicus GLO-90 ailleurs.

## 2.13 — 2026-12-06

### Ajouté

- **Couche apprise** (`learn.py`, `ml.py`) : arbres boostés en Python pur sur la vraisemblance des liens, au-dessus du modèle physique. Activée pour les appareils portatifs une fois validée par le wardriving.

## 2.12.1 — 2026-12-05

### Modifié

- **Wardrive** : chaque tableau de bord régional affiche sa propre clé publique. Tous écrivent dans le même `wardrive.db`.

## 2.12 — 2026-12-05

### Ajouté

- **Wardrive** depuis le navigateur, sans MeshMapper : onglet « Mesurer », radio compagnon en Web Bluetooth, GPS du téléphone, envoi par la porte publique.

## 2.11.1 — 2026-12-05

### Modifié

- **Wardrive** : tout le monde peut contribuer avec une clé publique connue (`brumesh` par défaut), limitée en débit par client.

## 2.11 — 2026-12-05

### Ajouté

- **Wardrive** : envois au format « Custom API » de MeshMapper (`POST /api/v1/wardrive`, `serve --wardrive-db`) et confrontation du modèle de couverture aux mesures du terrain.

## 2.10 — 2026-12-05

### Modifié

- **Portée** : appareils portatifs dans la rue à −20 dB (fenêtre −10 dB), bâtiments et arbres issus du LiDAR (`clutter.py`). « Puis-je me connecter ici ? » était trop optimiste.

## 2.9 — 2026-12-05

### Modifié

- **Planificateur** : planifie pour les habitants (`population.py`, Kontur Population), dans les trous entre répéteurs et sur le vrai graphe des relais.

### Corrigé

- Une instance régionale peut reconstruire sa mémoire des liens à partir des observations partagées (`memory-rebuild --region-code --observations-db`).
- La vivacité reste « indisponible » pour une région sans répéteur en service, au lieu de valoir 0.

## 2.8 — 2026-12-05

### Modifié

- **Audit** : le pilier RF repose sur la probabilité de lien plutôt que sur une marge mal contrainte par les données. Les tableaux de bord régionaux reçoivent toutes les données.

### Ajouté

- Tableaux de bord MeshCore belges par région, annuaire national multilingue et sous-domaines régionaux (déploiement).

## 2.7 — 2026-12-05

### Ajouté

- **Paquets** : explorateur des 250 derniers paquets régionaux avec leur arbre de propagation résolu (`packets.json`, `/api/v1/packets`).

### Corrigé

- L'ajustement du modèle radio converge de nouveau.
- L'historique du score réseau est dédoublonné par horodatage d'instantané (#1).

## 2.6 — 2026-12-05

### Modifié

- **Résolveur** : chemin conjoint le plus probable, a priori de distance appris, mémoire des liens (demi-vie de 7 jours) et contrôle intégré.

## 2.5 — 2026-12-05

### Ajouté

- **Préfixes** : choix d'un préfixe de hachage de chemin libre pour un nouveau répéteur (`/api/v1/prefixes/suggest`).

## 2.4 — 2026-12-05

### Ajouté

- **Historique** : disponibilité par répéteur sur 7 et 30 jours, pannes, MTBF, MTTR et fiche répéteur enrichie (`history.json`).

### Corrigé

- Les répéteurs retirés ne comptent plus dans la disponibilité moyenne.

## 2.3 — 2026-12-05

### Ajouté

- **Couverture** : « Puis-je me connecter ici ? », probabilité de joindre le maillage principal selon l'appareil, carte de portée (`/api/v1/reach`).

## 2.2 — 2026-12-05

### Modifié

- **Tableau de bord** : mode Simple par défaut, synthèse en langage clair (`summary.py`), mode Expert regroupé.

## 2.1 — 2026-12-04

### Modifié

- **Tableau de bord** : interface découpée en modules `web/js/NN-*.js`, liens profonds (`#vue?k=v`, `#node=<clé>`), recherche et graphiques tactiles.

## 2.0 — 2026-12-04

### Modifié

- **Rapport v2** (`schema_version: 2`) : un seul modèle radio censuré pour tous les effets de nœud, EM convergé avec démarrage à chaud.

## 1.2 — 2026-12-04

### Ajouté

- Relief de Bruxelles (Copernicus EU-DEM), PWA bilingue hors ligne, alertes, API JSON avec OpenAPI, MCP sur stdio et HTTP, déploiement DigitalOcean.
- Page de référence OpenAPI, configuration MCP et liens directs depuis le tableau de bord.

## 1.1 — 2026-12-04

### Modifié

- Horloges des répéteurs à partir de toute la série d'annonces signées (`clock.py`), vivacité fondée sur le taux de panne, exécution sur GitHub toutes les 15 minutes.

## 1.0 — 2026-12-04

- Première version : refonte de BruMesh Health au niveau du paquet. Décodeur local avec contrôle du hachage, vérification Ed25519 des annonces, sources CoreScope, MQTT, radio compagnon et JSONL, résolution probabiliste des sauts, vivacité débiaisée des observateurs, signal à effets fixes, topologie.
- Peu après : carte géographique Leaflet (empreinte SRI vérifiée) et vivacité plus stable.
