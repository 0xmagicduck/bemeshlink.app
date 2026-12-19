# BeMeshLink

## Étude de marché

Comparaison qualitative des interfaces publiques consultées le 8 décembre 2026. Le parcours de référence part d’un aperçu régional, passe par une zone ou un relais précis et se termine sur une mesure vérifiable. Les critères sont la hiérarchie carte/données, l’accès au détail, la lisibilité des couches et l’adaptation aux petits écrans.

| Référence | Ce que l’interface permet de lire ou de faire | Application à BeMeshLink |
| --- | --- | --- |
| [MeshCore Node Map](https://map.meshcore.io/) | Recherche sur la carte, filtres par type de nœud et panneau de couverture lié à un point. | Conserver la carte dès l’accueil. Relier symbole, état et fiche du relais. Proposer le test de couverture dans la vue cartographique. |
| [Windy](https://www.windy.com/articles/41954) | Les couches changent le phénomène représenté. La prévision ponctuelle s’ouvre depuis un lieu sur la carte. | Associer les couches aux légendes. Placer l’estimation de connexion à côté de la carte et directement sous celle-ci sur téléphone. |
| [Grafana Geomap](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/geomap/) | Les couches servent des lectures différentes du même territoire. Le cadrage peut être lié aux données et les panneaux donnent accès aux détails. | Donner un cadrage régional réinitialisable, hiérarchiser les graphiques et répéter les mêmes conventions d’unités, de filtres et de sélection en mode Expert. |
| [Flightradar24](https://www.flightradar24.com/) | Le produit ouvre sur le suivi cartographique. La recherche et les outils d’analyse restent accessibles depuis ce contexte. | Réserver la plus grande surface de l’accueil à la carte. Maintenir une recherche globale et ouvrir le détail par-dessus la vue en cours. |
| [LightningMaps.org](https://www.lightningmaps.org/) | L’accès direct aux vues régionales et aux statistiques facilite la lecture d’un phénomène local. | Donner à chaque réseau une adresse durable et relier les tableaux de bord au répertoire belge. |

## Direction visuelle

BeMeshLink est un instrument de veille radio, vu de nuit. L’accueil répond dans l’ordre à trois questions : le réseau fonctionne-t-il, où puis-je me connecter et qu’est-ce qui mérite une vérification ? La phrase d’état, le relief radio et la bande de trois chiffres organisent cette lecture.

Le relief est l’élément mémorable de l’interface ; le reste reste sobre. Il reprend la grille de couverture du rapport. Chaque ligne de la grille devient une crête dont la hauteur est la probabilité qu’un portable dans la rue atteigne le réseau. Les seuils de 20, 50 et 80 % de la carte éclaircissent la ligne. Les répéteurs se dressent en mâts dont le symbole reprend la forme et la couleur d’état de la carte. Les liens actifs forment des arcs. Des impulsions ambre parcourent les liens, choisis selon leur nombre de paquets, à un rythme tiré des relais de la dernière heure. Un répéteur en panne clignote lentement : c’est la seule animation continue destinée à attirer l’œil. On peut figer le mouvement, changer le zoom et restaurer le cadrage initial. La préférence système de réduction des animations désactive aussi les transitions de vue. À l’échelle du pays, le relief prend la silhouette de la Belgique : seules les crêtes à l’intérieur des frontières sont tracées, les limites des provinces s’y posent, une échelle remplace les cercles de distance et seuls les liens les plus chargés restent dessinés. Sous la phrase d’état, une ligne par région donne les répéteurs en service, la longueur de la barre suivant la part du réseau qu’elle porte.

L'identité « Chirp » (2.61) vient de la radio elle-même. Sur un spectrogramme, un symbole LoRa est une diagonale montante qui reboucle en haut de la bande : c'est le logo. Une trame entière (préambule, synchronisation, puis les octets du nom) forme la bande sous la marque. C'est le seul élément décoratif, et il se lit comme un vrai signal.

| Rôle | Clair | Sombre |
| --- | --- | --- |
| Zinc (fond) · plaque | `#e3e7e9` · `#d3d9dc` | `#16191b` · `#22272a` |
| Encre · secondaire | `#000000` · `#3d464c` | `#f3f5f5` · `#b1bbc0` |
| Filets | `#bfc7cc` · `#76818a` | `#30373b` · `#6f7a81` |
| Vert (en service, couverture) | `#006b4f` | `#4fd1a5` |
| Brun (incertain) | `#8f4700` | `#f0a35e` |
| Bleu (observateurs) | `#1c57a5` | `#82b4f2` |
| Rouge (panne, ponts) | `#c20f2b` | `#ff6b7a` |
| Jaune de marque · dalle noire | `#fdda24` · `#000000` | identiques |

Le jaune est un aplat : il porte du texte noir (bouton principal) ou se pose sur la dalle noire (repère de la vue ouverte, trame). Il ne sert jamais de couleur de texte ni d'aplat sur le zinc, où il ne se lit pas. Le rouge n'apparaît que pour ce qui est en panne. La forme des symboles double toujours la couleur.

Une seule famille, Archivo, est intégrée en base64 sous le nom « Chirp ». Sa largeur variable remplace une seconde police : élargie (125 %, graisse 800) pour le nom du lieu et la marque, semi-élargie (112 %, 700) pour les titres, normale pour la lecture. Les chiffres sont tabulaires. B612 Mono (« Chirp Key ») reste réservée aux clés publiques et au code.

Un bandeau noir porte la marque, la recherche, la fraîcheur des données et les outils. À partir de 1 024 px, une colonne latérale liste les vues ; en Expert elle les range en quatre familles (Réseau, Trafic, Modèles, Données) et un repère jaune glisse jusqu'à la vue ouverte. L'accueil pose un cartouche sur la carte (état, « À surveiller », actions) et une bande de chiffres à son pied.

Les rayons sont de 4 px partout et il n'y a pas d'ombre : les plaques tiennent par un filet d'encre. Les mouvements répondent aux actions du lecteur ou portent une donnée.

## Parcours et composants

| Surface | Composition et interaction |
| --- | --- |
| Accueil simple | Trois indicateurs existants dans une bande unique. Carte et état général sont alignés sur une même grille, avec une légende commune sous les deux panneaux. Les problèmes s’ouvrent en accordéon et peuvent mener à un relais. |
| Carte et planificateur | La carte est prioritaire. Les filtres et la légende la bordent. Le résultat ponctuel ou le site proposé apparaît dans l’inspecteur. Les cartes des paquets, des préfixes et des mesures reprennent les mêmes contrôles. |
| Répéteurs et recherche | Regroupement par état en mode Simple et tableau filtrable en mode Expert. La recherche globale et les marqueurs ouvrent la même fiche avec historique, liens et détails techniques. |
| Diagnostic Expert | Vue d’ensemble, paquets, trafic, radio, planificateur, mesures, observateurs et qualité partagent en-têtes, graphiques et tableaux. Les nombres et unités réels du rapport alimentent l’affichage. |
| Rejoindre, aide, méthode | Étapes et préréglages pour configurer une radio. Glossaire et méthode en colonnes de lecture confortables, avec accès aux termes depuis les mesures. |
| Répertoire belge | Carte administrative et liste régionale synchronisées. Le tableau national est l’action principale. Français, néerlandais et anglais sont disponibles. |
| API et MCP | Référence des routes avec paramètres dépliables. Connexion MCP accessible à côté de la référence sur grand écran et par lien direct sur téléphone. |
| Scan de rue | Consentement avec des détails dépliables, puis prise de vue, compteur de session et suivi d’envoi. Le visualiseur privé associe la liste des parcours à la carte et ouvre les mesures de la capture. |

À partir de 1 024 px, les vues du tableau de bord se trouvent dans la colonne latérale. En dessous, les vues Expert défilent horizontalement dans une bande qui garde la vue ouverte visible. En mode Simple sur téléphone, les destinations principales occupent le bas de l’écran. Les indicateurs passent en rangées et le panneau d’état suit la carte à mesure que l’espace se réduit. Les tableaux larges défilent dans leur propre cadre.

L’interface cible un contraste de texte d’au moins 4,5:1 et des cibles principales de 44 px sur téléphone. Le focus est visible au clavier. Les états vides et périmés gardent un libellé explicite. Le réglage de réduction des animations s’applique aux transitions. [Contraste WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [Taille des cibles WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)

Le moteur Python remplit la page compilée (`meshinsight/web/app/index.html`) avec le rapport, les traductions et les polices. Les fonds de carte vectoriels MapLibre et les données du rapport constituent les visuels de production. Les langues utilisent les mêmes composants et jetons de couleur.

## Système de composants (React, 2.69)

Le tableau de bord est une application React 19 compilée par Vite en une seule page. Les règles ci-dessus restent la référence ; voici où elles vivent dans `frontend/src/` :

| Élément | Où | Règle |
| --- | --- | --- |
| Jetons | `design/tokens.css` | Les couleurs de `web/theme.css` exposées à Tailwind 4 (`@theme`). Aucune teinte hors du tableau ci-dessus ; six tailles de texte (libellé, corps, accroche, titre, affichage, lieu). |
| Composants de base | `design/ui/` | Primitives Radix (feuille, info-bulle, popover, accordéon, bascules) restylées : rayon 4 px, filet d'encre, pas d'ombre. |
| États | `design/StatusMark.tsx` | La forme double la couleur, comme sur la carte. |
| Chiffres | `design/Figure.tsx` | Chiffres tabulaires ; ils glissent vers la nouvelle valeur quand le direct apporte un rapport, jamais au premier affichage. |
| Tableaux | `design/DataTable.tsx` | TanStack Table et Virtual : tri au clavier, en-tête collant, longues listes virtualisées dans leur propre cadre. |
| Graphiques | `design/charts/` | visx, grille et axes des jetons ; la marge gauche suit la largeur des libellés et chaque graphique expose son tableau de valeurs. |
| Termes | `design/Term.tsx`, `Tip.tsx` | Le glossaire s'ouvre depuis le mot mesuré et annonce s'il est ouvert. |
| Mouvement | `design/motion.ts` | Durées 120, 200 et 320 ms, ressorts amortis sans rebond. La feuille d'une vue glisse sur la carte qui reste en place ; la fiche d'un relais s'ouvre depuis sa ligne. Avec la réduction des animations, tout est au repos. |
| Carte et relief | `lib/engines/` | MapLibre, minicarte et relief en JavaScript sans React, enveloppés par un composant ; ils s'arrêtent proprement quand la vue se ferme. |

Une vue tient dans `views/<vue>/` et se compose de ces pièces ; une couleur, une ombre ou une durée qui n'existe pas dans les jetons n'a pas sa place dans une vue.

## Module 3D et transitions

Le moteur Python intègre `web/vendor/atlas.js` dans le tableau de bord, où le relief de l'accueil (`lib/engines/relief.js`) l'utilise : Three.js calcule la rotation de la scène et Canvas 2D dessine les projections. Les transitions des vues React passent par `motion/react`, compilé avec l'application. Pour reconstruire le module, exécuter depuis la racine du dépôt dans un environnement avec npm :

```sh
vendor="$PWD/meshinsight/web/vendor"
(
  set -e
  cd "$(mktemp -d)"
  npm install --ignore-scripts three@0.180.0 motion@12.43.0 esbuild@0.28.2
  cat > atlas.js <<'JS'
export { Matrix4 } from "three/src/math/Matrix4.js"; export { Vector3 } from "three/src/math/Vector3.js";
export { animate } from "motion/mini";
JS
  node_modules/.bin/esbuild atlas.js --bundle --minify --format=iife --global-name=Atlas --outfile="$vendor/atlas.js"
  cat node_modules/three/LICENSE node_modules/{motion,framer-motion,motion-dom,motion-utils}/LICENSE.md > "$vendor/atlas-LICENSE.txt"
)
```

## Vérification visuelle

Les maquettes générées servent de référence pour la composition et la hiérarchie. Les captures Chromium utilisent le rapport public de Bruxelles. La session du scan et le visualiseur utilisent des données de test.

| Élément comparé | Décision validée dans le navigateur |
| --- | --- |
| Navigation et titre | Repère jaune qui glisse dans la colonne latérale, marque dans le bandeau noir et titre à gauche. En mode Simple sur téléphone, les destinations restent accessibles en bas de l’écran. |
| Indicateurs et libellés | Trois mesures réelles dans la bande. La fraîcheur, le périmètre et les actions correspondent à la vue active. |
| Carte et légende | Fond vectoriel MapLibre avec couche de couverture calculée, états par forme et légende séparée. Le cadrage régional s’adapte à la fenêtre et les touches Entrée et Espace ouvrent le relais sélectionné. |
| Diagnostic | La série de trafic et le détail relais reprennent les couleurs, la grille et les chiffres alignés. Les graphiques exposent aussi leur tableau de valeurs. |
| Référence API et pages de scan | Les routes et le panneau MCP suivent les mêmes surfaces. Les consignes se déplient sur le téléphone. Le formulaire du visualiseur met l’action d’accès au premier plan. |
| Répertoire belge | Les libellés et les couleurs permettent de relier Bruxelles, la Flandre et la Wallonie à leurs entrées dans le répertoire. |

Le contrôle couvre 1 440 px sur ordinateur et 390 × 844 px en émulation mobile (captures `docs/screenshots/react-*`). Il vérifie les vues Simple et Expert, les thèmes sombre et clair, les langues, l’absence de débordement horizontal et l’ouverture des fiches, de la recherche et des couches.
