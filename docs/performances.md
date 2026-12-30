# Calcul : plusieurs cœurs, GPU et machines distantes

## Calcul sur plusieurs cœurs

L’analyse répartit les deux passes de résolution des chemins, l’évaluation des sites du
planificateur (à chaque choix successif) et la grille de couverture CPU entre des processus
Python indépendants. Les calculs gardent leur ordre et les mêmes modèles ; SQLite et la
publication restent dans le processus principal. La collecte réseau reste inchangée.

```sh
python3 -m meshinsight analyze --out site --workers 4
python3 -m meshinsight run --out site --workers 2
python3 -m meshinsight analyze --out site --workers 1  # mode séquentiel
```

La priorité est `--workers`, puis la clé JSON `"workers"`, puis `MESHINSIGHT_WORKERS`.
Par défaut (`0`), le nombre est automatique : affinité CPU et quota Linux du conteneur,
avec un maximum de quatre processus. Une valeur positive impose le nombre voulu.
Avec l’option `pip install '.[radio-fast]'`, le modèle radio compile aussi le calcul des
postérieurs des liaisons et le répartit entre les fils CPU, et la carte de couverture sur CPU
parcourt la forêt de la couche apprise en code compilé (`forestfast.py`, douze fois plus vite). Les petits lots restent séquentiels
pour éviter le coût de démarrage. Chaque processus
possède une copie des modèles et du relief : réduisez ce nombre si la mémoire est limitée
ou si plusieurs analyses tournent simultanément. Sur l’origine maison, le job national utilise les processeurs de
l’hôte, et le planificateur peut travailler sur Modal pendant les diagnostics d’observateurs.
Le GPU calcule la grille dans un seul processus et NumPy la répartit par lots sur CPU.
Sur CPU, la carte nationale est tracée à 0,5 km (`coverage.map_cells` fixe le nombre maximal de cases)
et la part d’habitants couverts est lue au point de population de chacun, pas dans la case.
Le gain total dépend du temps passé dans les
étapes parallélisées et doit se mesurer sur une base représentative (`meta.timings`).

## Calcul sur GPU (et sur NumPy)

Le cœur reste en Python standard : sans dépendance, tout tourne comme avant (tests, CI). Quand NumPy est installé (`pip install .[fast]`), et mieux encore CuPy avec une carte NVIDIA (`pip install .[gpu]`), les calculs lourds passent sur des tableaux (`meshinsight/accel.py` ; `MESHINSIGHT_ACCEL=auto|gpu|cpu|off`). Les résultats sont ceux du chemin Python, aux arrondis près : les tests `test_fastgrid.py` et `test_learnfast.py` comparent les deux.

- **Cartes de couverture** (`meshinsight/fastgrid.py`) : visibilité et dégagement radio de chaque répéteur vers chaque case, à partir de la grille de relief belge. Sur le GPU, chaque profil de relief est un fil CUDA qui parcourt le terrain en registres (en simple précision, coordonnées en indices de grille : moins de 0,002 dB d'écart), les arbres de la couche apprise sont évalués pour tous les liens à la fois, et le meilleur lien par secteur est un maximum réparti. La carte devient bien plus fine et plus juste : mailles de 250 m (100 m pour Bruxelles) au lieu de 1 à 5 km, relief à 250 m au lieu de 500 m, profils de 320 échantillons (un tous les 125 m jusqu'à 40 km) au lieu de 160, quadrature à 5 nœuds comme le contrôle d'un point. Au-delà de 20 000 cases, la grille du rapport est compressée (`"encoding": "zlib-up"`) et décompressée dans le navigateur.
- **Planificateur** : les profils des sites candidats sont calculés en lot, en double précision, si bien que les sites choisis sont identiques à l'octet près.
- **Contrôle par le wardriving** (`meshinsight/wardrive.py`) : les pertes de lien de tous les relevés (relief en double précision, arbres de la couche apprise) sont calculées d'un coup avant de noter les relevés, au lieu d'un profil et d'un passage des arbres par paire. Sur la Flandre-Orientale (1 236 relevés, 900 arbres), l'étape passe de 140 s à 8 s.
- **Couche apprise** (`meshinsight/learnfast.py`) : la vraisemblance censurée de tous les liens est évaluée d'un coup, et les arbres sont entraînés par XGBoost (`device="cuda"`) sur les mêmes pas de Newton, avec arrêt précoce sur la même vraisemblance mise de côté. Ils reviennent au format de `ml.py` : le tableau de bord et l'API les lisent sans changement. Plus d'arbres et plus profonds (jusqu'à 1 500, profondeur 4, pas 0,03, `learnfast.XGB_DEFAULTS`).

Mesures sur le serveur maison (i7 12 fils, RTX 2070 SUPER), instance nationale `be` sur l'instantané du 4 décembre et la grille de relief : 1 040 s en Python pur (dont 818 s pour centrer la couche apprise et 96 s pour une carte à 5 km), **131 s** avec le GPU pour une carte à 250 m de 1,48 million de cases. La couche apprise passe de 84 à 11 s sur les liens bruxellois, avec le même gain hors échantillon (0,020 à 0,021 nat par lien) : sur un seul jour de liens, ajouter des arbres n'apporte presque rien, c'est l'historique qui compte. Le planificateur du Brabant flamand passe de 65 à 24 s. Un verrou (`MESHINSIGHT_GPU_LOCK`, par défaut `/tmp/meshinsight-gpu.lock`) fait passer les instances régionales lancées en parallèle l'une après l'autre sur la carte graphique.

**Entraînement déporté sur Modal.** Les instances régionales réentraînent leur couche apprise dans la même heure, et une nouvelle version de la couche les réentraîne toutes ensemble : à douze sur une carte et douze cœurs, l'entraînement prenait de 750 à 1 000 s au lieu de 85 s seul. Avec `"learned": {"remote": "modal"}`, `meshinsight/remote.py` envoie chaque entraînement (environ 3 Mo compressés : modèle radio, historique des liens, positions, grilles, liens de rue) à une fonction [Modal](https://modal.com) facturée à la seconde, et relit le résultat en JSON. Si le paquet `modal` ou son jeton manque, si l'appel échoue ou si la fonction déployée porte une autre version, l'entraînement se fait sur place, comme avant. Le rapport indique le moteur utilisé (`learned.remote`). Mesuré sur 17 jours bruxellois (10 000 liens) : 69 s sur 8 cœurs, avec les mêmes nombres qu'en local (environ 0,0075 $ par entraînement) ; 80 s sur un T4 avec 4 cœurs (environ 0,0175 $). Avec si peu de données, la carte passe son temps à lancer des noyaux, d'où les 8 cœurs par défaut.

## Calcul communautaire, workers de confiance et administration

Le calcul lourd peut sortir du serveur maison (`meshinsight/compute/`, voir [deploy/compute/README.md](../deploy/compute/README.md) et [COMMUNITY.md](../deploy/compute/COMMUNITY.md)) :

- **Tuiles de couverture bénévoles.** La carte nationale est découpée en tuiles (`coverage-tile-v1`) que des workers bénévoles calculent dans un conteneur isolé. Chaque tuile reçue est revérifiée par recalcul d’un échantillon secret et par une copie d’un second worker ; une tuile fausse part en quarantaine et compte une faute. Un point est gagné par centaine de cellules validées, comme sur Folding@home. L’installation tient en une commande (`curl -fsSL https://bemeshlink.app/worker-install | sh`) : le worker s’inscrit seul, sans secret du propriétaire, sur Linux, macOS ou WSL. Le dispatch (2.51) choisit la tâche la plus prioritaire que la machine peut tenir (mémoire, mémoire GPU, cœurs déclarés) avant l’échéance de la tuile.
- **Modèles 3D des répéteurs.** Un worker bénévole reçoit les silhouettes en noir et blanc d’un répéteur photographié par son propriétaire, sans photo, nom ni lieu, et dit quelles cases d’une grille fine sont dans le répéteur (`repeater-mesh-v1`, sur le processeur). Le site recalcule celles dont la surface dépend, fabrique et peint le modèle, puis le compare à des photos mises de côté avant de le publier. Sans worker, il le construit lui-même (voir [deploy/home/README.md](../deploy/home/README.md#scans-3d)).
- **Workers de confiance.** Un worker marqué « de confiance » dans `/admin` reçoit aussi les tâches privées, dont les entrées restent dans le Space privé du pilote : entraînement de la couche apprise (`learned-fit-v1`), sites du planificateur (`plan-sites-v1`) et, avec `MESHINSIGHT_STAGES_REMOTE=worker`, trois étapes de l’analyse (`analysis-stage-v1`) qu’un [VPS loué](../deploy/compute/README.md#louer-un-vps-pour-soulager-le-site) sans carte graphique peut prendre : la première se partage entre tous ces workers et le site. La chaîne de repli se règle par fournisseur, par exemple `"worker,modal"` ou `"remote": "worker,modal"` : worker de confiance d’abord, puis Modal, puis la machine du site. Le site vérifie l’empreinte SHA-256 du résultat, refuse tout écart et supprime l’entrée et le résultat dès lecture. Ces tâches ne vont jamais aux bénévoles ; repasser un worker en bénévole renvoie ses tâches privées en file.
- **Classements, avec retrait.** Chaque worker et chaque radio de wardriving figurent par défaut au classement de leur domaine (calcul ou wardriving), sous un alias aléatoire ou un pseudo choisi. Le détenteur d’un jeton de worker ou d’une clé individuelle en sort lui-même ; pour une radio qui envoie avec la clé publique partagée, le propriétaire lance `python3 -m meshinsight.compute ranking-hide wardriver-… --wardrive-db …` (`--show` pour annuler).
- **Salle de contrôle.** La page privée `/admin` (2.50) dit en une ligne si tout fonctionne ou liste les points à vérifier (service en retard, worker silencieux, tâches en échec ou en quarantaine), montre chaque worker en unité de rack avec ses slots, et pilote les files CPU/GPU et les inscriptions par interrupteurs.

Le coordinateur se pilote en ligne de commande : `python3 -m meshinsight.compute migrate`, `enqueue`, `assemble`, `maintain` (production) ou `cycle` (contrôle qualité), et `offload` pour exécuter une tâche privée sur un worker de confiance. Sans worker ni Modal, tout se calcule sur place comme avant, et un échec du calcul distribué laisse le dernier rapport local en service.
