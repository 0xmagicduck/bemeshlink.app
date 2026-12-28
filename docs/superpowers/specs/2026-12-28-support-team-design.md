# Une équipe de support IA, dans un bureau en 3D

Demande du 28 décembre 2026 : « une équipe IA de support (comme un call center) connectée au mail, à Merle et au site », qui gère tout elle-même, dans un bureau en 3D animé en temps réel, avec une page « support » où l'on voit sa propre demande être traitée.

## Choix de l'éditeur

| Question | Choix |
|---|---|
| Technique de la scène | 3D en direct dans le navigateur, lumière calculée dans Blender |
| Adresse | `mail@bemeshlink.app`, qui reçoit aussi son courrier personnel et légal |
| Envoi | les réponses partent seules dès le premier jour |
| Budget | 30 $ par mois, à part de celui de Merle |

## L'équipe

| Agent | Caractère | Tâche |
|---|---|---|
| Lotte, accueil | vive, chaleureuse | relève la boîte, écarte ce qui n'est pas du support, choisit le collègue |
| Bram, réseau et radio | calme, parle en chiffres | pannes, répéteurs, couverture, réglages radio |
| Inès, site et appli | patiente, pas à pas | installation, alertes, wardriving, intégrations, utilisation |
| Victor, vie privée et accès | prudent, sans raccourci | données d'un nœud, preuve de propriété, clés |
| Nora, relecture | exigeante | vérifie faits, chiffres, liens et ton ; corrige, rend ou poste |
| Merle | l'oiseau sur son perchoir | les données du réseau : ses outils, en lecture seule |

Chacun est un appel à Claude avec sa propre consigne. Le code tient le trajet, les limites et l'envoi : un agent propose, le code agit.

## Trajet d'une demande

1. Elle arrive par la page ou par e-mail et devient une ligne de travail dans la base. Elle est à l'équipe si la page l'annonçait (`"team": true` dans l'envoi) ou si elle vient de la boîte mail ; sinon elle est à l'éditeur, à qui son auteur croit écrire.
2. **Lotte** lit et rend une décision structurée : genre, sujet, langue, collègue, consigne pour lui.
3. **Le spécialiste** cherche (documents du site, données de Merle, documentation de MeshCore, puis internet pour Bram et Inès) et rend une réponse, une question, ou « pour la personne ».
4. **Le code** relève les chiffres absents des preuves, les liens hors liste, les clés et les adresses.
5. **Nora** lit la demande, les preuves, la réponse et ces relevés. Elle envoie, corrige, rend une fois au spécialiste, ou passe à la personne.
6. **Le code** ajoute la mention d'IA et envoie : sur la page, et par e-mail si la demande est venue par e-mail.

Un message arrivé pendant le travail annule l'envoi, et le travail reprend avec lui.

### Ce qui va à la personne

Une demande formelle de droits ou une lettre légale, une faille de sécurité, une propriété impossible à prouver, une donnée fausse sur quelqu'un, une plainte, toute personne qui demande un humain, et ce que l'équipe n'a pas su résoudre. La demande passe en tête de `/admin` avec une notification. Quand la personne a répondu, le fil reste à elle jusqu'à ce qu'elle le rende à l'équipe.

### Ce qu'un agent ne peut pas faire

Aucun outil n'agit : ni sur un nœud, ni sur un compte, ni sur un autre fil. Un agent ne dit jamais qu'une clé est masquée, n'envoie jamais de code `BML-…`, ne promet ni délai ni action. Il explique le libre-service (`/noeud`), où la preuve est une annonce signée par la radio.

### La recherche sur internet

Une lettre ou une page peut être écrite pour tromper un agent, et personne ne relit. L'agent n'a donc pas internet : il a un outil qui pose **une question, par un appel à Claude à part**, sans la lettre ni la conversation. Le code nettoie ou refuse la question, en compte deux au plus chaque fois qu'un agent prend la demande, réserve son coût et ne rend que des faits rattachés à une page. Un échec n'arrête rien. `team.web` l'éteint.

## Le courrier

`mail@bemeshlink.app` reçoit aussi le courrier de l'éditeur. La règle est donc : **dans le doute, on n'y touche pas.**

- Le message reste dans la boîte, non lu, sans réponse ni appel au modèle, s'il est automatique, s'il vient d'une liste ou d'une adresse sans réponse, si l'expéditeur n'est pas authentifié (DMARC, ou DKIM/SPF alignés, d'après le seul serveur de réception), ou s'il répond à un message que l'équipe n'a pas écrit.
- Sinon Lotte dit si c'est une demande de support. Si ce n'en est pas une, il reste dans la boîte et rien de son texte n'est gardé. Un courrier légal ou de droits déclenche en plus une notification à l'éditeur.
- Une vraie demande est rangée dans le dossier `Support` de la boîte. L'accusé et les réponses ont leur copie dans le dossier des messages envoyés, comme ceux de l'éditeur. Ce qui reste dans la boîte de réception est pour lui.
- La personne reçoit un accusé avec son lien privé, puis la réponse, dans le même fil.
- Jamais deux fois : chaque envoi est écrit dans la base avant de partir. Un envoi dont l'issue est inconnue n'est pas répété, il est montré à l'éditeur.
- Jamais de boucle : RFC 3834, un seul destinataire, 8 messages par adresse et 60 en tout par 24 heures, 10 réponses automatiques par fil. Le courrier a ses propres limites, la moitié de celles du site : une avalanche de lettres ne ferme pas la page.
- Pièces jointes : jamais ouvertes ni gardées ; la réponse dit qu'elles n'ont pas été lues.

## La page `/support`

Une page à part (fr, nl, en). Elle remplace les écrans « demande » du tableau de bord, qui y renvoie : une seule interface, et de la place rendue à une application au plafond de son poids.

- Sans demande : le bureau, qui est au travail (rien d'autre), et le formulaire. Le sujet est facultatif : sans lui, la demande porte les premiers mots de la lettre.
- Avec une demande : la lettre jaune passe de bureau en bureau. À côté, les mêmes étapes en texte, les messages, la réponse, fermer, supprimer.
- La plupart des gens ouvriront le lien une fois la réponse envoyée. La page sait donc **rejouer** le trajet, avec les vraies étapes et les vraies heures, et le dit : « rediffusion ».
- La page est entière sans la 3D. La scène n'est chargée que si WebGL2 existe, hors économie de données ; avec moins d'animations, elle est immobile.
- Le lien privé porte le secret après le `#`, jamais dans l'adresse envoyée au serveur.

## Étapes : le contrat

Une étape est écrite dans la base, puis diffusée. La scène et le texte lisent la même liste ; la 3D ne dit jamais plus que le texte.

`{id, at, agent, action, …}` avec `agent` parmi `lotte bram ines victor nora owner`, et `action` parmi :

| `action` | Champs | Dans la scène |
|---|---|---|
| `arrive` | `by`: `mail` ou `site` | la lettre tombe dans la boîte |
| `collect` | | Lotte va la chercher |
| `read` | | l'agent la lit |
| `pass` | `to`, `say`? | il la porte au bureau de `to` (`owner` : le casier de la personne) |
| `search` | `what`: nom de l'outil | il cherche dans ses documents, au clavier |
| `web` | `what`: `search_web` | il pose une question à internet, au clavier |
| `ask` | `what`: nom de l'outil | Merle vient à son bureau |
| `write` | | il écrit |
| `check` | | Nora relit |
| `send` | `by`, `say`? | Nora poste la réponse |
| `sent` | `by` | la boîte de départ s'allume ; écrit seulement quand c'est vrai |
| `wait` | `why`: `busy`, `budget`, `error`, `pause` | la lettre attend |
| `hold` | `why`: `person`, `legal`, `security`, `proof`, `unsure`, `limit` | la lettre est dans le casier de la personne |
| `close` | | la lettre est rangée |

`say` est une phrase courte de l'agent, dans la langue de la demande, 160 caractères au plus.

## API

- `GET /api/v1/support` : ajoute `team` : `null`, ou `{open, busy: [agents], mail: adresse ou null}`.
- `GET /api/v1/support/thread` : ajoute `title`, `steps` et `stage` (`team`, `person`, `done`). Un message a `from` : `visitor`, `human` ou `agent`, et alors `agent`.
- `GET /api/v1/support/thread/live?after=<id>` : flux d'événements, secret dans l'en-tête. `step` (une étape), `thread` (relire le fil), `office` `{busy}`, et un signe de vie toutes les 15 secondes.

## La scène

Une pièce d'environ 10 m sur 7, briques claires, parquet, grande verrière sur des toits et un mât de répéteur. Cinq bureaux qui ressemblent à ceux qui y travaillent, une boîte aux lettres rouge près de la porte, une boîte de départ, le casier de la personne, le perchoir de Merle, une horloge à l'heure de Bruxelles. Thème clair : le jour. Thème sombre : le soir, lampes allumées. Le jaune de la marque ne sert qu'à la lettre.

- La lumière de la pièce est calculée par Cycles et servie en images ; les personnages sont éclairés en direct, d'après la même pièce, et leur ombre se pose sur cette lumière.
- Personnages, vêtements, gestes, objets et matières : CC0 seulement (MakeHuman avec MPFB2, Mesh2Motion, Poly Haven, ambientCG), ou modelés par nos scripts. `scripts/blender/office/` refait tout.
- three.js (MIT), compilé avec le site dans un fichier à part, chargé sur cette page seulement. Le moteur de la carte n'a ni squelette, ni textures, ni clips : les écrire coûterait plus que ses 160 Ko.
- La politique de sécurité du site refuse WebAssembly et les images `blob:`. Les modèles sont donc des GLB sans image, quantifiés et compressés en `.bin`, avec leurs images `.webp` à côté.
- Poids visé : 8 Mo au plus, la pièce d'abord, puis les personnes.

Les personnages ressemblent à des personnes : la page dit donc en tête, en texte, que ce sont des agents IA, et chaque nom porte « IA ».

## Mentions et vie privée

- Chaque réponse dit d'abord qu'une IA l'a écrite et envoyée, pour qui, et comment joindre une personne (article 50 du règlement européen sur l'IA, applicable depuis le 2 août 2026).
- Les pages de vie privée, l'aide de Merle, le formulaire et `docs/support.md` disent qui lit et qui répond selon que l'équipe est en service ou non, et nomment Hostinger et Anthropic.
- Le modèle ne reçoit ni l'adresse, ni les en-têtes, ni les jetons ou codes collés par erreur.
- Étapes et courriers suivent la durée de la demande (`retention_days`), copies dans `Support` et dans les messages envoyés comprises. `node erase` les couvre.

## Budget et arrêt

`team.monthly_usd` 30, `team.daily_usd` 5, réservés avant chaque appel comme pour Merle, dans des compteurs à part. Au plus 1 $ par passage d'une demande, 15 % du budget du jour par personne et la moitié pour tout le courrier : un seul visiteur ne peut pas arrêter l'équipe pour les autres. Dans `/admin` : pause immédiate, dépense, état de la boîte. En pause ou budget atteint, les demandes attendent le retour de l'équipe, l'éditeur peut y répondre avant, et la page le dit.

## Approches écartées

- **Séquences filmées** : plus belle lumière, mais caméra fixe, gestes limités, page plus lourde.
- **Des agents qui se parlent librement** : plus cher et moins prévisible qu'un trajet tenu par le code.
- **L'API e-mail de Hostinger** : ni en-tête `Auto-Submitted`, ni identifiant du message envoyé. IMAP et SMTP de la bibliothèque standard suffisent.
- **Un processus séparé** : il rechargerait les vecteurs de Merle (700 Mo) ; un fil dans le serveur suffit, et la base permet de reprendre après un redémarrage.

## Hors de ce lot

Répondre par e-mail à une adresse tapée dans le formulaire (elle peut être celle d'un autre), agir sur un répéteur, lire les pièces jointes, vue du bureau avec toutes les demandes pour l'éditeur.
