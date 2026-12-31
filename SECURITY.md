# Politique de sécurité de BeMeshLink

Cette page s'adresse à toute personne qui a trouvé une faille dans BeMeshLink, et aux contributeurs qui touchent à une partie exposée. Elle dit à qui écrire, ce qui entre dans le périmètre et où vivent les secrets.

## Versions maintenues

Seule la dernière version de `main` est maintenue. C'est elle qui tourne en production ([bemeshlink.app](https://bemeshlink.app)). Les corrections ne sont pas reportées sur les versions précédentes.

## Signaler une vulnérabilité

**N'ouvrez pas d'issue publique pour une faille de sécurité.**

Utilisez le [signalement privé de GitHub](https://github.com/0xmagicduck/bemeshlink.app/security/advisories/new) : onglet **Security** du dépôt, puis **Report a vulnerability**. Il n'est lu que par les mainteneurs.

Si ce bouton n'est pas disponible, écrivez à [support@bemeshlink.app](mailto:support@bemeshlink.app) ou contactez le mainteneur via son profil GitHub ([0xmagicduck](https://github.com/0xmagicduck)), **sans détail technique dans le premier message** : des agents IA, avec un modèle d'Anthropic, lisent le formulaire du site avant une personne, et cette boîte aussi une fois qu'elle leur est confiée (la page [Vie privée](https://bemeshlink.app/privacy#support) du site le dit). Ils accusent réception, puis transmettent à l'éditeur tout ce qui touche à la sécurité, sans y répondre.

Indiquez si possible :

- le composant concerné (API, serveur MCP, envois de wardriving, tableau de bord, Merle, idées et bugs, images partagées, « Mon nœud », « Mon répéteur », canaux, support, calcul communautaire, intégration Home Assistant, BBS, déploiement) ;
- la version (`meta.version` dans `report.json` ou `/api/v1/meta`) ;
- les étapes pour reproduire et l'impact constaté.

Nous accusons réception sous 7 jours et vous tenons informé jusqu'à la correction. Une fois le correctif publié, nous pouvons vous créditer si vous le souhaitez.

## Périmètre

Tout le code du dépôt est concerné. Les surfaces exposées, et ce que nous cherchons surtout sur chacune, sont les suivantes.

### Lecture du réseau

- l'API HTTP (`meshinsight/api.py`, `/api/v1/…`) : lecture du rapport, recherche de paquets, couverture à une position (`/api/v1/reach`), flux en direct (`/api/v1/live`), limites de débit ;
- le serveur MCP en HTTP (`POST /api/v1/mcp`) : contrôle de l'en-tête `Origin`, jeton facultatif `MESHINSIGHT_MCP_TOKEN` ;
- le serveur MCP sur stdio (`meshinsight/mcp.py`) ;
- le décodage de paquets venant de sources non fiables (`decoder.py`, `sources/`) ;
- le rendu du tableau de bord et des pages d'un répéteur (`meshinsight/pages.py`, `/repeater/<clé>`, `/statut`, `/rejoindre`, `/badge/…`) : injection HTML ou script à partir de noms de nœuds ou de champs d'annonces ;
- la page « Canaux » (`meshinsight/channels.py`, `frontend/src/pages/channels.js`, `/api/v1/channels`) : tout ce qui ferait sortir une clé de l'appareil, ou exécuter le texte d'un message ;
- Merle, l'assistant du site (`meshinsight/assistant/`, `POST /api/v1/ask`, `/api/v1/ask/feedback`) : nom de nœud ou question qui lui fait suivre un ordre, réponse qui exécute du code dans la page, question ou position gardée au-delà de ce que dit la page « Vie privée », limite de budget contournée ;
- l'intégration Home Assistant (`custom_components/bemeshlink/`), qui ne fait que lire l'API publique.

### Envois des visiteurs

- le wardriving (`meshinsight/wardrive.py`, `/api/v1/wardrive`, `/api/v1/wardrive/mine`, `/wardrive-api.php/`) : mesures d'un autre lues ou effacées sans sa clé, clé d'envoi devinée ou visible dans une réponse ;
- les notifications Web Push (`meshinsight/api.py`, `meshinsight/alerts.py`, `/api/v1/push/subscriptions`) : abonnement qui ferait appeler au serveur une adresse de son choix ;
- la page « Idées et bugs » (`meshinsight/feedback.py`, `/idees`, `/ideas`, `/api/v1/feedback`) : écritures anonymes, votes, jeton du propriétaire ;
- les images partagées (`meshinsight/images.py`, `meshinsight/imageclean.py`, `/partage`, `/i/`, `/api/v1/images`) : envois anonymes, métadonnée qui survivrait au nettoyage, image encore visible après son heure, jeton de suppression ;
- les preuves de propriété et « Mon répéteur » (`meshinsight/privacy.py`, `meshinsight/mynode.py`, `meshinsight/repeaters.py`, `/noeud`, `/mon-repeteur`, `/api/v1/privacy`, `/api/v1/repeaters`) : répéteur pris sans tenir la radio, jeton qui sort de l'appareil, code publié comme nom, nœud masqué qui se montre, texte d'une description exécuté ;
- les scans 3D (`meshinsight/scans.py`, `meshinsight/scanprep.py`, `/api/v1/repeaters/<clé>/scan`, `/api/v1/repeaters/models`) : photo ou décor qui sortirait du serveur, photo piégée qui ferait plus que sa propre reconstruction, modèle falsifié par un worker et publié, modèle signalé ou masqué encore servi.

### Support et outils de l'éditeur

- le support (`meshinsight/support.py`, `meshinsight/team/`, `/support`, `/api/v1/support`) : demande lue sans son secret, texte d'un visiteur ou d'une lettre qui fait agir un agent, lui fait révéler une autre demande, envoyer un message à quelqu'un d'autre ou faire sortir des données par une recherche sur internet, expéditeur falsifié accepté, donnée personnelle transmise au modèle malgré le filtre ;
- la ligne téléphonique (`meshinsight/team/phone.py`, `/api/v1/support/phone`, `deploy/phone/`) : requête acceptée sans la signature de la passerelle ou sans la clé de la ligne, appel pris d'une autre adresse que celles d'OVH, appel sortant vers un autre numéro que celui de `PHONE_PERSON`, appel écouté sans la touche 1, demande d'un autre lue ou effacée sans son numéro de dossier, numéro d'appelant gardé en clair ou sorti de la passerelle, limite d'appels ou de budget contournée ;
- le bot Telegram de l'éditeur (`meshinsight/telegram.py`) : réponse envoyée à un visiteur par un autre compte que celui de l'éditeur, code de liaison deviné ou réutilisé, texte d'un visiteur qui passe pour une phrase, un bouton ou un lien du bot, sujet sensible ou moyen de contact transmis à Telegram, clé du bot visible dans une erreur ou un journal ;
- le secrétariat de l'éditeur (`meshinsight/team/secretary.py`) : lettre envoyée, événement changé ou lettre classée sans que l'éditeur ait touché le bouton, deux fois, ou autrement que ce qui était montré ; lettre, événement ou demande dont le texte fait sortir une donnée ou passe pour un ordre ; agent des visiteurs qui atteint cette conversation, l'agenda ou les lettres ;
- la salle de contrôle `/admin` (`meshinsight/compute/service.py`) : accès sans son mot de passe ou, en production, sans la connexion Cloudflare Access qui le précède, ou action déclenchée depuis un autre site.

### Calcul et infrastructure

- le calcul communautaire (`meshinsight/compute/`, `/api/compute/v1/`, `/api/community/v1/`, `/worker-install`) : coordinateur, API des workers, résultat faux accepté dans la carte, tâche privée confiée à un volontaire, script d'installation modifié ;
- le broker MQTT (`/mqtt`, `deploy/doks/chart/files/mosquitto.conf`) : publication ou lecture sans compte, ou hors des droits du compte ;
- le firmware du T-Deck et sa page d'installation (`/firmware/`, `/flash.html`) : image ou manifeste remplacé ;
- le BBS MeshCore (`bbs/`), service séparé : session d'administration, texte radio exécuté dans une page ;
- la page de statut des services (`status/`, status.bemeshlink.app), qui ne reçoit que des lectures et ne garde rien des visiteurs : fichier de la machine lu par une adresse, détail interne montré dans une panne ;
- le déploiement : `deploy/vps/`, `deploy/home/` (lanceur et configuration de la production) et ce que l'image reprend des anciens dossiers (configuration Caddy `deploy/digitalocean/mesh.caddy`, `deploy/doks/runtime.py`, `Dockerfile`), ainsi que les workflows de `.github/workflows/`.

### Hors périmètre

Ne sont pas concernés :

- le contenu des paquets MeshCore, que le serveur ne déchiffre jamais ;
- les failles du micrologiciel MeshCore ou de CoreScope, à signaler à leurs projets respectifs ;
- les attaques par déni de service volumétrique sur l'infrastructure publique.

## Bonnes pratiques pour les contributeurs

- Ne commitez jamais de secrets : `.env`, `config.json`, clés VAPID, clés de wardriving, état Terraform (`*.tfstate`, `*.tfplan`).
- Toute donnée venant d'un paquet, d'une annonce ou d'une source externe est hostile par défaut : échappez-la avant de l'afficher (`esc()` côté tableau de bord, `html.escape` côté Python).
- Le journal de l'API ne garde que le chemin d'une requête, jamais ses paramètres, qui peuvent contenir une position (`/api/v1/reach`). Gardez cette propriété.

## Où vivent les secrets de production

Aucun secret de production n'est dans le dépôt, ni chez GitHub : le déploiement tourne sur le VPS et lit ses fichiers sur place. Le seul secret facultatif de GitHub, `HF_TOKEN`, publie un jeu de données public.

| Où | Quoi |
|---|---|
| VPS, `~/.local/share/brumesh-home/` | `runtime.env` (bases, stockage, mots de passe, jetons), `anthropic.key`, `mail.key`, `phone.key`, `google.key`, `telegram.key`, `tunnel.key`, `broker/` (comptes MQTT), `vapid/vapid.pem` (Web Push), `backup.env` (sauvegardes) |
| Serveur maison | `bbs.env` du BBS et configuration du worker GPU |
| Second VPS, `~/.config/bemeshlink-status/` | `tunnel.token`, qui n'ouvre que le tunnel de la page de statut |

Le [guide du lanceur](deploy/home/README.md#fichiers-de-configuration) décrit chaque fichier et ses droits. Les clés et `runtime.env` ne sont dans aucune sauvegarde ([guide du VPS](deploy/vps/README.md#ce-qui-est-sauvegardé)) : si l'une fuit, remplacez-la chez son fournisseur, puis recréez le conteneur.
