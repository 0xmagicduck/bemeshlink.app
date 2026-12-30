# Méthode : comment les chiffres sont calculés

Ce guide explique d'où viennent les chiffres du tableau de bord : décodage des paquets, attribution des sauts, état des répéteurs, horloges, signal, modèle radio, couche apprise, topologie et planificateur. Il s'adresse à qui veut comprendre ou vérifier un chiffre, et à qui modifie les modèles. Les sections suivent l'ordre du calcul.

D'autres guides complètent celui-ci :

- [Le score de santé](score.md) : comment ces mesures deviennent une note ;
- [Modèle radio](etude-modele-radio.md) : état de l'art, expériences et mesures ;
- [Modèle de production](modele-production.md) : ce que le wardriving corrige, et comment la correction est jugée ;
- [Relief, bâtiments et arbres](terrain.md) : les grilles qui servent aux prédictions ;
- [Architecture](architecture.md) : le rôle de chaque module.

## Pourquoi le SNR d'un analyseur trompe

Le SNR qu'affiche un analyseur est celui du **dernier saut vers l'observateur** qui a capté le paquet. Il dépend donc du toit, de l'antenne et de la distance de cet observateur bien plus que du répéteur.

Sur les 47 observateurs de l'instantané du 4 décembre 2026, le biais propre de chaque récepteur va de **−6 dB à +10,5 dB**. Retirer un seul observateur déplace la médiane naïve de **2,4 dB**, contre **0,8 dB** pour la marge débiaisée.

## Décodage et contrôle d'intégrité des paquets

Chaque paquet est décodé à partir de `raw_hex` (`decoder.py`) :

- route sur 2 bits, type sur 4 bits, version sur 2 bits ;
- codes de transport, sur 4 octets, pour les deux routes qui en portent ;
- `path_len` : taille de hachage sur 2 bits, nombre de sauts sur 6 bits. Une taille de 1 à 3 octets est valide, la valeur 4 est réservée et le paquet est rejeté ;
- chemin. Un TRACE porte à la place un octet de SNR par saut.

Le hachage MeshCore `sha256(type ‖ [path_len si TRACE] ‖ payload)[:8]` est recalculé puis comparé à celui de la source, et tout écart est rejeté. La signature des annonces est vérifiée (`ed25519.py`).

Une même transmission vue par N observateurs devient 1 paquet et N observations, chacune avec son SNR, son RSSI et son chemin.

## Qui a relayé quoi : résolution des sauts

Un saut de chemin ne contient que les 1 à 3 premiers octets de la clé du relais. Sur 256 préfixes d'un octet, la région bruxelloise en occupait 77 le 4 décembre 2026 : un préfixe désigne souvent plusieurs répéteurs. Pour chaque paquet (`resolve.py`) :

1. Les chemins de toutes les réceptions sont fusionnés en un **arbre de propagation**.
2. Chaque nœud de l'arbre a pour candidats les répéteurs et salons dont la clé commence par ce préfixe (jamais les compagnons ni les capteurs), plus un état « inconnu ».
3. Un a priori de liaison par la distance relie parents et enfants. L'origine signée et la position des observateurs servent d'**ancres**. Un observateur qui est lui-même un répéteur rend le saut voisin presque certain.
4. La propagation de croyance somme-produit (montée puis descente) donne la probabilité a posteriori de chaque candidat et de chaque paire de relais.
5. Une deuxième passe ajoute la mémoire des liaisons déjà vues.

Un relais est crédité de sa probabilité, jamais d'un comptage de préfixe. Le chemin affiché est le chemin complet le plus probable (Viterbi), et un saut est dit sûr à partir de 60 %. Dans les données du 4 décembre 2026, 82 % des sauts ont une probabilité a posteriori ≥ 0,9.

### A priori de distance, part d'inconnus et rôles

Ces trois grandeurs s'apprennent sur les données. Les sauts de 2 ou 3 octets qui ne désignent qu'un seul relais servent de vérité. Chaque exécution garde 80 % de la valeur précédente et prend 20 % de la nouvelle, pour qu'une fenêtre atypique ne la déplace pas.

- **Distance.** La plausibilité d'une liaison est estimée par tranche de distance (16 tranches, jusqu'à 400 km). Elle ne peut pas croître avec la distance. Avec moins de 20 paires liées dans la fenêtre, l'exécution reprend la loi précédente. Le point de départ est le mélange 0,85 × Exp(8 km) + 0,15 × Uniforme(80 km), avec une queue très faible jusqu'à 140 km.
- **Inconnu.** La part de relais absents du répertoire part de 3 % et reste entre 0,5 et 25 %. Elle est apprise à partir de 50 sauts de plusieurs octets, puis divisée par le nombre de préfixes possibles (256 par octet).
- **Rôle.** Le poids d'un salon par rapport à un répéteur est appris de la même façon.

### Mémoire des liaisons déjà vues

Une première passe, sans mémoire, retient les paires de relais dont la probabilité conjointe atteint 0,9. Leur compte est gardé dans la base avec une demi-vie de 7 jours. La passe finale multiplie la plausibilité d'une liaison par `(1 + n)^0,6 × (1 + s)^0,4`, où `n` est ce compte et `s` celui des passages sans ambiguïté, tous deux plafonnés à 200.

Après un changement de règle ou un import, `python3 -m meshinsight memory-rebuild --days 7` recompte cette mémoire dans les observations stockées (de 1 à 30 jours).

### Vérification de l'attribution

À chaque exécution, jusqu'à 400 paquets aux sauts de 2 ou 3 octets sont tronqués à 1 octet, résolus de nouveau, puis comparés à la vérité. L'exactitude et l'erreur de calibration s'affichent dans **Qualité des données**, avec la courbe **Plausibilité d'un lien selon la distance**.

## Un répéteur est-il en service ?

Cette section décrit la vivacité : la probabilité qu'un répéteur silencieux marche encore, le statut qui en découle et l'historique des pannes (`analysis.py`, `history.py`).

### P(vivant) : un silence mesuré en exposition

L'horloge ne compte pas en heures murales mais en **exposition**, c'est-à-dire le volume de paquets que captaient les observateurs qui entendent habituellement ce nœud. Si ces observateurs se taisent, le temps s'arrête pour le nœud. Les 5 dernières minutes de la fenêtre sont ignorées, le temps que les observations arrivent.

La probabilité d'un silence aussi long chez un nœud en marche se calcule à partir de **ses propres intervalles** (résidu empirique pondéré par la longueur, avec une queue lissée). On retient la plus grande de deux estimations :

- la fenêtre de 24 h, en exposition ;
- **tout l'historique stocké du nœud**, en heures, dès qu'il compte 6 heures actives (table `hourly`, une ligne par heure suivie, jamais purgée).

Un répéteur qui se tait chaque nuit n'est donc pas déclaré en panne à 3 h du matin, et un répéteur silencieux depuis plus de 24 h reste jugé sur ses relais passés au lieu de disparaître des pannes.

Pour qu'un nœud soit tombé, une panne doit s'être produite **pendant** le silence. L'a priori de panne vaut donc 1 − exp(−λ·t), où t est la durée murale du silence et λ une panne par répéteur et par mois (réglable : `"liveness": {"failures_per_day": …}`, 1/30 par défaut). Une accalmie de 20 minutes chez un répéteur très actif n'est pas une alerte ; des heures de silence chez un nœud qui relaie toutes les trois minutes en sont une. Un silence de moins de 15 minutes ne dégrade jamais un statut.

Pendant un même silence, P(vivant) ne remonte jamais : sans paquet, aucun fait nouveau ne plaide pour le nœud. L'heure exacte du dernier signe de vie est gardée d'une exécution à l'autre, avec sa nature (relais ou annonce).

### Statuts d'un répéteur

| Statut | Condition |
|---|---|
| `up` | P(vivant) ≥ 90 % |
| `uncertain` | P(vivant) de 50 à 90 % |
| `likely-down` | P(vivant) de 10 à 50 % |
| `down` | P(vivant) < 10 % |
| `idle` | rien dans la fenêtre et trop peu d'historique pour juger, mais une annonce de moins de 72 h |
| `retired` | 7 jours sans signe de vie pour un nœud qui a un historique, 72 h sans preuve sinon, ou clé remplacée |

**Sept jours sans signe de vie** : le nœud quitte tout ce qui est publié (`without_gone`), sauf s'il sert encore d'observateur. Rien n'est effacé de la base : il revient avec son historique dès qu'il est entendu.

### Seuls les relais certains prouvent qu'un répéteur vit

Un saut d'un octet désigne une dizaine de répéteurs à la fois. La résolution choisit le plus probable, même quand le vrai relais n'est aucun d'eux, et ces attributions gardaient « en service » des répéteurs muets depuis des jours.

Un répéteur qui a relayé pendant au moins 6 heures sous un préfixe de 2 octets ou plus qu'il est seul à porter est donc jugé sur ces relais-là et sur ses propres annonces (métrique `sure` de `hourly`, annonces comprises). Les autres (ancien firmware, préfixe de 2 octets partagé) restent jugés sur tous leurs relais. Au premier lancement, `backfill_sure_hours` recompte cette métrique dans les observations stockées.

### Répéteur réinstallé : la clé remplacée

Un répéteur réinstallé reçoit une nouvelle clé. L'ancienne passe en `retired`, sans panne, quand un nœud de même nom et de même rôle, à moins de 1 km, a donné signe de vie après elle et est apparu depuis (ou est le seul des deux entendu depuis 7 jours).

### Au bout de combien de temps une panne se voit (`detect_h`)

`detect_h` est le silence, en heures, au bout duquel P(vivant) passe sous 50 % : la vitesse à laquelle une panne de ce répéteur se voit. Le champ reste vide au-delà de 7 jours.

Au-delà de 24 h, le répéteur est entendu trop rarement pour être mesuré (`measurable` faux). Il garde son statut, mais ne compte ni dans la disponibilité moyenne, ni dans MTBF et MTTR, ni dans le pilier Fiabilité, ni dans le niveau de l'accueil.

### Historique des pannes, disponibilité, MTBF et MTTR

`history.py` relit les statuts enregistrés à chaque exécution.

- **Heures connues.** Un statut vaut jusqu'à l'exécution suivante, une heure au plus. `up` et `uncertain` comptent en service, `likely-down` et `down` en panne. Un trou plus long ne compte ni en service ni en panne, comme les statuts `idle` et `retired`.
- **Panne.** Elle demande au moins deux exécutions et 30 minutes. Deux pannes séparées de moins de 30 minutes n'en font qu'une. Elle ne se termine que si le répéteur a vraiment été entendu.
- **Dates d'une panne.** `start` est l'heure de déclaration ; `last` donne le dernier signe de vie qui la précède.
- **Disponibilité**, sur 7 et 30 jours, à partir d'une heure connue. Pour un répéteur mesurable, elle compte la panne depuis le dernier signe de vie, dans la limite de `detect_h`, et seulement si le collecteur a reçu des paquets à chaque heure de l'intervalle.
- **MTBF et MTTR.** Le MTBF est le temps en service divisé par le nombre de pannes, le MTTR la durée moyenne des pannes terminées. La médiane de durée (Kaplan–Meier) tient aussi compte des pannes en cours.
- **Comparaison de deux semaines.** Elle n'apparaît que pour les répéteurs dont 48 h sont connues chaque semaine, avec une collecte présente au moins 80 % du temps et sans changement de règle entre les deux.

Les changements de règle sont datés (`uptime.breaks`) et la règle en cours est numérotée (`uptime.rules`) : les chiffres d'avant et d'après ne se comparent pas.

### Chance d'être entendu dans les 24 h

P(vivant) ne se vérifie pas ; cette probabilité-ci, si, dès le lendemain (`forecast.py`, champ `p_heard_24h`). Une régression logistique sur sept grandeurs connues au moment du calcul, plus une constante, est réajustée chaque jour sur 14 jours d'exécutions.

Une prévision par jour est figée, puis notée sur 14 jours (`validation.heard_24h`), à côté de P(vivant) lu comme la même prévision. Le résultat s'affiche dans **Validation du modèle**. La prévision reste vide tant que 2 000 cas n'ont pas été observés avec les règles en cours.

Elle ne décide d'aucun statut et n'entre dans aucun score : un répéteur sain peut rester un jour sans être entendu.

## Horloges des répéteurs

Chaque annonce porte l'heure du nœud, signée. Son décalage est l'heure signée moins l'instant d'émission : c'est la médiane des réceptions les plus directes, une fois retiré le décalage d'horloge propre à chaque observateur. Ces décalages sont calibrés sur les transmissions captées simultanément par au moins trois observateurs, à partir de dix transmissions de ce type.

Lire la **dernière** annonce seule trompe. Un nœud sans RTC sauvegardée repart d'une date de firmware à chaque redémarrage : le 15 mai 2024 pour l'horloge volatile de MeshCore, la date de compilation pour les versions récentes. Il émet souvent une annonce dès le boot, avant que l'heure soit réglée de nouveau.

Les annonces des 7 derniers jours sont donc découpées à chaque saut de plus d'une heure, et seul le dernier tronçon est résumé, par la médiane de ses 5 dernières annonces. La dérive par jour demande au moins 3 annonces sur 12 h. Les seuils sont ceux de CoreScope (ON8AR) : ≤ 5 min ok, ≤ 1 h dérive.

| Catégorie | Signification |
|---|---|
| ok / drift | ≤ 5 min / ≤ 1 h d'écart |
| wrong | horloge qui tourne mais décalée de plus d'une heure (souvent en avance) |
| reset | redémarré, horloge repartie à la date par défaut, alors qu'elle était juste avant : ce n'est pas une horloge cassée |
| unset | plus d'un jour de retard, jamais juste sur la semaine ; avec l'époque volatile, ce retard donne l'uptime |

Chaque remise à zéro compte comme un redémarrage. Plusieurs redémarrages dans la semaine trahissent souvent un problème d'alimentation (solaire, batterie). Le tableau est dans **Qualité des données**, sous **Horloges des répéteurs**.

## Signal corrigé des observateurs

Pour chaque liaison (émetteur, récepteur, distance) d'au moins deux mesures (`signal.py`) :

```
SNR = μ + a[émetteur] + b[récepteur] + β·log10(d) + ε
```

Le modèle est ajusté en ridge, par descente de coordonnées par blocs, sur le SNR médian de chaque liaison. Une liaison pèse la racine de son nombre de mesures, plafonné à 25.

- **Liaisons observateur** : le dernier saut résolu vers l'observateur.
- **Liaisons mesurées par les répéteurs** : un DISCOVER_RESP contient le SNR *entrant* mesuré par le répéteur qui répond (783 échantillons le 4 décembre 2026). Les TRACE contiennent le SNR de chaque saut.

`a[émetteur]` est l'indice d'émission d'un répéteur, c'est-à-dire ce qu'il vaut une fois retirés la distance et la qualité de celui qui écoute.

Ce modèle à effets fixes sert de diagnostic : la partie **Signal corrigé** de la vue **Radio et signal** montre son résultat et sa sensibilité à chaque observateur. Le [pilier RF du score](score.md#rf) vient du modèle censuré ci-dessous, et ne revient à celui-ci que si le modèle censuré n'a pas pu être ajusté.

## Modèle radio censuré

La vue **Radio et signal** montre ce modèle (`radio.py`). Il combine atténuation selon la distance, effets d'émission et de réception, ombrage et probabilité de blocage.

### Les données : lectures plafonnées et réceptions manquées

- **Bruit.** Le RSSI sert à étalonner le bruit de chaque récepteur.
- **Plafond.** Les lectures de SNR qui plafonnent restent des bornes inférieures quand le RSSI manque.
- **Réceptions manquées.** Elles sont estimées à partir de transmissions attestées par un autre observateur, pendant les créneaux actifs des observateurs qui journalisent plusieurs copies : au moins 5 % de leurs paquets en plusieurs exemplaires, et au moins 300 paquets.
- **Seuil de décodage.** Il vient des SNR les plus faibles réellement décodés, à partir de 500 lectures, sans descendre à plus de 4 dB sous la fiche technique (−10 dB en SF8).
- **Liens invraisemblables.** Une liaison dont le SNR médian dépasse de plus de 6 dB ce que l'espace libre permet à sa distance est écartée et listée.
- **Positions suspectes.** Un répéteur qui a déménagé au moins deux fois de plus de 2 km en 30 jours (`mobile`), ou dont toutes les liaisons, cinq au moins, dépassent 30 km (`doubtful`), n'entre ni dans l'ajustement, ni dans la couverture, ni dans le planificateur.

L'analyse utilise le profil radio compatible le plus observé, à partir de la fréquence, de la largeur de bande, du SF et du codage. Le profil de chaque réception prime sur celui déclaré par l'observateur. Les réceptions de profil inconnu restent utilisables. Les émissions locales et les autres profils restent dans l'archive, et leurs exclusions sont comptées dans **Qualité des données**.

### Les liens entre répéteurs

Ils viennent des arbres de diffusion (`radio.tree_attempts`). Un répéteur relaie la première copie qu'il décode : le saut qui le précède dans son chemin est une transmission décodée, et chaque saut plus haut une transmission qu'il a manquée.

Seuls comptent les sauts résolus sans ambiguïté et les transmissions attestées ailleurs que par la branche du récepteur. Une paire entre dans le modèle à partir de 10 transmissions. Ces liens n'ont pas de SNR, mais ils couvrent toutes les paires de répéteurs que les diffusions traversent, et non les seules paires qui ont un observateur au bout.

### Ajustement et étalonnage

- Les paires qui n'ont jamais réussi à décoder apportent de l'information sur le blocage. Le blocage a son propre niveau pour les liens entre répéteurs.
- L'ombrage des liens entendus suit une Student-t (ν = 4), et l'exposant d'affaiblissement reste entre 1,5 et 6.
- L'ajustement repart de zéro une fois par jour ; les autres exécutions partent du précédent.
- Le graphique d'étalonnage compare les fréquences observées aux probabilités du modèle et à celles d'une correction monotone apprise sur d'autres groupes d'émetteurs (cinq groupes).

Le modèle physique utilise toute la fenêtre. Une validation temporelle reste nécessaire pour estimer sa précision à une date future.

### Réglages `radio_model`

| Clé | Défaut | Rôle |
|---|---|---|
| `noise_figure_db` | 6 | facteur de bruit des récepteurs |
| `sat_snr` | 10 | SNR (dB) où commence le plafonnement |
| `max_pair_km` | 60 | distance maximale des tentatives inférées |
| `sigma_tx_db` | 8 | écart-type a priori des effets d'émission |
| `sigma_rx_db` | 6 | écart-type a priori des effets de réception |
| `relay_links` | `true` | usage des liens de relais |

## Couche apprise : arbres boostés sur la vraisemblance des liens

Le modèle radio laisse au hasard tout ce que la distance, les effets des deux nœuds et le relief n'expliquent pas : environ 8 à 10 dB d'ombrage d'un lien à l'autre. Une partie de ce « hasard » ne l'est pas. Une antenne masquée vers le nord-est perd tous ses liens dans cette direction ; un trajet au-dessus d'îlots denses et hauts perd plus qu'un trajet au-dessus de parcs.

`meshinsight/learn.py` apprend cette part-là à partir de **toutes** les données du store : SNR décodés, lectures saturées, tentatives comptées qui ont échoué et paires qui n'ont jamais décodé. La vue **Radio et signal** affiche les scores, ce qu'utilisent les arbres et les directions qui s'écartent le plus ; la section `learned` de l'API publie le tout.

### La cible : la vraisemblance censurée du lien

La cible n'est pas un nombre. Pour un lien de moyenne a priori m + F, l'identité de Fisher donne le gradient et la courbure de sa log-vraisemblance marginale à partir des moments a posteriori que le modèle radio sait déjà calculer. Des arbres de décision boostés font des pas de Newton sur cette somme. Chaque paire silencieuse pèse exactement l'information qu'elle porte, et une paire bloquée ne pèse que pour sa part « ouverte ». La correction d'un lien est limitée à ±15 dB.

Les arbres sont entraînés par `meshinsight/ml.py`, en Python pur (histogrammes, pas de Newton, valeurs manquantes, sous-échantillonnage, arrêt précoce), ou par XGBoost quand il est installé, sur GPU s'il y en a un (voir [Calcul sur GPU](performances.md#calcul-sur-gpu-et-sur-numpy)).

### Un ombrage à queue lourde (Student-t)

L'ombrage d'un lien entendu suit une Student-t (ν = 4), comme dans le modèle radio (depuis 2.22). Un saut attribué au mauvais nœud (préfixes de 1 octet partagés), une position fausse ou un épisode troposphérique donnent des liens entendus 40 à 100 dB au-dessus de ce que leur distance permet. Sous un a priori gaussien, ces quelques liens fixaient l'écart d'ombrage (14 à 15 dB hors échantillon au lieu de 8) et tiraient les arbres de toute leur force.

La t est écrite comme un mélange de gaussiennes (8 échelles de précision, règle des trapèzes en log λ) : le gradient d'un aberrant est borné, et la courbure reste positive. Les paires muettes gardent l'a priori gaussien, dont la queue basse est déjà la composante « bloquée ». Le niveau des portables (étage rue) reste une moyenne.

Sur 17 jours bruxellois, en validation croisée par paire, la t bat la gaussienne sur toutes les mesures : vraisemblance, AUC entendu/muet (0,982 → 0,985), erreur sur le SNR moyen (19,0 → 18,7 dB). Le détail est dans l'[étude du modèle radio](etude-modele-radio.md).

### Les variables des arbres

Ce sont celles qu'un lien de portable a aussi :

- distance ;
- diffraction du relief aux hauteurs du lien, et hauteur du récepteur ;
- effets des deux nœuds ;
- bâtiments et arbres aux deux bouts et le long du trajet (grille LiDAR) ;
- **résidu par secteur** de chaque nœud : moyenne rétrécie des résidus de ses autres liens dans la même direction à 45°, les deux rôles confondus.

### Validation : la couche doit battre la physique

Cinq groupes de paires donnent des prédictions hors échantillon : les effets des nœuds sont réajustés sans les liens mis de côté, et les résidus par secteur ne viennent que des liens d'entraînement. La physique et la couche apprise reçoivent chacune leur meilleur écart d'ombrage sur la même vraisemblance, et un facteur de calibrage κ est appris hors échantillon.

La couche n'est appliquée que si elle gagne au moins `min_gain` nat par lien (0,002 par défaut). L'AUC hors échantillon (paires entendues classées avant les paires muettes, parmi les paires aux tentatives comptées) est publiée à côté (`cv.auc_physical`, `cv.auc_learned`) : elle ne dépend pas de l'écart d'ombrage choisi.

L'ombrage restant est celui du modèle radio multiplié par le rapport mesuré sur les liens mis de côté (`cv.tau_ratio`, gardé entre 0,5 et 1). Avant la 2.17, il était déduit de la dispersion des arbres sur leurs propres liens, ce qui rendait les cartes trop sûres d'elles.

### Tout l'historique des liens, pas seulement 24 h

Dès que la fenêtre de 24 h ne chevauche plus le dernier jour conservé, ses liens radio sont rangés dans la table `link_days` : un bloc par jour, avec un échantillon de 40 valeurs par lien et les décomptes exacts, sans calcul supplémentaire. À l'entraînement, chaque paire orientée est fusionnée sur tous les jours où elle a été vue (60 valeurs au plus), ses tentatives et réussites étant mises à l'échelle de la part de valeurs gardée.

L'historique passe le même filtre de plausibilité que la fenêtre : une paire dont le SNR médian dépasse le plafond de l'espace libre à sa distance (+6 dB) est écartée (`learned.history.implausible`).

La référence physique reste le modèle radio de la fenêtre courante, et seuls les nœuds absents de la fenêtre voient leur effet estimé sur l'historique, avec les poids t du modèle radio. Réajuster tout le modèle sur des jours cumulés ne marche pas : une paire entendue une seule fois en deux semaines devient un lien « ouvert », et l'exposant d'affaiblissement tombe de 3,15 sur un jour à 1,5 (la borne) sur seize jours. Les arbres apprennent donc le résidu du modèle même auquel la carte l'ajoute.

Pour remplir la table à partir des jours que la base contient déjà :

```bash
python3 -m meshinsight learn-history
```

La commande prend 3 à 5 s par jour rejoué ; `--days` limite le nombre de jours. Ajoutez `--region-code` et `--observations-db` pour une instance régionale. `"learned": {"history_days": …}` limite la profondeur (par défaut, tout).

### Réentraînement et coût

Les arbres sont réentraînés une fois par jour (`retrain_hours`), et plus tôt dans deux cas :

- les liens de rue ont augmenté de 20 %, plus 20 liens ;
- la physique sous ces liens a dérivé de 3 dB, avec au moins 6 h entre deux réentraînements dus à cette dérive.

Un entraînement prenait environ 40 s sur trois jours d'historique le 6 décembre 2026. Il peut aussi se faire [sur une machine distante](performances.md) (`"learned": {"remote": …}`). Les arbres sont conservés dans le store, avec leurs résidus par secteur, entre les exécutions, et l'ombrage restant est rapporté au modèle radio de la fenêtre courante. Les réglages se trouvent dans `"learned": {…}` (voir `learn.DEFAULTS`).

### Gain mesuré

Sur les données d'ON8AR du 6 décembre 2026 (5 704 liens, dont 278 entendus), la couche gagne +0,026 nat par lien hors échantillon et ramène l'erreur sur le SNR moyen des liens entendus de 26,0 à 23,7 dB. Le gain est réel mais modeste, et le même ordre de grandeur se retrouve sur l'instantané du 4 décembre. Les arbres s'appuient surtout sur l'effet de l'émetteur, puis sur les résidus par secteur. L'étude sur 17 jours donne 0,048 nat par lien ([résultats](etude-modele-radio.md)).

### Portables dans la rue : le wardriving tranche

Les liens entre répéteurs ne disent rien du niveau d'un portable à 1,5 m du sol. Appliquée telle quelle, la couche faisait passer la couverture « rue » de 9 % à 16 % (6 décembre 2026). Trois garde-fous en découlent :

- **Un étage rue.** Les découvertes et les échos des relevés de [wardriving](wardriving.md) forment des liens de rue. Ils entraînent un second étage, avec un effet propre à chaque répéteur. Il ne sert qu'aux récepteurs sous 3,25 m : les liens entre répéteurs ne bougent pas. Il n'est appliqué que s'il gagne sur des carrés de terrain mis de côté.
- **Un centrage régional.** Sans lien de rue, la couche est centrée sur la région (`device_shift`), pour ne pas inventer un niveau moyen.
- **Une confirmation par les pings.** La couche n'entre dans « Puis-je me connecter ici ? » que lorsque les pings mis de côté montrent qu'elle prédit mieux que la physique seule. Un verdict défavorable sur les pings suivants la retire.

Le détail de ces étapes et leurs réglages sont dans [Modèle de production](modele-production.md).

## Position des répéteurs

Les distances partent de la position que chaque nœud annonce. Deux estimateurs la contrôlent :

- `localization.py` lit les signaux reçus par les stations fixes et le wardriving. Une correction acceptée sert aux distances et aux modèles, si son rayon ne dépasse pas 3 km (`max_radius_km`) ;
- `placement.py` lit les liens entre répéteurs. C'est un diagnostic : il ne déplace rien dans les modèles, sauf si `links_apply` est activé (`false` par défaut).

Les coordonnées estimées ne sont jamais publiées, et un nœud qui n'annonce pas de position n'est jamais placé. Les positions des compagnons et des capteurs sont arrondies à environ 1 km. La méthode, les critères et les erreurs mesurées sont dans [Localisation des répéteurs](architecture.md#localisation-des-répéteurs).

## Topologie : le graphe des liaisons

Le graphe des liaisons est construit à partir des sauts consécutifs fiables (`graph.py`) : une paire compte dans un paquet si sa probabilité atteint 50 %, et une liaison est retenue à partir d'un poids de 2 paquets. Une paire distante de plus de 160 km est refusée. La carte l'affiche sur un fond OpenStreetMap ; la forme de chaque nœud indique aussi son statut, pour rester lisible sans les couleurs. On en tire :

- les points d'articulation et les ponts (Tarjan itératif). Ils doivent l'être dans le graphe du jour et dans celui de la semaine ;
- l'**impact d'isolement**, c'est-à-dire qui perd le maillage principal si tel nœud tombe ;
- la centralité de Brandes, le k-core et la part des nœuds ayant au moins 2 voisins.

## Planifier les répéteurs et les observateurs

La vue **Planification** (`planner.py`) classe les sites par résilience, par habitants nouvellement couverts ou par un équilibre des deux.

### Comment un site est évalué

- **Raccordement.** Un site est proposé dès qu'il rejoint le maillage principal avec une probabilité d'au moins 50 %, même sans liaison isolée à 50 % : c'est ce qui permet de proposer des sites dans les trous entre répéteurs. Chaque site indique aussi la qualité de site nécessaire pour se raccorder à 50 % et 90 %.
- **Incertitude.** Un nouveau répéteur a une qualité de site incertaine, commune à toutes ses liaisons (`site_sigma_db`, ± 4 dB). Les liaisons d'un même secteur de 45° comptent pour une chance.
- **Résilience.** C'est une espérance sur les liaisons du site : 4 points par répéteur raccordé au maillage principal, 3 par répéteur qu'une seule panne n'isole plus, 1 par répéteur qui gagne un second voisin.
- **Couverture.** Elle compte les habitants (Kontur Population, CC BY 4.0, fichier `meshinsight/belgium-population.json.gz` reconstruit par `scripts/build_population.py`).
- **Point exact.** La grille ne sert que de présélection. Chaque site affiché est essayé en 25 points de sa maille, dans la même province, et ses habitants sont comptés à leur point de population avec le modèle de « Puis-je me connecter ici ? ».

Le graphe des relais inclut les liaisons vues trop rarement pour la topologie mais plausibles pour le modèle radio (au moins 20 % dans les deux sens), et celles de la semaine écoulée. Un répéteur actif sans aucune liaison observée, mais que le modèle place déjà à portée du maillage principal, est listé à part (`planner.unobserved`) : le « raccorder » ne rapporte rien.

### Listes publiées et essai d'un site

- `planner.provinces` donne le meilleur site raccordable de chaque province.
- La liste d'améliorations vise les répéteurs existants (15 au plus) et celle des sites d'observation les zones faiblement observées (5 au plus).
- La carte et le formulaire de coordonnées refont dans la page le calcul de la grille, sans le comptage fin des habitants.

### Réglages `planner`

| Clé | Défaut | Rôle |
|---|---|---|
| `grid_km` | 1,5 | maille des candidats, en km (le calcul refuse une grille de plus de 50 000 cases : augmentez-la pour une grande région) |
| `margin_km` | 3 | marge autour de la région |
| `spacing_km` | 3 | espacement minimal entre deux sites proposés |
| `p_join` | 0,5 | probabilité de raccordement exigée |
| `p_link` | 0,5 | seuil d'une liaison « probable » |
| `companion_offset_db` | −20 | portable dans la rue, par rapport à un nœud moyen |
| `new_node_offset_db` | 0 | nouveau répéteur, par rapport à un nœud moyen |
| `upgrade_db` | 6 | gain supposé d'une amélioration |
| `site_sigma_db` | 4 | incertitude d'un site que personne n'a mesuré, sur la carte de couverture aussi |
| `coverage_floor` | 0,05 | probabilité sous laquelle une liaison portative est écartée |
| `max_link_km` | 60 | distance maximale d'une liaison |
| `picks` / `top` | 3 / 8 | longueur des listes |
| `draws` | 31 | nombre de tirages de résilience |
| `blind_observers` | 2 | nombre maximal d'observateurs d'un répéteur considéré comme insuffisamment observé |

`population_file` (racine de la configuration) remplace la grille de population.

Le planificateur utilise la distance, les effets radio estimés et le profil d'altitude disponible. Les bâtiments n'entrent que dans le compte des habitants, pas dans les liaisons entre répéteurs. Les résultats restent des hypothèses à vérifier sur place pour l'altitude, le relief, les obstacles et le montage d'antenne.

## Limites connues

- **Les tentatives radio sont inférées**. Si aucun observateur n'entend la transmission, elle échappe au modèle. Une interruption de collecte ou l'émission d'un répéteur pendant une écoute peut ressembler à un échec de réception. La couverture, le blocage et le seuil restent des estimations.
- **Le temps d'antenne est une borne inférieure** : une transmission qu'aucun observateur n'entend n'est pas comptée.
- **La référence du pilier flux** est la médiane par heure de la journée sur les 28 derniers jours. Tant qu'il n'y a pas au moins deux jours d'historique pour une même heure, la moyenne de la fenêtre la remplace.
- **Les répéteurs sans position** ne sont résolus que par élimination, avec un a priori plus faible.
- **Le gain hors échantillon de la couche apprise reste modeste** (environ 0,03 nat par lien le 6 décembre 2026, 0,05 sur 17 jours) : l'effet propre de chaque nœud en explique déjà l'essentiel, et la position de beaucoup de nœuds n'est connue qu'à quelques centaines de mètres près.
- **Le serveur ne déchiffre jamais les contenus chiffrés** (la page [Canaux](tableau-de-bord.md#canaux), si elle est activée, le fait dans le navigateur du visiteur) : seuls l'en-tête, le chemin et les champs publics (annonces, TRACE, découverte) sont exploités.
- **La page est un instantané.** Son âge s'affiche dans l'en-tête, et un bandeau apparaît quand la dernière réception a plus de 2 h. Un analyseur en direct montrera alors des annonces plus récentes : comparez d'abord l'heure de génération.
- **Les compteurs de relais d'un analyseur ne sont pas comparables** : ceux d'ON8AR attribuent un saut à chaque nœud dont la clé commence par le préfixe. Un nœud bruxellois qui partage un octet avec un relais allemand très actif y affiche ainsi des centaines de relais qui ne sont pas les siens.
