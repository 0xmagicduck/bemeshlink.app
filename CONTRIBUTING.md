# Contribuer à BeMeshLink

Merci de votre intérêt pour `meshinsight`. Ce guide réunit tout ce qu'il faut pour proposer une correction, une fonctionnalité ou un signalement. Il précise aussi les conventions du dépôt, pour que chacun s'y retrouve.

> **English speakers**: issues and pull requests in English are welcome. Code, commit messages and code comments are written in English. The user-facing documentation (README, this guide) is in French.

## Sommaire

1. [Avant de commencer](#avant-de-commencer)
2. [Mettre en place l'environnement](#mettre-en-place-lenvironnement)
3. [Où se trouve quoi](#où-se-trouve-quoi)
4. [Conventions de code](#conventions-de-code)
5. [Tests](#tests)
6. [Branches, commits et versions](#branches-commits-et-versions)
7. [Pull requests](#pull-requests)
8. [Signaler un problème](#signaler-un-problème)
9. [Publication et déploiement](#publication-et-déploiement)
10. [Langues](#langues)

## Avant de commencer

- **Petite correction** (faute, bug évident, test manquant) : ouvrez directement une pull request.
- **Changement de modèle, de score ou de format du rapport** : ouvrez d'abord une issue. Ces changements modifient les chiffres publiés et l'historique accumulé (voir [Versions](#versions)), il vaut donc mieux en discuter avant d'écrire le code.
- **Faille de sécurité** : ne l'ouvrez pas en public. Suivez [SECURITY.md](SECURITY.md).

En participant, vous acceptez le [code de conduite](CODE_OF_CONDUCT.md). Toute contribution est publiée sous la [licence MIT](LICENSE) du projet.

## Mettre en place l'environnement

Python 3.10 ou plus récent suffit. Le cœur n'utilise que la bibliothèque standard : il n'y a ni étape de compilation ni dépendance à installer.

```bash
git clone https://github.com/0xmagicduck/bemeshlink.app.git
cd bemeshlink.app
python3 scripts/run_tests.py                     # la suite complète doit passer
python3 -m meshinsight run --out site            # collecte + analyse → site/index.html
python3 -m http.server -d site 8000              # http://localhost:8000 (la carte exige http)
```

Options facultatives, à n'installer que si vous touchez au code concerné :

| Extra | Commande | Sert à |
|---|---|---|
| `mqtt` | `pip install -e '.[mqtt]'` | source MQTT `meshcoretomqtt` |
| `companion` | `pip install -e '.[companion]'` | radio compagnon comme observateur |
| `push` | `pip install -e '.[push]'` | notifications Web Push du serveur |

Les autres extras (`fast`, `gpu`, `radio-fast`, `remote`, `postgres`) sont déclarés dans `pyproject.toml`.

**Node.js** est facultatif : `tests/test_wardrive_live.py` l'utilise pour exécuter le client de wardriving du navigateur et se met en pause (`skipped`) sans lui. Installez-le si vous modifiez `frontend/src/lib/logic/wardrive-live.js`.

Configuration locale : copiez `config.example.json` vers `config.json` (ignoré par git) et passez-le **avant** la sous-commande :

```bash
python3 -m meshinsight --config config.json --db data/mesh.db analyze --out site
```

Pour rejouer un magasin existant sans collecter, `analyze` suffit. `status` affiche l'état de la base.

## Où se trouve quoi

La chaîne de traitement est **sources → magasin → analyseur → rapport → rendus**. [`docs/architecture.md`](docs/architecture.md) décrit chaque module.

| Vous voulez… | Regardez |
|---|---|
| ajouter ou corriger une source de paquets | `meshinsight/sources/`, `decoder.py`, `store.py` |
| changer un modèle (vivacité, signal, radio, topologie…) | le module dédié (`resolve.py`, `signal.py`, `radio.py`, `graph.py`…) puis `analysis.py` qui assemble le rapport |
| modifier le tableau de bord | `frontend/src/` (React), `meshinsight/web/fr.json` et `nl.json`, puis `render.py` qui remplit la page compilée `meshinsight/web/app/index.html` |
| modifier l'API ou le MCP | `meshinsight/api.py`, `meshinsight/mcp.py` |
| ajouter une sous-commande | `meshinsight/cli.py` |
| toucher au calcul communautaire | `meshinsight/compute/`, `deploy/compute/` |
| toucher au BBS MeshCore | `bbs/`, `deploy/bbs/` (service séparé de `meshinsight`) |
| toucher à la production | `deploy/vps/` et `deploy/home/` (voir leurs README) |
| comprendre un choix de modélisation | le [README](README.md) et [`docs/audit-brumeshhealth.md`](docs/audit-brumeshhealth.md) |

**Agents de code** (Claude Code, Codex, Copilot…) : leurs consignes sont dans [`AGENTS.md`](AGENTS.md), que `CLAUDE.md` se contente d'importer. Modifiez `AGENTS.md` seulement.

## Conventions de code

### Python

- Quatre espaces, `snake_case` pour les fonctions, variables et modules, `PascalCase` pour les classes.
- `from __future__ import annotations` en tête des modules, annotations de type sur les signatures publiques.
- **Bibliothèque standard uniquement dans le cœur.** Une dépendance tierce n'est acceptable que derrière un extra facultatif (`[project.optional-dependencies]` dans `pyproject.toml`), importée paresseusement, avec un repli en Python pur. La CI et les tests tournent sans aucun extra.
- Chaque module commence par une docstring qui dit ce qu'il calcule et d'où viennent ses données.
- Les commentaires expliquent le *pourquoi* (hypothèse physique, biais corrigé, cas limite), pas le *quoi*.
- Les dates sont des secondes Unix (UTC) partout : magasin, rapport, API.
- Le rapport (`report.json`) est un contrat public : l'API, le MCP, le tableau de bord et les instances régionales le lisent. Ajouter un champ est sans risque. Renommer ou supprimer un champ exige d'adapter tous les lecteurs et d'en parler dans la PR.
- Aucun calcul ne doit dépendre de l'heure murale de la machine : l'analyseur reçoit `now`, ce qui permet de rejouer un magasin hors ligne.

### Tableau de bord (React, TypeScript, Tailwind)

- React 19, TypeScript strict, Tailwind CSS 4, deux espaces, `camelCase`. `frontend/src/app/` contient la coquille, le routeur et le registre des vues, `design/` les jetons et composants partagés, `views/<vue>/` une vue par dossier, `lib/` les données, `tr()` et les moteurs de carte. [`docs/architecture.md`](docs/architecture.md#le-tableau-de-bord) explique comment ajouter une vue.
- `frontend/src/lib/logic/` reste en **JavaScript pur** (ni JSX, ni TypeScript, ni React ; types JSDoc permis) : les tests Python exécutent ces modules sous Node via `tests/js/*.mjs`.
- Node.js 22 est nécessaire pour modifier le tableau de bord : `npm --prefix frontend ci` une fois, puis `npm --prefix frontend test` (Vitest), `npm --prefix frontend run build` et `npm --prefix frontend run size`. Versionnez les fichiers recompilés, `meshinsight/web/app/` (la page et le script de la carte en 3D), `meshinsight/web/channels.js` et `meshinsight/web/model.js`, avec les sources : la CI échoue s'ils diffèrent d'une compilation fraîche. Le poids de la page reste sous 350 Ko gzip.
- La page ne dépend d'**aucun tiers** : CSS et rapport intégrés au HTML ; l'application avec ses traductions, les polices et les deux grandes grilles (`render.py: PARTS`) dans `vendor/` à côté d'elle, nommées d'après leur contenu et chargées comme scripts classiques, pour que la page s'ouvre aussi depuis un fichier et hors ligne ; MapLibre et PMTiles aussi dans `vendor/`. Aucune ressource externe, à part les tuiles de carte. Rien qui nomme un nœud ne va dans un fichier de `vendor/` : ils restent un an en cache.
- Toute chaîne visible passe par `tr(...)` et ses traductions française et néerlandaise vont dans `web/fr.json` et `web/nl.json`. `tests/test_i18n.py` échoue si une chaîne n'a pas de traduction, si `fr.json` contient une clé morte ou si `nl.json` n'a pas exactement les mêmes clés.
- La page doit fonctionner en thème clair et sombre, sur mobile et au clavier.

### Fichiers

`.editorconfig` fixe l'indentation, l'encodage (UTF-8) et les fins de ligne (LF). La plupart des éditeurs l'appliquent automatiquement.

`ruff check` signale les imports inutilisés et les noms non définis (règles pyflakes seulement, configurées dans `pyproject.toml`). Lancez-le avec `uvx ruff check` ou `pipx run ruff check` ; la CI le fait aussi. Il n'y a pas de formateur : ne reformatez pas le code que vous ne modifiez pas.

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
- La CI exécute la suite sur Python 3.10 à 3.13 pour chaque pull request. Le workflow `deploy.yml` la relance sur `main` avant le déploiement.

## Branches, commits et versions

### Branches

Chaque push sur `main` déploie la production sur le serveur maison (`.github/workflows/deploy.yml`). La branche est **protégée** : on n'y pousse pas directement, tout passe par une pull request dont la CI est verte, et ni l'historique réécrit (`push --force`) ni la suppression ne sont acceptés. Travaillez sur une branche nommée `<domaine>/<sujet-court>`, en minuscules et avec des tirets :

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
4. La CI doit être verte : les cinq vérifications (`tests (Python 3.10)` à `tests (Python 3.13)` et `package`) sont obligatoires pour fusionner.
5. Mettez à jour la documentation concernée : README pour un comportement visible, `deploy/vps/README.md` pour la production, `CHANGELOG.md` pour un changement versionné.
6. Liez l'issue (`Closes #12`).

Le mainteneur relit, demande des changements au besoin, puis fusionne. La branche de la PR est supprimée automatiquement après la fusion. Pour la reprendre, recréez-la depuis `main`.

### Liste de vérification de la relecture

- Les chiffres publiés changent-ils ? Si oui, la PR le dit et donne une mesure.
- Le rapport garde-t-il ses champs existants ?
- Le cœur reste-t-il en bibliothèque standard ?
- Les chaînes visibles sont-elles traduites dans `fr.json` et `nl.json` ?
- La page reste-t-elle sans ressource externe ?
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
| `area: ingest` | sources, décodeur, magasin |
| `area: models` | résolution des sauts, vivacité, signal, radio, topologie, couche apprise |
| `area: dashboard` | interface web, traductions, PWA |
| `area: api` | API HTTP, OpenAPI, MCP |
| `area: deploy` | serveur maison, `deploy.yml`, redirection GitHub Pages |
| `area: wardrive` | wardriving et couverture terrain |
| `good first issue`, `help wanted` | pour les nouveaux venus et les coups de main |

## Publication et déploiement

- L’origine de [BeMeshLink](https://bemeshlink.app) tourne sur un VPS. Cloudflare termine le HTTPS ; PlanetScale (PostgreSQL) et R2 conservent les données. Voir le [guide de déploiement](deploy/vps/README.md).
- Chaque push sur `main` lance `.github/workflows/deploy.yml` : la suite de tests, puis la reconstruction de l’image et le redémarrage de l’origine sur le runner auto-hébergé du serveur maison, suivis d’un contrôle du site.
- **GitHub Pages** publie la redirection vers la carte Belgique lors d’un changement à cette page ou au workflow `pages.yml`.

Ne commitez jamais `data/`, `site/`, `config.json`, `.env`, ni les fichiers `*.tfstate` et `*.tfplan`.

## Langues

| Quoi | Langue |
|---|---|
| code, identifiants, commentaires, docstrings | anglais |
| messages de commit, titres de PR | anglais |
| README, guides, CHANGELOG | français |
| interface du tableau de bord | anglais dans le code, français via `web/fr.json` (langue par défaut), néerlandais via `web/nl.json` |
| issues et discussions | français ou anglais, au choix |
