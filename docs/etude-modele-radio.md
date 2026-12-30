# Modèle radio de BeMeshLink : état de l'art et modèle de production

*Étude rédigée le 7 décembre 2026, sur 17 jours d'historique de liens de l'instance bruxelloise de production (20 novembre au 7 décembre 2026, 90 801 lignes `link_days`, 10 283 paires orientées).*

*C'est un document daté, complété le 18 décembre ([section 10](#10-étude-du-18-décembre--ce-qui-limite-le-modèle-version-262)) et le 26 décembre 2026 ([section 11](#11-étude-du-26-décembre--la-propagation-troposphérique-version-278)). Le modèle en service aujourd'hui est décrit dans [modele-production.md](modele-production.md).*

Ce document répond à trois questions :

1. Que fait le modèle radio actuel, et où sont ses limites mesurées ?
2. Qu'existe-t-il comme modèles de propagation pour ce problème (LoRa à 869,6 MHz, maillage de répéteurs sur les toits, appareils dans la rue), dans la littérature et dans les outils ?
3. Quel modèle mettre en production, et que gagne-t-on, mesuré hors échantillon ?

Le code de référence est en Python standard (`radio.py`, `learn.py`, `ml.py`), avec des versions tableaux facultatives (`learnfast.py`, `fastgrid.py`) et un portage JavaScript pour le tableau de bord (`frontend/src/lib/logic/models.js`). Toute proposition doit rester compatible avec ces trois exécutions.

---

## 1. Le problème

### 1.1 Ce que mesurent les données

Chaque transmission MeshCore est captée par un ou plusieurs observateurs, avec un SNR et un RSSI par réception. Les sauts sont identifiés par un préfixe de clé publique de 1 à 3 octets, résolu de façon probabiliste (`resolve.py`). On en tire, par lien orienté (émetteur, récepteur) :

- des **valeurs de SNR** décodées. Elles sont **tronquées** : sous le seuil de démodulation (environ −13 dB en SF8, 62,5 kHz), rien n'est jamais enregistré ;
- des **valeurs saturées** : le SNR du SX126x plafonne vers +12 à +15 dB. Au-delà, on le remplace par RSSI − bruit, ou on le garde comme valeur **censurée à droite** ;
- des **tentatives comptées** pour les observateurs qui consignent chaque copie : chaque transmission d'un nœud voisin captée par un autre récepteur est une tentative ; ne pas la consigner est un **échec**. On obtient ainsi les paires qui ne décodent **jamais** (9 035 paires muettes comptées sur 9 459 dans l'historique étudié).

Ces données sont donc à la fois censurées, tronquées et composées en grande majorité de non-détections. Une régression des moindres carrés sur les SNR moyens aplatit la pente de distance : exposant inférieur à 1 sur Bruxelles, alors que l'espace libre vaut 2 et la ville 3 à 4. C'est le constat qui a motivé `radio.py`.

### 1.2 Ce que le modèle doit prédire

| Usage | Question | Liens concernés |
|---|---|---|
| Carte « Puis-je me connecter ici ? » (`coverage.py`) | P(un appareil à 1,5 m en ce point joint le maillage) | appareil → répéteurs, **jamais observés** |
| Planificateur (`planner.py`) | Où un nouveau répéteur apporte-t-il le plus ? | nouveau nœud → existants, **jamais observés** |
| Score RF, constats | Marge d'un répéteur à 5 km | répéteurs connus |
| Graphe, `predict_link` | P(ce saut fonctionne) | liens connus ou non |

Les deux usages principaux portent sur des liens **jamais vus**. La qualité qui compte est donc la **généralisation spatiale**, pas l'ajustement des liens connus.

---

## 2. Le modèle actuel (version 2.21)

### 2.1 Couche physique (`radio.py`)

Pour la réception j du lien orienté i = (tx, rx) à la distance d :

```
y_ij = mu + e[tx] + b[rx] + beta (log10 d - xbar) - L_terrain(i) + u_i + eps_ij
u_i ~ t_4(0, tau^2)        ombrage du lien (Student-t, queue lourde)
eps_ij ~ N(0, omega^2)     évanouissement d'un paquet à l'autre
e ~ N(0, 4^2), b ~ N(0, 6^2) effets des nœuds (a priori fixés)
P(bloqué) = logistic(a0 + a1 (log10 d - xbar))  mélange bloqué / ouvert (type LOS / NLOS)
```

L'ajustement se fait par EM accéléré (SQUAREM). Les moments a posteriori de chaque lien sont calculés sous sa vraisemblance censurée/tronquée exacte : quadrature, forme probit-normale fermée pour les paires muettes. La calibration de chaque récepteur (sémantique du RSSI, plancher de bruit, désensibilisation, cycle diurne) est faite à partir des données. C'est un modèle de Tobit hiérarchique robuste, au niveau de l'état de l'art statistique pour des données censurées de perte de propagation (voir § 3.4).

La diffraction de relief (`terrain.py`) est une **arête unique** : le point le plus intrusif du profil, perte J(v) de l'UIT-R P.526, plafonnée à 18 dB, Terre à 4/3. Elle est **soustraite avec un coefficient fixé à 1**.

### 2.2 Couche apprise (`learn.py`, `ml.py`)

Des arbres boostés modélisent le résidu du modèle physique. Ils sont entraînés sur la **vraisemblance marginale censurée** de chaque lien (pas de Newton sur le gradient et la courbure de Fisher). Les variables sont la distance, la diffraction, la hauteur du récepteur, les effets des nœuds, le bâti et la végétation aux extrémités et le long du trajet, et un **résidu de secteur** : la moyenne réduite des résidus des autres liens d'un nœud dans le même secteur de 45°. Un second étage, activé par la hauteur du récepteur, apprend les liens de rue à partir des discoveries MeshMapper. La validation croisée à 5 plis est groupée par paire. La couche ne s'applique que si elle bat la physique hors pli.

### 2.3 Ce que nous avons mesuré (production, 7 décembre)

Le banc d'essai de cette étude reproduit la validation croisée de production sur la copie de la base : gain de **+0,067 nat/lien** hors pli (production : +0,056) et RMSE des liens entendus de **21,7 → 18,3 dB** (production : 24,7 → 19,6). Les diagnostics :

1. **Le relief manque presque partout.** L'instance bruxelloise n'a pas de grille paysage à côté de sa base. Elle lit la grille EU-DEM à 1 km de 49 × 49 km : **222 liens sur 6 086** ont une perte de relief, les autres reçoivent 0. Avec une grille couvrant tous les liens (paysage à 250 m), l'exposant ajusté passe de **2,80 à 2,17** : le relief prend une partie de la pente qu'on attribuait à la distance.
2. **Les variables géographiques ne servent presque à rien** : relief 0,3 %, bâti 1 % chacune de l'importance. Les arbres corrigent surtout les effets des nœuds (`e_tx` 30 %) et la loi de distance (`logd` 26 %).
3. **99,7 % de la vraisemblance vient des 909 liens entendus.** Les paires muettes comptent presque pas dans le score, alors qu'elles décident des faux positifs de la carte.
4. **Les résidus des liens entendus ont une queue impossible** : 99ᵉ centile à +78 dB, SNR moyens de 35 à 68 dB à 5–130 km, 168 liens entendus au-delà de 40 km. Ce sont des sauts mal résolus (préfixes de 1 octet partagés entre plusieurs nœuds), des positions annoncées fausses, et quelques épisodes réels de **propagation troposphérique** (un lien de 118 km entendu un seul jour, avec 34 paquets). Le filtre de plausibilité (plafond de l'espace libre + 6 dB) n'est appliqué qu'au modèle physique de la fenêtre, pas à l'historique. Et la couche apprise utilise un a priori **gaussien** : les aberrants y dominent, et la largeur gaussienne qui ajuste le mieux les liens hors pli monte à **14–15 dB** au lieu des 7,5–8 dB du modèle physique robuste.
5. **Les liens sont stables d'un jour à l'autre** : écart-type médian de 1,6 dB de la moyenne journalière (90ᵉ centile : 4,1 dB). La variabilité restante ne vient pas du temps ; elle vient des attributions et de la géométrie.

---

## 3. État de l'art

### 3.1 Modèles empiriques

- **Log-distance / close-in (CI)** : PL = PL(d0) + 10 n log10(d/d0) + X_sigma. C'est la base de presque toutes les études LoRa. Une grande campagne urbaine (Rademacher et al., VTC 2021 : 200 km², 230 jours, 112 000 mesures) a comparé onze modèles et conclut que le log-distance et les grands modèles empiriques (Okumura, WINNER+) donnent des estimations raisonnables en ville, **et que les modèles de relief comme ITM ou ITWOM n'apportent rien** dans ce cadre.
- **Okumura-Hata, COST-231 Hata** : formules en hauteur d'antenne et en fréquence, calées au Japon (150–1500 MHz, puis 2 GHz). Jörke et al. (PIMRC 2017, Dortmund, 433 et 868 MHz) trouvent qu'Okumura-Hata, ITU-Advanced, WINNER+ et le 3GPP SCM prédisent mal les liens LoRa en ville et proposent leurs propres modèles. Petäjäjärvi et al. (ITST 2015, Oulu) mesurent plus de 15 km au sol et près de 30 km sur l'eau à 868 MHz, et en tirent un modèle d'atténuation spécifique.
- **COST-231 Walfisch-Ikegami et UIT-R P.1411** : perte de diffraction toit-rue, avec la largeur de rue, la hauteur des toits et l'orientation. C'est déjà le terme de rue de `clutter.py`.
- **3GPP TR 38.901 (UMa, UMi, RMa)** : modèles à deux branches LOS/NLOS, avec une **probabilité de LOS fonction de la distance**. C'est exactement la structure du mélange bloqué/ouvert de `radio.py`.
- **UIT-R P.2108** : perte de « clutter » statistique (30 MHz à 100 GHz) quand on ne connaît pas la géométrie locale. **P.833** : atténuation par la végétation (dB/m, saisonnière). **P.2109** : pénétration dans les bâtiments.

**Ce qu'on en retient.** Ces modèles décrivent une *moyenne* par type de milieu, avec 8 à 12 dB d'écart-type de masquage. Ils ne voient ni l'antenne d'un répéteur précis, ni le bâtiment qui la masque au nord-est. Les études LoRa concordent : recalés sur les données locales, ils valent un log-distance bien estimé, et pas mieux.

### 3.2 Modèles déterministes et semi-déterministes sur le relief

- **ITM / Longley-Rice** (NTIA) : diffraction, visibilité directe, diffusion troposphérique selon le profil du terrain et la climatologie. C'est le moteur de **SPLAT!**, de **Radio Mobile** et du **Meshtastic Site Planner**, l'outil de planification de référence des maillages LoRa amateurs (compilé en WebAssembly, avec le balayage de zone de SPLAT!).
- **UIT-R P.1812** : méthode point-zone de 30 MHz à 6 GHz. Elle ajoute une **hauteur de clutter représentative** à chaque point du profil avant la diffraction, et calcule la diffraction par le modèle **delta-Bullington** de l'UIT-R P.526 (Bullington plus une correction de Terre sphérique). Les pertes des terminaux sous le clutter sont ajoutées séparément.
- **Diffraction sur plusieurs obstacles** (UIT-R P.526) : arête unique (le modèle actuel), Bullington (arête équivalente : intersection des rayons les plus raides), **Deygout** (arête principale puis secondaires, récursif), Epstein-Peterson, Giovaneli. Bullington sous-estime la perte d'obstacles multiples ; Deygout la surestime un peu ; delta-Bullington est le compromis recommandé.
- **Lancer de rayons** : précis à l'échelle de la rue (1–3 dB), mais il faut des modèles 3D de bâtiments et des propriétés de matériaux, et il est trop coûteux pour une carte de 1 000 km² recalculée toutes les 15 minutes.

**Ce qu'on en retient.** La structure de P.1812, avec un profil sol + bâti (MNS) et une diffraction multi-arêtes, est la meilleure description physique disponible avec nos données (grille LiDAR à 250 m sur la Belgique). Mais elle ne connaît pas non plus les hauteurs réelles d'antenne, ni les gains des antennes, ni les câbles. Elle ne remplace pas les effets de nœuds appris ; elle fournit des variables.

### 3.3 Campagnes LoRa et télédétection

- **Callebaut et Van der Perre** (KU Leuven, IEEE IoT Journal 2020) : quatre campagnes LoRa (ville, forêt, côte) avec de vrais modules. Ils estiment la perte de propagation **en tenant compte des paquets perdus comme données censurées**, puis en déduisent le taux d'erreur paquet ; la portée atteint environ 1 km en ville dense et en forêt. Les données sont publiques (DRAMCO, GitHub). C'est l'étude la plus proche de notre problème, en Belgique et avec la même approche censurée.
- **Demetri et al.** (IPSN 2019) : estiment la qualité des liens LoRa **avant déploiement**, sans mesure sur place. Ils combinent l'imagerie satellite multispectrale, classée en couverture du sol, avec un modèle de canal (Okumura-Hata modifié par type de couverture).
- **Propagation troposphérique** : à 868 MHz, des liens bien au-delà de l'horizon radio apparaissent lors des inversions et des conduits (liens de plusieurs centaines de kilomètres documentés ; observatoire TROPPO LoRa). Ces épisodes sont rares, mais ils produisent des liens réels de 50 à 150 km un jour donné. Un modèle de couverture « jour typique » doit les traiter comme des événements, pas comme la norme.

### 3.4 Données censurées

La régression Tobit (Tobin, 1958) est l'outil standard. **Gustafson, Abbas, Bolin et Tufvesson** (IEEE WCL 2015) montrent qu'ignorer les échantillons censurés par le plancher de bruit biaise à la fois l'exposant et l'écart-type de masquage, et que le maximum de vraisemblance de Tobit est convergent. `radio.py` va plus loin que la littérature sur trois points : la troncature (décodages sans tentative comptée), les tentatives comptées (Tobit binomial au niveau du paquet) et le mélange bloqué/ouvert. Sur ce plan, il n'y a pas de meilleur modèle à importer.

### 3.5 Masquage corrélé, tomographie et cartographie radio

- **Gudmundson** (1991) : le masquage est spatialement corrélé (corrélation exponentielle, quelques dizaines à quelques centaines de mètres).
- **Agrawal et Patwari** (IEEE TWC 2009) : dans un réseau multi-sauts, le masquage de deux liens sans extrémité commune est corrélé (jusqu'à 0,33 mesuré) ; supposer les liens indépendants sous-estime la probabilité de rupture d'un chemin d'un facteur 2 ou plus. Leur modèle **NeSh** écrit le masquage d'un lien comme l'intégrale d'un champ d'atténuation spatial le long du trajet (base de la **tomographie radio**, RTI).
- **Romero et Kim** (IEEE SPM 2022) : synthèse de l'estimation de cartes radio (krigeage, interpolation de mesures, apprentissage).
- Le krigeage d'un résidu est équivalent à une régression par processus gaussien. Les études qui l'appliquent trouvent un gain quand des mesures voisines existent, et peu de gain pour un émetteur fixe à grande échelle.

`coverage.py` traite déjà une forme de corrélation : un seul meilleur répéteur par secteur, et un effet commun de l'appareil sur tous ses liens. `learn.py` en traite une autre : le résidu de secteur, qui capte le diagramme d'antenne et les obstacles proches d'un nœud.

### 3.6 Apprentissage automatique

- **Arbres boostés et forêts** sur des variables physiques : c'est la famille la plus performante sur données tabulaires réelles en propagation. Une étude d'explicabilité sur des budgets de liaison LoRaWAN trouve le gradient boosting le plus précis (RMSE de 5,5 dB) ; d'autres comparent XGBoost, LightGBM et CatBoost aux modèles empiriques. Une étude de 2026 sur les LPWAN souligne la **quantité de données** nécessaire, et préfère des modèles simples à l'apprentissage profond.
- **Hybrides modèle + apprentissage** : Thrane et al. (IEEE Access 2020) apprennent sur des images satellites *aidés* par un modèle simple de perte. Le modèle aidé gagne environ 1 dB et les images environ 0,8 dB. C'est l'architecture de `learn.py` : un résidu appris sur une physique.
- **Réseaux convolutifs sur cartes urbaines** (RadioUNet, Levie et al. 2021) : une carte radio de 256 × 256 m en quelques millisecondes, avec une erreur d'environ 1 dB, mais **par rapport à un simulateur** (RadioMapSeer), sur des cartes de bâtiments complètes. Ce n'est pas transposable sans données simulées massives ni modèle 3D de la ville.
- **Régression par processus gaussien** : fournit une incertitude cohérente, mais son coût est cubique et elle traite mal la censure sans approximation.

### 3.7 Évaluation

Une règle de score **propre** (log-vraisemblance, score de Brier ; Gneiting et Raftery, 2007) est nécessaire pour comparer des modèles probabilistes. Pour des décisions binaires (« ce lien fonctionne-t-il ? »), on ajoute la discrimination (AUC) et la calibration (fiabilité par classe de probabilité). La validation doit imiter l'usage : **groupée par paire ou par nœud** pour la généralisation spatiale, et **en avant dans le temps** (entraîné sur J−1, testé sur J) pour la production.

---

## 4. Méthode d'évaluation

Toutes les expériences utilisent la copie de la base de production (17 jours, 9 944 paires avec positions, dont 877 entendues) et le **chemin de code de production** : `radio.fit` sur la fenêtre, `learn.history_baseline` sur l'historique, puis les arbres. Deux protocoles :

- **Validation croisée par paire** (5 plis, celle de `learn.fit`). Les effets des nœuds sont réajustés sans le pli, les résidus de secteur ne viennent que des liens d'entraînement, et l'écart d'ombrage τ et le facteur de calibrage κ sont optimisés hors pli, pour la physique comme pour les arbres. On rapporte la log-vraisemblance marginale par lien sous deux règles : **gaussienne** (celle de la production jusqu'en 2.21) et **Student-t** (celle de `radio.fit`). On ajoute l'**AUC** entendu/muet sur les paires aux tentatives comptées, qui ne dépend pas de τ, et l'erreur quadratique sur le SNR moyen des liens entendus, biaisée par la sélection et donc donnée à titre indicatif.
- **Backtest en avant** (4 jours) : tout est entraîné sur les jours < J, puis noté sur les liens du jour J. C'est ce que vit la production : des arbres de la veille appliqués aux liens du jour. On y sépare les **paires nouvelles**, jamais vues dans l'historique, qui sont ce que rencontrent la carte et le planificateur.

Le banc d'essai a d'abord été validé : il reproduit la validation croisée de production (§ 2.3).

## 5. Expériences

| # | Hypothèse | Mise en œuvre | Résultat hors échantillon | Décision |
|---|---|---|---|---|
| E1 | Le relief manquant limite la physique | grille paysage à 250 m pour tous les liens (au lieu de l'EU-DEM 1 km de 49 × 49 km) | physique : +0,010 nat/lien ; arbres : +0,003 nat/lien ; exposant 2,80 → 2,17 | **garder** (déploiement, § 8) |
| E2 | Une meilleure géométrie aide les arbres | 11 variables : Deygout à 3 arêtes et Bullington sur le relief et sur un MNS (relief + bâti/végétation), profondeur et part du trajet obstrué, dégagement de Fresnel, rugosité Δh de l'ITM, proéminence et site des extrémités | +0,0013 nat/lien (0,0583 → 0,0596) | **écarter** : un portage Python + `fastgrid` + JavaScript pour 2 % du gain |
| E3 | Les aberrants viennent d'une contamination | mélange de Huber : lien = (1 − ε) modèle + ε fond large | ε → 0,63 : le fond explique aussi les vrais liens | **écarter** |
| E4 | Les aberrants demandent une queue lourde | a priori Student-t (ν = 4) des liens entendus dans l'objectif des arbres | gain en t 0,0422 → **0,0484** ; en gaussien 0,0596 → **0,0645** ; AUC 0,982 → **0,985** ; RMSE 19,01 → **18,69 dB** | **garder** |
| E5 | Le masquage est un champ spatial (NeSh, tomographie) | champ GMRF sur une grille de 1 km, intégré le long de chaque trajet, Newton + gradient conjugué | prédiction corrélée à 0,34 avec le résidu des liens entendus hors pli, mais κ → 0,01 : le champ étend les zones « bonnes » aux paires muettes voisines (300 échecs comptés chacune) | **écarter** |
| E6 | Le champ complète les arbres | champ ajusté sur le résidu des arbres en t (λ = 3 et 30) | 0,0484 → 0,0457 et 0,0478 | **écarter** |
| E7 | Une mémoire par paire suffit pour les liens connus | moyenne a posteriori historique de la paire, arbres sinon | RMSE 18,1 → **12,3 dB** et AUC 0,985 → 0,990 au backtest, mais vraisemblance plus mauvaise (−4,041 contre −4,011) : il manque une variance prédictive par lien | **plus tard** (§ 9) |
| E8 | Les réglages Python pur (Pages) sous-apprennent | 150 tours, pas 0,08, profondeur 3, contre 400 tours, et contre profondeur 4 au pas 0,05 | gain en t 0,0528 ; 0,0531 ; 0,0553 | **garder** en Python pur : +5 % pour 2 à 3 fois plus d'arbres à évaluer dans le navigateur. Le chemin NumPy devait utiliser les réglages longs (`learnfast.XGB_DEFAULTS`), mais l'analyse les écrasait avec ceux du Python pur jusqu'en 2.23.1 (gain 0,0508 → 0,0538 une fois corrigé) |

Lecture des résultats :

1. **La géométrie fine n'est pas le goulot.** Ni la diffraction multi-arêtes, ni le MNS, ni le champ spatial n'apportent de gain mesurable hors échantillon. Ce qui limite, ce sont les **erreurs d'attribution et de position** : les résidus des liens entendus ont une queue impossible (99ᵉ centile à +78 dB, § 2.3). Les cartes radio de la littérature (§ 3.5) supposent des mesures propres et géolocalisées. Ici, chaque mesure passe par une résolution de préfixe probabiliste.
2. **La robustesse paie partout.** La t gagne sur la vraisemblance gaussienne aussi, ce qui n'est pas automatique. Sous l'a priori gaussien, chaque aberrant tire les feuilles de toute sa force. Sous la t, son gradient est borné (environ τ²(ν + 1)/r), et les arbres apprennent la structure des liens normaux. Hors pli, la meilleure gaussienne de la physique a un écart de 14,7 dB, gonflé par ces aberrants ; l'échelle de la meilleure t est de 10,5 dB.
3. **Le champ tomographique échoue pour une raison précise** : 99,7 % de la vraisemblance vient des liens entendus, mais un champ lissé déplace aussi les prédictions des paires muettes voisines, qui pèsent des centaines d'échecs chacune. Un champ utile devrait être conditionné par direction (secteurs), ce que le résidu de secteur fait déjà.

## 6. Le modèle de production 2.22

La structure reste celle de 2.21 : une physique de Tobit hiérarchique robuste, plus des arbres boostés sur la vraisemblance marginale de chaque lien. Trois changements la rendent cohérente de bout en bout.

### 6.1 Ombrage Student-t dans la couche apprise

Pour un lien avec données (valeurs décodées, saturées ou tentatives comptées), l'a priori de son niveau η devient

```
η ~ t_4(m + F, τ²) = Σ_j w_j N(m + F, τ² / λ_j)
λ_j : 8 nœuds de la loi Gamma(ν/2, ν/2), trapèzes en log λ sur [0,004 ; 6]
```

Chaque échelle j passe par la postérieure gaussienne exacte existante (même grille, mêmes termes censurés et tronqués), d'où des poids a posteriori r_j. Le pas de Newton des arbres utilise, en unités de τ² :

```
G = Σ_j r_j λ_j (E_j − m − F)              = τ² · d log Z / dF   (exact)
H = Σ_j r_j λ_j (1 − λ_j V_j / τ²) ≥ 0     information sans la variance entre échelles
```

Avec une seule échelle (λ = 1), on retrouve exactement l'objectif gaussien de 2.21 (G = E − μ, H = 1 − V/τ²). La courbure exacte de la t peut être négative pour un aberrant ; H en est un majorant positif, ce qui garde les pas de Newton stables. Les paires muettes gardent l'a priori gaussien, comme dans `radio.fit` : leur queue basse est la composante « bloquée », et une queue lourde y créerait une crête plate entre les deux.

Précision mesurée contre l'intégrale de la t sur une grille fine : moins de 0,01 nat par lien avec 8 échelles (0,001 avec 10). Pour les liens seulement saturés, l'erreur est de 0,03 nat, due à la grille des échelles les plus larges. La version tableaux (`learnfast.Links`) évalue toutes les échelles de tous les liens entendus en **une seule quadrature** et reproduit la référence Python à 10⁻⁶ près (tests de parité).

### 6.2 Historique filtré et effets robustes

`learn.history_baseline` applique désormais le filtre de plausibilité de `radio.fit` : SNR médian au-dessus du plafond de l'espace libre à la distance du lien (+6 dB). Neuf paires sont écartées sur les 17 jours, dont des SNR de 60 dB à 22 km et des lectures saturées à 98 km. Les effets des nœuds que la fenêtre n'a pas vus sont estimés avec les poids t de `radio.fit` : (ν + 1) / (ν + ((E − m)² + V) / τ²).

### 6.3 Ce qui ne change pas

- Le niveau moyen des portables de l'étage rue reste une **moyenne** sous a priori gaussien. Sous la t, ce niveau devient une localisation robuste que la pente plus forte des liens de rue tire 3 à 4 dB plus bas sur la simulation des tests. Ce choix devra être validé sur les pings réels avant d'être changé.
- Les cartes, le planificateur et `p_link` utilisent le même modèle radio. Les arbres ne changent que la moyenne, comme avant.
- Le format du rapport est inchangé, avec en plus `cv.auc_physical`, `cv.auc_learned`, `cv.shadow_nu` et `history.implausible`. La couche passe en version 5 et se réentraîne à la première analyse. `"learned": {"shadow_nu": null}` rétablit l'objectif gaussien.

### 6.4 Coût

Mesuré sur les 17 jours bruxellois (10 283 paires), chemin NumPy sur CPU. L'entraînement complet de la couche (validation croisée, recherches de τ et κ, arbres finaux) prenait **90 s** en 2.21. En 2.22, il prend **24 s** avec l'a priori gaussien et **35 s** avec la t, pour des résultats identiques. Deux changements de `learnfast` font ce gain, sans changer l'arithmétique d'aucun lien :

- la recherche de Newton du mode ne traite plus que les liens qui bougent encore. Les échelles larges de la t demandent des dizaines de pas plafonnés à 6 dB ; la plupart des liens convergent en trois pas ;
- les termes censurés ne sont calculés que pour les liens qui ont des valeurs censurées.

Toutes les échelles de tous les liens entendus passent en une seule quadrature.

En Python pur, la boucle de quadrature va **2,6 fois plus vite** (constantes sorties de la boucle, mêmes nombres au bit près). La t y coûte environ trois fois l'ancienne postérieure par lien entendu. Pages n'a qu'environ 5 % de liens entendus (382 sur 7 266), et l'effet y reste faible. `test_learn` passe de 95 à 122 s : les deux tests de l'étage rue gardent l'a priori gaussien, car leur logique n'en dépend pas.

## 7. Résultats

### 7.1 Validation croisée par paire (17 jours, 9 944 liens)

| | Physique | Arbres 2.21 (gaussien) | Arbres 2.22 (t) |
|---|---|---|---|
| Gain par lien, règle t | — | +0,0422 | **+0,0484** |
| Gain par lien, règle gaussienne | — | +0,0596 | **+0,0645** |
| AUC entendu / muet | 0,942 | 0,982 | **0,985** |
| RMSE SNR moyen, liens entendus | 21,95 dB | 19,01 dB | **18,69 dB** |
| τ optimal hors pli (t / gaussien) | 10,5 / 14,7 dB | 11,5 / 15,7 dB | 11,5 / 15,6 dB |

### 7.2 Backtest en avant (4 jours, moyenne)

Prédicteur appris noté sur les liens du jour J, entraîné sur les jours précédents. Les quatre variantes séparent l'effet de la t et celui du filtre de l'historique. Les paires plausibles excluent les liens entendus au-dessus du plafond de l'espace libre (1 à 5 par jour). Les paires nouvelles (96 à 599 par jour) n'ont jamais été vues dans l'historique.

| Jour J | 2.21 | t seule | filtre seul | **2.22** (t + filtre) |
|---|---|---|---|---|
| Vraisemblance t par lien | −4,0113 | −4,0095 | −4,0103 | **−4,0098** |
| AUC entendu / muet | 0,9845 | 0,9842 | 0,9847 | 0,9840 |
| Log loss des paquets comptés | 0,0200 | 0,0182 | 0,0201 | **0,0179** (−11 %) |
| RMSE SNR moyen, liens entendus | 18,1 dB | 19,0 dB | 17,9 dB | 19,1 dB |
| Paires plausibles : vraisemblance t | −3,9288 | −3,9268 | −3,9275 | **−3,9267** |
| Paires plausibles : RMSE | 17,0 dB | 17,9 dB | 16,7 dB | 17,9 dB |
| Paires nouvelles : vraisemblance t | −1,7992 | −1,7897 | −1,7939 | **−1,7894** |
| Paires nouvelles : log loss des paquets | 0,0441 | 0,0322 | 0,0497 | **0,0269** (−39 %) |
| Paires nouvelles : RMSE | 26,6 dB | 27,0 dB | 25,6 dB | 27,1 dB |

Pour référence, la physique seule donne une AUC de 0,949, un log loss des paquets de 0,0220 et une RMSE de 22,6 dB. La mémoire de la paire donne une RMSE de 12,3 dB (E7).

Ce que disent ces chiffres :

- **La t échange de l'erreur quadratique contre de la détection.** Le log loss des paquets mesure la probabilité qu'un paquet passe, c'est-à-dire ce que calculent la carte et le planificateur. Il baisse de 11 %, et de 39 % sur les paires jamais vues, celles que rencontrent justement la carte et le planificateur. La vraisemblance t s'améliore partout.
- **La RMSE des liens entendus augmente d'environ 1 dB**, même sur les seules paires plausibles. Cette mesure récompense le fait de suivre les liens entendus plus forts que prévu, et la sélection la biaise : seuls les liens entendus y entrent. Les arbres en t ne suivent plus ces liens ; ils cessent du même coup de relever les paires muettes voisines. En validation croisée par paire, la RMSE baissait (19,0 → 18,7 dB). La hausse vient donc du passage d'un jour au suivant. Le score RF et `predict_link`, qui dépendent de la valeur du SNR des liens connus, utilisent la postérieure du lien et pas les arbres.
- **Le filtre seul change peu.** Combiné à la t, il améliore encore la détection des paires nouvelles (0,0322 → 0,0269). Il rend aussi l'historique cohérent avec la fenêtre.
- La validation croisée de production publie maintenant l'AUC. Sur les 17 jours, physique → arbres : 0,930 → **0,985** avec la t (0,943 → 0,984 en gaussien ; l'ensemble diffère de 9 paires écartées par le filtre).

## 8. Mise en production

1. **Fusionner 2.22.** La couche apprise se réentraîne à la première analyse de chaque instance (version 5). Rien d'autre à faire côté serveur.
2. **Donner la grille paysage à l'instance bruxelloise.** C'est le gain physique le plus net de l'étude (E1), et il profite aux usages qui n'ont pas de données : carte et planificateur. `belgium-landscape.json.gz` a été construit sur le Droplet (`/srv/brumesh/data`) avant la bascule vers le serveur maison. L'instance de production lit encore la grille EU-DEM à 1 km (222 liens sur 6 086 avec une perte de relief dans le rapport du 7 décembre). Il suffit de copier le fichier à côté de `mesh.db` sur le serveur maison (`analyze` le trouve seul), ce qui demande `sudo` sur `/srv/brumesh/data`.
3. **Surveiller l'AUC** dans l'onglet Radio (« Paires entendues classées avant les muettes ») : elle compare physique et arbres sur une mesure qui ne dépend pas de τ.

## 9. Limites et feuille de route

Par ordre de gain attendu :

1. **Boucler la résolution et le modèle radio.** Les erreurs d'attribution sont la première source d'erreur. `resolve.py` pourrait utiliser la vraisemblance radio (t) de chaque candidat pour départager les préfixes de 1 octet, puis le modèle se réentraînerait sur des attributions plus propres. La t limite les dégâts ; elle ne corrige pas l'attribution.
2. **Variance prédictive par lien pour les paires connues** (E7) : la mémoire de la paire donne 12 dB d'erreur au lieu de 18, mais il faut une variance (postérieure + variation journalière d'environ 1,6–2 dB) pour qu'elle améliore aussi la vraisemblance. Cela profiterait au score RF et à `predict_link`, pas à la carte.
3. **Modèle temporel par lien-jour** : épisodes troposphériques (liens de 50 à 150 km un seul jour) traités comme des événements, et végétation saisonnière.
4. **Effets des nœuds prédits** pour le planificateur : un nouveau répéteur n'a pas d'effet propre. Le prédire à partir de la hauteur, de l'environnement et du matériel déclaré réduirait l'incertitude des emplacements proposés.
5. **Champ spatial conditionné par direction** (NeSh par secteur), seulement si les attributions deviennent assez propres pour qu'un champ puisse être estimé.

## 10. Étude du 18 décembre : ce qui limite le modèle (version 2.62)

La question posée était de repartir de zéro. Trois refontes ont été construites et mesurées sur le magasin national ; une seule améliore ce que la production calcule.

### 10.1 Banc d'essai

Le magasin national du 18 décembre contient 28 jours d'historique de liens (164 174 lignes lien-jour) et 6,1 millions d'observations. Chaque modèle est entraîné sur les 21 premiers jours par le chemin de production (`radio.fit` sur le dernier jour, `history_baseline`, `learn.fit`), puis il prédit les 7 jours suivants. Les paires distantes de moins de 100 m sont écartées. Deux populations sont notées :

- les liens vers un observateur qui compte ses copies (46 108 lien-jours de test), par la log-perte de « entendu au moins une fois dans la journée », la log-perte par paquet, le score de Brier et l'AUC ;
- les liens entre répéteurs lus dans les arbres de diffusion (section 10.3 ; 25 770 paires avec au moins 20 transmissions en 7 jours), par la probabilité qu'un paquet passe et celle que le lien « fonctionne » (plus de 20 % des transmissions décodées).

Ce banc mesure la prévision de liens nouveaux, ce que font la carte et le planificateur. La validation croisée par paire de la section 7.1 ne le mesure pas : elle mélange les jours.

### 10.2 Deux refontes écartées

**Modèle hiérarchique par lien-jour.** La moyenne d'une paire, un écart par jour (1,6 dB, plus des levées sporadiques de propagation dont la fréquence croît avec la distance) et l'évanouissement par paquet, estimés par vraisemblance profilée sur une grille. C'est le point 3 de la feuille de route. Il corrige un vrai défaut : la production suppose les tentatives d'un jour indépendantes et prédit « entendu » pour 75 % des lien-jours des paires connues, contre 56 % observés (log-perte par jour 1,53 ; 0,45 avec le modèle lien-jour). Mais la probabilité par paquet ne s'améliore pas (0,317 → 0,332) et l'erreur de SNR à peine (2,36 → 2,22 dB), et les paires nouvelles n'y gagnent rien (0,0843 contre 0,0830 avec les arbres). La carte, le planificateur et le score RF calculent des probabilités par paquet. Le modèle n'est pas retenu : il coûterait un second cœur d'estimation dans les trois moteurs pour une grandeur qu'aucun écran n'affiche.

**Effets des nœuds prédits par le site.** C'est le point 4 de la feuille de route. En validation « émetteurs entiers retirés » (5 plis, 13 587 paires), les arbres sur la géométrie gagnent 0,0536 nat par paire sur la physique. Y ajouter la proéminence du site à 1, 3 et 10 km, le bâti autour du site, le rôle déclaré et les mots du nom ne gagne que 0,0008 nat de plus. L'effet propre d'un répéteur ne se devine pas depuis la carte : il faut l'avoir écouté.

### 10.3 La limite était la quantité de liens

Le modèle n'apprenait que des liens qui finissent chez un observateur : 1 681 paires entendues en 28 jours, autour de 64 observateurs. Les arbres de diffusion contiennent bien plus. Un répéteur relaie la première copie qu'il décode, et son chemin dit de qui elle venait : le saut précédent est une transmission décodée, chaque saut plus haut une transmission que le répéteur a manquée, puisqu'il aurait sinon relayé cette copie-là. Avec les préfixes de 2 et 3 octets, 94 % des sauts n'ont qu'un candidat.

Deux biais sont traités, un troisième reste :

- un décodage connu seulement parce que le récepteur l'a relayé compterait toujours comme réussi. Une tentative ne compte que si la transmission est attestée ailleurs que par la branche du récepteur ; la règle retire 30 % des décodages (4,49 → 3,14 millions) et la moitié des paires « entendues » ;
- garder toute paire qui a décodé une fois, mais seulement les paires muettes au-delà d'un seuil, compterait la chance comme de la portée. Le seuil est le même pour toutes : 10 transmissions dans la fenêtre ;
- un répéteur qu'aucune copie n'atteint n'apparaît pas dans l'arbre : ses échecs ne sont pas comptés. Les taux des nœuds mal reliés sont donc optimistes.

La règle se vérifie sur les 27 répéteurs qui sont aussi des observateurs et journalisent chaque copie reçue. Quand l'arbre dit « manqué », le récepteur avait reçu la copie dans 0,1 % des cas (946 381 tentatives). Quand il dit « décodé », il l'a journalisée dans 86 % des cas, le reste correspondant aux trous de remontée des observateurs.

Sur 28 jours : 17,6 millions de tentatives, 3,1 millions de décodages, 12 986 paires avec au moins un décodage, soit huit fois les paires entendues par les observateurs. Part des paires qui fonctionnent, parmi celles qui ont au moins 30 tentatives :

| Distance | < 1 km | 1–2 | 2–5 | 5–10 | 10–20 | 20–40 | 40–80 | 80–150 |
|---|---|---|---|---|---|---|---|---|
| Entre répéteurs | 98 % | 87 % | 63 % | 41 % | 20 % | 6 % | 1,6 % | 0,3 % |
| Vers un observateur (entendu au moins une fois) | 67 % | 40 % | 32 % | 19 % | 6 % | 2 % | 1 % | — |

Les deux populations ne se ressemblent pas : à distance égale, un lien entre répéteurs fonctionne deux fois plus souvent. Mélangées sans précaution dans un seul blocage π(d), elles rendent le modèle physique trop optimiste pour les observateurs (log-perte 0,094 → 0,225 sur leurs liens jamais vus). Le blocage reçoit donc un niveau propre aux liens de relais, `block_relay`, estimé à −5,3 en logit : presque aucune paire de répéteurs n'est masquée au-delà de ce que la distance et le relief expliquent, contre 44 % des paires vers un observateur à la distance moyenne.

### 10.4 Résultats (entraînement 21 jours, test 7 jours)

| | 2.60 physique | 2.60 arbres | 2.62 physique | **2.62 arbres** |
|---|---|---|---|---|
| Observateurs, paires jamais vues : log-perte par jour | 0,0942 | 0,0830 | 0,0820 | **0,0689** (−17 %) |
| — log-perte par paquet | 0,0830 | 0,0720 | 0,0824 | **0,0594** (−18 %) |
| — score de Brier | 0,0250 | 0,0223 | 0,0227 | **0,0179** |
| — AUC | 0,953 | 0,935 | 0,955 | 0,953 |
| Répéteurs, paires jamais vues : log-perte « fonctionne » | 0,185 | 0,267 | **0,159** | 0,200 |
| — AUC | 0,928 | 0,848 | **0,947** | 0,916 |
| Répéteurs, paires déjà vues, mémoire de la paire : AUC | 0,924 | — | **0,979** | 0,972 |
| — score de Brier | 0,051 | — | **0,022** | 0,028 |
| — log-perte par paquet | 0,344 | — | **0,146** | 0,164 |

Les lignes « répéteurs, paires jamais vues » couvrent toutes les distances jusqu'à 150 km. À moins de 60 km, la portée que la carte et le planificateur utilisent, et sans la mémoire de la paire (14 890 paires, dont 1 345 jamais vues) :

| Liens entre répéteurs à moins de 60 km | 2.60 physique | 2.60 arbres | 2.62 physique | **2.62 arbres** |
|---|---|---|---|---|
| Toutes les paires : AUC « fonctionne » | 0,884 | 0,880 | 0,946 | **0,967** |
| — log-perte « fonctionne » | 0,286 | 0,334 | 0,207 | **0,169** (−49 %) |
| — score de Brier | 0,086 | 0,092 | 0,062 | **0,050** |
| — log-perte par paquet | 0,485 | 0,484 | 0,339 | **0,291** |
| Paires jamais vues : AUC | 0,888 | 0,879 | 0,920 | **0,926** |
| — log-perte « fonctionne » | 0,287 | 0,366 | **0,243** | 0,266 |
| — score de Brier | 0,082 | 0,088 | 0,072 | **0,070** |
| Au-delà de 60 km (10 880 paires) : log-perte « fonctionne » | 0,030 | 0,137 | 0,033 | 0,112 |

Ce que disent ces chiffres :

- **Les liens d'observateurs jamais vus gagnent 17 %**, alors que les observateurs n'ont pas une mesure de plus. Le gain vient des effets des nœuds : un émetteur se mesure maintenant sur tous les répéteurs qui l'entendent (écart-type des effets d'émission 1,3 → 2,4 dB, ils étaient écrasés vers zéro faute de liens), et 529 récepteurs ont un effet de réception au lieu de 255.
- **Ces effets sont réels.** Le wardriving mesure dans la rue ce qu'un répéteur entend d'un appareil ; le modèle radio ne voit pas ces données. La corrélation de rang entre ce résidu de rue et l'effet de réception du répéteur passe de 0,31 (p = 0,13) à 0,62 (p = 0,001) sur 25 répéteurs.
- **Entre répéteurs, la mémoire de la paire existe enfin** : 12 986 paires ont une postérieure au lieu de n'avoir que la loi de distance.
- **La couche apprise de la 2.60 n'aidait pas les liens entre répéteurs** : entraînée sur les seuls observateurs, elle ne se transpose pas (AUC 0,884 → 0,880 à moins de 60 km). En 2.62 elle les améliore (0,946 → 0,967). Au-delà de 60 km elle les dégrade dans les deux versions (section 10.5), ce qui explique les lignes « toutes distances » du premier tableau.

### 10.5 Limites

1. **Au-delà de 60 km, les arbres n'ont vu que des paires qui ont décodé** (les paires muettes s'arrêtent à `max_pair_km`), et ils ajoutent environ 6 dB aux liens lointains. L'artefact existait déjà pour les liens d'observateurs ; il est maintenant mesurable. Garder les paires de relais muettes à toute distance le supprime, mais force la loi de distance à une seule pente à expliquer l'au-delà de l'horizon : la physique se dégrade alors sur les observateurs (0,082 → 0,105). La bonne correction est une perte de diffraction au-delà de l'horizon dans `terrain.py`, pas une sélection de données.
2. *(Corrigé depuis pour le planificateur, le calibrage et les portées entre répéteurs ; la carte ne juge que des portables et garde le niveau des observateurs.)* **La carte et le planificateur gardent le blocage des observateurs**, y compris pour les liens entre un site proposé et les répéteurs existants. À 10 km ils prédisent 21 % là où 30 % des paires de répéteurs fonctionnent. Passer ces liens au niveau `block_relay` demande de toucher les trois moteurs (Python, tableaux, JavaScript) et de revalider les sites proposés.
3. **La calibration par jour des paires connues** reste celle de la 2.60 (section 10.2), faute d'usage.
4. **Les tentatives des liens de relais dépendent du résultat.** Un répéteur n'entre dans l'arbre que s'il relaie, et surtout derrière ceux qu'il entend : une paire atteint ses 10 tentatives surtout quand elle fonctionne. C'est la cause principale de l'écart du tableau de calibrage (`radio.calibration` : 0,35 prédit, 0,47 observé), pas une perte mal estimée. Test du 23 décembre sur des paires retirées de l'ajustement (15 jours, au moins 20 tentatives) :

   | P(lien) prédite, niveau relais | Part qui fonctionne, paires comptées par les arbres | Part qui fonctionne, répéteurs qui journalisent chaque copie |
   |---|---|---|
   | 0,35 | 0,53 | 0,34 |
   | 0,45 | 0,59 | 0,47 |
   | 0,55 | 0,67 | 0,58 |
   | 0,95 | 0,94 | 0,85 [0,76 ; 0,93] |

   Dans la seconde population, les tentatives ne dépendent pas de l'état du lien, et la prévision est juste, sauf tout en haut où elle est trop haute. Le planificateur garde donc P(lien) sans correction : la courbe de calibrage le rendrait trop optimiste. Seule la « part habituelle » du tableau des livraisons, qui ne porte que sur des liens comptés, est corrigée (`radio.usual_share`) : sur les liens du lendemain, l'erreur de calibration passe de 0,010 à 0,002, et de 0,049 à 0,006 entre 0,1 et 0,7.
5. Les points 1 et 5 de la section 9 restent ouverts. Les liens de relais n'utilisent que les sauts à un seul candidat : la boucle résolution ↔ modèle radio en ferait entrer davantage.

## 11. Étude du 26 décembre : la propagation troposphérique (version 2.78)

Question : l'indice tropo (`tropo.py`, plus forte baisse de la réfractivité, en N/km) doit-il entrer dans le modèle radio et dans la couverture ? Règle habituelle : un changement entre si le gain de log-vraisemblance hors échantillon dépasse son erreur appariée.

Données : export de production, 27 jours (20 novembre au 18 décembre 2026), 306 447 paires-heures, 1 265 paires, météo d'Open-Meteo aux mêmes heures. Les effets sont mesurés à l'intérieur de chaque paire, pour +40 N/km.

| Distance | Effet sur le SNR des paquets entendus |
|---|---|
| < 10 km | −0,14 dB [−0,26 ; +0,02] |
| 10–30 km | +0,04 dB [−0,22 ; +0,36] |
| 30–60 km | −0,07 dB [−0,31 ; +0,17] |
| > 60 km | −0,08 dB [−1,12 ; +0,81] |

La probabilité d'entendre ne bouge pas sous 30 km, à peine entre 30 et 60 km (pente logistique de +0,05 à +0,22), et monte nettement au-delà de 60 km (+1,05 à +2,16, dans tous les découpages). L'effet physique existe donc, mais seulement loin. Il ne suffit pas à mieux prévoir :

| Essai, gain de log-vraisemblance (positif = mieux) | Gain ± erreur appariée |
|---|---|
| Terme tropo, toutes distances, 21 jours → 7 jours | −0,00009 ± 0,00026 |
| Terme tropo, > 60 km, 21 jours → 7 jours | −0,00058 ± 0,00174 |
| Terme tropo, > 60 km, chaque semaine mise de côté | +0,00203 ± 0,00154 ; −0,00039 ± 0,00086 ; +0,00331 ± 0,00176 ; −0,00154 ± 0,00179 |
| Retirer de l'entraînement les liens > 60 km des jours tropo (indice ≥ 100), 3 jours suivants, cinq dates | +0,0004 ± 0,0002 ; 0 ; 0 ; −0,0001 ± 0,0006 ; 0 |

**Décision : aucun des deux modèles ne lit l'indice.** La couverture se joue presque toujours à moins de 60 km, où il n'apporte rien. Au-delà, deux semaines sur quatre gagnent et le test en avant ne gagne pas.

Limites : peu d'épisodes forts en 27 jours, tous en fin d'automne, alors que la saison tropo est surtout l'été ; le SNR n'est connu que des paquets entendus ; le retrait des jours tropo n'a été essayé que sur le modèle physique, pas sur la couche apprise. L'indice et les liens inhabituels sont archivés heure par heure depuis la 2.78 : l'essai est à refaire quand l'archive contiendra davantage d'épisodes.

## Références

- Agrawal, P., Patwari, N. « Correlated link shadow fading in multi-hop wireless networks ». *IEEE Trans. Wireless Commun.* 8(8), 2009.
- Bullington, K. « Radio propagation at frequencies above 30 megacycles ». *Proc. IRE* 35, 1947.
- Demetri, S. et al. « Automated estimation of link quality for LoRa: a remote sensing approach ». *IPSN* 2019.
- Deygout, J. « Multiple knife-edge diffraction of microwaves ». *IEEE Trans. Antennas Propag.* 14(4), 1966.
- Gneiting, T., Raftery, A. « Strictly proper scoring rules, prediction, and estimation ». *JASA* 102, 2007.
- Gudmundson, M. « Correlation model for shadow fading in mobile radio systems ». *Electronics Letters* 27(23), 1991.
- Gustafson, C., Abbas, T., Bolin, D., Tufvesson, F. « Statistical modeling and estimation of censored pathloss data ». *IEEE Wireless Commun. Lett.* 4(5), 2015.
- Hata, M. « Empirical formula for propagation loss in land mobile radio services ». *IEEE Trans. Veh. Technol.* 29(3), 1980.
- ITU-R P.526 (diffraction), P.1546, P.1812, P.452.
- Levie, R. et al. « RadioUNet: fast radio map estimation with convolutional neural networks ». *IEEE Trans. Wireless Commun.* 20(6), 2021.
- Longley, A., Rice, P. « Prediction of tropospheric radio transmission loss over irregular terrain (ITM) ». NTIA/ESSA, 1968.
- Romero, D., Kim, S.-J. « Radio map estimation: a data-driven approach to spectrum cartography ». *IEEE Signal Process. Mag.* 39(6), 2022.
- Thrane, J. et al. « Model-aided deep learning method for path loss prediction in mobile communication systems at 2.6 GHz ». *IEEE Access* 8, 2020.
- Tobin, J. « Estimation of relationships for limited dependent variables ». *Econometrica* 26, 1958.

