# Refonte du tableau de bord en React

Date : 2026-12-19 · Branche : `frontend/react-rewrite` (renommée depuis `t3/refonte-frontend-moderne`)

## Intention

Le tableau de bord (`meshinsight/web/index.html` et `web/js/*.js`) est écrit en JavaScript sans framework : 36 modules concaténés (370 Ko), un `style.css` de 900 lignes, rendus par `render.py`. L'auteur veut changer d'architecture : un vrai framework de composants, un vrai système de design et des animations, avec un niveau de finition « digne des meilleurs designers », **sans aspect généré par IA**. La nouvelle version remplace directement la page principale, sans phase `/beta`.

## Objectifs

- Réécrire **toute** la page principale (FR, NL, EN) en React, à parité fonctionnelle avec la version actuelle : les 14 vues (`overview`/accueil, `map`, `repeaters`, `join`, `heard`, `help`, `regions`, et en Expert `radio`, `planner`, `wardrive`, `traffic`, `validation`, `observers`, `quality`, `packets`), la fiche d'un relais (`#node=`), la recherche, les modes Simple et Expert, le relief, l'atlas MapLibre, la PWA hors ligne et les mises à jour en direct (`87-live.js`).
- Garder les URL actuelles (`#vue?clé=valeur`, `#node=<clé>`, anciens ancres `#signal`, `#method`…) : des liens circulent déjà.
- Un système de design explicite (jetons, composants, échelle typographique, mouvement), documenté dans `DESIGN.md`.
- Des animations qui servent la lecture : transitions entre vues, ouverture de la fiche par-dessus la vue en cours, éléments partagés (un marqueur de carte qui devient l'en-tête de la fiche), chiffres qui s'animent quand ils changent, panneaux qui se déplient.

## Non-objectifs

- Les pages secondaires (`api`, `scan`, `scan-viewer`, `feedback`, `community`, `compute-admin`, `belgium`, `method`) ne changent pas dans ce chantier. Elles pourront suivre avec la même pile.
- Aucun changement de `report.json`, de l'API, du MCP ni de l'analyse Python.
- Pas de rendu serveur (SSR) ni de framework de site (Next, Remix).

## Anti-objectifs : ce qui ferait échouer la refonte même si elle fonctionne

Le rendu « AI slop » est un échec. Il est interdit :

- l'apparence shadcn par défaut laissée telle quelle (zinc, `rounded-xl`, ombres douces, `Card` partout) ;
- dégradés violets ou bleu-violet, verre dépoli (glassmorphism), halos lumineux décoratifs ;
- grilles « bento » sans raison de données ; cartes à icône + titre + phrase en série ;
- apparitions en fondu au défilement sur chaque bloc, parallaxe, animations en boucle décoratives ;
- emojis comme icônes, illustrations génériques, textes marketing (« Découvrez », « puissant », « fluide ») ;
- un chiffre ou un état inventé : tout ce qui est affiché vient du rapport.

Le test : posée à côté de Flightradar24, Windy ou Linear, la page doit sembler faite pour **ce** réseau radio, pas sortie d'un modèle.

## Contraintes

- **Page autonome et hors ligne.** Le résultat reste **un seul fichier HTML** par langue, avec CSS, JS, polices et données intégrées. MapLibre reste chargé depuis `vendor/` comme aujourd'hui (build CSP, worker en fichier).
- **Politique de sécurité de production** : `script-src 'self' 'unsafe-inline'`, `style-src 'unsafe-inline'`, `font-src data:`, `worker-src 'self'`. Pas de feuille de style externe, polices en base64, pas de `blob:` pour les workers.
- **Aucune dépendance Node à l'installation ou en CI Python.** Le paquet Python et les cinq vérifications obligatoires (`tests (Python 3.10)` à `3.13`, `package`) tournent sans Node. Le résultat compilé est donc **versionné** dans le paquet.
- **Traductions** : `web/fr.json` et `web/nl.json` restent la source, avec la même règle (`tr("…")` en anglais, mêmes clés FR/NL, pas de clé morte). `tests/test_i18n.py` est adapté pour lire les sources TypeScript.
- **Accessibilité** : contraste ≥ 4,5:1, cibles de 44 px sur téléphone, focus visible, `prefers-reduced-motion` respecté (toutes les animations au repos, rien de caché).
- **Poids** : la page actuelle fait environ 1,5 Mo dont l'essentiel en données ; son JS pèse 125 Ko gzip. Budget de l'application : **≤ 250 Ko gzip pour le JS et le CSS compilés**, hors polices base64, données, `atlas.js` et MapLibre. La tâche CI `frontend` avertit au-delà, sans échouer.
- `main` déploie la production : la refonte arrive en **une seule pull request**, à parité, jamais à moitié.
- **Gel** (décision de l'auteur) : pendant le chantier, aucune fonctionnalité n'est ajoutée à l'ancien front (`web/js/`, `web/index.html`, `web/style.css`) sur `main`. Seules les corrections urgentes y passent, et elles sont reportées dans la nouvelle version.

## Approches envisagées

| Approche | Pour | Contre |
| --- | --- | --- |
| **A. React 19 + Tailwind CSS 4 + shadcn/ui (Radix) + Motion** — retenue par l'auteur | Écosystème de référence des interfaces actuelles ; composants accessibles et modifiables ; Motion pour les transitions et éléments partagés | Plus lourd (≈150–200 Ko compressés) |
| B. Svelte 5 + Tailwind 4 + bits-ui | 2 à 3 fois plus léger, transitions natives | Écosystème plus petit |
| C. Garder le JS sans framework et ajouter des bibliothèques (GSAP…) | Pas de changement d'architecture | Rejetée : l'auteur veut un vrai framework |

Migration : l'auteur a choisi le remplacement direct de la page principale plutôt qu'une version `/beta` en parallèle. Le travail se fait sur la branche jusqu'à parité complète.

## Pile retenue

| Rôle | Choix |
| --- | --- |
| Langage | TypeScript strict |
| Build | Vite 7, `vite-plugin-singlefile` (un seul HTML, JS et CSS en ligne) |
| UI | React 19 |
| Style | Tailwind CSS 4 (`@theme` alimenté par les jetons Chirp) |
| Composants | shadcn/ui copiés dans le dépôt puis **restylés** (primitives Radix : Dialog, Sheet, Tabs, Popover, Tooltip, Accordion, ToggleGroup, ScrollArea) |
| Recherche | `cmdk` (palette de commande, ⌘K et `/`) |
| Animation | Motion (`motion/react`) : `AnimatePresence`, `layoutId`, ressorts |
| Carte | MapLibre GL existant (`vendor/`), enveloppé dans un composant maison (pas de `react-map-gl`, pour garder le build CSP chargé depuis `vendor/`). Les cartes encore en Leaflet aujourd'hui (`20-map`, préfixes, planificateur, wardriving, paquets) passent sur MapLibre avec les mêmes couches, et Leaflet n'est plus chargé sur la page principale |
| Graphiques | visx (rendu SVG contrôlé, aucun style par défaut à défaire) |
| Tableaux | TanStack Table (tri, filtres, colonnes) avec virtualisation TanStack Virtual pour les longues listes (paquets, répéteurs) |
| Icônes | lucide-react, plus les symboles d'état existants (la forme double la couleur) |
| Tests front | Vitest pour la logique portée (modèles, calculs) |

## Organisation

```
frontend/                  application (package.json, vite.config.ts, tsconfig, src/)
  src/app/                 coquille, routeur hash, modes Simple/Expert
  src/design/              jetons, composants restylés, mouvement
  src/views/<vue>/         une vue par dossier
  src/lib/                 données, tr(), calculs portés de 00-core / 30-models
  src/lib/logic/           calculs sans framework, en JS pur chargeable par Node :
                           modèles (30-models), direct (87-live), « suis-je entendu » (54-heard),
                           surveillance PWA (86-pwa), client radio (65-wardrive-live)
meshinsight/web/app/       résultat compilé versionné : index.html (gabarit à jetons __X__)
```

`render.py: render()` lit `web/app/index.html` au lieu de `web/index.html` + `bundle_js()` et garde la substitution `__DATA__`, `__TRANSLATIONS__`, `__TITLE__`… en une passe. `bundle_js`, `web/js/`, `web/index.html` et `web/style.css` sont supprimés à la bascule (les pages secondaires gardent `theme.css`/`theme.js`). `pyproject.toml` ajoute `web/app/*` aux données du paquet.

Les tests Python qui exécutent aujourd'hui ces calculs sous Node (`test_clutter`, `test_coverage`, `test_prefixes`, `test_planner`, `test_live`, `test_watch`, `test_wardrive_live`) pointent vers `frontend/src/lib/logic/` : la parité Python/JS reste gardée par les vérifications obligatoires. Les composants React importent ces modules ; ils ne contiennent ni JSX ni TypeScript.

Une tâche CI **non obligatoire** `frontend` installe Node, compile et échoue si `web/app/index.html` diffère du fichier versionné (le compilé ne doit jamais dériver des sources), puis lance Vitest et la vérification de poids.

## Direction visuelle

Les fondations de l'identité Chirp (2.61) restent : c'est la marque publique, récente, et elle évite le look générique. La refonte la pousse plus loin au lieu de la remplacer.

- **Palette** : zinc, encre, vert/brun/bleu/rouge d'état, jaune de marque en aplat sur dalle noire (tableau de `DESIGN.md`), clair et sombre. Aucune autre teinte.
- **Typographie** : Archivo variable (élargie pour le lieu et la marque, semi-élargie pour les titres), chiffres tabulaires, B612 Mono pour les clés. Une échelle de 6 tailles maximum.
- **Surfaces** : rayon 4 px, filets d'encre, pas d'ombre portée. La carte reste le fond de l'accueil, les instruments flottent dessus ; les vues Expert sont des « feuilles » posées sur la carte.
- **Mouvement** (durées 120–320 ms, ressorts amortis, jamais de rebond) :
  - changement de vue : la feuille glisse et la carte reste en place ;
  - fiche d'un relais : s'ouvre depuis sa ligne (`layoutId`) ou depuis son marqueur. Les marqueurs étant dessinés en WebGL, un repère DOM placé à la position projetée du marqueur sert de point de départ à l'animation. Elle se ferme par Retour ;
  - chiffres : interpolation à la mise à jour en direct, pas à l'affichage initial ;
  - relief et impulsions sur les liens : conservés, seule animation continue avec le clignotement d'un répéteur en panne, avec bouton pause ;
  - réduction des animations : tout au repos.
- **Densité** : mode Simple aéré et lisible ; mode Expert dense comme un instrument (tableaux serrés, petits graphiques alignés).

## Ordre de portage

1. Socle : projet Vite, jetons, composants restylés, `tr()`, routeur hash compatible, coquille (bandeau, navigation latérale ≥ 1024 px, barre basse sur téléphone en Simple), modes, thèmes, intégration `render.py`, tests i18n adaptés.
2. Accueil et carte : atlas MapLibre, relief, phrase d'état, bande de chiffres, « À surveiller ».
3. Répéteurs, fiche d'un relais, recherche.
4. Vues Simple restantes : rejoindre, suis-je entendu, aide et méthode, portée, préfixes, régions.
5. Vues Expert : vue d'ensemble, radio et signal, planificateur, wardriving (et client en direct), trafic, observateurs, qualité et validation, paquets.
6. PWA, mises à jour en direct, premier affichage (`_home_first_paint`), suppression de l'ancien code, documentation (`DESIGN.md`, `docs/architecture.md`, `AGENTS.md`, `CONTRIBUTING.md`), version 2.69.0 et `CHANGELOG.md`.

**Point de validation visuelle** : après les étapes 1 et 2, une pull request en brouillon montre la coquille et l'accueil (captures claires et sombres, 1440 et 390 px). L'auteur valide la direction avant le portage des autres vues.

Chaque étape se vérifie dans un navigateur, en clair et en sombre, à 1440, 1024, 768 et 390 px, contre la version actuelle.

## Laissé au constructeur

- Le découpage exact des composants et des hooks.
- Le choix entre état local et contexte React pour les filtres, tant que l'URL reste la source de vérité.
- Le portage ligne à ligne des calculs (`30-models.js`, `10-charts.js`) : les nombres affichés doivent rester identiques à la version actuelle sur le même rapport.

## Décisions prises par l'assistant, à vérifier

- Garder l'identité Chirp comme base visuelle (plutôt qu'une nouvelle identité).
- Résultat compilé versionné dans le paquet, plutôt qu'un build Node dans l'image Docker.
- visx pour les graphiques, MapLibre sans `react-map-gl`, Leaflet retiré de la page principale.
- Version 2.69.0 (fonctionnalité, pas de changement de `schema_version`).
- Calculs gardés en JS pur dans `src/lib/logic/` pour que les tests Node obligatoires continuent de vérifier la parité avec Python.
- Budget de poids compté sur le JS et le CSS compilés seulement, en avertissement.
- Animation marqueur → fiche approchée par un repère DOM, pas de marqueurs DOM pour tous les répéteurs.
- Point de validation visuelle après la coquille et l'accueil.
