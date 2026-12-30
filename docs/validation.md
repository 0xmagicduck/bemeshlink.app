# Validation publique, livraison et provenance

Ce guide explique comment lire la vue **Validation du modèle**, les sections du
rapport qui l’alimentent et l’archive publique des résultats. Il s’adresse à qui veut
juger les prédictions de BeMeshLink, réutiliser les chiffres par l’API ou les
comparer d’une version à l’autre. Les calculs eux-mêmes sont décrits dans
[la méthode](methode.md) et [le modèle de production](modele-production.md).

## Ouvrir la vue Validation du modèle

La vue est réservée au mode **Expert** : [bemeshlink.app/#validation](https://bemeshlink.app/#validation).
Elle compte quatre parties : *Résumé*, *Couverture*, *Liaisons* et *Temps d’antenne*.

Le résumé pose quatre questions, chacune avec sa propre mesure :

| Question | Mesure | Section du rapport |
|---|---|---|
| Ce répéteur sera-t-il entendu dans les 24 heures ? | Prévisions figées chaque jour, puis notées le lendemain, sur 14 jours | `validation.heard_24h` |
| Quel répéteur a relayé ce paquet ? | Attribution comparée aux sauts dont le répéteur est connu | `quality.validation` |
| Un paquet passe-t-il sur cette liaison ? | Calibrage du modèle radio sur les liaisons observées | `radio.calibration` |
| Capte-t-on dans la rue ? | Prévisions de couverture comparées aux pings suivants | `validation.overall` |

Les trois premières sont expliquées dans [la méthode](methode.md). La suite de ce
guide détaille la quatrième, puis la livraison et le temps d’antenne.

## Validation prospective de la couverture

La section `validation` publie les scores de prévisions faites **avant** la mesure :
Brier, log loss, AUC (indisponible avec une seule classe), ECE et diagramme de
fiabilité, avec les effectifs et des intervalles descriptifs à 95 % (Wilson).

### Comment une mesure est comptée

- Le calcul fige une carte de référence au plus une fois par 24 heures, dans l’état
  privé du serveur. Il faut donc une carte antérieure conservée pour compter une mesure.
- Chaque nouveau ping est comparé à la dernière carte figée qui précède strictement
  son émission, même lorsque son envoi arrive après le calcul suivant.
- Les résultats couvrent 30 jours, par campagne (jour UTC), posture et distance au
  répéteur le plus proche du maillage principal figé (0–1, 1–3, 3–10 et plus de 10 km).
- Les doublons d’un contributeur dans un carré de 100 m le même jour partagent un
  poids de 1.
- Les journées « succès seulement » sont écartées ([explication](wardriving.md#ce-qui-compte-comme-un-ping-réussi)).
  La version 2.60.2 les a aussi retirées des résultats déjà enregistrés.

### Lire le gain sur une réponse constante

Un score de Brier dépend de la part de pings réussis : seul, il ne dit pas si la carte
apporte quelque chose. Depuis la version 2.72, chaque groupe publie donc :

| Champ | Lecture |
|---|---|
| `base_rate` | Part de pings réussis |
| `brier_reference` | Brier d’une réponse constante égale à cette part |
| `skill` | Gain de la carte sur cette réponse constante ; négatif, la carte fait moins bien |

La page affiche « trop peu de pings » sous 30 pings effectifs. `validation.point` donne les
mêmes prévisions calculées à l’endroit exact de chaque ping, et non au centre de la
case de la grille ; il est absent quand la couche apprise sert les portables.

### Résultats du 30 décembre 2026

Rapport national, version 2.100.0 : 171 pings, soit 158 effectifs, comparés à cinq
cartes figées entre le 13 et le 23 décembre.

| Score | Valeur |
|---|---:|
| Brier | 0,230 (réponse constante : 0,238 ; gain de 3,5 %) |
| Log loss | 0,696 |
| AUC | 0,718 |
| ECE | 0,157 |
| Gain à moins de 1 km (122 pings) | +3,5 % |
| Gain de 1 à 3 km (46 pings) | −10,7 % |

La carte classe donc mieux les endroits que le hasard, mais ses probabilités ne font
guère mieux qu’une réponse constante. L’effectif reste faible.

### Limites

- Les mesures actuelles vérifient la posture **rue** sans antenne externe. Fenêtre et
  toit affichent des effectifs nuls et des scores indisponibles : il faut des campagnes
  identifiant ces postures avant de les valider.
- Au premier lancement, la page attend de nouvelles mesures. Elle ne remplace jamais
  cette absence par les scores de sélection de la vue *Wardriving*. `validation.reason`
  dit ce qui manque : `awaiting-future-probes` ou `no-frozen-grid`.
- La grille quantifie les probabilités dans l’espace, et les mesures proches restent
  corrélées.

Pour ajouter des mesures, voir [le guide du wardriving](wardriving.md).

## Archive publique sur Hugging Face

Le [Space Hugging Face](https://huggingface.co/spaces/evil2root/bemeshlink-validation)
archive le rapport national chaque jour depuis le 10 décembre 2026. On peut y comparer
des versions, visualiser leur fiabilité, tester la probabilité prédite à des coordonnées
et télécharger les scores agrégés, la grille publique et les paramètres publiés du modèle.

Chaque instantané a une URL stable, une empreinte SHA-256 et un commit dans l’historique
Git du Space. Les scores d’un instantané résument les cartes de référence de sa fenêtre
de 30 jours. L’export refuse un instantané qui contiendrait la clé publique d’un nœud.

**Activer la publication.** Ajoutez le secret GitHub `HF_TOKEN` avec un droit d’écriture
dans le Space, puis lancez le workflow **Hugging Face model validation** sur `main`
(`.github/workflows/huggingface.yml`). Il tourne ensuite chaque jour à 3 h 22 UTC et à
chaque changement de `deploy/huggingface/`. Il lit le rapport public
`https://bemeshlink.app/report.json`. Sans secret, il s’arrête sur un avis et ne publie rien.

## Sections du rapport et de l’API

Ces sections de `report.json` sont aussi servies sous `/api/v1/` (voir [l’API](api.md)) :

| Section | Contenu et limites |
|---|---|
| `validation` | Scores prospectifs, campagnes, postures, distances et fiabilité ; aucune trace individuelle publique |
| `delivery` | PDR directionnel et intervalle de Wilson par lien, part attendue par le modèle (`predicted`, corrigée par ce que font les liens déjà comptés) ; les paires muettes que le modèle n’attendait pas sont seulement comptées (`never_decoded`) ; agrégats par émetteur sur toutes les paires ; nombre de récepteurs comme redondance observée |
| `link_margins` | SNR moins le seuil de décodage ajusté par le modèle radio (à défaut, celui du SF configuré) : médiane et décile bas par lien, réceptions réussies uniquement |
| `airtime_accounting` | Coût cumulé des floods observés (tous relais inférés), part des relais, coûts par type de paquet, duty par répéteur et bande configurée |
| `evidence_layers` | Collections déclaré / mesuré / prédit avec champ `source` obligatoire ; référence à la grille `coverage.grid` |

La page affiche les 200 premières lignes d’un tableau ; l’API les donne toutes.

### Livraison des paquets (PDR)

Le PDR est la part de paquets reçus. Il est **conditionnel** à une émission attestée par
un autre observateur et à l’activité du récepteur. Les transmissions manquées par tous
les collecteurs ne sont pas connues.

- `delivery.links` garde les paires qui ont livré au moins un paquet, et les paires
  muettes auxquelles le modèle donnait au moins 30 % de chances. Les liens qui ont manqué
  le plus de paquets viennent d’abord.
- Le PDR d’un émetteur agrège les opportunités par récepteur, sans prétendre mesurer la
  livraison unique de bout en bout.
- `delivery.paths` expose jusqu’à 250 chemins observés. Leur fiabilité prédite est le
  produit des PDR directionnels, sous hypothèse d’indépendance des sauts. Un chemin dont
  un saut est inconnu n’est pas publié.
- La redondance de récepteurs ne garantit pas des routes indépendantes.

### Temps d’antenne et duty cycle

Le temps d’antenne et le duty cycle restent des **bornes inférieures observées**.

- La part des relais (`relay_share`) mesure le surcoût de l’inondation.
- Les coûts par type (`by_type`) distinguent les catégories de trafic, sans assimiler
  tout contrôle à du trafic utilisateur.
- Un profil radio unique est comptabilisé par analyse.
- Sans fréquence connue, la sous-bande reste inconnue, sans affectation automatique d’une
  limite réglementaire.

### Déclaré, mesuré, prédit : la provenance

`evidence_layers` sépare trois collections : les positions déclarées des nœuds, les cases
mesurées sur le terrain et la couverture prédite. Sur la carte, la couverture prédite et
les mesures de terrain sont deux couches distinctes, que l’on active séparément. Une
position estimée par le modèle n’est jamais publiée.

Les champs historiques restent compatibles ; `meta.field_sources` précise la provenance
des métriques mélangées dans ces objets.
