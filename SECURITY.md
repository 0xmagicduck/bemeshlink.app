# Politique de sécurité

## Versions maintenues

Seule la dernière version de `main` est maintenue. C'est elle qui tourne en production ([bemeshlink.app](https://bemeshlink.app)). Les corrections ne sont pas reportées sur les versions précédentes.

## Signaler une vulnérabilité

**N'ouvrez pas d'issue publique pour une faille de sécurité.**

Utilisez le signalement privé de GitHub : onglet **Security** du dépôt, puis **Report a vulnerability**. Si ce bouton n'est pas disponible, écrivez à [support@bemeshlink.app](mailto:support@bemeshlink.app) ou contactez le mainteneur en privé via son profil GitHub ([0xmagicduck](https://github.com/0xmagicduck)), sans détail technique dans le premier message. Des agents IA lisent le formulaire du site avant une personne, et cette boîte aussi une fois qu'elle leur est confiée (la page [Vie privée](https://bemeshlink.app/privacy#support) du site le dit), avec un modèle d'Anthropic : ils accusent réception, puis transmettent à l'éditeur tout ce qui touche à la sécurité, sans y répondre.

Indiquez si possible :

- le composant concerné (API, serveur MCP, envois de wardriving, tableau de bord, idées et bugs, images partagées, « Mon répéteur », calcul communautaire, déploiement) ;
- la version (`meta.version` dans `report.json` ou `/api/v1/meta`) ;
- les étapes pour reproduire et l'impact constaté.

Nous accusons réception sous 7 jours et vous tenons informé jusqu'à la correction. Une fois le correctif publié, nous pouvons vous créditer si vous le souhaitez.

## Périmètre

Sont concernés en particulier :

- l'API HTTP (`meshinsight/api.py`) : lecture du rapport, envois de wardriving, limites de débit, MCP en HTTP et son jeton `MESHINSIGHT_MCP_TOKEN` ;
- le serveur MCP sur stdio (`meshinsight/mcp.py`) ;
- le décodage de paquets venant de sources non fiables (`decoder.py`, `sources/`) ;
- le rendu du tableau de bord : injection HTML ou script à partir de noms de nœuds ou de champs d'annonces ;
- la page « Idées et bugs » (`meshinsight/feedback.py`, `/idees`, `/ideas`, `/api/v1/feedback`) : écritures anonymes, votes, jeton du propriétaire ;
- les images partagées (`meshinsight/images.py`, `meshinsight/imageclean.py`, `/partage`, `/i/`, `/api/v1/images`) : envois anonymes, métadonnée qui survivrait au nettoyage, image encore visible après son heure, jeton de suppression ;
- les preuves de propriété et « Mon répéteur » (`meshinsight/privacy.py`, `meshinsight/mynode.py`, `meshinsight/repeaters.py`, `/noeud`, `/mon-repeteur`, `/api/v1/privacy`, `/api/v1/repeaters`) : répéteur pris sans tenir la radio, jeton qui sort de l'appareil, code publié comme nom, nœud masqué qui se montre, texte d'une description exécuté ;
- les scans 3D (`meshinsight/scans.py`, `meshinsight/scanprep.py`, `/api/v1/repeaters/<clé>/scan`, `/api/v1/repeaters/models`) : photo ou décor qui sortirait du serveur, photo piégée qui ferait plus que sa propre reconstruction, modèle falsifié par un worker et publié, modèle signalé ou masqué encore servi ;
- la page « Canaux » (`meshinsight/channels.py`, `frontend/src/pages/channels.js`, `/api/v1/channels`) : tout ce qui ferait sortir une clé de l'appareil, ou exécuter le texte d'un message ;
- le support (`meshinsight/support.py`, `meshinsight/team/`, `/support`, `/api/v1/support`) : demande lue sans son secret, texte d'un visiteur ou d'une lettre qui fait agir un agent, lui fait révéler une autre demande, envoyer un message à quelqu'un d'autre ou faire sortir des données par une recherche sur internet, expéditeur falsifié accepté, donnée personnelle transmise au modèle malgré le filtre ;
- la ligne téléphonique (`meshinsight/team/phone.py`, `/api/v1/support/phone`, `deploy/phone/`) : requête acceptée sans la signature de Telnyx ou sans la clé de la ligne, appel écouté sans la touche 1, demande d'un autre lue ou effacée sans son numéro de dossier, numéro d'appelant gardé en clair, limite d'appels ou de budget contournée ;
- le bot Telegram de l'éditeur (`meshinsight/telegram.py`) : réponse envoyée à un visiteur par un autre compte que celui de l'éditeur, code de liaison deviné ou réutilisé, texte d'un visiteur qui passe pour une phrase, un bouton ou un lien du bot, sujet sensible ou moyen de contact transmis à Telegram, clé du bot visible dans une erreur ou un journal ;
- le secrétariat de l'éditeur (`meshinsight/team/secretary.py`) : lettre envoyée, événement changé ou lettre classée sans que l'éditeur ait touché le bouton, deux fois, ou autrement que ce qui était montré ; lettre, événement ou demande dont le texte fait sortir une donnée ou passe pour un ordre ; agent des visiteurs qui atteint cette conversation, l'agenda ou les lettres ;
- le calcul communautaire (`meshinsight/compute/`) : coordinateur, API des workers, administration `/admin` ;
- les fichiers de déploiement : `deploy/home/` (`start.sh`, stockage PostgreSQL et Garage) et ce qu'il reprend des anciens dossiers (configuration Caddy `deploy/digitalocean/mesh.caddy`, `deploy/doks/runtime.py`, `Dockerfile`).

Ne sont pas concernés :

- le contenu des paquets MeshCore, que le serveur ne déchiffre jamais ;
- les failles du micrologiciel MeshCore ou de CoreScope, à signaler à leurs projets respectifs ;
- les attaques par déni de service volumétrique sur l'infrastructure publique.

## Bonnes pratiques pour les contributeurs

- Ne commitez jamais de secrets : `.env`, `config.json`, clés VAPID, clés de wardriving, état Terraform (`*.tfstate`, `*.tfplan`).
- Les secrets de production vivent sur le serveur maison (`runtime.env` sous `~/.local/share/brumesh-home`), jamais dans le dépôt.
- Toute donnée venant d'un paquet, d'une annonce ou d'une source externe est hostile par défaut : échappez-la avant de l'afficher (`esc()` côté tableau de bord, `html.escape` côté Python).
- Le serveur ne journalise pas les paramètres de requête qui contiennent une position (`/api/v1/reach`). Gardez cette propriété.
