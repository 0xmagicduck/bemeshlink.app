# Le design de BeMeshLink

Ce document fixe l’apparence, les mots et le comportement des interfaces de BeMeshLink : le tableau de bord, les pages à côté, la carte en 3D et l’assistant Merle. Il s’adresse à qui ajoute ou modifie une vue. Le contenu de chaque vue, lui, est décrit dans [docs/tableau-de-bord.md](docs/tableau-de-bord.md), et les règles de code dans [AGENTS.md](AGENTS.md).

**Avant de toucher à une vue**, les règles qui décident de presque tout :

1. **Une couleur n’a qu’un sens.** Vert, ambre, orange et rouge disent un état (le vert, aussi, une couverture ou une zone saine), et une [forme](#couleurs) double toujours celle d’un état.
2. **Le jaune de la marque est un aplat** sous du texte noir ou sur la dalle noire, jamais une couleur de texte.
3. **Ce qui parle du réseau porte une donnée.** Un décor ne ressemble jamais à une mesure, et ce qui n’est pas mesuré se dit « non mesuré ».
4. **La réponse d’abord, en une phrase**, puis le détail.
5. **Les jetons suffisent.** Une couleur, une ombre ou une durée absente de `design/tokens.css` n’a pas sa place dans une vue ; un rayon fait 4 px et il n’y a pas d’ombre.
6. **Un mot par chose**, celui du [tableau des mots](#mots), dans les trois langues.
7. **Tout se lit au clavier, sans couleur et sans mouvement** ([accessibilité](#accessibilité)).

## Direction visuelle

BeMeshLink est un instrument de veille radio, vu de nuit. L’accueil répond dans l’ordre à trois questions : le réseau va-t-il bien, qu’est-ce qui est tombé, où et depuis quand, et quand cela a-t-il mal été cette semaine ? La phrase d’état, la carte et la bande des sept jours organisent cette lecture.

### La carte en 3D

La carte en 3D est l’élément mémorable de l’interface ; le reste reste sobre. C’est la même carte que le plan, qui se soulève et s’incline en 1,1 s : même cadrage, mêmes couches, mêmes gestes, sur l’accueil, Incidents et Carte. Le réseau y est posé dans un paysage (voir [Le décor vivant](#le-décor-vivant)), et rien de ce qui parle du réseau n’est décoratif.

| Ce que l’on voit | Ce que cela mesure |
| --- | --- |
| Le sol | l’altitude mesurée (une cellule tous les 250 m), agrandie 16 fois à l’échelle du pays et 2 fois à celle d’une ville |
| Une colonne | un répéteur ; sa hauteur suit la racine de ses relais des 24 dernières heures ; ce qui est en panne ou incertain porte son symbole au sommet |
| Un arc | relie chaque répéteur à celui avec qui il échange le plus, et ceux qui tiennent seuls une partie du maillage |
| Des paquets le long des arcs | courent plus vite sur les plus chargés |

**De près** (à partir du zoom 13), la colonne devient ce qu’elle représente : un répéteur solaire, avec son mât, son boîtier, son panneau et son antenne. Le modèle ne décore pas, il se lit comme la colonne : seul le mât s’étire avec les relais, l’équipement garde sa taille, une bague porte la couleur de l’état et le symbole reste au sommet. Entre les zooms 12 et 13, la colonne s’affine en mât pendant que l’équipement grandit ; de loin, et si le modèle ne se charge pas, il n’y a que des colonnes.

**Pendant une relecture**, le trafic de l’heure n’est pas connu : les colonnes ont toutes la même taille et les arcs disparaissent. « Entre provinces » reste à plat, car c’est une figure.

**Premier affichage** : la 3D est le premier affichage sur un grand écran, le plan sur téléphone ; le choix du lecteur est retenu. On peut figer le mouvement, tourner la carte avec un bouton et restaurer le cadrage. Avec la réduction des animations, la carte passe d’un état à l’autre sans mouvement et les paquets ne courent pas.

### L'identité « Chirp »

L'identité « Chirp » (2.61) vient de la radio elle-même. Sur un spectrogramme, un symbole LoRa est une diagonale montante qui reboucle en haut de la bande : c'est le logo. Une trame entière (préambule, synchronisation, puis les octets du nom) forme la bande sous la marque. C'est le seul élément décoratif, et il se lit comme un vrai signal.

### Couleurs

| Rôle | Clair | Sombre |
| --- | --- | --- |
| Zinc (fond) · plaque | `#e3e7e9` · `#d3d9dc` | `#16191b` · `#22272a` |
| Encre · secondaire | `#000000` · `#3d464c` | `#f3f5f5` · `#b1bbc0` |
| Filets | `#bfc7cc` · `#76818a` | `#30373b` · `#6f7a81` |
| Vert (en service, couverture dès 50 %) | `#006b4f` | `#4fd1a5` |
| Ambre (incertain) | `#a67a10` | `#ffe07a` |
| Orange brûlé (panne probable) | `#ad4208` | `#fb9a4b` |
| Rouge (en panne) | `#980020` | `#ff4d55` |
| Prune · bleu (séries de graphique, observateurs) | `#a4569d` · `#1c4f9c` | `#efb0e4` · `#6ea4ee` |
| Jaune de marque · dalle noire | `#fdda24` · `#000000` | identiques |

Le jaune est un aplat : il porte du texte noir (bouton principal) ou se pose sur la dalle noire (repère de la vue ouverte, trame). Il ne sert jamais de couleur de texte ni d'aplat sur le zinc, où il ne se lit pas.

**États.** Une couleur n'a qu'un sens. Les quatre couleurs d'état ne servent à rien d'autre qu'un état. Mesurées dans `theme.css` :

| | Vert | Ambre | Orange | Rouge |
| --- | ---: | ---: | ---: | ---: |
| Contraste sur la page, en clair | 5,2 | 3,1 | 4,7 | 7,2 |
| Contraste sur la page, en sombre | 9,2 | 13,6 | 8,3 | 5,4 |

L'écart OKLab (× 100) entre deux états est d'au moins 10,9 en clair et 15,8 en sombre, et d'au moins 6,7 et 9,9 pour un lecteur daltonien (deutan, protan, tritan). L'ambre clair est donc une couleur de symbole, jamais de petit texte : `--warning-ink` (`#785600`) prend le relais.

**Formes.** La forme double la couleur partout, légendes, barres et listes comprises : disque (en service), losange (incertain), triangle (panne probable), croix (en panne), anneau (annonce seule), point (inactif). Le tableau `lib/status.ts` relie une fois pour toutes un état, sa couleur et sa forme ; les composants et les cartes dessinent les mêmes tracés.

**Volumes et scores.** Un volume ordinaire (relais par heure, paquets) est à l'encre (`--data`), un score est une gamme à part : vert pâle quand la zone est saine, puis des tons de terre de plus en plus foncés (de plus en plus clairs en sombre) à mesure qu'il baisse, pour qu'une zone dégradée ne se lise jamais comme une bonne nouvelle.

**Couverture et liens.** La couverture n'est verte qu'à partir d'une chance sur deux ; de 20 à 50 % elle est au gris de l'encre secondaire, dessous elle n'est pas peinte (`lib/engines/atlas.js: coverageClasses`, lu par toutes les cartes et les légendes). Un pont ou un répéteur fragile fonctionne encore : il est tracé à l'encre, pas en rouge.

Les filets colorés en bord de texte et les encadrés teintés n'existent pas : un avertissement est précédé du symbole de son état.

### Typographie

Une seule famille, Archivo, est servie par le site lui-même sous le nom « Chirp » : dans `vendor/` à côté du tableau de bord, en base64 dans les autres pages (`render.py: fonts_css`, `theme_css`). Sa largeur variable remplace une seconde police : élargie (125 %, graisse 800) pour le nom du lieu et la marque, semi-élargie (112 %, 700) pour les titres, normale pour la lecture. Les chiffres sont tabulaires. B612 Mono (« Chirp Key ») reste réservée aux clés publiques et aux empreintes ; une commande à recopier prend la police à chasse fixe du système, où le point se lit mieux ; une heure ou une mesure est en Archivo.

### Structure de la page

Un bandeau noir porte la marque, la recherche, la fraîcheur des données et les outils. À partir de 1 024 px, une colonne latérale liste les vues ; en Expert elle les range en quatre familles (Réseau, Trafic, Modèles, Données) et un repère jaune glisse jusqu'à la vue ouverte. « Incidents » est la deuxième entrée dans les deux modes : après « le réseau fonctionne-t-il ? » vient « qu'est-ce qui est tombé, et quand ? ». L'accueil pose un cartouche sur la carte (état, « À surveiller », actions) et une bande de chiffres à son pied.

Les rayons sont de 4 px partout et il n'y a pas d'ombre : les plaques tiennent par un filet d'encre. Les mouvements répondent aux actions du lecteur ou portent une donnée.

## Parcours et composants

| Surface | Composition et interaction |
| --- | --- |
| Accueil simple | La carte est le fond. Un panneau posé dessus dit l’état, puis combien de répéteurs importants sont en panne (la première phrase, qui est aussi un lien), puis le compte complet. Un répéteur important en panne suffit pour « Le réseau fonctionne, sauf par endroits » et un losange ambre (`summary.py: verdict`, repris par `lib/outages.ts`, `/statut`, l’aperçu et Merle). Viennent les pannes qui comptent le plus, par importance, l’endroit où les messages ne passent pas et les provinces touchées. Sur téléphone, dans l’ordre : l’état et sa phrase, la semaine en une ligne à toucher, une carte d’environ 260 px, deux pannes, les boutons, les provinces. En service, en panne et incertains s’additionnent toujours au total suivi. Au pied, la semaine heure par heure et trois chiffres. On compte les répéteurs suivis, comme `/statut` (`lib/outages.ts`, `render.py: followed_out`). Le premier affichage écrit par Python porte les mêmes mots et les mêmes chiffres. |
| Incidents | Même carte, panneau plus large, trois onglets : pannes (en cours, groupées, terminées), endroits où ça coince, écoute entre provinces. Province, état et onglet vivent dans l’adresse. « Entre provinces » remplit les provinces sur la carte, hachure ce qui n’est pas mesuré, et un clic change le point de départ ; la réponse est écrite avant la carte (« Presque aucun message ne passe : … »). Un silence qu’une seconde analyse n’a pas confirmé est « incertain » partout et se range sous « À confirmer ». Sur téléphone, la carte est plus basse et la relecture tient en un bouton posé dessus : les pannes restent dans le premier écran. Une panne dépliée cercle sur la carte le répéteur et ceux qu’elle isole. Une cause inconnue se dit posément ; ce qui n’est pas mesuré se dit « non mesuré », sans barre ni zéro. |
| Relecture des 7 jours | La bande au pied de l’accueil et d’Incidents (`views/replay/`). Elle dit d’abord ce qu’il faut y voir : un trait au niveau habituel, les heures calmes en gris, un crochet sur la pire période, une phrase, et « Revoir le pire moment » comme bouton principal. Choisir ou lire une heure encadre la carte de jaune, passe les commandes sur la dalle noire « Vous regardez le passé » et laisse une seule sortie, « Revenir à maintenant ». L’heure choisie porte une tête jaune et les heures suivantes pâlissent. Sur téléphone, cette dalle reste au-dessus de la barre du bas quand on défile. L’heure en cours n’est pas dans la bande : c’est le présent, dit par la page. Un lien vers une heure trop ancienne le dit. La lecture avance de 400 ms par heure, 1,2 s quand le système demande moins de mouvement. Un changement de règle de mesure est tracé dans la bande. |
| Carte et planificateur | La carte est prioritaire. Les filtres et la légende la bordent. Le résultat ponctuel ou le site proposé apparaît dans l’inspecteur. Sur la carte du planificateur, la façon dont un répéteur tient au réseau est à l’encre (point plein ; point cerclé s’il tient à un seul autre ; cercle vide hors du maillage) : le vert n’y est que la couverture et aucune couleur d’état n’y paraît. La clé est au pied de la carte. Les cartes des paquets, des préfixes et des mesures reprennent les mêmes contrôles. |
| Provinces | La carte dit combien de répéteurs sont en panne : sans remplissage à zéro, puis trois tons de terre ; en dessous, plus petit, ceux en service. Les incertains sont comptés à part, avec leur losange. |
| Répéteurs et recherche | Un tableau et une rangée de pastilles à choix unique (tous, un état, panne récente, répéteurs clés). La recherche globale trouve chaque mot tapé, dans n’importe quel ordre, une espace valant un tiret ou un point, et les pages que l’on cherche par un autre nom (« mes données », « contact »). Elle et les marqueurs ouvrent la même fiche avec historique, liens et détails techniques. |
| Diagnostic Expert | La vue d’ensemble ouvre sur la même phrase que l’accueil, puis deux chiffres égaux, « Aujourd’hui » et « Structure » ; le score composite, sans mot de jugement, est rangé avec ses composantes. Vue d’ensemble, paquets, trafic, radio, planificateur, mesures, observateurs et qualité partagent en-têtes, graphiques et tableaux. Les nombres et unités réels du rapport alimentent l’affichage. |
| Rejoindre, aide, méthode | « MeshCore, c’est quoi ? » en deux phrases et un film de douze secondes, puis étapes et préréglages pour configurer une radio. Glossaire et méthode en colonnes de lecture confortables, avec accès aux termes depuis les mesures. |
| Répertoire belge | Carte administrative et liste régionale synchronisées. Le tableau national est l’action principale. Français, néerlandais et anglais sont disponibles. |
| API et MCP | Référence des routes avec paramètres dépliables. Connexion MCP accessible à côté de la référence sur grand écran et par lien direct sur téléphone. |

### Navigation sur ordinateur et sur téléphone

À partir de 1 024 px, les vues du tableau de bord se trouvent dans la colonne latérale. En dessous, une barre au pied de l’écran donne Accueil, Incidents, Carte, Répéteurs et « Plus » dans les deux modes ; « Plus » ouvre une feuille avec toutes les autres vues rangées par famille, le mode, le thème, la langue, les alertes et les liens. Aucune vue ne se cache au bout d’une bande qui défile. Le bandeau du téléphone ne garde que la marque, l’âge des données, la recherche et Merle. Sur l’accueil et Incidents, le début du panneau vient d’abord, puis la carte, la semaine et la suite du panneau. Les tableaux larges défilent dans leur propre cadre : la colonne du nom reste en place et le bord où il reste des colonnes s’estompe.

### Accessibilité

L’interface cible un contraste de texte d’au moins 4,5:1 et des cibles principales de 44 px sur téléphone. Le focus est visible au clavier. Les états vides et périmés gardent un libellé explicite. Le réglage de réduction des animations s’applique aux transitions. [Contraste WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [Taille des cibles WCAG 2.2](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)

### Ce que Python ajoute à la page

Le moteur Python remplit la page compilée (`meshinsight/web/app/index.html`) avec le rapport, et écrit l’application, ses traductions et les polices dans `vendor/`, à côté d’elle. Les fonds de carte vectoriels MapLibre et les données du rapport constituent les visuels de production. Les langues utilisent les mêmes composants et jetons de couleur.

## Système de composants (React, 2.69)

Le tableau de bord est une application React 19 compilée par Vite en une seule page. Les règles ci-dessus restent la référence ; voici où elles vivent dans `frontend/src/`. Une vue tient dans `views/<vue>/` et se compose de ces pièces.

| Élément | Où | Règle |
| --- | --- | --- |
| Jetons | `design/tokens.css` | Les couleurs de `web/theme.css` exposées à Tailwind 4 (`@theme`). Aucune teinte hors du [tableau des couleurs](#couleurs) ; six tailles de texte (libellé, corps, accroche, titre, affichage, lieu), plus une de 11 px (`2xs`) pour les repères serrés. |
| Composants de base | `design/ui/` | Primitives Radix (feuille, info-bulle, popover, accordéon, bascules) restylées : rayon 4 px, filet d'encre, pas d'ombre. |
| États | `lib/status.ts`, `design/StatusMark.tsx` | Un état, une couleur, une forme ; `decorative` quand le mot est écrit à côté. `meshinsight/pages.py` (`STATES`, `SHAPES`) reprend couleurs et formes pour les pages à partager : un test les compare. |
| Page | `design/ViewPage.tsx` | Titre élargi, chapeau d'une ou deux lignes, filet d'encre ; `Section` et sa note, `Kpis` pour une bande de chiffres. |
| Réponse et parties | `design/Parts.tsx`, `answer` de `ViewPage` | Une vue Expert répond d’abord en une phrase, chiffres compris, puis montre le détail. Une longue vue se découpe en parties (`#radio?part=receivers`), une seule à l’écran ; `Fold` replie ce que seul un spécialiste ouvre. |
| Listes | `design/List.tsx` | `ListRow` : symbole, nom, précision, chiffre au bout ; toute la ligne est la cible (44 px). `Plate` encadre, `Tag` qualifie. |
| Filtres | `design/FilterBar.tsx` | Recherche, choix, puis pastilles à choix unique avec leur symbole et leur nombre ; celle qui sert est en gras, sur un fond, au filet d’encre ; sur téléphone tout passe à la ligne, rien ne se cache. |
| Vide, attente, avertissement | `design/States.tsx` | `Empty` dit ce que l'absence veut dire, `Loading` garde la place des lignes, `Note` prévient avec le symbole d'un état. |
| Temps | `design/TimeStrip.tsx`, `Since.tsx`, `lib/format.ts` | Sept jours heure par heure, à lire et à parcourir (doigt, souris, flèches) ; une rupture de méthode est un trait tireté ; une durée s'écrit « 45 min », « 3 h 20 », « 4,2 j » et un instant du jour « 23:58 », de la veille « hier 23:58 ». |
| Matrice | `design/Heat.tsx` | Zones par heures. Un niveau se lit à l’encre (plus d'encre, plus d'activité). Comparée à l'habitude (`step`), une heure ordinaire est le fond de la page, un manque prend les tons de terre du score (le pire ressort le plus), un surplus reste neutre ou cerclé ; les lignes vont de la province qui manque le plus aujourd’hui à celle qui va bien, et la pire case est écrite au-dessus. Un vrai zéro est un point, trop peu pour comparer un tiret, non observé des hachures. La légende ne montre que les cases présentes. Le nom de la ligne porte sa note. |
| Fiabilité | `design/charts/Reliability.tsx` | Prédit contre observé, la diagonale pour référence, l'intervalle à 95 % en trait : tout modèle vérifié se lit sur ce même graphique. |
| Scores | `design/Score.tsx`, `AreaMap.tsx` | Vert pour « sain » seulement, puis des tons de terre ; une zone sans score est hachurée, comme une zone qui a moins de 5 répéteurs suivis : peu de répéteurs n'est pas une panne. |
| Chiffres | `design/Figure.tsx` | Chiffres tabulaires ; ils glissent vers la nouvelle valeur quand le direct apporte un rapport, jamais au premier affichage. |
| Tableaux | `design/DataTable.tsx` | TanStack Table et Virtual : tri au clavier, en-tête collant, longues listes virtualisées dans leur propre cadre. |
| Graphiques | `design/charts/` | SVG écrit par nos composants (`Bars`, `Dots`, `LineChart`), grille et axes des jetons ; la marge gauche suit la largeur des libellés et chaque graphique expose son tableau de valeurs. |
| Termes | `design/Term.tsx`, `Tip.tsx` | Le glossaire s'ouvre depuis le mot mesuré et annonce s'il est ouvert. |
| Mouvement | `design/motion.ts` | `motion/react`, compilé avec l'application. Durées 120, 200 et 320 ms, ressorts amortis sans rebond. La feuille d'une vue glisse sur la carte qui reste en place ; la fiche d'un relais s'ouvre depuis sa ligne ; à côté de la carte, sur grand écran, elle laisse la carte utilisable. Avec la réduction des animations, tout est au repos. Une vue écrit `m.div`, jamais `motion.div` : `App.tsx` ne charge que les animations simples (`LazyMotion`, 17 Ko gzip de moins) ; `slideFrom` fait glisser un nom ou une marque d'un endroit à l'autre. |
| Carte et 3D | `lib/engines/` | MapLibre (`atlas.js`), la troisième dimension (`depth.js` : sol, colonnes ou répéteurs, arcs, en WebGL 2, compilé à part dans `web/app/depth.js` et chargé quand la carte se soulève) et la minicarte, en JavaScript sans React, enveloppés par un composant ; ils s'arrêtent proprement quand la vue se ferme. |

### La carte

La Belgique est la figure : elle se pose en plaque claire sur la page, sous son contour à l'encre. Les voisins passent sous un voile, les limites de provinces sont des filets fins, qui s'effacent de près quand le fond de carte trace les siennes. À l'échelle du pays, un répéteur en service est un petit point calme et ce qui est tombé se pose au-dessus, avec sa forme ; une panne de plus d'un jour, ou le silence d'un répéteur rarement entendu, est dessinée plus légère qu'une panne récente. Les symboles complets et les ondes n'arrivent qu'à partir du zoom 8,5. Le répéteur choisi se pose sur le jaune de la marque, ceux d'un incident sont cerclés d'encre, et le reste passe sous le voile. Un répéteur seul se cadre à l’échelle d’une province, avec ses voisins et leurs liaisons nets ; sans liaison connue, il n’y a pas de voile. Avec la couverture viennent les essais faits dans la rue : un petit carré d'encre, plein où au moins la moitié ont reçu une réponse, vide sinon ; sans carré, la couverture est seulement calculée. La légende nomme les symboles sans les compter : la carte montre tous les répéteurs, les pages comptent les répéteurs suivis. Sur téléphone, elle tient en une ligne au pied de la carte, deux avec la couverture.

`useAtlas()?.atlas()` donne la même carte à toutes les vues : `at(codes)` redessine une heure passée, `highlight(pks)` cercle les répéteurs d'un incident, `cut(pk)` montre ce que la panne d'un répéteur isole, `filter`, `hover`, `focus`, `center` et `fit` font le reste. `null` rend la main, et changer de vue aussi : une autre vue repart du présent. Pendant une relecture, la légende et l'infobulle disent l'heure montrée. La carte ne se dessine que sous une vue déclarée « map » dans `surfaceOf` (`app/route.tsx`) ; une telle vue peut appeler l'atlas dès son montage.

### Merle

Merle est l'assistant : un merle noir au bec jaune, le noir et le jaune de la marque. La dalle noire du logo est coupée par sa diagonale à 45° : l'oiseau est noir sur le jaune, l'anneau de l'œil et le bec sont jaunes sur le noir. En anglais, « chirp » désigne à la fois le cri d'un oiseau et le signal de la radio LoRa. Le dessin vient de [Figma](https://www.figma.com/design/B6lqzwWlSoBtYwKcaDKkSI) ; dans le code, une seule tête prend quatre poses, qui se distinguent sans la couleur ni le mouvement, à partir de 24 px. Le dessin est toujours doublé par un mot à côté de lui ; il n'annonce jamais rien seul.

| État | Dessin | Mouvement |
| --- | --- | --- |
| Au repos | tête droite, œil ouvert, bec fermé | aucun |
| Cherche | tête levée, anneau de l'œil interrompu | la tête se baisse et se relève en 1,6 s |
| Répond | bec grand ouvert | le bec s'ouvre et se ferme en 0,5 s |
| Indisponible | tête basse, œil fermé, tout en gris | aucun |

Ces deux mouvements portent une donnée (une réponse est en route) et s'arrêtent avec elle. Avec la réduction des animations, les mêmes dessins restent immobiles.

Merle parle à la première personne et dit ce que les chiffres montrent : « Je regarde les pannes… », pas « Lecture des pannes ». Il vouvoie en français et tutoie en néerlandais. Il se présente comme l'IA du site, sans emoji, et ne plaisante jamais sur une panne. Quand il ne répond pas, le texte est celui du site, à la troisième personne : il dit que le reste fonctionne et mène au support.

Sur ordinateur, la bulle (`views/merle/Bubble.tsx`) est un bouton de 52 px au coin de chaque vue ; sur téléphone, où elle couvrait les listes, le même bouton est dans le bandeau, à côté de la recherche. Il est partout sauf « Demander à Merle » qui dessine la même conversation en pleine page. Elle ne s'ouvre jamais seule, se masque depuis son menu et revient par celui du site. Tant qu'elle est là, elle pose `--bubble` sur la page : la légende et le crédit de la carte, la colonne de droite des pages lui laissent la place. Sans assistant, elle porte une bouée et mène à la page Support : le visage de Merle n'apparaît jamais là où il ne répond pas. Un point sur la bulle dit qu'une réponse du support n'a pas été lue. Sur ordinateur, le panneau prend la place de la bulle, au coin de la page, qui reste utilisable ; sur téléphone il prend tout l'écran et suit le clavier.

« Écrire au support » reste sous le champ dans tous les états. Le brouillon que Merle prépare se lit et s'envoie sur la page Support ; rien n'en part avant.

## Les pages à côté du tableau de bord

API, support, vie privée, installateur du T-Deck, soleil d’un nœud solaire, idées et bugs, partage d’image, « Mon nœud », « Mon répéteur », répéteur, état du réseau, calculateurs, classements et page introuvable sont une seule famille, écrite en Python et sans React. `/admin` a sa propre feuille (`web/compute-admin.css`) mais prend les mêmes jetons, la même police et une forme par niveau ; une demande de sécurité y passe en tête, et un téléphone montre la liste ou la demande, jamais les deux. `web/page.html` est leur coquille (bandeau noir, contenu, pied de page), `web/page.css` leurs pièces, `render.page()` les assemble ; une page n'ajoute que ce qu'elle est seule à avoir.

| Élément | Classe | Règle |
| --- | --- | --- |
| Titre et chapeau | `page-title`, `pg-lead` | Un seul titre, qui donne aussi celui de l'onglet et de l'aperçu ; une ou deux phrases dessous. |
| Boutons | `pg-btn`, `is-primary` | Un bouton jaune par écran : la prochaine chose à faire. Les autres sont au filet d'encre. |
| Réponse de la page | `pg-state` et `data-kind` | La forme de l'état, puis les mots : disque (fait), triangle (attention), croix (erreur), anneau (en attente). |
| Étapes | `pg-steps` et `data-step` | Numérotées sur un rail ; l'étape en cours porte le jaune, celles qui sont faites une coche. Quand chaque étape demande un geste (« Mon répéteur »), seule celle en cours est ouverte, avec son bouton jaune. |
| Chiffres, tableaux, plis | `pg-figures`, `pg-table`, `pg-fold` | Les mêmes filets que le tableau de bord ; un chiffre inconnu est un tiret. |

Les pages d'un répéteur et de l'état du réseau s'ouvrent depuis une conversation, souvent sur un téléphone : elles n'embarquent que les lettres latines d'Archivo, une graisse pour les titres et 400 à 750 pour le texte (33 Ko au lieu de 90). Leur aperçu social est une image dessinée à la demande par `preview.py` (la carte, l'état, la phrase de la page) ; `scripts/build_preview.py` en refait le fond et les lettres après un changement de marque.

`/statut` montre la carte avant les listes : un point calme pour un répéteur en service, sa forme pour ce qui est tombé ou incertain, le contour du pays à l'encre et les provinces en filets. La carte, les chiffres et la table des provinces comptent les mêmes répéteurs suivis que l'accueil, et leurs totaux tombent juste : en service, en panne, incertains. La page d'un répéteur le situe sur la même carte, posé sur le jaune. « Décrit par son propriétaire » y est toujours un titre à part : ce sont ses mots, pas une mesure, et « Signaler cette description » les suit.

### La page Support et son bureau

`/support` est la vitrine du site et une page de service : on y vient poser une question ou lire une réponse. Le texte est à gauche, le bureau à droite, du bandeau au bas de l'écran ; sur tablette et téléphone, le bureau vient d'abord, avec « Lire la réponse » juste dessous quand elle est là.

- **La page est entière sans la 3D.** Chaque étape est écrite ; la scène n'en montre pas une de plus. Une image fixe tient sa place le temps qu'elle charge, sans WebGL 2, ou en économie de données.
- **Le jaune est la lettre**, dans la scène, dans le trajet et sur le bouton qui l'envoie. Rien d'autre n'en porte sur cette page : « Lire la réponse » est blanc.
- **Une IA ne passe jamais pour une personne.** Les visages sont réalistes : le chapeau le dit donc en premier, chaque nom porte « IA », et chaque réponse aussi, avec « Aucune personne ne l'a relu ». Une réponse de l'éditeur se reconnaît à son filet d'encre et à « Écrit par une personne ».
- **Rien n'est joué pour faire joli.** Quelqu'un travaille quand une demande est chez lui ; sinon il est à son bureau, libre. Une étape qui attend dit pourquoi. Revoir le trajet s'annonce comme une rediffusion, avec les vraies heures.
- **Les noms sont au-dessus des têtes**, celui du plus proche d'abord ; un nom qui couvrirait un autre visage disparaît.
- **La lumière suit le thème** : le jour en clair, le soir en sombre, lampes allumées. Elle est calculée dans Blender pour la pièce, et en direct pour les personnes.
- **Le téléphone n'existe que s'il y a une ligne.** Le bloc « Par téléphone » vient alors après le formulaire : numéro, prix, public et 112 avant tout bouton. Le code est la seule grande chose du bloc, dans un cadre d'encre et sans jaune ; un lecteur d'écran l'entend chiffre par chiffre. Pendant l'appel, la page dit qui est en ligne et rien de ce qui s'y dit ; l'agent garde le combiné à l'oreille jusqu'à ce que l'appel passe à un autre ou finisse.
- **Elle se met en pause** par un bouton, d'elle-même hors de l'écran, et change de plan sans mouvement avec la réduction des animations.

Tout se refait avec les scripts de `scripts/blender/office/` (Blender 5.2 LTS), à partir d'éléments CC0 nommés dans `CREDITS.md`. Une nouvelle version d'un fichier prend un nouveau numéro.

## Mots

Un mot par chose, le même partout : tableau de bord, pages à partager, alertes et API.

| Français | Néerlandais | Anglais |
| --- | --- | --- |
| répéteur | repeater | repeater |
| observateur | observer | observer |
| annonce | advert | advert |
| panne | storing | outage |
| en service · panne probable · en panne | in dienst · waarschijnlijk uitgevallen · uitgevallen | in service · likely down · down |
| les 22 en panne : un seul mot, jamais « hors service » | uitgevallen, nooit « buiten dienst » ; une panne est een storing | down, jamais « out of service » |
| province (jamais « région » ni « zone » pour elle) | provincie | province |
| messages ouverts à tous · limités à une région (scope) | zonder scope · met scope | messages open to all · kept to a region |
| annonce seule | alleen adverts | advert only |
| répéteurs suivis | gevolgde repeaters | followed repeaters |
| liaison | verbinding | link |
| portée (scope) | scope | scope |
| état du réseau | toestand van het netwerk | network status |
| pseudo · classement | bijnaam · ranglijst | nickname · leaderboard |
| calculateur bénévole | vrijwillige rekenaar | volunteer worker |
| support ; une demande ; l'équipe (les agents IA) ; une personne ou l'éditeur | support ; een aanvraag ; het team ; een mens, de uitgever | support ; a request ; the team ; a person, the publisher |
| prouver, puis décrire un répéteur ; la description (la « fiche » est le détail du tableau de bord) | bewijzen, beschrijven ; de beschrijving | prove, describe ; the description |

Le néerlandais est celui de Belgique et dit « je » au lecteur ; seule la page Vie privée, un texte juridique, garde « u ». Le français dit « vous ». « Pas de mesure » n'est ni « zéro » ni « en panne », et une cause inconnue se dit telle quelle, sans alarme.

## Sol de la carte en 3D

`web/vendor/belgium-ground-1.bin` (580 Ko) n’est téléchargé qu’à la première carte en 3D. Il vient de la [grille paysage belge](docs/terrain.md#relief-et-bâti-pour-toute-la-belgique) et se refait avec `python3 scripts/build_ground.py belgium-landscape.json.gz` ; un nouveau sol prend un nouveau numéro.

## Le décor vivant

Le paysage de la carte en 3D (2.85) rend le pays reconnaissable et montre l’heure et le temps qu’il fait. Il suit ces règles :

- **La donnée reste devant.** Répéteurs, symboles, arcs et noms se dessinent par-dessus ; une clairière entoure chaque répéteur. Le sol peint (champs, eau, neige) est une couche à part, sous la couverture, les liens et les frontières ; quand une couleur au sol porte une valeur, il pâlit, la teinte de l’heure aussi, et les nuages deviennent transparents. Le décor s’efface quand la carte est une figure (provinces, incident isolé, fiche ouverte) ou rejoue le passé.
- **Ce qui peut être vrai l’est** : soleil, météo, avions, bois, champs, bâtiments, monuments. De loin, un arbre veut dire « il y a un bois ici » et une maison « c’est bâti ici » ; de près (zoom 15), chaque bâtiment est le sien, avec ses cours. À partir du zoom 10, la météo est celle de l’endroit affiché et la pastille nomme la ville. Les nuages suivent la vraie direction du vent, plus vite qu’en vrai, sinon rien ne bougerait à l’échelle du pays.
- **Ce qui roule, navigue ou bat des ailes est là pour la vie** : trains, voitures, péniches et cyclistes suivent les vraies lignes, mais leur nombre ne mesure rien, et aucun texte ne laisse croire le contraire.
- **Les couleurs d’état ne servent qu’aux états.** La végétation prend des verts jaunes, loin de `--green` ; les avions, les toits et les décorations n’ont jamais la forme d’un symbole d’état.
- **Rien de brut** : arêtes adoucies et lumière ambiante calculées dans Blender, ombres et nuages floutés, sol peint par un programme graphique (parcelles, grain, eau), brume au loin. Pas d’aplat, pas de violet.
- **Il se coupe et se fige.** « Décor vivant » l’éteint, le bouton pause et la réduction des animations l’arrêtent sans l’enlever.
- **Les saisons** viennent de la date (`YEAR` dans `sky.js`) et les **fêtes** aussi (`feast`) : Saint-Nicolas du 1er au 6 décembre, Noël du 8 décembre au 6 janvier, Nouvel An les 31 décembre et 1er janvier, Pâques des Rameaux au lundi, fête nationale les 20 et 21 juillet, Halloween du 24 octobre au 1er novembre. Une fête pose un modèle dans quinze villes et entre les maisons, et peut faire passer quelque chose dans le ciel. Elle ne touche ni aux répéteurs, ni à la légende.

Le dessin est dans `frontend/src/lib/engines/living.js`, le ciel et le calendrier dans `sky.js`, la lecture des tuiles dans `tiles.js`. Les modèles se refont avec Blender 5.2 LTS (`blender -b -P scripts/blender/scenery.py`, `movers.py` pour ce qui bouge, `festive.py` pour les fêtes). Un modèle peut avoir jusqu’à seize articulations (ailes, pattes, drapeau), animées par le programme graphique ; leur format est décrit dans `movers.py`. Les monuments se refont avec `python3 scripts/build_landmarks.py`. Une nouvelle version d’un de ces fichiers prend un nouveau numéro.

## Le film et le modèle du répéteur

Le film « Le voyage d’un message » (Rejoindre, « MeshCore, c’est quoi ? ») explique le réseau en douze secondes à qui ne le connaît pas. Il ne montre que ce qui se passe : un message part d’une petite radio, saute sur un toit, puis sur une colline, et arrive. C’est la seule image filmée du site, et elle suit ces règles :

- **Le jaune est le signal**, et la source de lumière la plus vive : le message, l’onde, le voyant de ce qui l’entend. Les fenêtres et la lueur du soir restent loin en dessous. L’onde a la diagonale du logo, jamais des cercles.
- **Aucun mot dans l’image.** Les quatre étapes sont du texte de la page, toujours toutes lisibles ; celle qui se joue est à l’encre pleine (`CUES` dans `Film.tsx`).
- Sur une ardoise noire, identique en clair et en sombre. En boucle, avec un bouton pause et un bouton son : muet tant qu’on ne le demande pas. Il ne se charge qu’à l’approche de l’écran ; avec la réduction des animations, il n’y a que l’image fixe, et avec l’économie de données il attend qu’on le demande.
- 2,5 Mo au plus par cadrage (16:9, et 4:5 sur téléphone), 80 Ko pour l’image fixe.

Tout se refait avec les scripts de `scripts/blender/` (Blender 5.2 LTS) : `journey.py` est la scène entière du film, `render.py` la calcule sur une machine louée, `sound.py` fabrique sa bande son (sept enregistrements CC0 et de la synthèse, mixés et masterisés), `grade.py` l’étalonne et l’encode, `repeater.py` construit le modèle de la carte (`web/vendor/repeater-1.bin`). Une nouvelle version d’un de ces fichiers prend un nouveau numéro. Les surfaces scannées (briques, sol, sapins, ciel) viennent de Poly Haven, en CC0 ; aucune n’est dans le dépôt.

## Vérification visuelle

Les maquettes générées servent de référence pour la composition et la hiérarchie. Les captures Chromium utilisent le rapport public de Bruxelles.

| Élément comparé | Décision validée dans le navigateur |
| --- | --- |
| Navigation et titre | Repère jaune qui glisse dans la colonne latérale, marque dans le bandeau noir et titre à gauche. En mode Simple sur téléphone, les destinations restent accessibles en bas de l’écran. |
| Indicateurs et libellés | Trois mesures réelles dans la bande. La fraîcheur, le périmètre et les actions correspondent à la vue active. |
| Carte et légende | Fond vectoriel MapLibre avec couche de couverture calculée, états par forme et légende séparée. Le cadrage régional s’adapte à la fenêtre et les touches Entrée et Espace ouvrent le relais sélectionné. |
| Diagnostic | La série de trafic et le détail relais reprennent les couleurs, la grille et les chiffres alignés. Les graphiques exposent aussi leur tableau de valeurs. |
| Référence API | Les routes et le panneau MCP suivent les mêmes surfaces. |
| Répertoire belge | Les libellés et les couleurs permettent de relier Bruxelles, la Flandre et la Wallonie à leurs entrées dans le répertoire. |

Le contrôle couvre 1 440 px sur ordinateur et 390 × 844 px en émulation mobile (captures `docs/screenshots/react-*`). Il se refait après un changement visible et vérifie les vues Simple et Expert, les thèmes sombre et clair, les langues, l’absence de débordement horizontal et l’ouverture des fiches, de la recherche et des couches.

## Étude de marché du 8 décembre 2026

Comparaison qualitative des interfaces publiques consultées ce jour-là, à l’origine des choix ci-dessus. Le parcours de référence part d’un aperçu régional, passe par une zone ou un relais précis et se termine sur une mesure vérifiable. Les critères sont la hiérarchie carte/données, l’accès au détail, la lisibilité des couches et l’adaptation aux petits écrans.

| Référence | Ce que l’interface permet de lire ou de faire | Application à BeMeshLink |
| --- | --- | --- |
| [MeshCore Node Map](https://map.meshcore.io/) | Recherche sur la carte, filtres par type de nœud et panneau de couverture lié à un point. | Conserver la carte dès l’accueil. Relier symbole, état et fiche du relais. Proposer le test de couverture dans la vue cartographique. |
| [Windy](https://www.windy.com/articles/41954) | Les couches changent le phénomène représenté. La prévision ponctuelle s’ouvre depuis un lieu sur la carte. | Associer les couches aux légendes. Placer l’estimation de connexion à côté de la carte et directement sous celle-ci sur téléphone. |
| [Grafana Geomap](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/geomap/) | Les couches servent des lectures différentes du même territoire. Le cadrage peut être lié aux données et les panneaux donnent accès aux détails. | Donner un cadrage régional réinitialisable, hiérarchiser les graphiques et répéter les mêmes conventions d’unités, de filtres et de sélection en mode Expert. |
| [Flightradar24](https://www.flightradar24.com/) | Le produit ouvre sur le suivi cartographique. La recherche et les outils d’analyse restent accessibles depuis ce contexte. | Réserver la plus grande surface de l’accueil à la carte. Maintenir une recherche globale et ouvrir le détail par-dessus la vue en cours. |
| [LightningMaps.org](https://www.lightningmaps.org/) | L’accès direct aux vues régionales et aux statistiques facilite la lecture d’un phénomène local. | Donner à chaque réseau une adresse durable et relier les tableaux de bord au répertoire belge. |
