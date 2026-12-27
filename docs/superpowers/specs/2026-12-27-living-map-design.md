# Une carte vivante

La carte en 3D montre le relief, les répéteurs et le trafic. Elle devient un paysage : arbres, maisons, églises, éoliennes, nuages, avions, sous le soleil et la météo du moment. Demande du 27 décembre 2026 : « que ça soit vivant », « que tout soit en temps réel », modèles faits dans Blender.

## Ce qui est vrai

| Élément | Source | Fraîcheur |
|---|---|---|
| Soleil (direction, couleur, longueur des ombres, nuit) | équations de la NOAA, calculées dans le navigateur | à la minute |
| Nuages, pluie, neige, brouillard, vent, température, neige au sol | Open-Meteo (CC BY 4.0), 60 points, et de près l'endroit affiché à 0,1° près | 30 minutes |
| Avions (position, altitude, cap, vitesse) | adsb.lol (ODbL 1.0) | une minute, prolongée à l'estime entre deux relevés |
| Forêts, prés, zones bâties, maisons, immeubles | tuiles OpenStreetMap déjà servies par le site | celle du fond de carte |
| Éoliennes, moulins, églises, phares, l'Atomium, la butte du Lion, beffrois | OpenStreetMap, fichier fait une fois (`scripts/build_landmarks.py`) | celle du fichier |

Un arbre n'est pas un arbre précis, mais il pousse là où il y a un bois. De loin, une maison veut dire « c'est bâti ici » ; de près (zoom 15), chaque maison est à sa place, avec son orientation et sa taille.
Les nuages dérivent dans la vraie direction du vent, plus vite qu'en vrai, sinon rien ne bougerait à l'échelle du pays.

Demandes ajoutées en cours de route : un rendu moins brut (« la le rendu fais trop brut »), des shaders, les saisons, des décorations pour les fêtes, des modèles 3D animés, et une surprise pour un ami.

| Élément | Source |
|---|---|
| Saisons (feuilles, fleurs, cultures, arbres nus) | la date, `YEAR` dans `sky.js` |
| Fêtes (Saint-Nicolas, Noël, Nouvel An, Pâques, 21 juillet, Halloween) | la date à Bruxelles, `feast` dans `sky.js` ; `scripts/blender/festive.py` → `web/vendor/festive-1.bin` |
| Trains, voitures, péniches, cyclistes | les lignes des mêmes tuiles ; symboliques, ils ne mesurent aucun trafic |
| Oiseaux, montgolfières | la saison et le temps qu'il fait ; symboliques |
| Sol peint (parcelles, eau, neige, lumières des villes) | l'occupation du sol des mêmes tuiles, un programme graphique par tuile |

## Règles

1. La donnée reste devant. Répéteurs, symboles, arcs et noms se dessinent par-dessus le décor, la couverture et les liens par-dessus le sol peint ; une clairière entoure chaque répéteur. Le décor s'efface quand la carte devient une figure (provinces, incident isolé, fiche ouverte) et quand on rejoue une heure passée.
2. Les couleurs d'état ne servent qu'aux états : la végétation prend des verts sourds, loin de `--green`.
3. Un bouton l'éteint, et le choix est retenu. Avec la réduction des animations, le décor est immobile. Le plan à plat ne change pas.
4. Le navigateur ne parle qu'au site. Le serveur interroge les deux services, seulement quand quelqu'un regarde, et garde une copie en mémoire. Aucune donnée de visiteur ne sort.
5. Un avion n'a de nom que s'il vole sous le numéro de vol d'un opérateur. Ni immatriculation, ni identifiant OACI, ni avion militaire, ni avion dont le propriétaire a demandé la discrétion.
6. Sans serveur, sans tuiles ou sans modèles, ce qui manque ne s'affiche pas et la carte reste celle d'avant.

## Morceaux

- `meshinsight/sky.py` : `/api/v1/sky` (météo et avions), désactivé par défaut (`"sky": {"enabled": true}`).
- `scripts/blender/scenery.py` → `web/vendor/scenery-1.bin` : les modèles, avec leur lumière ambiante calculée dans Blender.
- `scripts/blender/movers.py` → `web/vendor/movers-1.bin` : ce qui bouge, avec des articulations que le programme graphique anime.
- `scripts/build_landmarks.py` → `web/vendor/landmarks-1.bin`.
- `frontend/src/lib/engines/` : `tiles.js` (lire une tuile, y planter arbres et maisons), `sky.js` (soleil, météo, avions, sans WebGL), `living.js` (le dessin), compilés avec `depth.js` dans le script chargé quand la carte se soulève : la page ne grossit pas.
- `atlas.js`, `Atlas.tsx` : l'interrupteur, le crédit, l'infobulle d'un avion.

## Approches écartées

- three.js ou deck.gl : 150 à 300 Ko de plus pour ce que quelques programmes WebGL font déjà dans `depth.js`.
- Un fichier de couverture du sol précalculé : 250 m par cellule, trop grossier de près ; les tuiles sont déjà téléchargées et vont jusqu'à la maison.
- Le navigateur qui appelle les services : contraire à la politique du site (pas de tiers) et aux quotas (500 requêtes par jour).
