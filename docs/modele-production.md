# Modèle de production : le wardriving d'abord

*Version 2.54.0, décembre 2026. Fait suite à [l'étude du modèle radio](etude-modele-radio.md).*

Ce document décrit le modèle de couverture servi en production à partir de la 2.54 : ce qu'il apprend, de quelles données, avec quelle confiance, et comment il se réentraîne et se contrôle seul à mesure que le réseau et les relevés évoluent. Le principe : **les relevés de wardriving (MeshMapper, envoyés directement au serveur) décident ; les données des observateurs (ON8AR, CoreScope) informent.**

## 1. Les deux sources de données

### Observateurs (ON8AR / CoreScope)

Ce sont les paquets captés par des observateurs fixes et publiés par CoreScope. Ils fournissent beaucoup de liens entre répéteurs, tous les jours, mais avec quatre défauts connus :

| Défaut | Conséquence pour le modèle |
|---|---|
| **Seuls les paquets observés sont publiés.** Un lien absent peut être un lien muet, un paquet perdu ailleurs sur le chemin ou un observateur qui n'écoutait pas. | Les échecs ne sont jamais observés directement : `radio.py` les traite comme une censure (Tobit) et les reconstruit à partir de l'exposition, ce qui reste une hypothèse. |
| **Positions approximatives.** Les coordonnées annoncées des nœuds sont souvent arrondies ou fausses de plusieurs centaines de mètres. | Une erreur de position fausse la distance de *tous* les liens du nœud dans le même sens. Sur les liens courts, 400 m d'erreur valent plusieurs dB. |
| **Attribution par préfixe.** Le chemin d'un flood ne donne que les premiers octets des répéteurs. | Des sauts mal attribués : l'étude mesurait des résidus au 99ᵉ centile de +78 dB, typiques d'une mauvaise attribution. |
| **Antennes en hauteur.** Observateurs vers 5 m, répéteurs vers 15 m. | Le cas d'usage réel (un piéton avec un handheld à 1,5 m) n'est jamais mesuré : il est extrapolé par le modèle de clutter. |

### Wardriving (MeshMapper)

Ce sont nos propres relevés, envoyés par l'application MeshMapper (Custom API) ou par le client web à `wardrive.db`.

| Type | Ce qu'il apporte |
|---|---|
| `TX` (ping) | Un message envoyé depuis un point GPS précis ; la liste des répéteurs qui l'ont répété (`heard_repeats` : préfixe + SNR). **Un ping non répété par un répéteur proche est un vrai échec**, l'information que les observateurs ne donnent jamais. |
| `DISC` (discovery) | Les répéteurs qui répondent directement, avec leur clé publique complète et le SNR dans les deux sens : aucune ambiguïté d'attribution. |
| `RX` | Réceptions passives, utilisées pour la localisation des répéteurs. |

Le protocole est le nôtre : position GPS au mètre, hauteur de main connue (`HANDHELD_HEIGHT_M` = 1,5 m), antenne externe déclarée, horodatage exact. Les limites sont ailleurs : le volume est plus faible, les mesures suivent les routes parcourues et les zones jamais visitées restent sans donnée.

## 2. Le modèle avant la 2.54

| Étage | Données | Rôle |
|---|---|---|
| `radio.py`, modèle physique | Observateurs + relief + clutter | Pertes de propagation, effets d'émission et de réception par nœud, ombrage Student-t (ν = 4), mélange ouvert / bloqué |
| `learn.py`, étage 1 | Historique des liens observateurs | Arbres boostés sur le résidu du modèle physique (secteurs d'antenne, relief, clutter) |
| `learn.py`, étage 2 (`street_stage`) | Discoveries `DISC` seulement | Arbres sur les liens handheld → répéteur, limités aux récepteurs de moins de 3,25 m (`STREET_GATE_M`) |
| `wardrive.py: evaluate` | Pings `TX` | Score de couverture, décalage du handheld, porte de la couche apprise sur les pings mis de côté, correction spatiale `Field` |

Le modèle restait centré sur les observateurs. Le wardriving jouait le rôle de correction et de juge. Quatre manques :

1. **Les pings `TX` n'entraînaient rien.** Ils sont pourtant les plus nombreux et les seuls à contenir des échecs certains à hauteur de rue.
2. **Les arbres ne pouvaient pas apprendre un répéteur.** Leurs variables (distance, relief, clutter, hauteur) ne contiennent pas l'identité du nœud : un répéteur mal installé (antenne derrière un mur, câble à pertes) ou très bien placé restait faux partout où on le mesurait.
3. **Aucune validation dans le temps réel.** Les plis de validation croisée sont tirés des mêmes jours que l'entraînement : une couche qui vieillit mal (répéteur déplacé, saison) n'était pas détectée.
4. **Aucune mémoire des entraînements.** Impossible de dire quand un modèle a changé, avec quelles données et pourquoi.

## 3. Le modèle de production 2.54

```
                     ┌──────────────────────────────────────────────────────────┐
 observateurs ─────▶ │ couche 0  physique (radio.py)            a priori        │
 (ON8AR)             │ couche 1  arbres liens répéteurs (learn) a priori        │
                     ├──────────────────────────────────────────────────────────┤
 wardriving ───────▶ │ couche 2  étage rue : DISC + échos TX                    │
 (MeshMapper)        │           effets par répéteur, poids de récence          │
                     │ couche 3  décalage handheld, Field       (wardrive.py)   │
                     ├──────────────────────────────────────────────────────────┤
                     │ garde-fous : plis par carrés de 1,5 km → porte sur pings │
                     │ mis de côté → verdict prospectif apparié → veto          │
                     └──────────────────────────────────────────────────────────┘
                                         │
                                         ▼  P(reach) servie (carte, planner, API)
```

La hiérarchie de confiance est explicite. Les observateurs fixent l'a priori (couches 0 et 1). Les relevés de wardriving corrigent cet a priori pour le cas d'usage réel (couches 2 et 3) et sont **les seuls juges** : la porte, le verdict prospectif et le veto ne regardent que les pings handheld.

### 3.1 Les échos `TX` deviennent des liens rue

`wardrive.device_links` transforme maintenant chaque ping `TX` en tentatives handheld → répéteur, à côté des discoveries.

- **Candidats.** Tous les répéteurs vivants de la topologie, localisés et à moins de `disc_max_km` du bord de la région (`Analyzer._echo_candidates`).
- **Attribution d'un écho.** Un préfixe entendu peut désigner plusieurs répéteurs. `wardrive.resolve_echo` les classe par la probabilité de lien que donne le modèle physique à cette distance (`radio.p_link`). Le premier n'est retenu que si le second obtient moins de `tx_ambiguity` (25 %) de son score.
- **Échecs.** Seuls les répéteurs qui ont répété au moins un ping reçoivent des tentatives `TX` : certains ne répètent jamais le trafic de canal. Un tel répéteur, dans sa portée (`disc_reach` fois son écho le plus lointain, entre `disc_min_km` et `disc_max_km`) et absent des échos du ping, compte comme un échec.
- **Écho ambigu.** Quand plusieurs candidats restent en lice, aucun d'eux ne reçoit de tentative de ce ping : l'un a répondu, on ne sait pas lequel. Une collision de préfixe ne fabrique donc ni faux succès, ni faux échec.
- Un écho et une discovery du même répéteur, dans la même case de 100 m (`disc_cell_m`), forment **un seul lien** (`sources: {"disc": n, "tx": n}`), avec les mêmes plis géographiques (`wardrive.fold_of`).

### 3.2 Un effet de rue par répéteur

`learn.street_levels` ajoute à l'étage rue un effet aléatoire par répéteur : `effet ~ N(0, σ²)`, estimé par scoring de Fisher par blocs avec les niveaux de classe d'appareil.

- **Rétrécissement.** Un répéteur peu mesuré garde un effet proche de 0 et un répéteur très mesuré prend son propre niveau. Plus les relevés s'accumulent, plus l'effet s'éloigne de l'a priori, sans réglage manuel.
- **σ choisi hors échantillon.** σ est cherché dans `street_effect_grid` (3, 6 et 10 dB) sur les carrés de 1,5 km mis de côté. Les effets ne sont appliqués que s'ils battent les seuls niveaux de classe sur ces carrés (`cv.device.effects.applied`).
- **Servi seulement en rue.** L'effet s'ajoute au résidu appris uniquement pour un récepteur de moins de 3,25 m (`Learned.device_residual`, `fastgrid.ArrayReach`, `30-models.js`). Les liens entre répéteurs ne bougent pas. La borne de ±15 dB (`CLAMP_DB`) s'applique à la somme.

Sur données simulées (160 points, répéteurs à −9, −4, 0, +4 ou +9 dB), les effets retrouvent les vrais niveaux avec une corrélation de 0,99. Le gain hors échantillon de l'étage rue passe de 0,29 à 0,67 nat par lien avec XGBoost, et de 0,36 à 0,66 en Python pur.

### 3.3 Récence

Les liens rue sont construits sur `street_days` (90 jours) de relevés. Chaque tentative pèse `0,5^(âge / street_half_life_days)` (demi-vie de 30 jours). Le plafond `disc_max_att` garde les tentatives les plus récentes. Un répéteur déplacé ou réorienté est donc oublié en quelques semaines, sans perdre l'historique des zones rarement parcourues. L'évaluation garde sa fenêtre `days` (30 jours).

### 3.4 Confiance dans les positions des observateurs : implémentée, désactivée

`learn.position_trust` peut pondérer chaque lien répéteur selon l'incertitude de position de ses deux extrémités : le rayon de stabilité de `localization.py` quand il est connu, sinon `position_sd_km`. Un lien court entre deux nœuds mal placés compte alors moins. Cette pondération reste **désactivée par défaut** (`position_sd_km: null`). Sur trois mondes simulés avec 400 m d'erreur, elle a gagné deux fois et perdu une fois (gain de 0,134 à 0,104 nat par lien), avec une AUC légèrement moins bonne.

L'explication : une erreur de position est **commune à tous les liens d'un nœud**. Baisser le poids de chaque lien ne corrige pas le biais. Il faut corriger la position (localisation par wardriving, `localization.py`) et laisser les effets de nœud absorber le reste. L'option reste disponible pour la mesurer sur les données réelles.

### 3.5 Champion et challenger prospectifs

C'est le mécanisme qui permet au modèle d'évoluer sans se dégrader. `wardrive.prospective_rows` :

1. enregistre **une seule fois** chaque ping handheld postérieur au dernier entraînement de la couche apprise, avec la probabilité donnée par la physique seule (le champion) et celle donnée par la couche apprise (le challenger) ;
2. évalue chacun au décalage handheld ajusté **au run précédent** : ni le ping, ni son décalage n'ont servi à la prédiction, ce qui en fait un vrai test prospectif ;
3. regroupe les pings par contributeur, jour et case d'environ 100 m (poids 1/n par groupe), pour qu'une voiture arrêtée ne vote pas cent fois ;
4. calcule la différence **appariée** de log loss et son erreur type.

Le verdict vaut `learned` ou `physical` dès qu'il y a au moins `prospective_min_pings` (100) pings effectifs et que la différence dépasse `prospective_z` (2) erreurs types. Sinon il reste `undecided`. **Un verdict `physical` retire la couche des handhelds** (`wardrive.learned.reason = "prospective-regression"`), même si la validation croisée la favorise encore. L'état est gardé dans le magasin (`wardrive_prospective`, 30 jours glissants) et repart de zéro quand la version de son format change. Comme la couche se réentraîne chaque jour, la fenêtre mêle les pings de plusieurs entraînements : le verdict juge la procédure d'entraînement, pas un seul jeu d'arbres. Chaque ligne garde la date de l'entraînement qui l'a prédite (`trained`).

### 3.6 Registre des modèles

Chaque entraînement ajoute une fiche à `model_registry` dans le magasin (90 dernières fiches). Les 30 dernières sont publiées dans `report.json` → `learned.registry`. Une fiche contient la date, la version de l'application et de la couche, le moteur, la décision (`applied`, `reason`), les volumes (liens, jours d'historique, liens rue par source `disc` / `tx`, répéteurs), les gains hors échantillon des deux étages et l'a priori retenu pour les effets. Elle ne contient ni arbre, ni position, ni contributeur.

## 4. La boucle d'évolution

```
 MeshMapper ──▶ /api wardrive ──▶ wardrive.db ─┐
 CoreScope  ──▶ collect ────────▶ mesh.db ─────┤
                                               ▼
                         analyze (toutes les 15 min)
                                               │
          réentraînement si 24 h écoulées ou liens rue +20 %
                                               │
               plis par carrés de 1,5 km : gain > min_gain ?
                                               │
              pings mis de côté : la couche bat la physique ?
                                               │
          verdict prospectif : pas de régression sur les pings
                    postérieurs à l'entraînement ?
                                               │
                         P(reach) servie ◀─────┘ (sinon la physique seule)
```

- **Réentraînement.** Toutes les `retrain_hours` (24 h), ou plus tôt quand les liens rue ont grandi de `retrain_device_growth` (20 %). Une nouvelle campagne de wardriving entre donc dans le modèle le jour même.
- **Montée en puissance automatique.** Plus il y a de relevés, plus l'étage rue et les effets par répéteur s'écartent de l'a priori des observateurs, grâce au rétrécissement. Aucun poids n'est fixé à la main entre les deux sources.
- **Retour arrière automatique.** Si le réseau change et que la couche se met à prédire moins bien que la physique sur les nouveaux pings, le veto prospectif la désactive pour les handhelds, jusqu'à ce que les pings suivants renversent le verdict.
- **Changement de version.** `learn.VERSION` passe à 7 : le premier run après le déploiement réentraîne la couche au lieu de relire l'ancienne.

## 5. Configuration

Clés du bloc `wardrive` :

| Clé | Défaut | Rôle |
|---|---|---|
| `street_tx` | `true` | Les pings `TX` entrent dans les liens rue |
| `tx_ambiguity` | `0.25` | Part du meilleur score sous laquelle le second candidat laisse l'écho au premier |
| `street_days` | `90` | Jours de relevés des liens rue |
| `street_half_life_days` | `30` | Demi-vie du poids de récence (`null` : poids égaux) |
| `prospective_days` | `30` | Fenêtre des pings prospectifs |
| `prospective_min_pings` | `100` | Pings effectifs avant tout verdict |
| `prospective_z` | `2.0` | Écart, en erreurs types, qui décide |

Clés du bloc `learned` :

| Clé | Défaut | Rôle |
|---|---|---|
| `street_effect_grid` | `[3, 6, 10]` | A priori (dB) essayés pour les effets par répéteur ; vide : pas d'effet, comme avant la 2.54 |
| `position_sd_km` | `null` | Active la pondération par confiance de position (section 3.4) |

## 6. Exploitation

À surveiller dans `report.json` :

| Champ | Lecture |
|---|---|
| `learned.device.sources` | Tentatives rue par source. Les `tx` doivent dominer dès que les pings sont réguliers. |
| `learned.cv.device.gain_per_link`, `learned.cv.device.effects` | Gain hors échantillon de l'étage rue ; a priori retenu et gain des effets |
| `learned.street_effects` | Répéteurs de la région classés par effet. Un effet de −10 dB ou moins signale souvent une installation à vérifier (antenne, câble, masque). |
| `wardrive.prospective` | `verdict`, `n_effective`, `difference` (négatif : la couche gagne), `se` |
| `wardrive.learned.reason` | `applied`, `no-gain`, `too-few-pings` ou `prospective-regression` |
| `learned.registry` | Historique des entraînements |

```bash
jq '.wardrive.prospective | {verdict, n_effective, difference, se}' site/report.json
jq '.learned.registry[-5:][] | {trained, applied, links, street}' site/report.json
jq '.learned.street_effects[:10]' site/report.json
```

Un verdict `physical` mérite une enquête : répéteur déplacé, changement de firmware, nouvelle source de données biaisée. Un `n_effective` qui stagne veut dire qu'il faut plus de pings dans des zones et des jours différents.

## 7. Conseils pour les campagnes de wardriving

Le modèle apprend de ce qu'on mesure. Quelques règles en tirent le plus :

- **Activer les pings `TX` automatiques.** Chaque ping produit des succès *et* des échecs pour tous les répéteurs proches, alors qu'une discovery ne produit que des succès.
- **Varier les carrés.** Les plis sont des carrés de 1,5 km : dix passages dans le même carré valent moins qu'un passage dans dix carrés.
- **Aller aussi là où ça ne passe pas.** Les zones mortes sont celles où la physique se trompe le plus, et le `Field` ne les apprend que si on y mesure.
- **Déclarer l'antenne externe.** Une antenne de voiture a son propre niveau (`external_antenna`) ; non déclarée, elle fausse le décalage du handheld.
- **Repasser régulièrement.** Les poids de récence oublient en quelques semaines : une zone mesurée une fois en septembre ne pèse presque plus en décembre.

## 8. Limites et suite

- **Validation.** Les nouveautés ont été validées sur des données simulées et par les tests (`tests/test_learn.py`, `test_fastgrid.py`, `test_coverage.py`, `test_learnfast.py`, `test_remote.py`). Les données de production n'étaient pas accessibles pendant le développement : le premier mois de `wardrive.prospective` et de `learned.registry` en production fera office de mesure réelle.
- **Collisions de préfixe.** Elles restent possibles quand deux répéteurs proches partagent un préfixe et ont des scores voisins. Ces échos sont écartés plutôt que devinés.
- **Biais des routes.** Les relevés suivent les routes. Le `Field` et les effets ne corrigent que là où l'on passe.
- **Pistes suivantes.** Proposer les carrés où une mesure apporterait le plus d'information (apprentissage actif), et apprendre des effets de rue par secteur d'antenne quand un répéteur aura assez de relevés tout autour de lui.
