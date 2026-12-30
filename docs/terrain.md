# Relief, bâtiments et arbres

## Relief et prédictions radio

La configuration bruxelloise utilise une grille de 49 × 49 points à 1 km. Elle a été obtenue à partir de **Copernicus EU-DEM v1.1**, fourni par le programme Copernicus et distribué via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/). Le modèle et la simulation restent utilisables hors ligne. La planification propose un calque d’altitude et indique l’altitude du site simulé.

Pour une autre zone, un pas plus fin ou une grille plus large, générez un cache à côté de la base de paquets. Le service d’élévation est interrogé par lots et le cache est ensuite réutilisé à chaque analyse. Le fournisseur par défaut est l’[API d’élévation Open-Meteo](https://open-meteo.com/en/docs/elevation-api), qui distribue les données Copernicus DEM GLO-90. Le fournisseur `opentopodata` utilise EU-DEM pour l’Europe.

```bash
python3 -m meshinsight --config config.json terrain --provider opentopodata --step-km 1
python3 -m meshinsight --config config.json analyze --out site
```

Le modèle calcule une perte de diffraction à partir du profil d’altitude, de la fréquence et de hauteurs d’antenne supposées. La correction est plafonnée à 18 dB et s’applique aux trajets couverts par la grille. Hors de la grille, la prédiction utilise la distance et les effets radio estimés. Les portées génériques et la marge de référence du score décrivent un trajet ouvert.

## Relief et bâti pour toute la Belgique

`meshinsight/landscape.py` construit une grille de mailles de 250 m sur la Belgique et ses abords (49,45–51,55 N, 2,50–6,45 E). Chaque maille porte l'altitude moyenne du sol, la hauteur moyenne des obstacles d'au moins 3 m et la part du sol qu'ils couvrent, calculées comme pour la grille bruxelloise :

- **Flandre et Bruxelles** : [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (MNS et MNT à 1 m, WCS), 10 × 10 échantillons par maille.
- **Wallonie** : [LiDAR 2021-2022 du SPW](https://geoportail.wallonie.be/catalogue/5a4c28fe-d30c-493e-861e-a80ebc703b64.html) (MNS et MNT à 0,5 m). Le service ne publie pas de WCS, seulement une carte ArcGIS dont l'opération *identify* renvoie les valeurs brutes d'un multipoint, à environ 250 points par seconde. La grille prend donc 3 × 3 échantillons par maille, ce qui représente quelques heures de construction, une seule fois.
- **Ailleurs** (mer, pays voisins, trous du LiDAR) : Copernicus EU-DEM v1.1 sur une maille de 1 km, via [Open Topo Data](https://www.opentopodata.org/datasets/eudem/) (100 points par appel, un appel par seconde : 11 minutes). Open-Meteo répond 429 dès les premiers lots des 66 000 points de la base.

```bash
python3 -m meshinsight.landscape --out data/belgium-landscape.json.gz --work data/landscape-work
```

La construction reprend où elle s'est arrêtée. `analyze` cherche `belgium-landscape.json.gz` à côté de la base, puis à côté de la base du collecteur (instances régionales), puis dans le paquet (ou `"landscape_file"`). Les liens radio, le modèle physique et la couche apprise lisent la grille entière : relief et bâti sont connus pour tous les liens belges, plus seulement dans un disque de 24 km autour de Bruxelles. Le planificateur, la couverture et le rapport en lisent une découpe autour de la région, regroupée en mailles plus grandes quand la région est vaste, pour que la page reste légère. Une grille régionale (`terrain.json`, `clutter.json` à côté de la base, `--terrain`, `--clutter`) garde la priorité.

## Bâtiments et « Puis-je me connecter ici ? »

Le modèle radio est ajusté sur des liaisons entre répéteurs, presque tous sur des toits. Un portable dans la rue compte donc −20 dB par rapport à un nœud moyen (de 10–15 m à 1,5 m, environ 20 dB de gain de hauteur à 868 MHz, plus le corps et une antenne courte), une fenêtre −10 dB, une antenne sur le toit 0 dB. Pour un appareil, une liaison suit le cœur gaussien de l’ombrage, et l’effet propre de l’appareil, commun à toutes ses liaisons, ajoute 6 dB d’écart dans la rue et 4 dB à une fenêtre aux 4 dB du modèle.

Autour de Bruxelles, ces écarts suivent les bâtiments et les arbres. `meshinsight/brussels-clutter.json` est une grille de mailles de 200 m (rayon de 20 km) tirée du LiDAR du [Digitaal Hoogtemodel Vlaanderen II](https://www.vlaanderen.be/datavindplaats/catalogus/wcs-digitaal-hoogtemodel-vlaanderen) (modèle de surface moins modèle de terrain à 1 m, qui couvre la Flandre et Bruxelles), échantillonné tous les 5 m par son service WCS gratuit. Chaque maille donne la part du sol couverte par des obstacles d’au moins 3 m et leur hauteur moyenne. La perte toit-rue de COST 231 Walfisch–Ikegami décale l’écart d’un endroit par rapport à l’endroit typique de la région, de 15 dB de perte et 6 dB de gain au plus. Les mailles sans données, les autres régions et l’antenne sur le toit gardent l’écart de base.

```bash
python3 -m meshinsight --config config.json clutter --step-m 200 --sample-m 5
```

La commande écrit `clutter.json` à côté de la base de paquets ; `analyze` le prend avant la grille bruxelloise livrée. D’autres sources gratuites existent pour aller plus loin : le LiDAR 2021 de Bruxelles (UrbIS, CC0, sur datastore.brussels) et les modèles de surface wallons 2013-2014 et 2021-2022 (geoservices.wallonie.be). OpenStreetMap n’a de hauteur que pour une fraction infime des bâtiments bruxellois.
