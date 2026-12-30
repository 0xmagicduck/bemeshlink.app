# Le score de santé

Ce guide explique la note sur 100 du réseau : ce que mesure chacun des sept piliers, comment ils se combinent, ce que valent les fourchettes, comment une province est notée et quand une baisse devient une alerte. Il s'adresse à qui veut comprendre une note ou régler ses poids. Les mesures dont le score part (état des répéteurs, modèle radio, topologie) sont décrites dans [Méthode](methode.md).

Le score décrit l’état observé du réseau. Il ne donne pas la probabilité de livraison d’un message. [Exemple de lecture du score](screenshots/score.png).

## Les sept piliers et leur poids

| Pilier | Poids | Mesure |
|---|---|---|
| Vivacité | 20 | P(vivant) moyenne pondérée par l'importance |
| Fiabilité | 15 | Part du temps connu passée en service sur 7 jours, pondérée par l’importance et les heures observées |
| Résilience | 15 | Moyenne des parts de paires de relais reliées par au moins un chemin et par deux chemins sans relais intermédiaire commun |
| RF | 15 | Probabilité qu'un récepteur moyen situé à 5 km ait une liaison qui fonctionne avec le répéteur, obstacles et ombrage compris (`p_link` du modèle censuré), en médiane pondérée par l'importance des répéteurs mesurés |
| Couverture | 15 | Probabilité moyenne qu'un habitant de la zone joigne le maillage avec une radio portative dans la rue (carte de couverture × grille de population) |
| Congestion | 10 | Part des émissions qui trouvent le canal libre, d'après la charge du canal au récepteur de chaque répéteur : temps d'antenne des émetteurs (formule Semtech) × probabilité de liaison, étalonné sur les observateurs qui notent chaque copie |
| Flux | 10 | Volume de relais et part des diffusions relayées dans la région sur les 3 dernières heures complètes. Réseau entier seulement |

Le score est une **moyenne géométrique pondérée** des piliers disponibles, chacun compté au minimum pour 1 : un pilier effondré n’est pas racheté par un pilier fort. Les poids du tableau se règlent dans `"weights": {…}` de la configuration. Le tableau de bord affiche les poids après renormalisation.

## Importance d’un répéteur

Plusieurs piliers pèsent chaque répéteur par son importance, entre 0,2 et 1 :

| Part | Ce qu’elle mesure |
|---|---|
| 0,2 | minimum, acquis à tout répéteur |
| jusqu’à 0,4 | centralité dans le graphe, rapportée à la plus forte |
| jusqu’à 0,3 | racine des relais sur 24 h, rapportés au plus actif |
| jusqu’à 0,1 | nœuds que sa perte isolerait, plafonnés à 5 |

Un répéteur qui n’est plus en service garde au moins son importance moyenne des 30 derniers jours où il l’était : une panne ne le rend pas négligeable. Un répéteur `retired` ne compte plus ; un répéteur `idle` compte encore.

## Ce que mesure chaque pilier

### Vivacité

C’est la moyenne de P(vivant), pondérée par l’importance. Le calcul de cette probabilité est dans [Un répéteur est-il en service ?](methode.md#un-répéteur-est-il-en-service-).

### Fiabilité

Chaque répéteur compte en proportion de son importance et de ses heures connues (`known7_h`). Les heures inconnues ne comptent ni en succès ni en panne. Seuls comptent les répéteurs dont une panne se verrait en moins de 24 h (`measurable`).

Le poids du pilier est lui-même multiplié par la fraction des 168 heures documentée sur ces répéteurs, pondérée par l’importance (`history_share`). Avec une demi-semaine connue pour tous, la fiabilité dispose de 7,5 points de poids sur les 15 prévus, avant renormalisation.

### Résilience

Sur le graphe non orienté des liaisons observées, une paire de relais vaut :

- 0 sans chemin ;
- 50 avec un chemin (un pont unique n’offre aucun secours) ;
- 100 avec deux chemins sans intermédiaire commun.

**Quels relais comptent.** Un relais actif doit avoir une liaison retenue ou un relais de paquet attribué avec au moins 60 % de confiance. Une simple annonce ne suffit pas. Le calcul demande deux relais actifs dans l’instance.

**Relais sous-observés.** Un relais qui a relayé a reçu ce paquet : il a au moins une liaison. S’il a été vu trop rarement pour qu’une liaison atteigne le seuil de deux paquets, il est sous-observé et non coupé. Il entre dans le calcul des chemins comme une feuille accrochée à sa liaison brute la plus lourde (un chemin, aucun secours), sans rejoindre la carte ni les points de coupure. Avant la 2.66, ces relais comptaient pour zéro chemin et la résilience suivait la position des observateurs.

**Mémoire de sept jours.** Le calcul des chemins reprend aussi les liaisons vues depuis moins de sept jours entre deux relais actifs (mémoire du résolveur, poids décru d’au moins deux paquets) : une liaison relie deux sites fixes, et la fenêtre d’un jour ne contient que celles dont le trafic est passé devant un observateur ce jour-là. La carte ne montre que les liaisons de la fenêtre.

**Points de coupure.** Un point de coupure doit l’être dans les deux graphes, celui du jour et celui de la semaine : sur huit jours rejoués, le lendemain démentait 35 % des points tirés du seul graphe du jour, et 17 % de ceux qui restent.

**Par zone.** Les départs sont locaux et les destinations couvrent toute l’instance. Les trajets peuvent passer par des relais actifs à l’étranger. Ces chemins ont été déduits des observations de la fenêtre, sans garantie de simultanéité ni de fonctionnement dans les deux sens.

### RF

La marge n’est connue que pour les répéteurs qu’un observateur entend directement. Le poids du pilier est donc multiplié par leur part du parc en service, pondérée par l’importance (`measured_share`), comme la fiabilité l’est par l’historique.

**Récepteur de référence.** « Un récepteur moyen » est la moyenne des observateurs mesurés. La fourchette du pilier ajoute l’erreur type de cette moyenne (l’écart-type de leurs effets de réception, au moins `sigma_rx`, divisé par `√n`), une erreur commune à toutes les zones, qui ne se réduit pas avec le nombre de répéteurs.

**Terrain stable.** Le terrain derrière la probabilité (niveau, pente, part de trajets masqués et dispersion du modèle radio) ne change pas d’une exécution à l’autre, mais son ajustement suit les observateurs en service : le pilier garde celui des exécutions passées, avec une demi-vie d’une semaine (`Analyzer.rf_past`). Les effets d’émission des répéteurs restent ceux de la fenêtre. Quand un quart, la moitié ou les trois quarts des observateurs tombent, le pilier bouge de 0,5, 1,3 et 0,7 point au lieu de 6,0, 11,4 et 23,4.

**Sans modèle censuré.** Quand le [modèle radio](methode.md#modèle-radio-censuré) n’a pas pu être ajusté, le pilier se rabat sur la marge du signal corrigé des observateurs (méthode `legacy-signal`).

### Couverture

Le pilier vient de la carte de couverture : la probabilité de joindre le maillage dans la rue, moyennée sur les habitants de la zone. La carte, le relief et les bâtiments sont décrits dans [Relief, bâtiments et arbres](terrain.md), et son contrôle par le terrain dans [Wardriving](wardriving.md).

### Congestion

Un observateur qui note chaque copie entendue mesure le temps pendant lequel le canal est occupé là où il écoute. Une émission passe si rien d’autre n’est en l’air pendant sa durée ni juste avant : `exp(−2 × occupation)`, le débit d’un canal ALOHA non synchronisé.

**Charge au récepteur de chaque répéteur.** Elle vient d’un modèle : la somme, sur les émetteurs, de leur part de temps en émission multipliée par la probabilité que ce récepteur les entende (`p_link` du modèle radio, avec l’effet de réception du répéteur). Le modèle est mis à l’échelle des mesures des observateurs qui notent chaque copie, par une droite passant par l’origine (`Analyzer.channel_model`). Le 18 décembre 2026, il suivait les 19 sites de mesure avec une corrélation de 0,92.

**Erreurs comptées dans la fourchette :**

- l’erreur de cette échelle, estimée en retirant chaque site à son tour, commune à toutes les zones ;
- l’erreur du modèle sur la charge de chaque province, indépendante d’une province à l’autre : la moitié de l’erreur qu’il commet sur un site qu’il n’a pas vu, réestimée à chaque exécution (20 % de la charge le 18 décembre 2026). C’est ce qui manquait aux provinces chargées (Bruxelles, Limbourg, Liège), dont la congestion bougeait entre moitiés d’observateurs de 2,6 à 3,4 fois l’erreur publiée.

**Repli.** Sous trois sites de mesure, si le modèle ne suit pas les mesures (corrélation sous 0,7) ou si l’erreur de l’échelle atteint l’échelle elle-même, chaque répéteur prend la mesure de l’observateur le plus proche à moins de 15 km, et le poids du pilier suit la part du parc ainsi mesurée (`measured_share`).

**Limites.** C’est un ordre de grandeur : les émissions perdues dans une collision ne sont pas entendues (le pilier est trop favorable), et un signal nettement plus fort survit à une collision (il est trop sévère). Jusqu’à la 2.65, le pilier comparait le temps d’émission observé de chaque répéteur à la limite légale de 10 % : il valait 100 partout, et baissait quand une zone gagnait des observateurs.

### Flux

C’est une alarme et non une mesure de qualité : le pilier vaut 100 tant que le réseau porte son trafic habituel (quatre exécutions sur cinq dans l’historique de production) et descend quand le trafic s’effondre.

- Le volume apporte 70 points au maximum, atteints à 80 % du volume de référence (voir les [limites connues](methode.md#limites-connues)).
- Les diffusions apportent les 30 autres, atteints quand 90 % ont un relais local attribué. Sans diffusion, seul le volume compte.
- Une heure complète sans aucun paquet capté sur le réseau rend le pilier indisponible.

Le trafic de chaque province est suivi à part, sans entrer dans le score. Il est comparé à la médiane des mêmes heures sur 14 jours, à partir de 3 jours d’historique et de 30 relais attendus. La comparaison est annulée si plus de 10 % des relais attendus dépendaient d’observateurs devenus sourds. Sous 35 % pendant deux exécutions, elle déclenche l’alerte `flow:<code>`.

## Fourchettes à 90 %

Les fourchettes sont indicatives. Elles utilisent la dispersion des répéteurs rapportée à leur effectif efficace de Kish (`n_eff`). Le calcul combine les bornes comme si les piliers variaient ensemble.

Elles incluent aussi des erreurs que davantage de répéteurs ne réduisent pas : l’échelle de la congestion, décrite plus haut, et ces deux-ci :

- le récepteur de référence du pilier RF ;
- l’écart d’un portable dans la rue sur lequel repose la carte de couverture. Chaque cellule de la carte est déplacée d’autant sur l’échelle logit.

| Réglage de l’écart d’un portable | Erreur retenue |
|---|---|
| calé par les pings du wardriving | son erreur d’ajustement |
| correction ajustée, mais laissée de côté | le décalage qu’elle proposait et son erreur, réunis |
| sans ajustement | 4 dB (les pings ont déplacé l’écart national de 3,8 dB) |

Une baisse d’une zone est jugée contre la seule dispersion des répéteurs (`ci_sampling`), les erreurs communes étant les mêmes d’une exécution à l’autre. Le calcul ne modélise ni les dépendances entre chemins, ni l’incertitude du flux.

## Score des régions et des provinces

Sur une instance belge, le même score est calculé pour chaque région (Bruxelles, Flandre, Wallonie) et chaque province (`report.areas`, vue **Provinces**), sans le pilier Flux.

Une province compte parfois un seul répéteur. Sa vivacité, sa fiabilité, sa résilience, son RF et sa congestion suivent donc une estimation pour petits domaines de type Fay–Herriot, comme les instituts statistiques pour les petites communes :

- une province emprunte à sa région d'autant plus qu'elle mesure peu ;
- la variance entre provinces est estimée par l'équation des moments de Fay–Herriot, mise en commun sur toutes les provinces ;
- la variance d'échantillonnage d'une province vient de la dispersion de sa région divisée par son effectif efficace ;
- une province d'un seul répéteur montre surtout le niveau de sa région, sauf si l'écart dépasse nettement le bruit ;
- une province de 20 répéteurs efficaces garde au moins la moitié de sa propre valeur.

La couverture n’emprunte rien : elle est calculée sur la carte de chaque zone.

Le niveau de preuve dit quelle part de la valeur est mesurée sur place : `solid` à partir de 80 %, `partial` à partir de 40 %, `weak` en dessous. Une zone sans répéteur en service garde sa couverture et affiche « Sans score ».

## État du jour, construction du réseau et voyant de l’accueil

À côté du score composite, deux notes utilisent le même calcul sur une partie des piliers (`health.py`) :

| Note | Piliers | Question |
|---|---|---|
| `score.now` | vivacité, fiabilité, congestion, flux | le réseau marche-t-il bien aujourd’hui ? |
| `score.build` | résilience, RF, couverture | le réseau est-il bien construit ? |

Le composite suit surtout la couverture : sur 175 exécutions de décembre 2026, sa corrélation est de 0,99 avec elle et de −0,47 avec la vivacité. L’accueil et l’alerte `score-now` lisent donc `score.now` : la couverture se construit en années et n’a pas à garder le voyant orange.

Le voyant de l’accueil (`summary.py`) prend le niveau le plus grave atteint par l’un de ces critères :

| Critère | Orange | Rouge |
|---|---|---|
| Répéteurs mesurables en service | moins de 85 % | moins de 60 %, ou aucun répéteur en service |
| Répéteurs clés (quart le plus important) en panne | plus de 5 % | – |
| Relais par rapport au volume habituel | moins de 60 % | moins de 30 % |
| `score.now` | baisse signalée par l’alerte | moins de 35 |
| Dernier paquet reçu | il y a plus de 2 h | il y a plus de 6 h |

## Quand une baisse devient une alerte

Chaque exécution enregistre le score de chaque zone. Une baisse ne devient une alerte (`area:<code>`, notification push) que si elle dure au moins deux exécutions et dépasse à la fois :

- le bruit habituel (3 × MAD) ;
- la demi-largeur de la fourchette `ci_sampling` ;
- 5 points.

La référence est la médiane des exécutions vieilles d’au moins 24 h ; il en faut au moins 24. L’alerte `score-now` suit la même règle. Une alerte distincte signale un score composite inférieur à 55. La liste complète et les notifications sont dans [PWA et alertes](tableau-de-bord.md#pwa-et-alertes).

Les variations, tendances régionales et alertes ne comparent que des exécutions de même méthode. Celle du score composite est `hierarchical-evidence` depuis la 2.66 (`hierarchical-paths` à partir de la 2.59), celle de `score.now` est `measurable-now`.
