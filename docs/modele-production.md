# Modèle de production de la couverture : le wardriving d'abord

*Vérifié sur la version 2.100.0 (30 décembre 2026) ; couche apprise en version 9 (`learn.VERSION`). Fait suite à [l'étude du modèle radio](etude-modele-radio.md).*

Ce document décrit le modèle de couverture servi en production depuis la 2.54 : ce qu'il apprend, de quelles données, avec quelle confiance, et comment il se réentraîne et se contrôle seul à mesure que le réseau et les relevés évoluent. Il s'adresse à qui règle ou surveille une instance, et à qui veut comprendre un chiffre du rapport.

Le principe : **les relevés de wardriving (MeshMapper, navigateur, T-Deck) décident ; les données des observateurs (ON8AR, CoreScope) informent.**

- [Ce qui sert la carte aujourd'hui](#ce-qui-sert-la-carte-aujourdhui)
- [Les deux sources de données](#les-deux-sources-de-données)
- [Les couches du modèle](#les-couches-du-modèle)
- [Quand le modèle se réentraîne, et ce qui l'arrête](#quand-le-modèle-se-réentraîne-et-ce-qui-larrête)
- [Configuration](#configuration)
- [Surveiller le modèle en production](#surveiller-le-modèle-en-production)
- [Mesures datées](#mesures-datées) : 14, 17 et 30 décembre 2026
- [Pourquoi ce modèle : la situation avant la 2.54](#pourquoi-ce-modèle--la-situation-avant-la-254)
- [Limites et suite](#limites-et-suite)

Pour contribuer des mesures, voir [le guide du wardriving](wardriving.md). Pour les équations du modèle physique, voir [la méthode](methode.md). Pour les scores publiés, voir [la validation](validation.md).

## Ce qui sert la carte aujourd'hui

Une couche entraînée n'est pas forcément une couche servie : chaque correction doit d'abord battre la physique sur des mesures mises de côté. Au 30 décembre 2026, la carte des portables est tracée avec **la physique et la correction locale**, rien d'autre.

| Correction | En service | Depuis | Raison |
|---|---|---|---|
| Correction locale (`Field`) | oui | 23 décembre | log loss de 0,683 à 0,659 |
| Couche apprise pour les portables | non | 23 décembre | `no-gain` : 0,792 contre 0,683 pour la physique |
| Écart du portable ajusté | non | 26 décembre | 0,732 contre 0,683 : l'écart reste à −20 dB |

L'état courant est dans `wardrive.served` et dans la vue *Validation du modèle*. Le détail de ce relevé est [plus bas](#rapport-du-30-décembre-2026).

## Les deux sources de données

### Observateurs (ON8AR / CoreScope)

Ce sont les paquets captés par des observateurs fixes et publiés par CoreScope. Ils fournissent beaucoup de liens entre répéteurs, tous les jours, mais avec quatre défauts connus :

| Défaut | Conséquence pour le modèle |
|---|---|
| **Seuls les paquets observés sont publiés.** Un lien absent peut être un lien muet, un paquet perdu ailleurs sur le chemin ou un observateur qui n'écoutait pas. | Les échecs ne sont pas observés directement : `radio.py` compte comme tentatives les transmissions qu'un autre récepteur a attestées (arbre de chaque flood, depuis la 2.62) et traite le SNR manquant comme une censure (Tobit). Cela reste une hypothèse. |
| **Positions approximatives.** Les coordonnées annoncées des nœuds sont souvent arrondies ou fausses de plusieurs centaines de mètres. | Une erreur de position fausse la distance de *tous* les liens du nœud dans le même sens. Sur les liens courts, 400 m d'erreur valent plusieurs dB. |
| **Attribution par préfixe.** Le chemin d'un flood ne donne que les premiers octets des répéteurs. | Des sauts mal attribués : l'étude mesurait des résidus au 99ᵉ centile de +78 dB, typiques d'une mauvaise attribution. |
| **Antennes en hauteur.** Observateurs vers 5 m, répéteurs vers 15 m. | Le cas d'usage réel (un piéton avec un portable à 1,5 m) n'est jamais mesuré : il est extrapolé par le modèle de clutter. |

### Wardriving (MeshMapper, navigateur, T-Deck)

Ce sont les relevés que les contributeurs envoient directement au serveur, dans `wardrive.db`.

| Type | Ce qu'il apporte |
|---|---|
| `TX` (ping) | Un message envoyé depuis un point GPS précis ; la liste des répéteurs qui l'ont répété (`heard_repeats` : préfixe + SNR). **Un ping non répété par un répéteur proche, connu pour répéter ces pings, est un vrai échec**, l'information que les observateurs ne donnent jamais. |
| `DISC` (découverte) | Les répéteurs qui répondent directement, avec leur clé publique complète et le SNR dans les deux sens : aucune ambiguïté d'attribution. |
| `RX` | Réceptions passives, utilisées pour la localisation des répéteurs. |

Le protocole est connu : position GPS et sa précision, hauteur de main connue (`HANDHELD_HEIGHT_M` = 1,5 m), antenne externe déclarée, horodatage exact. Les limites sont ailleurs : le volume est plus faible, les mesures suivent les routes parcourues, les zones jamais visitées restent sans donnée, et certaines installations n'envoient pas les échecs ([journées « succès seulement »](wardriving.md#ce-qui-compte-comme-un-ping-réussi), écartées depuis la 2.60.2).

## Les couches du modèle

```
                     ┌──────────────────────────────────────────────────────────┐
 observateurs ─────▶ │ couche 0  physique (radio.py)            a priori        │
 (ON8AR)             │ couche 1  arbres liens répéteurs (learn) a priori        │
                     ├──────────────────────────────────────────────────────────┤
 wardriving ───────▶ │ couche 2  étage rue : DISC + échos TX                    │
 (MeshMapper)        │           effets par répéteur, poids de récence          │
                     │ couche 3  décalage du portable, Field    (wardrive.py)   │
                     ├──────────────────────────────────────────────────────────┤
                     │ garde-fous : plis par carrés de 1,5 km → porte sur pings │
                     │ mis de côté → verdict prospectif apparié → veto          │
                     └──────────────────────────────────────────────────────────┘
                                         │
                                         ▼
                     P(reach) servie : carte de couverture, « Puis-je me
                     connecter ici ? », API
```

La hiérarchie de confiance est explicite. Les observateurs fixent l'a priori (couches 0 et 1). Les relevés de wardriving corrigent cet a priori pour le cas d'usage réel (couches 2 et 3) et sont **les seuls juges** : la porte, le verdict prospectif et le veto ne regardent que les pings de portables sans antenne externe.

La planification des répéteurs reçoit le décalage du portable et la correction locale, mais jamais la couche apprise.

### Étage rue : découvertes et échos de pings deviennent des liens

`wardrive.device_links` transforme chaque découverte `DISC` et chaque ping `TX` en tentatives portable → répéteur.

- **Découvertes.** Chaque répéteur qui a répondu à au moins une découverte reçoit une tentative pour toute découverte faite à moins de `disc_reach` (1,5) fois sa réponse la plus lointaine, entre `disc_min_km` (5) et `disc_max_km` (20).
- **Candidats d'un écho `TX`.** Tous les répéteurs vivants de la topologie, localisés et à moins de `disc_max_km` du bord de la région (`Analyzer._echo_candidates`).
- **Attribution d'un écho.** Un préfixe entendu peut désigner plusieurs répéteurs. `wardrive.resolve_echo` les classe par la probabilité de lien que donne le modèle physique à cette distance (`radio.p_link`). Le premier n'est retenu que si le second obtient moins de `tx_ambiguity` (25 %) de son score.
- **Échecs d'un ping `TX`.** Seuls les répéteurs qui ont répété au moins un ping reçoivent des tentatives `TX` : certains ne répètent jamais le trafic de canal. Un tel répéteur, dans sa portée (`disc_reach` fois son écho le plus lointain, entre `disc_min_km` et `disc_max_km`) et absent des échos du ping, compte comme un échec.
- **Écho ambigu.** Quand plusieurs candidats restent en lice, aucun d'eux ne reçoit de tentative de ce ping : l'un a répondu, on ne sait pas lequel. Une collision de préfixe ne fabrique donc ni faux succès, ni faux échec.
- **Regroupement.** Un écho et une découverte du même répéteur, dans la même case de 100 m (`disc_cell_m`) et pour la même classe d'appareil, forment **un seul lien** (`sources: {"disc": n, "tx": n}`), avec les mêmes plis géographiques (`wardrive.fold_of`). Il garde au plus `disc_max_att` (30) tentatives, les plus récentes.

### Conditions pour garder l'étage rue

L'étage rue n'est gardé (`cv.device.applied`) que s'il passe deux contrôles sur des carrés de 1,5 km mis de côté :

1. son gain de vraisemblance par lien est positif ;
2. depuis la 2.72, il ne dégrade pas le SNR des liens **entendus** : leur erreur quadratique avec les arbres ne doit pas dépasser celle de la physique de plus d'un facteur 1 + 1/√(2·n), n étant le nombre de liens entendus.

La seconde règle vient d'un cas réel : le 21 décembre 2026, l'étage gagnait en vraisemblance grâce aux liens muets, bien plus nombreux, alors que son erreur sur les liens entendus passait de 15,2 à 19,3 dB. Un refus de ce type s'écrit `heard-links` dans `learned.cv.device.reason`.

L'étage 1 (liens entre répéteurs) a son propre seuil : au moins `min_gain` (0,002 nat par lien), sur des plis par paire de nœuds.

### Un effet de rue par répéteur

`learn.street_levels` ajoute à l'étage rue un effet aléatoire par répéteur : `effet ~ N(0, σ²)`, estimé par scoring de Fisher par blocs avec les niveaux de classe d'appareil.

- **Rétrécissement.** Un répéteur peu mesuré garde un effet proche de 0 et un répéteur très mesuré prend son propre niveau. Plus les relevés s'accumulent, plus l'effet s'éloigne de l'a priori, sans réglage manuel.
- **σ choisi hors échantillon.** σ est cherché dans `street_effect_grid` (3, 6 et 10 dB) sur les carrés de 1,5 km mis de côté. Les effets ne sont appliqués que s'ils battent les seuls niveaux de classe sur ces carrés (`cv.device.effects.applied`).
- **Servi seulement en rue.** L'effet s'ajoute au résidu appris uniquement pour un récepteur de moins de 3,25 m (`Learned.device_residual`, `fastgrid.ArrayReach`, `frontend/src/lib/logic/models.js`). Les liens entre répéteurs ne bougent pas. La borne de ±15 dB (`CLAMP_DB`) s'applique à la somme.

Sur données simulées (160 points, répéteurs à −9, −4, 0, +4 ou +9 dB), les effets retrouvent les vrais niveaux avec une corrélation de 0,99. Le gain hors échantillon de l'étage rue passe de 0,29 à 0,67 nat par lien avec XGBoost, et de 0,36 à 0,66 en Python pur.

### Récence : une mesure s'oublie en quelques semaines

Les liens rue sont construits sur `street_days` (90 jours) de relevés. Chaque tentative pèse `0,5^(âge / street_half_life_days)` (demi-vie de 30 jours). Un répéteur déplacé ou réorienté est donc oublié en quelques semaines, sans perdre l'historique des zones rarement parcourues. L'évaluation garde sa fenêtre `days` (30 jours).

### Confiance dans les positions des répéteurs (option désactivée)

`learn.position_trust` peut pondérer chaque lien répéteur selon l'incertitude de position de ses deux extrémités : la moitié du rayon de stabilité donné par `localization.py` quand il est connu (le rayon à 80 % divisé par 1,8 si la position ne vient que des liens entre répéteurs), sans dépasser `position_sd_km` ; sinon `position_sd_km`. Un lien court entre deux nœuds mal placés compte alors moins. Cette pondération reste **désactivée par défaut** (`position_sd_km: null`). Sur trois mondes simulés avec 400 m d'erreur, elle a gagné deux fois et perdu une fois (gain de 0,134 à 0,104 nat par lien), avec une AUC légèrement moins bonne.

L'explication : une erreur de position est **commune à tous les liens d'un nœud**. Baisser le poids de chaque lien ne corrige pas le biais. Il faut corriger la position (localisation par wardriving, `localization.py`) et laisser les effets de nœud absorber le reste. L'option reste disponible pour la mesurer sur les données réelles.

### Porte de validation : seuls les portables décident

La carte vise le portable sans antenne externe. Les deux classes d’appareils contribuent à l’apprentissage des liens et de la correction locale, chacune avec son niveau propre. Depuis la version 2.57, seuls les portables déterminent le gain et l’effectif nécessaires pour activer la couche apprise ou la correction locale.

- Pour chaque modèle, on évalue le décalage de référence et le décalage ajusté sur les autres carrés. La comparaison entre modèles retient le décalage autorisé par la configuration, le seuil d’effectif et le gain de validation. Une couche rue sans modèle de validation pour l’un des groupes évalués est écartée.
- Pour chaque groupe de test, on ajuste les niveaux des appareils et la correction locale sur les mêmes groupes d’entraînement. Quand le calibrage du portable est désactivé, la correction se mesure par rapport au niveau de référence.
- L’effectif de Kish vaut `(Σ W)² / Σ W²`, où chaque `W` est le poids total d’une case de 100 m pour un contributeur et un jour, après plafonnement journalier. Ce plafond limite l’influence d’une journée sur l’ajustement. Les cases voisines peuvent rester corrélées.
- Depuis la 2.74, un ping auquel seuls des répéteurs disparus depuis ont répondu compte comme un échec (`wardrive.tx.answer_gone`) : la carte est tracée sans eux, et le maillage d’aujourd’hui n’a pas répondu. Les cases publiées gardent les réponses mesurées. Avec les relevés exportés le 18 décembre et la carte du 23, 17 pings sur 900 sont concernés, dont 14 de portables ; le log loss de la physique hors pli passe de 0,647 à 0,588. C’est la mesure qui se corrige : la carte ne prédit pas mieux les pings suivants.

Les scores de sélection avant la 2.57 mélangeaient les appareils avec et sans antenne externe. La série historique conserve ces valeurs. Les mêmes groupes géographiques servent à choisir les corrections et à estimer leur gain. Pour vérifier le résultat sur des mesures ultérieures, consulter [`validation`](validation.md#validation-prospective-de-la-couverture), qui compare les pings aux cartes déjà publiées.

Une correction en service (décalage, couche apprise ou correction locale) ne change d'état que lorsque l'écart apparié entre les deux scores dépasse son erreur type (depuis la 2.72). En deçà, le dernier choix reste. `wardrive.served` donne pour chacune l'état, la date de la dernière bascule, le gain et son erreur type.

### Champion et challenger : le verdict prospectif

C'est le mécanisme qui permet au modèle d'évoluer sans se dégrader. `wardrive.prospective_rows` :

1. enregistre **une seule fois** chaque ping de portable postérieur aux données du dernier entraînement de la couche apprise (`pings_until`, le dernier envoi qu'il a pu lire), avec la probabilité donnée par la physique seule (le champion) et celle donnée par la couche apprise (le challenger) ;
2. utilise les décalages retenus lors du calcul précédent (zéro au démarrage). Les relevés horodatés dans le futur attendent que leur date soit atteinte avant de participer à l’analyse, y compris à l’entraînement.
3. regroupe les pings par contributeur, jour et case d'environ 100 m (poids 1/n par groupe), pour qu'une voiture arrêtée ne vote pas cent fois ;
4. calcule la différence **appariée** de log loss dans chaque groupe. L’effectif est le nombre de groupes. L’erreur type est l’écart-type des moyennes de groupe divisé par la racine de cet effectif. Un groupe seul ne donne aucun verdict.

Le verdict vaut `learned` ou `physical` dès qu'il y a au moins `prospective_min_pings` (100) pings effectifs et que la différence dépasse `prospective_z` (2) erreurs types. Sinon il reste `undecided`. **Un verdict `physical` retire la couche des portables** (`wardrive.learned.reason = "prospective-regression"`), même si la validation croisée la favorise encore. L'état est gardé dans le magasin (`wardrive_prospective`, 30 jours glissants) et repart de zéro quand la version de son format change.

Comme la couche se réentraîne chaque jour, la fenêtre mêle les pings de plusieurs entraînements : le verdict juge la procédure d'entraînement, pas un seul jeu d'arbres. Chaque ligne garde la date de l'entraînement qui l'a prédite (`trained`).

### Registre des modèles

Chaque entraînement ajoute une fiche à `model_registry` dans le magasin (90 dernières fiches). Les 30 dernières sont publiées dans `report.json` → `learned.registry`. Une fiche contient la date, la version de l'application et de la couche, le moteur, ce qui a déclenché l'entraînement (`trigger`), la dérive de la physique à ce moment (`drift_db`), la décision (`applied`, `reason`), les volumes (liens, jours d'historique, liens rue par source `disc` / `tx`, répéteurs), les gains hors échantillon des deux étages, l'AUC de la physique et de la couche, l'ombrage restant (`tau`) et l'a priori retenu pour les effets. Elle ne contient ni arbre, ni position, ni contributeur.

## Quand le modèle se réentraîne, et ce qui l'arrête

```
 wardriving ──▶ /api wardrive ──▶ wardrive.db ─┐
 CoreScope  ──▶ collect ────────▶ mesh.db ─────┤
                                               ▼
                         analyze (toutes les 30 min)
                                               │
   réentraînement si 24 h écoulées, liens rue +20 % ou physique dérivée de 3 dB
                                               │
      étage rue, carrés de 1,5 km mis de côté : gain positif,
             et liens entendus pas moins bien prédits ?
                                               │
              pings mis de côté : la couche bat la physique ?
                                               │
          verdict prospectif : pas de régression sur les pings
                    postérieurs à l'entraînement ?
                                               │
                         P(reach) servie ◀─────┘ (sinon la physique seule)
```

- **Réentraînement.** Toutes les `retrain_hours` (24 h), ou plus tôt quand les liens rue ont grandi de `retrain_device_growth` (20 %) plus 20 liens. L'analyse ne lit une journée de wardriving qu'à partir du lendemain à 6 h UTC, pour que personne ne puisse suivre un trajet en cours : une campagne entre donc dans le modèle le lendemain au plus tôt.
- **Réentraînement sur dérive.** L'étage rue est un résidu du modèle physique de son entraînement, or ce modèle est réajusté à chaque analyse sur les liens des observateurs. À l'entraînement, `learn.street_anchor` note pour chaque répéteur mesuré en rue le SNR moyen que donne la physique à la distance médiane de ses liens. À chaque analyse, `learn.street_drift` mesure de combien ce niveau a bougé. Au-delà de `retrain_drift_db` (3 dB en moyenne quadratique), la couche est réentraînée, au plus une fois toutes les `retrain_min_hours` (6 h). Le rapport publie la dérive courante (`learned.drift`) et la raison du dernier entraînement (`learned.retrain`, aussi sur chaque fiche du registre). C'est la réponse à l'[instabilité mesurée en production](#relevé-du-14-décembre-2026).
- **Montée en puissance automatique.** Plus il y a de relevés, plus l'étage rue et les effets par répéteur s'écartent de l'a priori des observateurs, grâce au rétrécissement. Aucun poids n'est fixé à la main entre les deux sources.
- **Retour arrière automatique.** Si le réseau change et que la couche se met à prédire moins bien que la physique sur les nouveaux pings, le veto prospectif la désactive pour les portables, jusqu'à ce que les pings suivants renversent le verdict.
- **Changement de version.** Quand `learn.VERSION` change, la première analyse réentraîne la couche. Version 8 (2.57) : portées `TX` propres à chaque répéteur. Version 9 (2.60.2) : journées « succès seulement » retirées ; le verdict prospectif est reparti de zéro à la même occasion.
- **Où tourne l'entraînement.** Avec `learned.remote`, il part sur un worker de confiance ou sur Modal, et le serveur le fait lui-même si l'envoi échoue. Voir [le calcul distribué](../deploy/compute/README.md).

## Configuration

Clés du bloc `wardrive` propres à l'étage rue et au verdict prospectif (les autres sont dans [le guide du wardriving](wardriving.md#réglages-de-lanalyse)) :

| Clé | Défaut | Rôle |
|---|---|---|
| `street_tx` | `true` | Les pings `TX` entrent dans les liens rue |
| `tx_ambiguity` | `0.25` | Part du meilleur score sous laquelle le second candidat laisse l'écho au premier |
| `street_days` | `90` | Jours de relevés des liens rue |
| `street_half_life_days` | `30` | Demi-vie du poids de récence (`null` : poids égaux) |
| `disc_cell_m` | `100` | Côté des cases (m) qui regroupent les tentatives en liens |
| `disc_min_km`, `disc_reach`, `disc_max_km` | `5`, `1.5`, `20` | Portée où un répéteur silencieux compte comme un échec |
| `disc_max_att` | `30` | Tentatives gardées par lien, les plus récentes |
| `prospective_days` | `30` | Fenêtre des pings prospectifs |
| `prospective_min_pings` | `100` | Pings effectifs avant tout verdict |
| `prospective_z` | `2.0` | Écart, en erreurs types, qui décide |

Clés du bloc `learned` :

| Clé | Défaut | Rôle |
|---|---|---|
| `enabled` | `true` | `false` : pas de couche apprise |
| `remote` | `null` | Machines qui entraînent, dans l'ordre : `"worker"`, `"modal"` ou `"worker,modal"` ; `null` : le serveur |
| `folds` | `5` | Groupes de la validation croisée |
| `min_gain` | `0.002` | Gain hors échantillon (nat par lien) avant d'appliquer l'étage 1 |
| `history_days` | `null` | Jours d'historique des liens répéteurs ; `null` : tout |
| `device_level_prior` | `15` | A priori (dB) sur le niveau de chaque classe d'appareil |
| `device_block_km` | `1.5` | Côté des carrés mis de côté pour les liens rue |
| `street_bags` | `1` | Ensembles d'arbres rue moyennés ; 3 et 5 n'ont rien gagné sur les données des 6 et 7 décembre 2026 |
| `shadow_nu` | `4` | Degrés de liberté de l'ombrage Student-t ; `null` : gaussien, comme avant la 2.22 |
| `retrain_hours` | `24` | Âge maximal de la couche |
| `retrain_device_growth` | `0.2` | Croissance des liens rue qui avance l'entraînement |
| `street_effect_grid` | `[3, 6, 10]` | A priori (dB) essayés pour les effets par répéteur ; vide : pas d'effet, comme avant la 2.54 |
| `position_sd_km` | `null` | Active la pondération par confiance de position ([voir plus haut](#confiance-dans-les-positions-des-répéteurs-option-désactivée)) |
| `retrain_drift_db` | `3.0` | Dérive (dB, moyenne quadratique) de la physique sous les liens rue qui déclenche un réentraînement ; `null` : jamais |
| `retrain_min_hours` | `6.0` | Délai minimal entre deux réentraînements dus à la seule dérive |

## Surveiller le modèle en production

À surveiller dans `report.json` :

| Champ | Lecture |
|---|---|
| `learned.device.sources` | Tentatives rue par source (`disc`, `tx`). Le 30 décembre : 43 957 et 836. |
| `learned.drift`, `learned.retrain` | Dérive de la physique depuis l'entraînement ; raison du dernier entraînement (`first`, `version`, `schedule`, `growth`, `drift`) |
| `learned.cv.device.applied`, `.reason` | L'étage rue est-il gardé ; sinon pourquoi (`heard-links`…) |
| `learned.cv.device.gain_per_link`, `learned.cv.device.effects` | Gain hors échantillon de l'étage rue ; a priori retenu et gain des effets |
| `learned.street_effects` | Répéteurs de la région classés par effet. Un effet de −10 dB ou moins signale souvent une installation à vérifier (antenne, câble, masque). |
| `wardrive.prospective` | `verdict`, `n_effective`, `difference` (négatif : la couche gagne), `se` |
| `wardrive.served` | Corrections en service : état, depuis quand, gain et erreur type |
| `wardrive.learned.reason` | `applied`, `no-gain`, `too-few-pings`, `prospective-regression`, `one-fold`, `no-held-out` ou `unavailable` |
| `wardrive.calibration.reason` | `applied`, `disabled`, `too-few-pings`, `no-gain` ou `one-fold` |
| `learned.registry` | Historique des entraînements |

```bash
jq '.wardrive.served' site/report.json
jq '.wardrive.prospective | {verdict, n_effective, difference, se}' site/report.json
jq '.learned.registry[-5:][] | {trained, trigger, drift_db, applied, street}' site/report.json
jq '.learned | {drift, retrain}' site/report.json
jq '.learned.street_effects[:10]' site/report.json
```

Un verdict `physical` mérite une enquête : répéteur déplacé, changement de firmware, nouvelle source de données biaisée. Un `n_effective` qui stagne veut dire qu'il faut plus de pings dans des zones et des jours différents.

Pour en obtenir de meilleurs, voir [Bien mesurer : où aller et quoi éviter](wardriving.md#bien-mesurer--où-aller-et-quoi-éviter). Les pings `TX` comptent autant que les découvertes : un ping mesure exactement l'événement servi par la carte, alors qu'un échec de découverte suppose qu'un répéteur qui répond aux découvertes aurait répondu s'il l'avait entendue.

## Mesures datées

Chaque relevé garde sa date et sa version. Le plus récent vient d'abord.

### Rapport du 30 décembre 2026

Rapport national de 6 h 01 UTC, version 2.100.0.

**Volume, sur 30 jours.** 1 285 pings de 6 contributeurs : 1 191 découvertes et 94 `TX`. 804 ont été faits avec une antenne externe ; il reste 299,8 pings de portables effectifs. 778 pings ont eu une réponse ; 9 n'ont été entendus que par des répéteurs disparus depuis.

**Corrections de la carte**, comparées sur les pings de portables mis de côté (log loss, plus bas = mieux) :

| Correction | Sans | Avec | Gain | En service |
|---|---:|---:|---:|---|
| Correction locale (2 127 cases de 200 m) | 0,683 | 0,659 | 0,024 ± 0,005 | oui, depuis le 23 décembre |
| Couche apprise | 0,683 | 0,792 | −0,109 ± 0,020 | non, depuis le 23 décembre |
| Écart ajusté (−0,25 ± 0,65 dB) | 0,683 | 0,732 | −0,049 | non, depuis le 26 décembre |

**Verdict prospectif : `physical`.** Sur 114 pings (107 groupes) et quatre entraînements, la physique a un log loss de 0,710 et la couche apprise de 0,843, soit une différence de +0,133 ± 0,053.

**Étage rue refusé.** 27 669 liens, dont 901 entendus, sur 37 répéteurs. Il gagne 0,104 nat par lien, mais son erreur sur les liens entendus passe de 11,97 à 18,49 dB : raison `heard-links`. Les effets par répéteur étaient retenus à l'intérieur de l'étage (a priori de 6 dB, +0,020 nat) ; ils ne sont donc pas servis non plus.

**Étage 1.** 28 851 liens entre répéteurs sur 39 jours : +0,038 nat par lien, AUC de 0,954 à 0,972, erreur sur les liens entendus de 21,1 à 18,1 dB. Il est appliqué à ces liens, mais aucune carte publiée ne s'en sert tant que la couche ne sert pas les portables.

**Réentraînements.** 22 depuis le 14 décembre : 11 à l'échéance, 6 sur dérive, 3 sur changement de version, 2 sur croissance. La dérive ne déclenche donc pas un entraînement à chaque analyse ; elle valait 0,86 dB au moment du rapport. L'étage rue a été gardé jusqu'au 22 décembre et refusé à chaque entraînement depuis le 23, avec la règle des liens entendus de la 2.72.

### Contrôle du 17 décembre 2026

Le rapport national du 17 décembre à 20 h 35 UTC (version 2.55.0) donne deux résultats distincts.

- Sur les liaisons entre répéteurs, la couche apprise fait passer l’AUC de 0,914 à 0,986 et l’erreur quadratique moyenne sur les liaisons entendues de 24,55 à 18,16 dB (racine de la moyenne des carrés).
- Sur les 66 pings comparés à quatre cartes figées, les 51 groupes effectifs donnent 48,8 % de réussite prédite pour 98,0 % observés. Le score de Brier vaut 0,392. Une seule unité pondérée correspond à un échec. Ces trois journées ne permettent pas de généraliser à la Belgique ni de fixer un décalage national.

**Correction apportée en 2.60.2.** 58 de ces 66 pings venaient de journées « succès seulement » : les 98 % de réussite étaient un artefact. Il en restait 8, avec un Brier de 0,06.

#### Test de la sélection du modèle

On simule volontairement deux populations qui donnent des indications opposées. Pour chaque graine de 920 à 927, réinitialiser `TestFieldGate` (`tests/test_learn.py`) et affecter `random.Random(graine)` à `rng`. Générer dans l’ordre 180 pings de portables, 720 pings avec antenne externe (contacts distincts, paramètre `residual` inversé) et 500 nouveaux pings de portables pour le test. Désactiver `field`, puis calculer les probabilités des 500 points avec `Reach.probability` et le modèle et le décalage retenus. Répéter en inversant les deux populations.

| Modèle suivi par les portables | Brier avant (`71e8b9c`) | Brier 2.57 |
|---|---:|---:|
| Physique | 0,138 | 0,121 |
| Couche apprise | 0,201 | 0,181 |

Un score plus bas indique de meilleures probabilités. Ces 8 000 prédictions simulées vérifient la sélection en cas de désaccord entre appareils. Le gain réel reste à mesurer sur les prochaines campagnes.

### Relevé du 14 décembre 2026

Lu dans le `report.json` publié par `bemeshlink.app` (version 2.53.3, instance nationale), après le développement de l'étage rue et du verdict prospectif. Ces chiffres précèdent la 2.60.2 : ils comptent encore les journées « succès seulement ».

**Le volume de wardriving.** 1 818 relevés en 30 jours, par 4 contributeurs : 1 403 `DISC`, 398 `RX`, **8 `TX`**. Ils forment 931 pings, dont 592 avec une antenne externe : seulement 244 pings de portables effectifs. Le dernier envoi datait de 2,8 jours. L'étage rue compte 22 902 liens sur 38 répéteurs, dont seulement 800 entendus (3,5 %).

**Ce qui marche.** Le décalage du portable est appliqué (+5,2 dB). La correction locale (`Field`) fait passer le log loss hors échantillon de 0,545 à 0,508. Sur les liens des observateurs, l'étage 1 fait passer l'AUC de 0,926 à 0,987 et l'erreur quadratique du SNR des liens entendus de 24,9 à 17,8 dB. Ces 25 dB d'erreur sous la physique confirment le bruit des données des observateurs (attribution, positions).

**Ce qui ne marche pas encore.** La couche apprise ne sert pas les portables (`no-gain` : log loss de 0,564 contre 0,545 pour la physique sur les pings mis de côté). Surtout, sa décision n'est pas stable :

- en 6,7 jours d'historique horaire, elle a basculé **4 fois** entre « appliquée » et « non appliquée » ;
- sur les **mêmes** 931 pings, le log loss de la couche varie de 0,43 à 0,65 d'une analyse à l'autre (écart type 0,060), contre 0,014 pour la physique ;
- une bascule survient **sans réentraînement** : avec la même couche, le décalage du portable passe de 14,6 à 5,7 dB en 10 heures, et la couche passe de gagnante (0,446) à perdante (0,542) ;
- sur ces 69 analyses, l'avantage de la couche suit le décalage de la physique (corrélation de −0,87).

Le modèle physique est réajusté à chaque analyse sur les liens des observateurs, et ses niveaux bougent de plusieurs dB d'un jour à l'autre. L'étage rue, appris comme un résidu de la physique d'un jour donné, devient faux quand elle bouge. C'est exactement la fragilité des données des observateurs. Deux réponses dans la 2.54 : le **[réentraînement sur dérive](#quand-le-modèle-se-réentraîne-et-ce-qui-larrête)** garde la couche cohérente avec la physique qu'elle corrige, et le **[verdict prospectif](#champion-et-challenger--le-verdict-prospectif)** décide sur 30 jours de pings plutôt que sur une seule analyse.

**Les effets par répéteur sont justifiés.** Le biais de SNR en rue publié par répéteur (`wardrive.snr.repeaters`, 27 répéteurs avec au moins 5 mesures) varie bien plus que son incertitude : écart type entre répéteurs de **5,4 dB** à la descente et **6,0 dB** à la montée (DerSimonian–Laird ; Q = 345 pour 26 degrés de liberté), avec des biais de 0 à +25 dB. Une part de cet écart vient du répéteur lui-même (installation, antenne), que les arbres ne pouvaient pas apprendre. La grille d'a priori (3, 6 et 10 dB) encadre cette valeur.

## Pourquoi ce modèle : la situation avant la 2.54

| Étage | Données | Rôle |
|---|---|---|
| `radio.py`, modèle physique | Observateurs + relief + clutter | Pertes de propagation, effets d'émission et de réception par nœud, ombrage Student-t (ν = 4), mélange ouvert / bloqué |
| `learn.py`, étage 1 | Historique des liens observateurs | Arbres boostés sur le résidu du modèle physique (secteurs d'antenne, relief, clutter) |
| `learn.py`, étage 2 (`street_stage`) | Découvertes `DISC` seulement | Arbres sur les liens portable → répéteur, limités aux récepteurs de moins de 3,25 m (`STREET_GATE_M`) |
| `wardrive.py: evaluate` | Pings `TX` | Score de couverture, décalage du portable, porte de la couche apprise sur les pings mis de côté, correction spatiale `Field` |

Jusqu'à la 2.53, le modèle restait centré sur les observateurs. Le wardriving jouait le rôle de correction et de juge. Quatre manques :

1. **Les pings `TX` n'entraînaient rien.** Ils sont pourtant les seuls à contenir des échecs certains à hauteur de rue.
2. **Les arbres ne pouvaient pas apprendre un répéteur.** Leurs variables (distance, relief, clutter, hauteur) ne contiennent pas l'identité du nœud : un répéteur mal installé (antenne derrière un mur, câble à pertes) ou très bien placé restait faux partout où on le mesurait.
3. **Aucune validation dans le temps réel.** Les plis de validation croisée sont tirés des mêmes jours que l'entraînement : une couche qui vieillit mal (répéteur déplacé, saison) n'était pas détectée.
4. **Aucune mémoire des entraînements.** Impossible de dire quand un modèle a changé, avec quelles données et pourquoi.

## Limites et suite

- **Validation.** Les nouveautés ont été validées sur des données simulées et par les tests (`tests/test_learn.py`, `test_fastgrid.py`, `test_coverage.py`, `test_learnfast.py`, `test_remote.py`). Les relevés bruts (`wardrive.db`) restent privés : la mesure réelle est celle du rapport public, dans `wardrive.prospective` et `learned.registry`. Ses premiers résultats ne sont pas favorables à la couche apprise pour les portables ([30 décembre](#rapport-du-30-décembre-2026)).
- **Collisions de préfixe.** Elles restent possibles quand deux répéteurs proches partagent un préfixe et ont des scores voisins. Ces échos sont écartés plutôt que devinés.
- **Biais des routes.** Les relevés suivent les routes. Le `Field` et les effets ne corrigent que là où l'on passe.
- **Où mesurer.** La liste des carrés où une mesure apporterait le plus d'information existe depuis la 2.66 (`wardrive.survey`).
- **Piste suivante.** Apprendre des effets de rue par secteur d'antenne quand un répéteur aura assez de relevés tout autour de lui.
