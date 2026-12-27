# Canaux MeshCore publics et privés dans le navigateur

Demande : lire et suivre sur le site les canaux publics de MeshCore (« Public » et les canaux hashtag) et, dans le navigateur ou l'application installée, les canaux privés dont la personne possède la clé. Lecture seule.

## Décisions de l'éditeur (27 décembre 2026)

| Point | Choix |
| --- | --- |
| Qui déchiffre | Le navigateur, pour tous les canaux. Le serveur ne déchiffre rien et ne publie aucun texte. |
| Fenêtre | 7 jours. |
| Retrait | Un message par sa référence, un nom d'auteur par une liste tenue par l'éditeur (canaux publics seulement). |
| Visibilité | Page et données non indexées ; rien n'est chargé avant que la personne choisisse un canal. |

## Approches

1. **Le navigateur déchiffre tout (retenue).** Le serveur donne le même lot chiffré à tous, donc ne sait pas quel canal est suivi. Revers : les paquets chiffrés des canaux privés de tous deviennent téléchargeables.
2. Le serveur déchiffre les canaux publics. Modération plus simple, mais des textes et des noms en clair sur le serveur.
3. Canaux publics seulement, filtrés par empreinte. Ne répond pas à la demande sur les canaux privés.

## Serveur (`meshinsight/channels.py`)

- `channels.enabled` (faux par défaut), `channels.days` (7), `channels.hidden_names` dans la configuration.
- `GET /api/v1/channels?since=<unix>` puis `?after=<curseur>` : `[réception, charge utile en base64]` des seuls paquets GRP_TXT, sans hachage, trajet ni observateur. Le serveur garde la fenêtre en mémoire et relit la base au plus toutes les 10 s, seulement quand une page demande.
- Aucun paramètre ne nomme un canal. Hors OpenAPI, hors MCP, hors Merle.
- `channel withdraw <référence>` vide `raw_hex` du paquet, comme `ciphertext_days` le fait déjà ; la relecture complète (5 min) le retire de la mémoire.

## Navigateur (`frontend/src/pages/channels.js`, `frontend/src/lib/logic/channels.js`)

- Script à part (`meshinsight/web/channels.js`, construit par Vite) : le tableau de bord ne grossit pas. Les fonctions de chiffrement viennent de `wardrive-live.js`.
- La clé devient deux `CryptoKey` non extractibles dans IndexedDB : aucune page ne peut la relire. Les messages privés gardés (1 000 par canal) le sont chiffrés. Aucun message des canaux publics n'est gardé, pour qu'un retrait vaille dès l'ouverture suivante ; une page ouverte et visible relit tout une fois par heure.
- L'empreinte de canal ne sert qu'à trier ; seul le MAC (HMAC-SHA256, 2 octets) dit si un paquet est du canal.
- Nom et texte viennent d'inconnus : `textContent`, longueur bornée, caractères de contrôle et d'inversion retirés, liens non cliquables, avertissement permanent sur les noms.

## Écarté

- **Notifications page fermée.** iOS exige une notification visible par envoi ; il faudrait donc que le serveur connaisse l'empreinte du canal et la lie à un appareil. La page suit en direct quand elle est ouverte et rattrape à l'ouverture.
- **Masquer automatiquement les messages d'un nœud masqué.** Un message de canal ne porte aucune clé publique, et un nom est libre : l'automatisme permettrait de faire taire quelqu'un en prenant son nom.
