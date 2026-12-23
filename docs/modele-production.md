# Modèle de production : le wardriving d'abord

*Version 2.57.0, décembre 2026. Fait suite à [l'étude du modèle radio](etude-modele-radio.md).*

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

### 3.5 Validation de la couverture en rue depuis la version 2.57

La carte vise le portable sans antenne externe. Les deux classes d’appareils contribuent à l’apprentissage des liens et de la correction locale, chacune avec son niveau propre. Seuls les portables déterminent le gain et l’effectif nécessaires pour activer la couche apprise ou la correction locale.

- Pour chaque modèle, on évalue le décalage de référence et le décalage ajusté sur les autres carrés. La comparaison entre modèles retient le décalage autorisé par la configuration, le seuil d’effectif et le gain de validation. Une couche rue sans modèle de validation pour l’un des groupes évalués est écartée.
- Pour chaque groupe de test, on ajuste les niveaux des appareils et la correction locale sur les mêmes groupes d’entraînement. Quand le calibrage du portable est désactivé, la correction se mesure par rapport au niveau de référence.
- L’effectif de Kish vaut `(Σ W)² / Σ W²`, où chaque `W` est le poids total d’une case de 100 m pour un contributeur et un jour, après plafonnement journalier. Ce plafond limite l’influence d’une journée sur l’ajustement. Les cases voisines peuvent rester corrélées.
- Un ping auquel seuls des répéteurs disparus depuis ont répondu compte comme un échec (`wardrive.tx.answer_gone`) : la carte est tracée sans eux, et le maillage d’aujourd’hui n’a pas répondu. Les cases publiées gardent les réponses mesurées. Avec les relevés exportés le 18 décembre et la carte du 23, 17 pings sur 900 sont concernés, dont 14 de portables ; le log loss de la physique hors pli passe de 0,647 à 0,588. C’est la mesure qui se corrige : la carte ne prédit pas mieux les pings suivants.

Les scores de sélection avant la 2.57 mélangeaient les appareils avec et sans antenne externe. La série historique conserve ces valeurs. Les mêmes groupes géographiques servent à choisir les corrections et à estimer leur gain. Pour vérifier le résultat sur des mesures ultérieures, consulter `validation`, qui compare les pings aux cartes déjà publiées.

### 3.6 Champion et challenger prospectifs

C'est le mécanisme qui permet au modèle d'évoluer sans se dégrader. `wardrive.prospective_rows` :

1. enregistre **une seule fois** chaque ping handheld postérieur au dernier entraînement de la couche apprise, avec la probabilité donnée par la physique seule (le champion) et celle donnée par la couche apprise (le challenger) ;
2. utilise les décalages retenus lors du calcul précédent (zéro au démarrage). Les relevés horodatés dans le futur attendent que leur date soit atteinte avant de participer à l’analyse, y compris à l’entraînement.
3. regroupe les pings par contributeur, jour et case d'environ 100 m (poids 1/n par groupe), pour qu'une voiture arrêtée ne vote pas cent fois ;
4. calcule la différence **appariée** de log loss dans chaque groupe. L’effectif est le nombre de groupes. L’erreur type est l’écart-type des moyennes de groupe divisé par la racine de cet effectif. Un groupe seul ne donne aucun verdict.

Le verdict vaut `learned` ou `physical` dès qu'il y a au moins `prospective_min_pings` (100) pings effectifs et que la différence dépasse `prospective_z` (2) erreurs types. Sinon il reste `undecided`. **Un verdict `physical` retire la couche des handhelds** (`wardrive.learned.reason = "prospective-regression"`), même si la validation croisée la favorise encore. L'état est gardé dans le magasin (`wardrive_prospective`, 30 jours glissants) et repart de zéro quand la version de son format change. Comme la couche se réentraîne chaque jour, la fenêtre mêle les pings de plusieurs entraînements : le verdict juge la procédure d'entraînement, pas un seul jeu d'arbres. Chaque ligne garde la date de l'entraînement qui l'a prédite (`trained`).

### 3.7 Registre des modèles

Chaque entraînement ajoute une fiche à `model_registry` dans le magasin (90 dernières fiches). Les 30 dernières sont publiées dans `report.json` → `learned.registry`. Une fiche contient la date, la version de l'application et de la couche, le moteur, la décision (`applied`, `reason`), les volumes (liens, jours d'historique, liens rue par source `disc` / `tx`, répéteurs), les gains hors échantillon des deux étages et l'a priori retenu pour les effets. Elle ne contient ni arbre, ni position, ni contributeur.

## 4. La boucle d'évolution

```
 MeshMapper ──▶ /api wardrive ──▶ wardrive.db ─┐
 CoreScope  ──▶ collect ────────▶ mesh.db ─────┤
                                               ▼
                         analyze (toutes les 15 min)
                                               │
   réentraînement si 24 h écoulées, liens rue +20 % ou physique dérivée de 3 dB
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
- **Réentraînement sur dérive.** L'étage rue est un résidu du modèle physique de son entraînement, or ce modèle est réajusté à chaque run sur les liens des observateurs. À l'entraînement, `learn.street_anchor` note pour chaque répéteur mesuré en rue le SNR moyen que donne la physique à la distance médiane de ses liens. À chaque run, `learn.street_drift` mesure de combien ce niveau a bougé. Au-delà de `retrain_drift_db` (3 dB en moyenne quadratique), la couche est réentraînée, au plus une fois toutes les `retrain_min_hours` (6 h). Le rapport publie la dérive courante (`learned.drift`) et la raison du dernier entraînement (`learned.retrain`, aussi sur chaque fiche du registre). C'est la réponse à l'instabilité mesurée en production (section 8).
- **Montée en puissance automatique.** Plus il y a de relevés, plus l'étage rue et les effets par répéteur s'écartent de l'a priori des observateurs, grâce au rétrécissement. Aucun poids n'est fixé à la main entre les deux sources.
- **Retour arrière automatique.** Si le réseau change et que la couche se met à prédire moins bien que la physique sur les nouveaux pings, le veto prospectif la désactive pour les handhelds, jusqu'à ce que les pings suivants renversent le verdict.
- **Changement de version.** `learn.VERSION` passe à 8 en version 2.57. La première analyse réentraîne la couche avec les portées TX propres à chaque répéteur.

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
| `retrain_drift_db` | `3.0` | Dérive (dB, moyenne quadratique) de la physique sous les liens rue qui déclenche un réentraînement ; `null` : jamais |
| `retrain_min_hours` | `6.0` | Délai minimal entre deux réentraînements dus à la seule dérive |

## 6. Exploitation

À surveiller dans `report.json` :

| Champ | Lecture |
|---|---|
| `learned.device.sources` | Tentatives rue par source (`disc`, `tx`). Le 14 décembre, il n'y avait presque que des discoveries (section 8). |
| `learned.drift`, `learned.retrain` | Dérive de la physique depuis l'entraînement ; raison du dernier entraînement (`first`, `version`, `schedule`, `growth`, `drift`) |
| `learned.cv.device.gain_per_link`, `learned.cv.device.effects` | Gain hors échantillon de l'étage rue ; a priori retenu et gain des effets |
| `learned.street_effects` | Répéteurs de la région classés par effet. Un effet de −10 dB ou moins signale souvent une installation à vérifier (antenne, câble, masque). |
| `wardrive.prospective` | `verdict`, `n_effective`, `difference` (négatif : la couche gagne), `se` |
| `wardrive.learned.reason` | `applied`, `no-gain`, `too-few-pings` ou `prospective-regression` |
| `learned.registry` | Historique des entraînements |

```bash
jq '.wardrive.prospective | {verdict, n_effective, difference, se}' site/report.json
jq '.learned.registry[-5:][] | {trained, trigger, drift_db, applied, street}' site/report.json
jq '.learned | {drift, retrain}' site/report.json
jq '.learned.street_effects[:10]' site/report.json
```

Un verdict `physical` mérite une enquête : répéteur déplacé, changement de firmware, nouvelle source de données biaisée. Un `n_effective` qui stagne veut dire qu'il faut plus de pings dans des zones et des jours différents.

## 7. Conseils pour les campagnes de wardriving

Le modèle apprend de ce qu'on mesure. Quelques règles en tirent le plus :

- **Activer les pings `TX` automatiques, en plus des discoveries.** Un ping mesure exactement l'événement servi par la carte : le répéteur a répété le message et la répétition est revenue. Une discovery n'est comptée comme échec qu'en supposant qu'un répéteur qui répond aux discoveries aurait répondu s'il l'avait entendue. Le 14 décembre, il y avait 8 pings `TX` pour 1 403 discoveries sur 30 jours : l'apport des échos `TX` reste à venir.
- **Varier les carrés.** Les plis sont des carrés de 1,5 km : dix passages dans le même carré valent moins qu'un passage dans dix carrés.
- **Aller aussi là où ça ne passe pas.** Les zones mortes sont celles où la physique se trompe le plus, et le `Field` ne les apprend que si on y mesure.
- **Déclarer l'antenne externe.** Une antenne de voiture a son propre niveau (`external_antenna`) ; non déclarée, elle fausse le décalage du handheld.
- **Repasser régulièrement.** Les poids de récence oublient en quelques semaines : une zone mesurée une fois en septembre ne pèse presque plus en décembre.

## 8. Ce que disent les données de production (14 décembre 2026)

Lu dans le `report.json` publié par `bemeshlink.app` (version 2.53.3, instance nationale), après le développement des sections 3.1 à 3.6.

**Le volume de wardriving.** 1 818 relevés en 30 jours, par 4 contributeurs : 1 403 `DISC`, 398 `RX`, **8 `TX`**. Ils forment 931 pings, dont 592 avec une antenne externe : seulement 244 pings handheld effectifs. Le dernier envoi datait de 2,8 jours. L'étage rue compte 22 902 liens sur 38 répéteurs, dont seulement 800 entendus (3,5 %).

**Ce qui marche.** Le décalage du handheld est appliqué (+5,2 dB). La correction locale (`Field`) fait passer le log loss hors échantillon de 0,545 à 0,508. Sur les liens des observateurs, l'étage 1 fait passer l'AUC de 0,926 à 0,987 et l'erreur quadratique du SNR des liens entendus de 24,9 à 17,8 dB. Ces 25 dB d'erreur sous la physique confirment le bruit des données des observateurs (attribution, positions).

**Ce qui ne marche pas encore.** La couche apprise ne sert pas les handhelds (`no-gain` : log loss de 0,564 contre 0,545 pour la physique sur les pings mis de côté). Surtout, sa décision n'est pas stable :

- en 6,7 jours d'historique horaire, elle a basculé **4 fois** entre « appliquée » et « non appliquée » ;
- sur les **mêmes** 931 pings, le log loss de la couche varie de 0,43 à 0,65 d'un run à l'autre (écart type 0,060), contre 0,014 pour la physique ;
- une bascule survient **sans réentraînement** : avec la même couche, le décalage du handheld passe de 14,6 à 5,7 dB en 10 heures, et la couche passe de gagnante (0,446) à perdante (0,542) ;
- sur ces 69 runs, l'avantage de la couche suit le décalage de la physique (corrélation de −0,87).

Le modèle physique est réajusté à chaque run sur les liens des observateurs, et ses niveaux bougent de plusieurs dB d'un jour à l'autre. L'étage rue, appris comme un résidu de la physique d'un jour donné, devient faux quand elle bouge. C'est exactement la fragilité des données des observateurs. Deux réponses dans la 2.54 : le **réentraînement sur dérive** (section 4) garde la couche cohérente avec la physique qu'elle corrige, et le **verdict prospectif** (section 3.6) décide sur 30 jours de pings plutôt que sur un seul run.

**Les effets par répéteur sont justifiés.** Le biais de SNR en rue publié par répéteur (`wardrive.snr.repeaters`, 27 répéteurs avec au moins 5 mesures) varie bien plus que son incertitude : écart type entre répéteurs de **5,4 dB** à la descente et **6,0 dB** à la montée (DerSimonian–Laird ; Q = 345 pour 26 degrés de liberté), avec des biais de 0 à +25 dB. Une part de cet écart vient du répéteur lui-même (installation, antenne), que les arbres ne pouvaient pas apprendre. La grille d'a priori (3, 6 et 10 dB) encadre cette valeur.

**À vérifier après le déploiement.** Que `learned.cv.device.effects.applied` vaut `true`, que `learned.retrain.trigger` ne vaut pas `drift` à chaque run (sinon relever `retrain_drift_db`), et que `wardrive.prospective` atteint 100 pings effectifs, ce qui demandera plusieurs semaines au rythme actuel.

## 9. Contrôle du 17 décembre 2026

Le rapport national du 17 décembre à 20 h 35 UTC (version 2.55.0) donne deux résultats distincts.

- Sur les liaisons entre répéteurs, la couche apprise fait passer l’AUC de 0,914 à 0,986 et l’erreur quadratique moyenne sur les liaisons entendues de 24,55 à 18,16 dB (racine de la moyenne des carrés).
- Sur les 66 pings comparés à quatre cartes figées, les 51 groupes effectifs donnent 48,8 % de réussite prédite pour 98,0 % observés. Le score de Brier vaut 0,392. Une seule unité pondérée correspond à un échec. Ces trois journées ne permettent pas de généraliser à la Belgique ni de fixer un décalage national.

### Test de la sélection du modèle

On simule volontairement deux populations qui donnent des indications opposées. Pour chaque graine de 920 à 927, réinitialiser `TestFieldGate` (`tests/test_learn.py`) et affecter `random.Random(graine)` à `rng`. Générer dans l’ordre 180 pings de portables, 720 pings avec antenne externe (contacts distincts, paramètre `residual` inversé) et 500 nouveaux pings de portables pour le test. Désactiver `field`, puis calculer les probabilités des 500 points avec `Reach.probability` et le modèle et le décalage retenus. Répéter en inversant les deux populations.

| Modèle suivi par les portables | Brier avant (`71e8b9c`) | Brier 2.57 |
|---|---:|---:|
| Physique | 0,138 | 0,121 |
| Couche apprise | 0,201 | 0,181 |

Un score plus bas indique de meilleures probabilités. Ces 8 000 prédictions simulées vérifient la sélection en cas de désaccord entre appareils. Le gain réel reste à mesurer sur les prochaines campagnes.

## 10. Limites et suite

- **Validation.** Les nouveautés ont été validées sur des données simulées et par les tests (`tests/test_learn.py`, `test_fastgrid.py`, `test_coverage.py`, `test_learnfast.py`, `test_remote.py`). Le rapport public de production a servi à vérifier les hypothèses (section 8), mais les relevés bruts (`wardrive.db`) restent privés : la couche n'a pas été réentraînée sur eux. Le premier mois de `wardrive.prospective` et de `learned.registry` en production fera office de mesure réelle.
- **Collisions de préfixe.** Elles restent possibles quand deux répéteurs proches partagent un préfixe et ont des scores voisins. Ces échos sont écartés plutôt que devinés.
- **Biais des routes.** Les relevés suivent les routes. Le `Field` et les effets ne corrigent que là où l'on passe.
- **Pistes suivantes.** Proposer les carrés où une mesure apporterait le plus d'information (apprentissage actif), et apprendre des effets de rue par secteur d'antenne quand un répéteur aura assez de relevés tout autour de lui.
