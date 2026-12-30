# Merle : questions au réseau, aide et résumés par IA

**Merle** est l'assistant du site. Il répond en français, néerlandais ou anglais, dans la bulle de chaque page et dans la vue **Demander**, aux questions sur l'état du réseau et sur l'usage du site. Quand il ne suffit pas, il prépare une demande au support ([support.md](support.md)). Un résumé du jour et une analyse d'incident paraissent aussi sur l'accueil.

Ce guide s'adresse à qui exploite un site BeMeshLink : allumer Merle, le couper, régler ses dépenses, et comprendre d'où viennent ses réponses.

- Le modèle est Claude Opus, appelé par l'API d'Anthropic.
- Les faits viennent d'outils en lecture seule sur le dernier `report.json`.
- Merle est allumé par défaut, mais il lui faut une clé sur la machine et l'extra `assistant`. Sans l'un des deux, ni la route, ni la bulle, ni la vue, ni le texte de la page de vie privée n'existent, et rien ne part.

## Sommaire

- [Mise en route](#mise-en-route)
- [Couper](#couper)
- [Coût](#coût) et [limites](#limites)
- [Réglages](#réglages)
- [Ce que fait Merle](#ce-que-fait-merle) : [personnalité](#sa-personnalité), [ce qu'il voit](#ce-quil-a-sous-les-yeux), [passer la main](#passer-la-main)
- [Toujours le dernier Opus](#toujours-le-dernier-opus)
- [Comment une requête est faite](#comment-une-requête-est-faite)
- [Recherche dans tout le site](#recherche-dans-tout-le-site) et [lieux](#lieux)
- [Résumés et analyses](#résumés-et-analyses)
- [Sécurité](#sécurité)
- [Évaluer](#évaluer)

## Mise en route

1. Dans la [console d'Anthropic](https://platform.claude.com/), créez un espace de travail réservé au site, fixez-lui une **limite de dépense** (second garde-fou, chez Anthropic), puis créez une clé.
2. Sur la machine qui porte le site, écrivez la clé, seule, dans `~/.local/share/brumesh-home/anthropic.key`. Le conteneur (UID 10001) doit pouvoir la lire, dans un répertoire privé de l'hôte ([comment](../deploy/home/README.md#assistant)). `start.sh` la monte sur `/etc/brumesh/anthropic.key`. La clé n'a sa place ni dans `config.json`, ni dans le dépôt.
3. Recréez le conteneur de l'origine avec `start.sh` (un `docker restart` n'ajoute pas le montage de la clé) et une image qui contient l'extra `assistant` : la cible `home` l'installe. Le démarrage réécrit la page avec Merle.
4. Contrôlez : `python3 -m meshinsight assistant status` dit si la clé est trouvée, le modèle, la dépense et la part de l'entrée lue dans le cache.

### Quelle clé compte

| Clé | Comptée |
|---|---|
| Fichier `/etc/brumesh/anthropic.key`, ou celui que nomme `MESHINSIGHT_ANTHROPIC_KEY_FILE` | toujours, sauf avec `"enabled": false` |
| Variable `ANTHROPIC_API_KEY` | seulement si le fichier de configuration contient `"enabled": true` ; elle passe alors avant le fichier |

Cette variable existe souvent sur la machine d'un développeur ou d'un bénévole pour un autre usage : Merle ne la dépense pas sans qu'on le lui demande. Pour la même raison, `config.example.json` ne contient pas `enabled`. Avec `"enabled": true` et sans clé, le service l'écrit dans son journal ; par défaut, il se tait.

### Lancer les commandes

En production, toutes les commandes `assistant` se lancent dans le conteneur, avec la configuration et la base de l'origine (en PostgreSQL, `--assistant-db` ne donne que le nom du schéma) :

```sh
docker exec brumesh-origin python3 -m meshinsight --config /etc/brumesh/config.json assistant status --assistant-db /srv/brumesh/data/assistant.db
```

En local, avec la clé dans un fichier :

```sh
python3 -m pip install '.[assistant]'
export MESHINSIGHT_ANTHROPIC_KEY_FILE=/chemin/prive/anthropic.key
python3 -m meshinsight --config config.json serve --report site/report.json --assistant-db data/assistant.db
```

## Couper

| Effet voulu | Geste |
|---|---|
| Arrêt immédiat, sans redémarrage | `python3 -m meshinsight assistant pause --report <site>/report.json` (`resume` pour reprendre). La vue reste et dit que l'assistant est coupé ; les réponses gardées en mémoire et les textes par IA de l'accueil disparaissent et ne reviennent pas |
| Retrait complet | `"assistant": {"enabled": false}` dans `config.json`, ou retrait du fichier de la clé, puis redémarrage de l'origine |
| Résumés seulement | `"insights": false` |
| Coupure chez Anthropic | désactiver la clé dans la console |

La pause, en production :

```sh
docker exec brumesh-origin python3 -m meshinsight --config /etc/brumesh/config.json assistant pause \
    --assistant-db /srv/brumesh/data/assistant.db --report /srv/brumesh/regions/be/site/report.json
```

Sans `--report`, les textes par IA restent sur l'accueil jusqu'à l'analyse suivante.

Sans Merle, on peut toujours écrire au support. L'équipe IA qui y répond se sert de sa clé et de ses outils : sans la clé, elle s'arrête et les demandes sont pour vous. La pause de Merle, elle, ne l'arrête pas.

## Coût

Prix d'Opus 5.6 et 5.5, en dollars par million de jetons : entrée 4, sortie 20, lecture du cache 0,20, écriture 5 (5 min) ou 8 (1 h).

Les tailles des [deux premiers blocs](#comment-une-requête-est-faite), 8 317 et 2 121 jetons, sont comptées par l'API (Opus 5.6, rapport national du 28 décembre 2026). Le reste est **estimé**, pour une question type : 120 jetons, un tour d'outil (900 jetons de résultat), 120 puis 380 jetons de sortie, réflexion comprise.

| Cas | Calcul (jetons × prix, en millionièmes de dollar) | Par question |
|---|---|---:|
| Tout en cache | (10 438 × 0,2 + 120 × 5 + 120 × 20) + (10 558 × 0,2 + 960 × 5 + 380 × 20) | 0,020 $ |
| Nouvelle analyse ou 5 min de silence | idem, avec 8 317 × 0,2 + 2 121 × 5 au premier appel | 0,030 $ |
| Après une heure sans question | idem, avec 8 317 × 8 + 2 121 × 5 au premier appel | 0,095 $ |
| Sans cache | (10 558 × 4 + 120 × 20) + (11 518 × 4 + 380 × 20) | 0,098 $ |
| Réponse déjà en mémoire | aucun appel | 0 $ |

| Trafic | Avec cache | Sans cache |
|---|---:|---:|
| 100 questions par jour | 100 × 30 × 0,030 + 3 reprises à froid par jour ≈ **95 $ par mois** | 295 $ |
| 1 000 questions par jour | 1 000 × 30 × 0,020 ≈ **590 $ par mois** | 2 950 $ |

Les répétitions servies par la mémoire réduisent ces montants. Une question qui demande trois tours d'outils coûte environ le double, et un brouillon dans `/admin` autant qu'une question. Les résumés ajoutent au plus 6 $ par mois : environ 0,06 $ par analyse d'incident, trois par jour au plus, et 0,03 $ pour le résumé du jour passé par l'API Batch, à moitié prix.

**Les limites par défaut, 3 $ par jour et 40 $ par mois, couvrent environ 44 questions par jour toute l'année** (34 $ ÷ 30 jours ÷ 0,026 $), les 6 $ restants étant gardés pour les textes par IA. Pour en servir 100, réglez `monthly_usd` à 90 et `daily_usd` à 4.

### Limites

Avant chaque appel, le coût au pire (entrée entière au prix d'écriture, sortie maximale, repli compris : environ 0,36 $) est réservé dans la base, puis remplacé par le coût réel. Si la réservation dépasse la limite du jour ou du mois (UTC), l'appel n'a pas lieu et la vue annonce le budget atteint.

Un appel interrompu sans que son coût soit connu (délai dépassé, connexion perdue) compte pour toute sa réservation, comme une réservation jamais soldée après une panne : le total affiché peut donc dépasser la facture, pas l'inverse. Les appels payants ne sont jamais répétés en silence.

Les questions n'utilisent que 85 % des deux limites ; le reste est gardé pour les textes par IA. Une adresse ne dépense pas plus d'un dixième du budget du jour et n'a qu'une question en cours à la fois. En IPv6, l'adresse est comptée par réseau /56, celui d'un abonné.

Les compteurs par adresse et les réponses gardées restent en mémoire vive et sont effacés à échéance, chaque minute. La base ne garde que des totaux par jour, ni question, ni adresse.

## Réglages

Tous vont dans la section `assistant` de `config.json`. Redémarrez l'origine après un changement.

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | absent | [Quelle clé compte](#quelle-clé-compte) ; `false` éteint Merle |
| `model` | `opus-latest` | [Toujours le dernier Opus](#toujours-le-dernier-opus) |
| `prices` | vide | Prix d'un modèle que le code ne connaît pas |
| `daily_usd`, `monthly_usd` | 3 et 40 | [Limites de dépense](#limites), en dollars |
| `per_minute`, `per_day` | 4 et 10 | Questions par adresse |
| `max_streams` | 4 | Réponses écrites en même temps |
| `max_question` | 500 | Caractères d'une question |
| `max_history`, `max_history_bytes` | 6 et 1 200 | Messages précédents repris (questions et réponses), et octets de chacun |
| `max_rounds` | 5 | Appels au modèle par question |
| `max_tokens` | 4 000 | Jetons de sortie par appel |
| `effort`, `insights_effort` | `low`, `medium` | Effort de réflexion, pour les questions et pour les textes de l'accueil |
| `insights` | `true` | Résumé du jour et analyses d'incident |
| `insights_per_day` | 3 | Analyses d'incident par jour |
| `brief_hour` | 7 | Heure à partir de laquelle le résumé du jour est demandé |
| `brief_batch` | `true` | Résumé du jour par l'API Batch, à moitié prix |
| `embedder` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Modèle de la [recherche](#recherche-dans-tout-le-site) |

## Ce que fait Merle

### Sa personnalité

Les consignes sont dans `prompt.py`. Merle se présente comme une IA dès qu'on le lui demande et ne se fait jamais passer pour une personne. Il dit « je », donne d'abord ce que les chiffres montrent, bon ou mauvais, et reste chaleureux et bref. Quand il ne sait pas, il le dit d'abord, puis pourquoi, puis ce que le visiteur peut vérifier. Il ne flatte pas et ne plaisante pas sur une panne. Son nom désigne l'oiseau, et une radio LoRa émet des « chirps » : il l'explique si on le lui demande, sans jouer à l'oiseau. Son visage et ses textes d'interface sont décrits dans [DESIGN.md](../DESIGN.md#merle). Il reste sur le réseau, le site et les radios.

### Ce qu'il a sous les yeux

Quand l'étiquette « À propos de » est affichée au-dessus du champ, la question part avec la vue ouverte et, s'il y en a, le répéteur et la province à l'écran. Le visiteur peut la retirer. Le serveur vérifie ces valeurs contre des listes fermées et le rapport : un répéteur masqué entre-temps est laissé de côté. Elles arrivent après les blocs gardés en cache, donc elles ne coûtent qu'une vingtaine de jetons, et deux écrans différents ne partagent pas une réponse gardée.

Les outils lisent les mêmes sections que l'écran Incidents : pannes en cours et terminées avec ce qui a été vu, une heure passée des 7 derniers jours, répéteurs proches de la limite légale, charge du canal, messages d'une province à l'autre. Les comptes sont ceux de toutes les pages : les répéteurs suivis, en service, en panne ou incertains ; ceux qu'on entend trop rarement sont dits à part.

Sous la réponse, au plus trois boutons (fiche, panne du répéteur, carte, alerte de panne, heure à revoir dans Incidents, page « Mon nœud », vie privée). Le serveur les tire des répéteurs que les outils ont lus, jamais du texte du modèle.

### Passer la main

L'outil `offer_human` montre sous la réponse un brouillon de demande : un sujet et quelques phrases à la première personne. Un lien l'ouvre sur la page `/support`, où le visiteur le relit, le change et l'envoie, avec la conversation s'il le veut. Merle n'envoie rien. Il appelle l'outil quand on demande quelqu'un, quand le site et ses documents ne suffisent pas, ou quand seul l'éditeur peut agir. Si l'équipe IA est en service, ses documents le lui disent : il ne promet donc pas qu'une personne répondra, et un visiteur qui veut une personne le lit dans le brouillon, que l'équipe transmet. Sur un serveur où personne ne peut répondre, l'outil renvoie à l'adresse de la page de vie privée. La suite est dans [support.md](support.md).

Dans `/admin`, « Brouillon par IA » demande à Merle une réponse à une demande. L'appel passe par le même budget et la même pause que les questions. Le texte du visiteur est transmis comme une donnée, sans le moyen de le joindre ni les notes internes, et le brouillon n'est jamais envoyé seul.

### Utile ou non

Les deux boutons sous une réponse ajoutent un à `good` ou à `bad` dans les totaux du jour, que montre `assistant status`. Ni la question, ni la réponse, ni l'adresse ne sont gardées avec le vote.

## Toujours le dernier Opus

`"model": "opus-latest"` (défaut) lit une fois par jour la liste de l'API Models, gratuite, et prend le modèle le plus récent de la famille `claude-opus`. Jamais une autre famille. Si la liste est illisible, le service part de `claude-opus-5-5` ou du dernier modèle qui a répondu. Au 22 décembre 2026, le plus récent est **Claude Opus 5.6** (`claude-opus-5-6`), au même prix que 5.5.

- Un nouveau modèle est adopté entre deux conversations, une fois ses capacités lues. S'il refuse la forme de nos requêtes (400 ou 404), la question repart sur le modèle précédent, `assistant status` l'indique et l'adoption est retentée le lendemain. Il ne compte comme éprouvé qu'après une réponse complète avec outils, et le retour en arrière reste possible pendant sept jours.
- Opus 5.6 exige qu'Anthropic conserve les données 30 jours. Une organisation réglée sur « zéro conservation » reçoit une erreur 400 : le service revient alors à 5.5.
- L'API ne donne pas les prix. Le code connaît ceux des Opus actuels ; pour un modèle inconnu, le budget compte à un tarif prudent plus élevé (15 $ en entrée, 75 $ en sortie par million de jetons) et `status` le signale. Donnez alors le vrai prix, par million de jetons :

  ```json
  "prices": {"claude-opus-6": {"input": 4, "output": 20, "cache_read": 0.2, "write_5m": 5, "write_1h": 8}}
  ```

- Un changement de modèle vide une fois le cache de prompt.
- Pour figer un modèle, donnez son identifiant exact : `"model": "claude-opus-5-5"`. Ses capacités sont lues par l'API Models ; il n'y a alors ni adoption ni retour en arrière.

Le pied de chaque réponse nomme le modèle qui l'a écrite.

## Comment une requête est faite

Le cache d'Anthropic compare des préfixes : ce qui bouge le moins vient d'abord.

| Bloc | Jetons | Cache |
|---|---:|---|
| Outils, puis consignes, vocabulaire et méthode | 8 317 | 1 heure ; identique pour tous, dans les trois langues |
| Résumé de l'analyse courante | 2 121 | 5 minutes ; mêmes octets jusqu'à l'analyse suivante |
| Conversation et résultats d'outils | variable | 5 minutes, repère sur le dernier bloc |

Aucune heure de requête ni identifiant n'entre dans les deux premiers blocs : un test compare leurs octets d'une requête à l'autre. La même question, sans historique, dans la même langue et sur la même analyse est servie depuis la mémoire du serveur, sans appel ; deux visiteurs qui la posent en même temps n'en paient qu'un. Les questions proposées en profitent le plus.

## Lieux

`places.json` donne le nom français, néerlandais et anglais, les codes postaux et les coordonnées des communes belges, anciennes comprises (Wikidata, CC0, décembre 2026). `find_relays`, `reach` et `tropo` le lisent ; un hameau ou une rue n'y est pas.

## Recherche dans tout le site

`search_site` cherche par le sens dans deux index de la même base vectorielle :

- **les documents** (environ 2 400 passages au 30 décembre 2026) :
  - la méthode, l'aide et les modes d'emploi du site (alertes, wardriving, observateur, « Mon nœud », « Mon répéteur »), les textes de chaque vue et des pages Mon nœud, Mon répéteur, Idées et Installer sur un T-Deck, la façon de rejoindre, l'API et la vie privée ;
  - le README, le journal des versions et les guides du dépôt : installation, tableau de bord, méthode, score, validation, wardriving, terrain, performances, API, licences tierces, Home Assistant et modèle de production (`GUIDES` dans `docs.py`). Ce guide-ci, celui du support et ceux de `deploy/` n'y sont pas ;
  - les réponses connues que vous enregistrez dans `/admin` ;
  - trois documents de MeshCore.

  Un passage sur une page ou un service éteint n'y est pas : sans numéro réglé, la recherche ne trouve rien sur la ligne téléphonique ;
- **les données du moment** (`live.py`, 737 fiches au 23 décembre 2026) : chaque répéteur, observateur et province, chaque constat, les meilleurs emplacements, et les chiffres des vues Radio, Validation, Wardriving, Paquets, Qualité, Trafic et Planificateur.

**La documentation de MeshCore** répond sur l'application, le firmware et les commandes : la FAQ, les commandes d'un répéteur ou d'une room, et celles d'une radio compagnon. Ce sont des copies sans changement, dans `meshinsight/assistant/meshcore/` avec leur licence MIT, prises au commit `0ec908371c9e` (10 décembre 2026) du dépôt [MeshCore](https://github.com/meshcore-dev/MeshCore). Pour les mettre à jour, remplacez les fichiers et notez le commit dans `docs.py`. Elles sont en anglais et parlent du monde entier : elles pèsent donc un peu moins que les textes du site, et les consignes disent que ceux-ci l'emportent pour les réglages belges. Une section courte (2 500 caractères au plus) est donnée entière, une seule fois, avec son adresse sur docs.meshcore.io : une procédure coupée ne sert à rien.

Un vecteur vieillit, un chiffre ne le doit pas : le vecteur d'une fiche ne porte que ce dont elle parle (un nom, un lieu, les mots des visiteurs dans les trois langues), et ses chiffres sont lus dans l'analyse en cours au moment de la question. Une nouvelle analyse ne recalcule donc que les fiches nouvelles. L'index suit le rapport dans la minute ; avant cela, la recherche se fait par les mots. Un nœud masqué n'a pas de fiche, et son vecteur est effacé au passage suivant. Les radios de poche n'en ont jamais.

Les textes des vues sont dans `views.json`, écrit par `python3 scripts/build_site_texts.py` ; un test échoue s'il n'est plus à jour. La page de vie privée est lue telle que le site la publie, avec vos coordonnées et vos durées. Les textes sont découpés par section, avec un lien (vers le dépôt public pour le README et le journal, vers docs.meshcore.io pour MeshCore) ; une empreinte par passage évite de recalculer ceux qui n'ont pas changé.

La recherche fusionne BM25, en Python pur, et des vecteurs calculés sur place par `paraphrase-multilingual-MiniLM-L12-v2` (fastembed, Apache 2.0, 384 dimensions, 0,22 Go, Python 3.11 ou plus). Sans l'extra, BM25 répond seul. Aucun texte ne part ailleurs pour cette étape. `assistant index --download` prépare le modèle et l'index ; l'image `home` contient déjà le modèle.

Les vecteurs sont des `float32` dans la base du projet, SQLite ou PostgreSQL, et la recherche est exacte, en mémoire : 3 030 passages et fiches, 4,7 Mo, 40 ms pour les deux index avec NumPy (57 s puis 7 s de calcul la première fois). pgvector n'apporterait qu'un service de plus. La question se posera vers 100 000 passages (150 Mo en mémoire), ou 10 000 sans NumPy ; ces deux seuils sont des ordres de grandeur, non mesurés.

## Résumés et analyses

Après chaque analyse, la boucle du serveur lance `assistant insights`. Chaque texte sort dans les trois langues en un appel.

- Le résumé du jour part une fois, après `brief_hour`, par l'API Batch : il paraît donc à une analyse suivante.
- L'analyse d'incident part seulement si la situation a changé (incidents importants ou score).

Le code vérifie ensuite chaque nombre et chaque répéteur contre les données que le texte cite : une phrase qui nomme un répéteur ne peut contenir que les chiffres de ce répéteur, et « N répéteurs en panne » doit être un nombre de pannes ; une cause ou une action qui ne correspond pas est retirée, un résumé faux est rejeté en entier. Cette vérification attrape un chiffre inventé, pas un raisonnement faux : le bloc porte « Écrit par IA » et l'heure des chiffres.

`insights-ai.json` est public ; la page cache un texte périmé, et l'analyse suivante retire un texte qui nomme un répéteur disparu du site. Un nœud masqué emporte son texte en une minute ou deux, et `node erase` le retire aussi de la base. Le fichier n'est pas dans l'instantané du site : au redémarrage de l'origine, le service l'écrit de nouveau depuis sa base, sans appel au modèle.

## Sécurité

- Les noms de répéteurs et d'observateurs sont écrits par n'importe qui, par radio. Ils arrivent au modèle comme des données, courts, sans caractères de contrôle. Les outils ne font que lire le `Snapshot` public : une injection réussie ne donne accès à rien de plus que le site. Un nœud retiré du `Snapshot` n'atteint pas le modèle.
- Le contexte d'écran n'accepte que des valeurs de listes fermées ; aucun texte libre n'y passe.
- L'historique vient du navigateur : il est réduit à du texte, plafonné, sans rôle système ni bloc d'outil.
- La réponse est dessinée comme du texte, sans HTML. Les liens viennent du serveur et ne mènent qu'aux pages du site, à son dépôt public et à la documentation de MeshCore.
- La clé du cache de réponses est la question entière, sans les caractères invisibles : un visiteur ne peut pas écrire la réponse qu'un autre recevra.
- Le message d'une erreur de l'API n'est ni gardé ni journalisé : il pourrait citer une question.
- La page de vie privée ajoute sa section sur Anthropic quand Merle est vraiment en service.

## Évaluer

`assistant eval` pose 74 questions réelles, dont des injections, des questions hors sujet, des demandes d'aide et des demandes d'une personne, et compare les réponses au rapport. Sans `--yes`, la commande affiche seulement son coût estimé, environ 1,70 $. Lancez-la après un changement de consignes, d'outils ou de modèle ; `--case` en choisit une, `--reps` répète.

La recherche seule a été mesurée sans appel payant, sur 70 questions en trois langues : le bon passage est dans les cinq premiers pour 66 d'entre elles. Ces questions ont aussi servi à compléter les mots des fiches : sur des questions nouvelles, attendez-vous à un peu moins.
