# Classement expérimental des trajets MeshCore

L’archive locale compte **265 107 réceptions, 27 597 paquets et 49 observateurs**. Aucun trajet réel vérifié indépendamment n’est disponible. L’API publique expose les réceptions et les relais choisis par le résolveur. Le schéma ne fournit ni journaux TX indépendants ni labels vérifiés. Les mesures ci-dessous proviennent de la simulation du banc d’essai, graine 26. Elles ne permettent pas de conclure à un gain sur le réseau bruxellois. [Schéma de l’API Brumesh](https://brumesh.arborisis.com/openapi.json)

## Reproduire l’essai

Depuis la racine du dépôt, avec Python 3.10 ou plus récent.

```bash
work=$(mktemp -d)
python3 -m meshinsight path-ranker train --synthetic --seed 26 --model "$work/model.json"
python3 -m meshinsight path-ranker evaluate --synthetic --seed 26 --model "$work/model.json"
python3 -m meshinsight path-ranker resolve --synthetic --seed 26 --packet 00000000000000a0 \
  --experimental --model "$work/model.json"
python3 -m meshinsight --db data/mesh.db path-ranker train --model "$work/reel.json"
python3 -m unittest discover -s tests
```

La commande sans labels inventorie l’archive. Chaque entraînement crée un nouvel artefact JSON. La commande `resolve` affiche jusqu’à trois trajets complets par suite de préfixes observée. Le 2.6 reste le mode par défaut et sert de repli si l’artefact manque, est incompatible ou dépasse le périmètre de l’expérience. Le modèle expérimental rend « indéterminé » si le premier trajet contient un relais inconnu, si sa confiance est indisponible ou si le seuil de validation est hors d’atteinte. Le top 3 reste visible.

## Protocole

- Le 2.6 fournit le score brut et les mêmes combinaisons de relais à tous les modèles, état inconnu compris. Le reclassement énumère l’espace complet jusqu’à 1 024 combinaisons par trajet observé. Au-delà, les deux classements reprennent le top 3 du 2.6 et l’évaluation signale le cas. Le résolveur de production garde son comportement.
- Une ligne numérique décrit chaque candidat. Elle combine les réceptions, le SNR/RSSI, les écarts au signal attendu, les distances, le relief, la mémoire des liens et le score brut du 2.6. Une valeur indisponible reste manquante. Les compteurs distinguent réception, hors ligne, silence confirmé en écoute exhaustive et disponibilité inconnue. Les identifiants servent à relier les observations aux trajets et restent hors des entrées du modèle.
- La relecture ferme le paquet 30 secondes après sa première réception exploitable et utilise l’annuaire et l’historique gelés avant la campagne. SQLite fournit l’heure de réception comme horloge de relecture, sans horodatage distinct d’arrivée chez le collecteur. Pour un flood, une absence de réception exige une plage exhaustive sur le profil exact, cinq secondes de marge de chaque côté et des preuves disponibles avant la clôture. Les intervalles peuvent inclure `available_at` pour dater une preuve reçue en différé. Sans ce champ, la relecture suppose la télémétrie disponible au fil de l’intervalle.
- La régression logistique conditionnelle apprend avec une pénalité L2. Chaque hachage pèse autant, en répartissant son poids sur ses trajets vérifiés. Les copies concordantes d’un même trajet sont dédupliquées. Les vérifications partielles (`"complete": false`) et les preuves contradictoires pour la même suite de préfixes sont écartées. Un vrai trajet absent compte comme un échec de génération et sort de l’objectif d’apprentissage. Si le premier choix est calibrable, cet échec compte dans ses erreurs de confiance.
- L’entraînement et les deux fenêtres de validation subdivisent le lot de calibration du banc précédent. Le réglage précède l’ajustement monotone de la confiance du premier choix. Celui-ci demande au moins 30 paquets calibrables et cinq de chaque issue. Le seuil maximise la couverture observée sous `--max-error` avec au moins 10 paquets pondérés. Le test utilise l’artefact figé et le même ensemble de paquets pour chaque comparaison. Aux couvertures communes, les ex æquo de confiance contribuent proportionnellement.
- Le test masqué reprend la méthode du premier banc. Le test avec observateurs non vus réintroduit leurs réceptions et leurs positions connues à la date du gel, sans utiliser leurs mesures historiques pour l’ajustement. Le rapport donne aussi les résultats sur les seuls paquets où ces observateurs ont effectivement reçu une copie.
- Les arbres boostés se déclenchent sur un corpus réel à partir de 500 paquets informatifs d’entraînement et 100 de réglage, avec le module optionnel `path-ranker` installé. Le réglage et le test comparent alors les deux méthodes sur les mêmes paquets. [Objectif de classement de XGBoost](https://xgboost.readthedocs.io/en/stable/tutorials/learning_to_rank.html)

## Résultats de la simulation

Le lot temporel compte **20 paquets d’entraînement, 22 de réglage et 58 de calibration**. Après masquage, les lots comptent **12, 8 et 26 paquets**. Les deux modèles masqués restent donc sous le minimum de calibration. Les 160 paquets du test d’origine sont conservés.

| Test | Paquets | Échecs de génération | Top 1 · 2.6 / logistique | Top 3 · 2.6 / logistique |
| --- | ---: | ---: | ---: | ---: |
| Temporel | 160 | 8 | 41,9 % / 57,5 % | 87,5 % / 90,0 % |
| Observateur masqué | 160 | 26 | 29,4 % / 42,5 % | 72,5 % / 75,6 % |
| Observateur non vu réintroduit | 160 | 8 | 41,9 % / 50,6 % | 87,5 % / 86,3 % |
| Avec une réception de cet observateur | 110 | 5 | 39,1 % / 51,8 % | 93,6 % / 86,4 % |

Sur les 160 paquets temporels, le score de Brier est de **0,245** pour le 2.6 et **0,227** pour la logistique. À **50 % de couverture**, les taux d’erreur sont respectivement de **56,7 %** et **31,0 %**. À l’objectif de **20 % d’erreur en validation**, aucun seuil n’a permis de répondre sur ce jeu. Les comparaisons à couverture imposée décrivent le classement des confiances dans le test. La comparaison d’arbres boostés attend des labels réels.

## Campagne réelle

Utilisez les formats de captures, d’écoute et de labels du [banc d’essai](../README.md#banc-dessai-des-trajets). Figez l’archive, l’instantané d’historique et les manifestes de labels avant de lancer les commandes. Les dates seules désignent minuit UTC. L’empreinte des labels de test permet de les sceller sans les lire pendant l’entraînement.

```bash
work=$(mktemp -d)
replay=(
  --history-db data/avant-campagne.db --history-as-of 2026-12-06T23:50:00Z
  --calibration-from 2026-12-07 --validation-from 2026-12-08
  --confidence-from 2026-12-09 --test-from 2026-12-10
  --listening data/ecoute.jsonl --holdout identifiant-observateur
  --model "$work/reel.json"
)
test_sha=$(sha256sum data/test.jsonl | cut -d ' ' -f 1)
python3 -m meshinsight --db data/campagne.db path-ranker train "${replay[@]}" \
  --labels data/developpement.jsonl --test-labels-sha256 "$test_sha"
python3 -m meshinsight --db data/campagne.db path-ranker evaluate "${replay[@]}" \
  --labels data/test.jsonl
python3 -m meshinsight --db data/campagne.db path-ranker resolve \
  --history-db data/avant-campagne.db --history-as-of 2026-12-06T23:50:00Z \
  --listening data/ecoute.jsonl --packet 1234567890abcdef \
  --experimental --model "$work/reel.json"
```
