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

| Rôle | Sombre | Clair |
| --- | --- | --- |
| Fond | `#090e16` | `#f4f7fb` |
| Rail et scène | `#0c131e` · `#080f1c` | `#e9eff6` · `#eef5ff` |
| Surface | `#101a29` | `#ffffff` |
| Surface secondaire | `#19263a` | `#eaf1fa` |
| Texte | `#eef5ff` | `#102039` |
| Texte secondaire | `#9eafc6` | `#475c75` |
| Séparateur | `#26364b` | `#cbd8e7` |
| Signal (couverture, séries) | `#69caff` | `#006994` |
| Balise (sélection, actions) | `#70bcff` | `#095eab` |

Le bleu clair marque les sélections et les actions. Sur le relief, le cyan souligne la couverture et l’ambre suit les messages. Les états de santé gardent vert, jaune, orange, rose et gris, et la forme des symboles complète la couleur.

Une seule famille, Geologica, est intégrée en base64 dans chaque page. Les grands chiffres et les titres utilisent une graisse légère (240 à 300) avec l’axe de netteté au maximum. Le corps de texte est en 400 avec cet axe à zéro. Les chiffres sont tabulaires. La monospace système reste réservée aux clés et aux empreintes de paquets.

Les rayons suivent la hiérarchie : 10 px pour la scène et les cartes du tableau de bord, 8 px pour les contrôles et 5 px pour les boutons des bascules. Les ombres ne servent qu’aux éléments superposés (menu, fiche, recherche). Les mouvements répondent aux actions : glissement du repère du rail, ouverture de la fiche, dépliage des points à surveiller.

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

À partir de 1 024 px, les vues du tableau de bord se trouvent dans une colonne latérale. En dessous, les onglets Expert défilent horizontalement. En mode Simple sur téléphone, les destinations principales occupent le bas de l’écran. Les indicateurs passent en rangées et le panneau d’état suit la carte à mesure que l’espace se réduit. Les tableaux larges défilent dans leur propre cadre.

L’interface cible un contraste de texte d’au moins 4,5:1 et des cibles principales de 44 px sur téléphone. Le focus est visible au clavier. Les états vides et périmés gardent un libellé explicite. Le réglage de réduction des animations s’applique aux transitions. [Contraste WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [Taille des cibles WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)

Le moteur Python intègre les styles et les scripts à chaque page. Les fonds de carte Leaflet et les données de rapport constituent les visuels de production. Les langues et variantes régionales utilisent les mêmes composants et jetons de couleur.

## Module 3D et transitions

Le moteur Python intègre `web/vendor/atlas.js` dans le tableau de bord. Three.js calcule la rotation de la scène, Canvas 2D dessine les projections et Motion anime les changements de vue. Pour reconstruire le module, exécuter depuis la racine du dépôt dans un environnement avec npm :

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
| Navigation et titre | Repère bleu qui glisse dans le rail, marque en tête du rail et titre à gauche. En mode Simple sur téléphone, les destinations restent accessibles en bas de l’écran. |
| Indicateurs et libellés | Trois mesures réelles dans la bande. La fraîcheur, le périmètre et les actions correspondent à la vue active. |
| Carte et légende | Fond OpenStreetMap avec couche de couverture calculée, états par forme et légende séparée. Le cadrage régional s’adapte à la fenêtre et les touches Entrée et Espace ouvrent le relais sélectionné. |
| Diagnostic | La série de trafic et le détail relais reprennent les couleurs, la grille et les chiffres alignés. Les graphiques exposent aussi leur tableau de valeurs. |
| Référence API et pages de scan | Les routes et le panneau MCP suivent les mêmes surfaces. Les consignes se déplient sur le téléphone. Le formulaire du visualiseur met l’action d’accès au premier plan. |
| Répertoire belge | Les libellés et les couleurs permettent de relier Bruxelles, la Flandre et la Wallonie à leurs entrées dans le répertoire. |

Le contrôle couvre 1 487 × 1 058 px sur ordinateur et 390 × 844 px en émulation mobile. Il vérifie les vues Simple et Expert, les thèmes sombre et clair, les langues, l’absence de débordement horizontal et l’ouverture des fiches, de la recherche et des couches.
