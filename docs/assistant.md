# L'assistant : questions au réseau et résumés par IA

La vue **Demander** répond en français, néerlandais ou anglais aux questions sur l'état du réseau. Le modèle est Claude Opus, appelé par l'API d'Anthropic ; les faits viennent d'outils en lecture seule sur le dernier `report.json`. Un résumé du jour et une analyse d'incident paraissent aussi sur l'accueil. Tout est éteint par défaut : sans `assistant.enabled` et sans clé, ni la route, ni la vue, ni le texte de la page de vie privée n'existent.

## Mise en route

1. Dans la [console d'Anthropic](https://platform.claude.com/), créez un espace de travail réservé au site, fixez-lui une **limite de dépense** (second garde-fou, chez Anthropic), puis créez une clé.
2. Sur le serveur maison, écrivez la clé, seule, dans `~/.local/share/brumesh-home/anthropic.key`. Le conteneur (UID 10001) doit pouvoir la lire, dans un répertoire privé de l'hôte. `start.sh` la monte sur `/etc/brumesh/anthropic.key`. La variable `ANTHROPIC_API_KEY` dans `runtime.env` marche aussi et passe avant le fichier. La clé n'a sa place ni dans `config.json`, ni dans le dépôt.
3. Dans `config.json` :

   ```json
   "assistant": {"enabled": true, "daily_usd": 3, "monthly_usd": 40}
   ```

4. Redémarrez l'origine avec une image qui contient l'extra `assistant` (la cible `home` l'installe). Le redémarrage réécrit la page avec la vue « Demander ».
5. Contrôlez : `python3 -m meshinsight assistant status` dit si la clé est trouvée, le modèle, la dépense et la part de l'entrée lue dans le cache.

En production, toutes les commandes `assistant` se lancent dans le conteneur, avec la configuration et la base de l'origine (en PostgreSQL, `--assistant-db` ne donne que le nom du schéma) :

```sh
docker exec brumesh-origin python3 -m meshinsight --config /etc/brumesh/config.json assistant status --assistant-db /srv/brumesh/data/assistant.db
```

En local : `pip install '.[assistant]'`, une clé dans l'environnement, puis `python3 -m meshinsight --config config.json serve --report site/report.json --assistant-db data/assistant.db`.

## Couper

| Effet voulu | Geste |
|---|---|
| Arrêt immédiat, sans redémarrage | `python3 -m meshinsight assistant pause --report <site>/report.json` (`resume` pour reprendre). La vue reste et dit que l'assistant est coupé ; les réponses gardées en mémoire et les textes par IA de l'accueil disparaissent et ne reviennent pas |
| Retrait complet | `"enabled": false`, puis redémarrage de l'origine |
| Résumés seulement | `"insights": false` |
| Coupure chez Anthropic | désactiver la clé dans la console |

Sur le serveur maison, `--report` vaut `/srv/brumesh/regions/be/site/report.json`. Sans ce chemin, les textes par IA restent sur l'accueil jusqu'à l'analyse suivante.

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

| Bloc | Jetons (estimés) | Cache |
|---|---:|---|
| Outils, puis consignes, vocabulaire et méthode | 5 166 | 1 heure ; identique pour tous, dans les trois langues |
| Résumé de l'analyse courante | 1 274 | 5 minutes ; mêmes octets jusqu'à l'analyse suivante |
| Conversation et résultats d'outils | variable | 5 minutes, repère sur le dernier bloc |

Aucune heure de requête ni identifiant n'entre dans les deux premiers blocs : un test compare leurs octets d'une requête à l'autre. La même question, sans historique, dans la même langue et sur la même analyse est servie depuis la mémoire du serveur, sans appel ; deux visiteurs qui la posent en même temps n'en paient qu'un. Les questions proposées en profitent le plus.

## Coût

Prix d'Opus 5.6 et 5.5, en dollars par million de jetons : entrée 4, sortie 20, lecture du cache 0,20, écriture 5 (5 min) ou 8 (1 h).

Les tailles sont **estimées** (octets divisés par 3, sur un rapport national recalculé depuis la base de production), pas mesurées par l'API. Question type : 120 jetons, un tour d'outil (900 jetons de résultat), 120 puis 380 jetons de sortie, réflexion comprise.

| Cas | Calcul (jetons × prix, en millionièmes de dollar) | Par question |
|---|---|---:|
| Tout en cache | (6 440 × 0,2 + 120 × 5 + 120 × 20) + (6 560 × 0,2 + 960 × 5 + 380 × 20) | 0,018 $ |
| Nouvelle analyse ou 5 min de silence | idem, avec 5 166 × 0,2 + 1 274 × 5 au premier appel | 0,024 $ |
| Après une heure sans question | idem, avec 5 166 × 8 + 1 274 × 5 au premier appel | 0,064 $ |
| Sans cache | (6 560 × 4 + 120 × 20) + (7 520 × 4 + 380 × 20) | 0,066 $ |
| Réponse déjà en mémoire | aucun appel | 0 $ |

| Trafic | Avec cache | Sans cache |
|---|---:|---:|
| 100 questions par jour | 100 × 30 × 0,024 + 3 reprises à froid par jour ≈ **76 $ par mois** | 199 $ |
| 1 000 questions par jour | 1 000 × 30 × 0,018 ≈ **540 $ par mois** | 1 990 $ |

Les répétitions servies par la mémoire réduisent ces montants. Une question qui demande trois tours d'outils coûte environ le double. Les résumés ajoutent au plus 6 $ par mois : environ 0,06 $ par analyse d'incident, trois par jour au plus, et 0,03 $ pour le résumé du jour passé par l'API Batch, à moitié prix.

**Les limites par défaut, 3 $ par jour et 40 $ par mois, couvrent environ 47 questions par jour toute l'année** (34 $ ÷ 30 jours ÷ 0,024 $), les 6 $ restants étant gardés pour les textes par IA. Pour en servir 100, réglez `monthly_usd` à 85 et `daily_usd` à 4.

### Limites

Avant chaque appel, le coût au pire (entrée entière au prix d'écriture, sortie maximale, repli compris : environ 0,35 $) est réservé dans la base, puis remplacé par le coût réel. Si la réservation dépasse la limite du jour ou du mois (UTC), l'appel n'a pas lieu et la vue annonce le budget atteint. Un appel interrompu sans que son coût soit connu (délai dépassé, connexion perdue) compte pour toute sa réservation, comme une réservation jamais soldée après une panne : le total affiché peut donc dépasser la facture, pas l'inverse. Les appels payants ne sont jamais répétés en silence.

Les questions n'utilisent que 85 % des deux limites ; le reste est gardé pour les textes par IA. Une adresse ne dépense pas plus d'un dixième du budget du jour et n'a qu'une question en cours à la fois. En IPv6, l'adresse est comptée par réseau /56, celui d'un abonné.

Autres réglages, avec leurs défauts : `per_minute` 4 et `per_day` 10 questions par adresse, `max_streams` 4 réponses à la fois, `max_question` 500 caractères, `max_history` 6 tours de `max_history_bytes` 1 200 octets, `max_rounds` 5 appels par question, `max_tokens` 4 000, `effort` `low`, `insights_effort` `medium`, `insights_per_day` 3, `brief_hour` 7. Les compteurs par adresse et les réponses gardées restent en mémoire vive et sont effacés à échéance, chaque minute. La base ne garde que des totaux par jour, ni question, ni adresse.

## Lieux

`places.json` donne le nom français, néerlandais et anglais, les codes postaux et les coordonnées des communes belges, anciennes comprises (Wikidata, CC0, décembre 2026). `find_relays` et `reach` le lisent ; un hameau ou une rue n'y est pas.

## Recherche dans la documentation

Les faits du moment ne viennent jamais des vecteurs, qui vieillissent. `search_docs` cherche dans ce qui change peu : méthode, README, aide, façon de rejoindre, API, vie privée, journal des versions. La page de vie privée est lue telle que le site la publie, avec vos coordonnées et vos durées. Les textes sont découpés par section, avec un lien (vers le dépôt public pour le README et le journal) ; une empreinte par passage évite de recalculer ceux qui n'ont pas changé.

La recherche fusionne BM25, en Python pur, et des vecteurs calculés sur place par `paraphrase-multilingual-MiniLM-L12-v2` (fastembed, Apache 2.0, 384 dimensions, 0,22 Go, Python 3.11 ou plus). Sans l'extra, BM25 répond seul. Aucun texte ne part ailleurs pour cette étape. `assistant index --download` prépare le modèle et l'index ; l'image `home` contient déjà le modèle.

Les vecteurs sont des `float32` dans la base du projet, SQLite ou PostgreSQL, et la recherche est exacte, en mémoire : 906 passages, 1,4 Mo, 8 ms par recherche avec NumPy. pgvector n'apporterait qu'un service de plus. La question se posera vers 100 000 passages (150 Mo en mémoire), ou 10 000 sans NumPy ; ces deux seuils sont des ordres de grandeur, non mesurés.

## Résumés et analyses

Après chaque analyse, la boucle du serveur lance `assistant insights`. Le résumé du jour part une fois, après `brief_hour`, par l'API Batch : il paraît donc à une analyse suivante. L'analyse d'incident part seulement si la situation a changé (incidents importants ou score). Chaque texte sort dans les trois langues en un appel. Le code vérifie ensuite chaque nombre et chaque répéteur contre les données que le texte cite : une phrase qui nomme un répéteur ne peut contenir que les chiffres de ce répéteur, et « N répéteurs en panne » doit être un nombre de pannes ; une cause ou une action qui ne correspond pas est retirée, un résumé faux est rejeté en entier. Cette vérification attrape un chiffre inventé, pas un raisonnement faux : le bloc porte « Écrit par IA » et l'heure des chiffres. `insights-ai.json` est public ; la page cache un texte périmé, et l'analyse suivante retire un texte qui nomme un répéteur disparu du site. Un nœud masqué emporte son texte en une minute ou deux, et `node erase` le retire aussi de la base. Le fichier n'est pas dans l'instantané du site : au redémarrage de l'origine, le service l'écrit de nouveau depuis sa base, sans appel au modèle.

## Sécurité

- Les noms de répéteurs et d'observateurs sont écrits par n'importe qui, par radio. Ils arrivent au modèle comme des données, courts, sans caractères de contrôle. Les outils ne font que lire le `Snapshot` public : une injection réussie ne donne accès à rien de plus que le site. Un nœud retiré du `Snapshot` n'atteint pas le modèle.
- L'historique vient du navigateur : il est réduit à du texte, plafonné, sans rôle système ni bloc d'outil.
- La réponse est dessinée comme du texte, sans HTML. Les liens viennent du serveur et ne mènent qu'aux pages du site et à son dépôt public.
- La clé du cache de réponses est la question entière, sans les caractères invisibles : un visiteur ne peut pas écrire la réponse qu'un autre recevra.
- Le message d'une erreur de l'API n'est ni gardé ni journalisé : il pourrait citer une question.
- La page de vie privée ajoute sa section sur Anthropic quand l'assistant est allumé.

## Évaluer

`assistant eval` pose 44 questions réelles, dont des injections et des questions hors sujet, et compare les réponses au rapport. Sans `--yes`, la commande affiche seulement son coût estimé, environ 1 $. Lancez-la après un changement de consignes, d'outils ou de modèle ; `--case` en choisit une, `--reps` répète.
