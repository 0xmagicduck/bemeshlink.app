# Méthode : comment les chiffres sont calculés

## Le problème des observateurs, concrètement

Le SNR qu'affiche un analyseur est celui du **dernier saut vers l'observateur** qui a capté le paquet. Il dépend donc du toit, de l'antenne et de la distance de cet observateur bien plus que du répéteur.

Sur les 47 observateurs, le biais propre de chaque récepteur va de **−6 dB à +10,5 dB**. Retirer un seul observateur déplace la médiane naïve de **2,4 dB**, contre **0,8 dB** pour la marge débiaisée.

## 1. Décodage et contrôle d'intégrité

Chaque paquet est décodé à partir de `raw_hex` :

- route sur 2 bits, type sur 4 bits, version sur 2 bits ;
- codes de transport ;
- `path_len` : taille de hachage sur 2 bits, nombre de sauts sur 6 bits ;
- chemin.

Le hachage MeshCore `sha256(type ‖ [path_len si TRACE] ‖ payload)[:8]` est recalculé puis comparé à celui de la source, et tout écart est rejeté. Une même transmission vue par N observateurs devient 1 paquet et N observations, chacune avec son SNR, son RSSI et son chemin.

## 2. Qui a relayé quoi : résolution des sauts

Un saut de chemin ne contient que les 1 à 3 premiers octets de la clé du relais. Sur 256 préfixes d'un octet, la région en occupe 77. Pour chaque paquet :

- les chemins de toutes les réceptions sont fusionnés en un **arbre de propagation** ;
- chaque nœud de l'arbre a pour candidats les répéteurs et salons dont la clé commence par ce préfixe (jamais les compagnons ni les capteurs), plus un état « inconnu » ;
- un a priori de liaison par la distance (mélange 0,85 × Exp(8 km) + 0,15 × Uniforme(80 km)) relie parents et enfants. L'origine signée et la position des observateurs servent d'**ancres** ;
- la propagation de croyance somme-produit (montée puis descente) donne la probabilité a posteriori de chaque candidat ;
- une deuxième passe ajoute l'a priori appris des arêtes fréquentes.

Un relais est crédité de sa probabilité, jamais d'un comptage de préfixe. Dans les données actuelles, 82 % des sauts ont une probabilité a posteriori ≥ 0,9.

## 3. Vivacité sans biais d'observateur

L'horloge ne compte pas en heures murales mais en **exposition**, c'est-à-dire le volume de paquets que captaient les observateurs qui entendent habituellement ce nœud. Si ces observateurs se taisent, le temps s'arrête pour le nœud.

La probabilité d'un silence aussi long chez un nœud en marche se calcule à partir de **ses propres intervalles** (résidu empirique pondéré par la longueur, avec une queue lissée). On retient la plus grande de deux estimations : la fenêtre de 24 h (en exposition) et **tout l'historique stocké du nœud** (table `hourly`, une ligne par heure suivie, jamais purgée, en heures). Un répéteur qui se tait chaque nuit n'est donc pas déclaré en panne à 3 h du matin, et un répéteur silencieux depuis plus de 24 h reste jugé sur ses relais passés au lieu de disparaître des pannes.

Pour qu'un nœud soit tombé, une panne doit s'être produite **pendant** le silence. L'a priori de panne vaut donc 1 − exp(−λ·t), où t est la durée murale du silence et λ une panne par répéteur et par mois (réglable : `"liveness": {"failures_per_day": …}`). Une accalmie de 20 minutes chez un répéteur très actif n'est plus une alerte ; des heures de silence chez un nœud qui relaie toutes les trois minutes en restent une.

Pendant un même silence, P(vivant) ne remonte jamais : sans paquet, aucun fait nouveau ne plaide pour le nœud. L'heure exacte du dernier signe de vie est gardée d'une exécution à l'autre, avec sa nature (relais ou annonce).

**Seuls les sauts certains comptent.** Un saut d'un octet désigne une dizaine de répéteurs à la fois ; la résolution choisit le plus probable, même quand le vrai relais n'est aucun d'eux, et ces attributions gardaient « en service » des répéteurs muets depuis des jours. Un répéteur qui a relayé pendant au moins 6 heures sous un préfixe de 2 octets ou plus qu'il est seul à porter est donc jugé sur ces relais-là et sur ses propres annonces (métrique `sure` de `hourly`, annonces comprises). Les autres (ancien firmware, préfixe de 2 octets partagé) restent jugés sur tous leurs relais. Au premier lancement, `backfill_sure_hours` recompte cette métrique dans les observations stockées.

**Clé remplacée.** Un répéteur réinstallé reçoit une nouvelle clé. L'ancienne passe en `retired`, sans panne, quand un nœud de même nom et de même rôle, à moins de 1 km, a donné signe de vie après elle et est apparu depuis (ou est le seul des deux entendu depuis 7 jours).

Statuts : up, uncertain, likely-down, down, idle (vu seulement par ses annonces), retired (7 jours sans signe de vie pour un nœud qui a un historique, 72 h sans preuve sinon, ou clé remplacée).

**Sept jours sans signe de vie** : le nœud quitte tout ce qui est publié (`without_gone`), sauf s'il sert encore d'observateur. Rien n'est effacé de la base : il revient avec son historique dès qu'il est entendu.

`detect_h` est le silence, en heures, au bout duquel P(vivant) passe sous 50 % : la vitesse à laquelle une panne de ce répéteur se voit. Au-delà de 24 h, le répéteur est entendu trop rarement pour être mesuré (`measurable` faux) : il garde son statut, mais ne compte ni dans la disponibilité moyenne, ni dans MTBF et MTTR, ni dans le pilier Fiabilité, ni dans le niveau de l'accueil.

**Historique des pannes** (`history.py`). Une panne garde son heure de déclaration (`start`) ; `last` donne le dernier signe de vie qui la précède. La disponibilité d'un répéteur mesurable compte la panne depuis ce dernier signe, dans la limite de `detect_h`, et seulement si le collecteur a reçu des paquets à chaque heure de l'intervalle. Une panne ne se termine que si le répéteur a vraiment été entendu. Les changements de règle sont datés (`uptime.breaks`) : les chiffres d'avant et d'après ne se comparent pas.

**Chance d'être entendu dans les 24 h** (`forecast.py`, champ `p_heard_24h`). P(vivant) ne se vérifie pas ; cette probabilité-ci, si, dès le lendemain. Une régression logistique sur huit grandeurs connues au moment du calcul est réajustée chaque jour sur 14 jours d'exécutions ; une prévision par jour est figée, puis notée (`validation.heard_24h`), à côté de P(vivant) lu comme la même prévision. Elle reste vide tant que 2 000 cas n'ont pas été observés avec les règles en cours. Elle ne décide d'aucun statut et n'entre dans aucun score : un répéteur sain peut rester un jour sans être entendu.

## 3 bis. Horloges des répéteurs

Chaque annonce porte l'heure du nœud, signée. Son décalage est l'heure signée moins l'instant d'émission : c'est la médiane des réceptions les plus directes, une fois retiré le décalage d'horloge propre à chaque observateur. Ces décalages sont calibrés sur les transmissions captées simultanément par plusieurs observateurs.

Lire la **dernière** annonce seule trompe. Un nœud sans RTC sauvegardée repart d'une date de firmware à chaque redémarrage : le 15 mai 2024 pour l'horloge volatile de MeshCore, la date de compilation pour les versions récentes. Il émet souvent une annonce dès le boot, avant que l'heure soit réglée de nouveau. La série est donc découpée à chaque saut de plus d'une heure, et seul le dernier tronçon est résumé, par la médiane de ses 5 dernières annonces. Les seuils sont ceux de CoreScope (ON8AR) : ≤ 5 min ok, ≤ 1 h dérive.

| Catégorie | Signification |
|---|---|
| ok / drift | ≤ 5 min / ≤ 1 h d'écart |
| wrong | horloge qui tourne mais décalée de plus d'une heure (souvent en avance) |
| reset | redémarré, horloge repartie à la date par défaut, alors qu'elle était juste avant : ce n'est pas une horloge cassée |
| unset | plus d'un jour de retard, jamais juste sur la semaine ; avec l'époque volatile, ce retard donne l'uptime |

Chaque remise à zéro compte comme un redémarrage. Plusieurs redémarrages dans la semaine trahissent souvent un problème d'alimentation (solaire, batterie).

## 4. Signal débiaisé

Pour chaque liaison (émetteur, récepteur, distance) :

```
SNR = μ + a[émetteur] + b[récepteur] + β·log10(d) + ε
```

Le modèle est ajusté en ridge par descente de coordonnées par blocs.

- **Liaisons observateur** : le dernier saut résolu vers l'observateur.
- **Liaisons mesurées par les répéteurs** : un DISCOVER_RESP contient le SNR *entrant* mesuré par le répéteur qui répond (783 échantillons). Les TRACE contiennent le SNR de chaque saut.

`a[émetteur]` est l'indice d'émission d'un répéteur, c'est-à-dire ce qu'il vaut une fois retirés la distance et la qualité de celui qui écoute. Ce modèle à effets fixes ne sert plus qu'à comparer les pentes : le pilier RF vient du modèle censuré (section 4 bis et score composite).

## 4 bis. Modèle radio censuré

L'onglet **Radio model** exploite le RSSI pour étalonner le bruit de chaque récepteur. Les lectures qui plafonnent restent des bornes inférieures quand le RSSI manque. Les réceptions en dessous du seuil de décodage sont estimées à partir de transmissions attestées par un autre observateur, pendant les créneaux actifs des observateurs qui journalisent plusieurs copies.

Les liens entre répéteurs viennent des arbres de diffusion (`radio.tree_attempts`). Un répéteur relaie la première copie qu'il décode : le saut qui le précède dans son chemin est une transmission décodée, et chaque saut plus haut une transmission qu'il a manquée. Seuls comptent les sauts résolus sans ambiguïté et les transmissions attestées ailleurs que par la branche du récepteur. Ces liens n'ont pas de SNR, mais ils couvrent toutes les paires de répéteurs que les diffusions traversent, et non les seules paires qui ont un observateur au bout.

Le modèle combine atténuation selon la distance, effets d'émission et de réception, ombrage et probabilité de blocage. Les paires qui n'ont jamais réussi à décoder apportent de l'information sur le blocage. Le graphique d'étalonnage compare les fréquences observées aux probabilités du modèle et à celles d'une correction monotone apprise sur d'autres groupes d'émetteurs. Le modèle physique utilise toute la fenêtre. Une validation temporelle reste nécessaire pour estimer sa précision à une date future.

Les paramètres `radio_model` règlent le facteur de bruit (`noise_figure_db`), le début du plafonnement (`sat_snr`), la distance maximale des tentatives inférées (`max_pair_km`), les écarts-types a priori des effets d'émission et de réception (`sigma_tx_db`, `sigma_rx_db`) et l'usage des liens de relais (`relay_links`, activé par défaut). L'onglet **Signal (debiased)** conserve l'estimateur sur les seules liaisons décodées et son diagnostic de sensibilité à chaque observateur.

L'analyse utilise le profil radio compatible le plus observé, à partir de la fréquence, de la largeur de bande, du SF et du codage. Le profil de chaque réception prime sur celui déclaré par l'observateur. Les réceptions de profil inconnu restent utilisables. Les émissions locales et les autres profils restent dans l'archive et leurs exclusions sont comptées dans **Data quality**.

## 4 ter. Couche apprise : arbres boostés sur la vraisemblance des liens

Le modèle radio laisse au hasard tout ce que la distance, les effets des deux nœuds et le relief n'expliquent pas : environ 8 à 10 dB d'ombrage d'un lien à l'autre. Une partie de ce « hasard » ne l'est pas. Une antenne masquée vers le nord-est perd tous ses liens dans cette direction ; un trajet au-dessus d'îlots denses et hauts perd plus qu'un trajet au-dessus de parcs. `meshinsight/learn.py` apprend cette part-là à partir de **toutes** les données du store : SNR décodés, lectures saturées, tentatives comptées qui ont échoué et paires qui n'ont jamais décodé.

- **La cible est la vraisemblance censurée du lien, pas un nombre.** Pour un lien de moyenne a priori m + F, l'identité de Fisher donne le gradient et la courbure de sa log-vraisemblance marginale à partir des moments a posteriori que le modèle radio sait déjà calculer. Des arbres de décision boostés (`meshinsight/ml.py`, en Python pur : histogrammes, pas de Newton, valeurs manquantes, sous-échantillonnage, arrêt précoce ; XGBoost sur GPU quand il est installé, voir « Calcul sur GPU ») font des pas de Newton sur cette somme. Chaque paire silencieuse pèse exactement l'information qu'elle porte, et une paire bloquée ne pèse que pour sa part « ouverte ».
- **L'ombrage d'un lien entendu suit une Student-t (ν = 4), comme dans le modèle radio** (depuis 2.22). Un saut attribué au mauvais nœud (préfixes de 1 octet partagés), une position fausse ou un épisode troposphérique donnent des liens entendus 40 à 100 dB au-dessus de ce que leur distance permet. Sous un a priori gaussien, ces quelques liens fixaient l'écart d'ombrage (14 à 15 dB hors échantillon au lieu de 8) et tiraient les arbres de toute leur force. La t est écrite comme un mélange de gaussiennes (8 échelles de précision, règle des trapèzes en log λ) : le gradient d'un aberrant est borné, et la courbure reste positive. Les paires muettes gardent l'a priori gaussien, dont la queue basse est déjà la composante « bloquée ». Le niveau des portables (étage rue) reste une moyenne. Sur 17 jours bruxellois, en validation croisée par paire, la t bat la gaussienne sur toutes les mesures : vraisemblance, AUC entendu/muet (0,982 → 0,985), erreur sur le SNR moyen (19,0 → 18,7 dB). Le détail est dans [docs/etude-modele-radio.md](etude-modele-radio.md).
- **L'historique passe le même filtre de plausibilité que la fenêtre** : une paire dont le SNR médian dépasse le plafond de l'espace libre à sa distance (+6 dB) est écartée (`learned.history.implausible`). Les effets des nœuds absents de la fenêtre sont estimés avec les poids t du modèle radio.
- **Les variables** sont celles qu'un lien de portable a aussi : distance, diffraction du relief aux hauteurs du lien, hauteur du récepteur, effets des deux nœuds, bâtiments et arbres aux deux bouts et le long du trajet (grille LiDAR), et le **résidu par secteur** de chaque nœud (moyenne rétrécie des résidus de ses autres liens dans la même direction à 45°, les deux rôles confondus).
- **Validation honnête.** Cinq groupes de paires donnent des prédictions hors échantillon : les effets des nœuds sont réajustés sans les liens mis de côté, et les résidus par secteur ne viennent que des liens d'entraînement. La physique et la couche apprise reçoivent chacune leur meilleur écart d'ombrage sur la même vraisemblance, et un facteur de calibrage κ est appris hors échantillon. La couche n'est appliquée que si elle gagne au moins `min_gain` nat par lien. L'AUC hors échantillon (paires entendues classées avant les paires muettes, parmi les paires aux tentatives comptées) est publiée à côté (`cv.auc_physical`, `cv.auc_learned`) : elle ne dépend pas de l'écart d'ombrage choisi. L'ombrage restant suit la loi de la variance totale (τ² = dispersion apprise² + τ restant²), si bien que la carte est redistribuée, pas gonflée.
- **Tout l'historique, pas seulement 24 h.** Dès que la fenêtre de 24 h ne chevauche plus le dernier jour conservé, ses liens radio sont rangés dans la table `link_days` (échantillon de 40 valeurs par lien et par jour, avec les décomptes exacts) : un bloc par jour, sans calcul supplémentaire. À l'entraînement, chaque paire orientée est fusionnée sur tous les jours où elle a été vue, ses tentatives et réussites étant mises à l'échelle de la part de valeurs gardée. La référence physique reste le modèle radio de la fenêtre courante, et seuls les nœuds absents de la fenêtre voient leur effet estimé sur l'historique. Réajuster tout le modèle sur des jours cumulés ne marche pas : une paire entendue une seule fois en deux semaines devient un lien « ouvert », et l'exposant d'affaiblissement tombe de 3,15 sur un jour à 1,5 (la borne) sur seize jours. Les arbres apprennent donc le résidu du modèle même auquel la carte l'ajoute. `python3 -m meshinsight learn-history` (avec `--region-code` et `--observations-db` pour une instance régionale) rejoue les jours que la base contient déjà, à raison de 3 à 5 s par jour. `"learned": {"history_days": …}` limite la profondeur (par défaut, tout).
- **Coût.** Les arbres sont réentraînés une fois par jour (`retrain_hours`, environ 40 s sur trois jours d'historique) et conservés dans le store, avec leurs résidus par secteur, entre les exécutions. L'ombrage restant est rapporté au modèle radio de la fenêtre courante.

Sur les données d'ON8AR du 6 décembre 2026 (5 704 liens, dont 278 entendus), la couche gagne +0,026 nat par lien hors échantillon et ramène l'erreur sur le SNR moyen des liens entendus de 26,0 à 23,7 dB. Le gain est réel mais modeste, et le même ordre de grandeur se retrouve sur l'instantané du 4 décembre. Les arbres s'appuient surtout sur l'effet de l'émetteur, puis sur les résidus par secteur.

**Les portables ne l'obtiennent que si le terrain la confirme.** Aucun lien d'entraînement n'est à 1,5 m : le niveau moyen du résidu pour un portable n'est pas identifiable, et appliquée telle quelle, la couche faisait passer la couverture « rue » de 9 % à 16 %. Elle est donc centrée sur la région (`device_shift`), puis n'entre dans « Puis-je me connecter ici ? » que lorsque les pings de wardriving montrent, sur les jours mis de côté, qu'elle prédit mieux qu'avec la physique seule (voir plus bas). L'onglet **Radio et signal** affiche les scores, ce qu'utilisent les arbres et les directions qui s'écartent le plus ; la section `learned` de l'API publie le tout. Les réglages se trouvent dans `"learned": {…}` (voir `learn.DEFAULTS`).

## 5. Topologie

Le graphe des liaisons est construit à partir des sauts consécutifs fiables (poids ≥ 2). La carte l'affiche sur un fond OpenStreetMap ; la forme de chaque nœud indique aussi son statut, pour rester lisible sans les couleurs. On en tire :

- les points d'articulation et les ponts (Tarjan itératif) ;
- l'**impact d'isolement**, c'est-à-dire qui perd le maillage principal si tel nœud tombe ;
- la centralité de Brandes, le k-core et la part des nœuds ayant au moins 2 voisins.

## 5 bis. Planifier les répéteurs et les observateurs

L'onglet **Planner** classe les sites par résilience, par habitants nouvellement couverts ou par un équilibre des deux. Un nouveau répéteur a une qualité de site incertaine (± l'écart des effets radio) commune à toutes ses liaisons ; les liaisons d'un même secteur de 45° comptent pour une chance. Un site est proposé dès qu'il rejoint le maillage principal avec une probabilité d'au moins 50 %, même sans liaison isolée à 50 % : c'est ce qui permet de proposer des sites dans les trous entre répéteurs. La résilience est une espérance sur les liaisons du site, la couverture compte les habitants (Kontur Population, CC BY 4.0, fichier `meshinsight/belgium-population.json.gz` reconstruit par `scripts/build_population.py`). Chaque site indique aussi la qualité de site nécessaire pour se raccorder à 50 % et 90 %. Le graphe des relais inclut les liaisons vues trop rarement pour la topologie mais plausibles pour le modèle radio. Un répéteur actif sans aucune liaison observée, mais que le modèle place déjà à portée du maillage principal, est listé à part (`planner.unobserved`) : le « raccorder » ne rapporte rien. La grille ne sert que de présélection : chaque site affiché est essayé en 25 points de sa maille, et ses habitants sont comptés à leur point de population avec le modèle de « Puis-je me connecter ici ? ». `planner.provinces` donne le meilleur site raccordable de chaque province. La carte et le formulaire de coordonnées refont dans la page le calcul de la grille, sans ce comptage fin. Les listes d'améliorations et de sites d'observation ciblent respectivement les répéteurs existants et les zones faiblement observées.

`grid_km`, `margin_km` et `spacing_km` règlent le maillage des candidats et leur espacement. `p_join` fixe la probabilité de raccordement exigée et `p_link` le seuil d'une liaison « probable ». `companion_offset_db`, `new_node_offset_db` et `upgrade_db` règlent les scénarios radio ; `site_sigma_db` (4 dB) est l’incertitude d’un site que personne n’a mesuré, sur la carte de couverture aussi ; `coverage_floor` écarte les liaisons portatives trop improbables. `picks` et `top` limitent les listes, `draws` fixe le nombre de tirages de résilience. `blind_observers` fixe le nombre maximal d'observateurs d'un répéteur considéré comme insuffisamment observé. `population_file` (racine de la configuration) remplace la grille de population.

Le planificateur utilise la distance, les effets radio estimés et le profil d’altitude disponible. Les résultats restent des hypothèses à vérifier sur place pour l'altitude, le relief, les obstacles et le montage d'antenne.

## Limites connues

- **Les tentatives radio sont inférées**. Si aucun observateur n'entend la transmission, elle échappe au modèle. Une interruption de collecte ou l'émission d'un répéteur pendant une écoute peut ressembler à un échec de réception. La couverture, le blocage et le seuil restent des estimations.
- **Le temps d'antenne est une borne inférieure** : une transmission qu'aucun observateur n'entend n'est pas comptée.
- **La référence du pilier flux** est la médiane par heure de la journée sur les 28 derniers jours. Tant qu'il n'y a pas au moins deux jours d'historique pour une même heure, la moyenne de la fenêtre la remplace.
- **Les répéteurs sans position** ne sont résolus que par élimination, avec un a priori plus faible.
- **Le gain hors échantillon de la couche apprise reste modeste** (environ 0,03 nat par lien) : l'effet propre de chaque nœud en explique déjà l'essentiel, et la position de beaucoup de nœuds n'est connue qu'à quelques centaines de mètres près.
- **Le serveur ne déchiffre jamais les contenus chiffrés** (la page [Canaux](#canaux), si elle est activée, le fait dans le navigateur du visiteur) : seuls l'en-tête, le chemin et les champs publics (annonces, TRACE, découverte) sont exploités.
- **La page est un instantané.** Son âge s'affiche dans l'en-tête, et un bandeau apparaît au-delà de 2 h sans collecte. Un analyseur en direct montrera alors des annonces plus récentes : comparez d'abord l'heure de génération.
- **Les compteurs de relais d'un analyseur ne sont pas comparables** : ceux d'ON8AR attribuent un saut à chaque nœud dont la clé commence par le préfixe. Un nœud bruxellois qui partage un octet avec un relais allemand très actif y affiche ainsi des centaines de relais qui ne sont pas les siens.
