# Relief, bâtiments et arbres

Le modèle radio tient compte de ce qui se trouve entre deux antennes : le relief, les bâtiments et les arbres. Ce guide dit quelles grilles `analyze` utilise, comment en construire une pour votre région ou pour toute la Belgique, et ce que les calculs en font. Il s’adresse à qui fait tourner sa propre instance ou veut comprendre une prédiction de portée.

## Quelle grille est utilisée

`analyze` cherche une grille de relief et une grille de bâti, chacune dans cet ordre :

| Ordre | Relief | Bâti et arbres |
|---|---|---|
| 1. Option de la commande | `--terrain` | `--clutter` |
| 2. Configuration | `terrain_file` | `clutter_file` |
| 3. À côté de la base de paquets | `terrain.json` | `clutter.json` |
| 4. Grille belge | `belgium-landscape.json.gz` | la même |
| 5. Livrée avec le paquet | `brussels-eudem.json` | `brussels-clutter.json` |

- **La grille belge** est cherchée à côté de la base, puis à côté de la base du collecteur (instances régionales), puis dans le paquet, ou au chemin de `"landscape_file"`. Elle n’est pas dans le dépôt : [construisez-la](#relief-et-bâti-pour-toute-la-belgique) une fois.
- **Une grille régionale et la grille belge ensemble** (lignes 1 à 3 et ligne 4) : la grille régionale sert au planificateur, au contrôle d’un point et au rapport ; les liens radio et la couche apprise gardent la grille belge. Pour n’utiliser que la vôtre, mettez `"landscape_file": null`.
- **Les grilles bruxelloises** ne servent que sans grille belge, et pour une région de la taille de Bruxelles : centre par défaut et 18 km de rayon au plus pour le relief, centre à 5 km au plus et 20 km de rayon au plus pour le bâti.
- **Sans grille**, la prédiction utilise la distance et les effets radio estimés. Le rapport le dit dans `radio.terrain.status` (`available`, `no-grid` ou `invalid-grid`).

Une fois la grille en place, le modèle et la simulation fonctionnent hors ligne.

## Construire le relief d’une région

Pour une autre zone, un pas plus fin ou une grille plus large, générez un cache à côté de la base de paquets. Le service d’élévation est interrogé par lots et le cache est ensuite réutilisé à chaque analyse.

```bash
python3 -m meshinsight --config config.json terrain --provider opentopodata --step-km 1
python3 -m meshinsight --config config.json analyze --out site
```

| Option | Défaut | Rôle |
|---|---|---|
| `--provider` | `open-meteo` | `open-meteo` : l’[API d’élévation Open-Meteo](https://open-meteo.com/en/docs/elevation-api), données Copernicus DEM GLO-90. `opentopodata` : EU-DEM, pour l’Europe |
| `--step-km` | 1 | Pas de la grille |
| `--radius-km` | rayon de la région + 6 km | Demi-côté de la grille |
| `--out` | `terrain.json` à côté de la base | Fichier écrit |

Si Open-Meteo refuse (erreur 429), prenez `opentopodata` : un appel par seconde, 100 points par appel.

La grille compte 10 000 points au plus : pour une grande région, augmentez le pas. Avec un pas de 1 km, le rayon maximal est de 49 km.

## Relief et prédictions radio

La grille bruxelloise livrée compte 49 × 49 points à 1 km. Elle a été obtenue à partir de **Copernicus EU-DEM v1.1**, fourni par le programme Copernicus et distribué via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/).

Le modèle calcule une perte de diffraction à partir du profil d’altitude, de la fréquence et de hauteurs d’antenne supposées : 15 m pour un répéteur, 5 m pour un observateur, 1,5 m pour un portable. La correction est plafonnée à 18 dB et s’applique aux trajets couverts par la grille. Hors de la grille, la prédiction utilise la distance et les effets radio estimés. Les portées génériques et la marge de référence du score décrivent un trajet ouvert.

La planification propose un calque d’altitude et indique l’altitude du site simulé.

## Relief et bâti pour toute la Belgique

`meshinsight/landscape.py` construit une grille de mailles de 250 m sur la Belgique et ses abords (49,45–51,55 N, 2,50–6,45 E). Chaque maille porte l'altitude moyenne du sol, la hauteur moyenne des obstacles d'au moins 3 m et la part du sol qu'ils couvrent, calculées comme pour la grille bruxelloise.

```bash
python3 -m meshinsight.landscape --out data/belgium-landscape.json.gz --work data/landscape-work
```

Comptez environ six heures avec les quatre requêtes simultanées par défaut (`--workers`), une seule fois. La construction garde chaque tuile dans `--work` et reprend où elle s'est arrêtée. Le résultat pèse quelques Mo.

### Les sources de la grille belge

- **Flandre et Bruxelles** : [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (MNS et MNT à 1 m, WCS), 10 × 10 échantillons par maille.
- **Wallonie** : [LiDAR 2021-2022 du SPW](https://geoportail.wallonie.be/catalogue/5a4c28fe-d30c-493e-861e-a80ebc703b64.html) (MNS et MNT à 0,5 m). Le service ne publie pas de WCS, seulement une carte ArcGIS dont l'opération *identify* renvoie les valeurs brutes d'un multipoint, à environ 250 points par seconde. La grille prend donc 3 × 3 échantillons par maille : c'est ce qui prend les six heures. La part de sol couverte n'y est connue qu'à ± 0,17 environ.
- **Ailleurs** (mer, pays voisins, trous du LiDAR) : Copernicus EU-DEM v1.1 sur une maille de 1 km, via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/) (100 points par appel, un appel par seconde : 11 minutes). Open-Meteo répondait 429 dès les premiers lots des 66 000 points de la base (7 décembre 2026).

### Ce que chaque calcul en lit

Les liens radio, le modèle physique et la couche apprise lisent la grille entière : relief et bâti sont connus pour tous les liens belges, plus seulement dans un disque de 24 km autour de Bruxelles.

Le planificateur, le contrôle d'un point et le rapport en lisent une découpe autour de la région (10 km de marge pour le relief, 2 km pour le bâti), regroupée en mailles plus grandes quand la région est vaste, pour que la page reste légère. Avec NumPy ou une carte graphique, la carte de couverture lit le relief de la grille entière ; le bâti vient toujours de la découpe.

Le relief est lu à 500 m, ou à 250 m avec une carte graphique (`landscape_terrain_m` pour imposer un pas), voir [performances.md](performances.md).

## Bâtiments et « Puis-je me connecter ici ? »

Le modèle radio est ajusté sur des liaisons entre répéteurs, presque tous sur des toits. Un appareil plus bas reçoit moins bien. Voici les écarts de départ :

| Appareil | Écart avec un nœud moyen | Hauteur | Dispersion propre à l’appareil |
|---|---|---|---|
| Portable dans la rue | −20 dB | 1,5 m | 6 dB |
| Portable à une fenêtre | −10 dB | 6 m | 4 dB |
| Antenne sur le toit | 0 dB | 10 m | aucune |

Les 20 dB de la rue viennent de la hauteur (de 10–15 m à 1,5 m, environ 20 dB de gain de hauteur à 868 MHz), plus le corps et une antenne courte. Quand le wardriving a permis de mesurer cet écart et que la correction est appliquée, la valeur mesurée remplace les −20 dB et la fenêtre en prend la moitié (voir [wardriving.md](wardriving.md)).

Pour un appareil, une liaison suit le cœur gaussien de l’ombrage. L’effet propre de l’appareil, commun à toutes ses liaisons, ajoute sa dispersion aux 4 dB du modèle.

### L’écart suit les bâtiments et les arbres

Là où une grille de bâti existe, la perte toit-rue de COST 231 Walfisch–Ikegami décale l’écart d’un endroit par rapport à l’endroit typique de la région, de 15 dB de perte et 6 dB de gain au plus. Les mailles sans données, une région sans grille et l’antenne sur le toit gardent l’écart de départ.

`meshinsight/brussels-clutter.json` est une grille de mailles de 200 m (rayon de 20 km) tirée du LiDAR du [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (modèle de surface moins modèle de terrain à 1 m, qui couvre la Flandre et Bruxelles), échantillonné tous les 5 m par son service WCS gratuit. Chaque maille donne la part du sol couverte par des obstacles d’au moins 3 m et leur hauteur moyenne.

### Construire le bâti d’une région flamande ou de Bruxelles

```bash
python3 -m meshinsight --config config.json clutter --step-m 200 --sample-m 5
```

La commande écrit `clutter.json` à côté de la base de paquets ; `analyze` le prend avant la grille belge et la grille bruxelloise livrée. Par défaut, elle couvre le rayon de la région plus 2 km (`--radius-km`). Le pas doit être un multiple de l’échantillonnage, et la grille compte 400 000 mailles au plus. Cette source ne couvre pas la Wallonie : utilisez-y la grille belge.

D’autres sources gratuites existent pour aller plus loin : le LiDAR 2021 de Bruxelles (UrbIS, CC0, sur datastore.brussels) et les modèles de surface wallons 2013-2014 (geoservices.wallonie.be ; ceux de 2021-2022 sont déjà dans la grille belge). OpenStreetMap n’a de hauteur que pour une fraction infime des bâtiments bruxellois.
