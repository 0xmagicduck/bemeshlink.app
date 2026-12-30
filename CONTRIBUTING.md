# Contribuer à BeMeshLink

Merci de votre intérêt pour BeMeshLink. Ce guide s'adresse à toute personne qui veut signaler un problème, corriger un texte ou proposer du code : il dit comment préparer sa machine, quelles conventions suivre, ce que la CI vérifie et ce qui se passe après la fusion.

Le produit s'appelle BeMeshLink ; le paquet Python et sa commande principale s'appellent `meshinsight`.

> **English speakers**: issues and pull requests in English are welcome. Code, commit messages and code comments are written in English. The documentation (README, this guide, `docs/`) is in French.

## Sommaire

1. [Avant de commencer](#avant-de-commencer)
2. [Mettre en place l'environnement](#mettre-en-place-lenvironnement)
3. [Où se trouve quoi](#où-se-trouve-quoi)
4. [Conventions de code](#conventions-de-code)
5. [Documentation](#documentation)
6. [Tests](#tests)
7. [Branches, commits et versions](#branches-commits-et-versions)
8. [Pull requests](#pull-requests)
9. [Signaler un problème](#signaler-un-problème)
10. [Publication et déploiement](#publication-et-déploiement)
11. [Langues](#langues)

## Avant de commencer

- **Petite correction** (faute, bug évident, test manquant) : ouvrez directement une pull request.
- **Changement de modèle, de score ou de format du rapport** : ouvrez d'abord une issue. Ces changements modifient les chiffres publiés et l'historique accumulé (voir [Versions](#versions)), il vaut donc mieux en discuter avant d'écrire le code.
- **Faille de sécurité** : ne l'ouvrez pas en public. Suivez [SECURITY.md](SECURITY.md).

En participant, vous acceptez le [code de conduite](CODE_OF_CONDUCT.md). Toute contribution est publiée sous la [licence MIT](LICENSE) du projet.

## Mettre en place l'environnement

Python 3.10 ou plus récent suffit. Le cœur n'utilise que la bibliothèque standard : il n'y a aucune dépendance à installer, et le tableau de bord compilé est versionné.

```bash
git clone https://github.com/0xmagicduck/bemeshlink.app.git
cd bemeshlink.app
python3 scripts/run_tests.py                     # la suite complète doit passer
python3 -m meshinsight run --out site            # collecte + analyse → site/index.html
python3 -m http.server -d site 8000              # http://localhost:8000 (la carte exige http)
```

Les options de la commande et les autres sources de paquets sont dans [docs/installation.md](docs/installation.md).

### Extras facultatifs

N'installez que ceux du code que vous touchez, avec `pip install -e '.[nom]'` :

| Extra | Paquets | Sert à |
|---|---|---|
| `mqtt` | paho-mqtt | source MQTT `meshcoretomqtt` |
| `companion` | meshcore | radio compagnon comme observateur |
| `push` | pywebpush | notifications Web Push du serveur |
| `fast` | NumPy, SciPy, XGBoost | calculs lourds sur des tableaux |
| `gpu` | les mêmes et CuPy (CUDA 12) | les mêmes sur une carte NVIDIA |
| `radio-fast` | Numba | postérieurs radio et forêt de la couche apprise compilés sur CPU |
| `postgres` | psycopg | PostgreSQL à la place de SQLite, comme en production |
| `scan` | pycolmap, ONNX Runtime, Pillow, NumPy, SciPy, Numba | modèles 3D des répéteurs |
| `assistant` | anthropic, fastembed (Python 3.11 au moins) | Merle, équipe du support et recherche par vecteurs |

Les versions exactes sont dans `pyproject.toml`.

### Node.js

Il est facultatif pour le code Python : une vingtaine de modules de test exécutent sous Node.js les scripts des pages et les modèles du tableau de bord, et se mettent en pause (`skipped`) sans lui. Il est nécessaire, en version 22, pour modifier `frontend/` ([ci-dessous](#tableau-de-bord-react-typescript-tailwind)).

### Configuration locale

Copiez `config.example.json` vers `config.json` (ignoré par git) et passez-le **avant** la sous-commande :

```bash
python3 -m meshinsight --config config.json --db data/mesh.db analyze --out site
```

Pour rejouer un magasin existant sans collecter, `analyze` suffit. `status` affiche l'état de la base.

## Où se trouve quoi

La chaîne de traitement est **sources → magasin → analyseur → rapport → rendus**. [`docs/architecture.md`](docs/architecture.md) décrit chaque module.

| Vous voulez… | Regardez |
|---|---|
| ajouter ou corriger une source de paquets | `meshinsight/sources/`, `decoder.py`, `store.py` |
| changer un modèle (signal, radio, topologie, score…) | le module dédié (`resolve.py`, `signal.py`, `radio.py`, `graph.py`, `health.py`…) puis `analysis.py`, qui porte la vivacité et assemble le rapport |
| modifier le tableau de bord | `frontend/src/` (React), `meshinsight/web/fr.json` et `nl.json`, puis `render.py` qui remplit la page compilée `meshinsight/web/app/index.html` |
| modifier l'API ou le MCP | `meshinsight/api.py`, `meshinsight/mcp.py` |
| modifier une page servie par l'API (support, idées, images, « Mon répéteur »…) | son module (`support.py`, `feedback.py`, `images.py`, `repeaters.py`…) et ses fichiers dans `meshinsight/web/` |
| toucher à Merle ou à l'équipe du support | `meshinsight/assistant/`, `meshinsight/team/` |
| ajouter une sous-commande | `meshinsight/cli.py` |
| toucher au calcul communautaire | `meshinsight/compute/`, `deploy/compute/` |
| toucher à l'intégration Home Assistant | `custom_components/bemeshlink/`, [docs/home-assistant.md](docs/home-assistant.md#développer) |
| toucher au BBS MeshCore | `bbs/`, `deploy/bbs/` (service séparé de `meshinsight`) |
| toucher à la page de statut des services | `status/`, `deploy/status/` (service séparé, déployé à la main) |
| toucher à la production | `deploy/vps/` et `deploy/home/` (voir leurs README) |
| comprendre un choix de modélisation | [docs/methode.md](docs/methode.md), [docs/score.md](docs/score.md) et [docs/modele-production.md](docs/modele-production.md) |

**Agents de code** (Claude Code, Codex, Copilot…) : leurs consignes sont dans [`AGENTS.md`](AGENTS.md), que `CLAUDE.md` se contente d'importer. Modifiez `AGENTS.md` seulement.

## Conventions de code

### Python

- Quatre espaces, `snake_case` pour les fonctions, variables et modules, `PascalCase` pour les classes.
- `from __future__ import annotations` en tête des modules, annotations de type sur les signatures publiques.
- **Bibliothèque standard uniquement dans le cœur.** Une dépendance tierce n'est acceptable que derrière un extra facultatif (`[project.optional-dependencies]` dans `pyproject.toml`), importée paresseusement, avec un repli en Python pur. La suite de tests passe sans aucun extra.
- Chaque module commence par une docstring qui dit ce qu'il calcule et d'où viennent ses données.
- Les commentaires expliquent le *pourquoi* (hypothèse physique, biais corrigé, cas limite), pas le *quoi*.
- Les dates sont des secondes Unix (UTC) partout : magasin, rapport, API.
- Le rapport (`report.json`) est un contrat public : l'API, le MCP, le tableau de bord et l'intégration Home Assistant le lisent. Ajouter un champ est sans risque. Renommer ou supprimer un champ exige d'adapter tous les lecteurs et d'en parler dans la PR.
- Aucun calcul ne doit dépendre de l'heure murale de la machine : l'analyseur reçoit `now`, ce qui permet de rejouer un magasin hors ligne.

### Tableau de bord (React, TypeScript, Tailwind)

- React 19, TypeScript strict, Tailwind CSS 4, deux espaces, `camelCase`. `frontend/src/app/` contient la coquille, le routeur et le registre des vues, `design/` les jetons et composants partagés, `views/<vue>/` une vue par dossier, `lib/` les données, `tr()` et les moteurs de carte. [`docs/architecture.md`](docs/architecture.md#le-tableau-de-bord) explique comment ajouter une vue.
- `frontend/src/lib/logic/` reste en **JavaScript pur** (ni JSX, ni TypeScript, ni React ; types JSDoc permis) : les tests Python exécutent ces modules sous Node via `tests/js/*.mjs`.
- Node.js 22 est nécessaire pour modifier le tableau de bord : `npm --prefix frontend ci` une fois, puis `npm --prefix frontend test` (Vitest), `npm --prefix frontend run build` et `npm --prefix frontend run size`. Versionnez les fichiers recompilés, `meshinsight/web/app/` (la page, les scripts de la carte en 3D et du bureau du support), `meshinsight/web/channels.js` et `meshinsight/web/model.js`, avec les sources : la CI échoue s'ils diffèrent d'une compilation fraîche. Gardez le poids de la page sous 350 Ko gzip : `size` avertit au-delà, sans faire échouer la CI.
- La page ne dépend d'**aucun tiers** : CSS et rapport intégrés au HTML ; l'application avec ses traductions, les polices et les deux grandes grilles (`render.py: PARTS`) dans `vendor/` à côté d'elle, nommées d'après leur contenu et chargées comme scripts classiques, pour que la page s'ouvre aussi depuis un fichier et hors ligne ; MapLibre et PMTiles aussi dans `vendor/`. Aucune ressource externe, à part les tuiles de carte. Rien qui nomme un nœud ne va dans un fichier de `vendor/` : ils restent un an en cache.
- Toute chaîne visible passe par `tr(...)` et ses traductions française et néerlandaise vont dans `web/fr.json` et `web/nl.json`. `tests/test_i18n.py` échoue si une chaîne n'a pas de traduction, si `fr.json` contient une clé morte ou si `nl.json` n'a pas exactement les mêmes clés.
- Après un changement des textes d'une vue, lancez `python3 scripts/build_site_texts.py` : `tests/test_assistant.py` échoue si les textes que lit Merle ne sont plus à jour.
- [DESIGN.md](DESIGN.md) décrit l'identité visuelle et les composants.
- La page doit fonctionner en thème clair et sombre, sur mobile et au clavier.

### Fichiers

`.editorconfig` fixe l'indentation, l'encodage (UTF-8) et les fins de ligne (LF). La plupart des éditeurs l'appliquent automatiquement.

`ruff check` signale les imports inutilisés et les noms non définis (règles pyflakes seulement, configurées dans `pyproject.toml`). Lancez-le avec `uvx ruff check` ou `pipx run ruff check` ; la CI le fait aussi. Il n'y a pas de formateur : ne reformatez pas le code que vous ne modifiez pas.

## Documentation

**Un changement de comportement met à jour le guide concerné, dans la même pull request.** Le README est une vitrine courte : il ne change que si la présentation du projet change.

| Vous changez… | Mettez à jour |
|---|---|
| une commande, une source, une option d'installation | [docs/installation.md](docs/installation.md) |
| un modèle ou sa mesure | [docs/methode.md](docs/methode.md) ou [docs/modele-production.md](docs/modele-production.md) ; [docs/validation.md](docs/validation.md) pour la validation publique |
| le score | [docs/score.md](docs/score.md) |
| une vue ou une page | [docs/tableau-de-bord.md](docs/tableau-de-bord.md) |
| l'API, le MCP | [docs/api.md](docs/api.md) |
| le wardriving, le relief, la vitesse de calcul | [docs/wardriving.md](docs/wardriving.md), [docs/terrain.md](docs/terrain.md), [docs/performances.md](docs/performances.md) |
| Merle, l'équipe du support | [docs/assistant.md](docs/assistant.md), [docs/support.md](docs/support.md) |
| un module, un job de CI | [docs/architecture.md](docs/architecture.md) |
| la configuration de production, une variable d'environnement | [deploy/home/README.md](deploy/home/README.md) ; [deploy/vps/README.md](deploy/vps/README.md) pour ce qui est propre au VPS |
| une donnée ou une bibliothèque tierce embarquée | [docs/licences-tierces.md](docs/licences-tierces.md) |
| une donnée personnelle collectée, gardée ou transmise | les pages « Vie privée », `meshinsight/web/privacy.*.html` et `privacy-*.json`, dans les trois langues |

L'index de tous les guides est [docs/README.md](docs/README.md). Un nouveau guide s'y ajoute. S'il doit aussi être trouvé par Merle, l'assistant du site, ajoutez-le à `GUIDES` dans `meshinsight/assistant/docs.py`.

- Donnez aux titres des mots qui se suffisent : ils servent d'ancres sur GitHub et de titres de recherche à Merle. Si vous renommez un titre, corrigez les liens qui y mènent.
- Une mesure garde sa date et ses conditions.
- `tests/test_docs.py` vérifie les liens et les ancres de tous les guides, la présence de chacun dans l'index, et que ceux que Merle cherche sont dans l'image Docker : `python3 -m unittest tests.test_docs`.

## Tests

```bash
python3 scripts/run_tests.py                                # tout, un processus par module (comme la CI)
python3 -m unittest tests.test_resolve                      # un module
python3 -m unittest tests.test_resolve.TestX.test_y         # un test
```

- `unittest.TestCase`, fichiers `tests/test_*.py`, méthodes `test_*` au nom descriptif (`test_silent_observer_does_not_mark_repeater_down` plutôt que `test_case_3`).
- Pas de réseau : utilisez les paquets réels de `tests/fixtures/` ou des données synthétiques à graine fixe (`random.Random(42)`).
- Tout changement de décodage, de vivacité, de topologie, de score ou de rendu s'accompagne d'un test de régression ciblé.
- Un bug corrigé = un test qui échouait avant la correction.
- Un `skipped` n'est pas un succès. Selon ce que vous touchez, installez Node.js, l'extra `fast` (`tests/test_fastgrid.py`, `tests/test_learnfast.py`) ou l'extra `assistant` : la CI n'a pas ces extras, vous êtes seul à lancer ces tests. Le GPU n'est testé que si CuPy en trouve un.

### Ce que vérifie la CI

`.github/workflows/ci.yml` tourne sur chaque pull request. [`docs/architecture.md`](docs/architecture.md#ce-que-vérifie-chaque-job) détaille chaque job.

| Job | En bref | Avant de pousser |
|---|---|---|
| `tests (Python 3.10)` à `tests (Python 3.13)` | la suite complète (**obligatoire**) | `python3 scripts/run_tests.py` |
| `package` | le paquet s'installe et démarre, les deux numéros de version sont égaux (**obligatoire**) | |
| `lint` | règles pyflakes | `ruff check` |
| `frontend` | tests Vitest, compilation, fichiers versionnés à jour | `npm --prefix frontend test`, puis `run build` |
| `3D models of the repeaters` | noyau des modèles 3D, avec l'extra `scan` | `python3 -m unittest tests.test_repeatermesh tests.test_compute_mesh` |
| `Home Assistant …`, `hassfest` | l'intégration dans deux versions de Home Assistant | [docs/home-assistant.md](docs/home-assistant.md#développer) |
| `DOKS chart and image` | l'image Docker se construit et démarre | |

Le workflow `deploy.yml` relance la suite sur `main`, en Python 3.12, avant le déploiement.

## Branches, commits et versions

### Branches

Chaque push sur `main` déploie la production sur le VPS (`.github/workflows/deploy.yml`). La branche est **protégée** : on n'y pousse pas directement, tout passe par une pull request dont la CI est verte, et ni l'historique réécrit (`push --force`) ni la suppression ne sont acceptés. Travaillez sur une branche nommée `<domaine>/<sujet-court>`, en minuscules et avec des tirets :

| Préfixe | Usage | Exemple |
|---|---|---|
| `fix/` | correction de bug | `fix/score-history-duplicates` |
| un domaine (`wardrive/`, `planner/`, `reach/`, `resolver/`, `dashboard/`…) | fonctionnalité dans ce domaine | `wardrive/server` |
| `perf/` | performance sans changement de résultat | `perf/gpu-coverage-learned` |
| `deploy/` | infrastructure et production | `deploy/home-relay` |
| `docs/` | documentation seule | `docs/api-examples` |
| `chore/` | outillage, CI, dépôt | `chore/github-conventions` |
| `experiment/` | essai qui peut ne jamais être fusionné | `experiment/learned-path-ranking` |

### Messages de commit

En anglais, au présent, sans point final, avec une ligne de titre d'environ 72 caractères au plus.

- **Changement versionné** : `<Domaine> <version>: <ce qui change, du point de vue de l'utilisateur>`
  - `Wardrive 2.12: wardrive from the browser, without MeshMapper`
  - `Learned 2.14.1: score the history against the window's physics`
- **Petite correction ou changement de déploiement** : une phrase qui nomme la zone et le comportement.
  - `Deduplicate network score history by snapshot timestamp`
  - `Allow SQLite WAL sidecars when restarting regional analyses`

Le corps du message, coupé vers 72 colonnes, explique **pourquoi** le changement est nécessaire et **ce qu'il change** pour les chiffres publiés. Quand c'est possible, donnez une mesure avant/après (par exemple `heard links' mean-SNR error 26.3 -> 23.1 dB`). Utilisez des puces quand le changement touche plusieurs parties.

Évitez les titres vagues (`fix`, `update`, `wip`). Un commit forme un tout cohérent : la suite de tests passe à chaque commit.

### Versions

Le numéro de version suit `MAJEUR.MINEUR.CORRECTIF` et vit à **deux endroits**, à garder identiques :

- `meshinsight/__init__.py` (`__version__`, repris par le rapport, l'API, le MCP et l'User-Agent),
- `pyproject.toml` (`version`).

| Changement | Incrément | Exemple |
|---|---|---|
| format du rapport incompatible (`schema_version`) | MAJEUR | `Report v2` → 2.0 |
| fonctionnalité, nouveau modèle, chiffres publiés qui changent | MINEUR | 2.13 → 2.14 |
| correction, réglage, changement sans effet sur le format | CORRECTIF | 2.14 → 2.14.1 |
| documentation, CI, déploiement seul | aucun | |

Chaque changement versionné ajoute son entrée en tête de [CHANGELOG.md](CHANGELOG.md).

## Pull requests

1. Partez de `main` à jour (`git fetch origin && git rebase origin/main`). `main` avance souvent : rebasez avant de pousser, sans jamais forcer par-dessus le travail des autres.
2. Gardez la PR centrée sur un seul sujet. Une refonte et une correction font deux PR.
3. Remplissez le modèle : **Summary** (ce qui change et pourquoi), **Checks** (commandes lancées, résultats, mesures), captures d'écran pour tout changement visible du tableau de bord (clair et sombre si le style change).
4. La CI doit être verte. Cinq vérifications bloquent la fusion (`tests (Python 3.10)` à `tests (Python 3.13)` et `package`) ; une autre en échec demande une explication. Les conversations de relecture doivent aussi être marquées comme résolues.
5. Mettez à jour le [guide concerné](#documentation), et `CHANGELOG.md` pour un changement versionné.
6. Liez l'issue (`Closes #12`).

Le mainteneur relit, demande des changements au besoin, puis fusionne. La branche de la PR est supprimée automatiquement après la fusion. Pour la reprendre, recréez-la depuis `main`.

### Liste de vérification de la relecture

- Les chiffres publiés changent-ils ? Si oui, la PR le dit et donne une mesure.
- Le rapport garde-t-il ses champs existants ?
- Le cœur reste-t-il en bibliothèque standard ?
- Les chaînes visibles sont-elles traduites dans `fr.json` et `nl.json` ?
- La page reste-t-elle sans ressource externe ?
- Le guide concerné dit-il encore vrai ?
- Aucune donnée locale (`data/`, `site/`, `config.json`, `.env`, état Terraform) n'est commitée ?

## Signaler un problème

Utilisez les modèles d'issue :

- **Bug** : quelque chose plante ou se comporte mal (CLI, API, tableau de bord, déploiement).
- **Constat douteux** : un chiffre du tableau de bord semble faux (un répéteur marqué en panne alors qu'il fonctionne, un mauvais relais attribué, un score incohérent). Indiquez le nœud (clé publique ou préfixe), l'heure et le lien vers la vue concernée.
- **Idée** : une fonctionnalité ou une amélioration.

Les questions générales sur MeshCore ont plutôt leur place dans la communauté MeshCore. Ici, posez celles qui portent sur l'outil et ses chiffres.

### Étiquettes

| Étiquette | Sens |
|---|---|
| `bug`, `enhancement`, `documentation`, `question` | type de ticket |
| `data` | chiffre ou constat contesté |
| `accessibility` | obstacle pour une personne en situation de handicap |
| `area: ingest` | sources, décodeur, magasin |
| `area: models` | résolution des sauts, vivacité, signal, radio, topologie, couche apprise |
| `area: dashboard` | interface web, traductions, PWA |
| `area: api` | API HTTP, OpenAPI, MCP |
| `area: deploy` | VPS, serveur maison, `deploy.yml`, redirection GitHub Pages |
| `area: wardrive` | wardriving et couverture terrain |
| `good first issue`, `help wanted` | pour les nouveaux venus et les coups de main |

## Publication et déploiement

- L’origine de [BeMeshLink](https://bemeshlink.app) tourne sur un VPS. Cloudflare termine le HTTPS ; PlanetScale (PostgreSQL) et R2 conservent les données. Le serveur maison ne garde que le worker GPU et le BBS. Voir le [guide de déploiement](deploy/vps/README.md).
- Chaque push sur `main` lance `.github/workflows/deploy.yml` : la suite de tests, puis, sur le runner auto-hébergé du VPS, la reconstruction de l’image, le redémarrage de l’origine et un contrôle du site. Si ce contrôle échoue, l’image précédente est remise en service et le workflow reste rouge.
- Un changement de documentation seule redéploie aussi : l'image contient les guides que Merle cherche.
- **Home Assistant** : une nouvelle version de `custom_components/bemeshlink/manifest.json` sur `main` crée une version GitHub, que HACS propose. Elle est indépendante de celle du site.
- **GitHub Pages** publie la redirection vers la carte Belgique lors d’un changement à cette page ou au workflow `pages.yml`.

Ne commitez jamais `data/`, `site/`, `config.json`, `.env`, ni les fichiers `*.tfstate` et `*.tfplan`.

## Langues

| Quoi | Langue |
|---|---|
| code, identifiants, commentaires, docstrings | anglais |
| messages de commit, titres de PR | anglais |
| README, guides (`docs/`, `deploy/*/README.md`), CHANGELOG | français |
| `AGENTS.md` | anglais |
| interface du tableau de bord | anglais dans le code, français via `web/fr.json` (langue par défaut), néerlandais via `web/nl.json` |
| issues et discussions | français ou anglais, au choix |
