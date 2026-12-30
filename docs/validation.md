# Validation publique, livraison et provenance

## Validation publique, livraison et provenance

L’onglet Expert **Validation du modèle** (`#validation`) publie les scores de
couverture prospectifs : Brier, log-loss, AUC (indisponible avec une seule classe),
ECE et diagramme de fiabilité avec effectifs et intervalles descriptifs à 95 %.
Le calcul fige une carte de référence au plus une fois par 24 heures dans l’état
privé. Chaque nouveau ping est comparé à la dernière carte figée qui précède
strictement son émission, même lorsque son envoi arrive après le calcul suivant.
Les résultats couvrent 30 jours, par campagne (jour
UTC), posture et distance au répéteur le plus proche du maillage principal figé.
Les doublons d’un contributeur dans un carré de 100 m le même jour partagent un
poids de 1. Il faut une carte de référence antérieure conservée pour compter une mesure.

Les mesures MeshMapper actuelles vérifient la posture **rue** sans antenne externe.
Fenêtre et toit affichent des effectifs nuls et des scores indisponibles : il faut
des campagnes identifiant ces postures avant de les valider. Au premier lancement,
l’onglet attend de nouvelles mesures ; il ne remplace jamais cette absence par
les scores en échantillon de l’onglet Wardriving. La grille quantifie les
probabilités dans l’espace ; les mesures proches restent corrélées.

Le [Space Hugging Face](https://huggingface.co/spaces/evil2root/bemeshlink-validation)
archive le rapport national chaque jour. On peut comparer des versions,
visualiser leur fiabilité, tester la probabilité prédite à des coordonnées et
télécharger les scores agrégés, la grille publique et les paramètres publiés du
modèle. Chaque instantané a une URL stable, une empreinte SHA-256 et un commit
dans l’historique Git du Space. Les scores d’un instantané résument les cartes
de référence de sa fenêtre de 30 jours. Pour activer la publication, ajoutez le
secret GitHub `HF_TOKEN` avec un droit d’écriture dans le Space, puis lancez
**Hugging Face model validation** sur `main`.

Les nouvelles sections de `report.json` sont aussi disponibles sous `/api/v1/` :

| Section | Contenu et limites |
|---|---|
| `validation` | Scores prospectifs, campagnes, postures, distances et fiabilité ; aucune trace individuelle publique |
| `delivery` | PDR directionnel et intervalle de Wilson par lien, part attendue par le modèle (`predicted`, corrigée par ce que font les liens déjà comptés) ; les paires muettes que le modèle n’attendait pas sont seulement comptées (`never_decoded`) ; agrégats par émetteur sur toutes les paires ; nombre de récepteurs comme redondance observée |
| `link_margins` | SNR moins le seuil de décodage ajusté par le modèle radio (à défaut, celui du SF configuré) : médiane et décile bas par lien, réceptions réussies uniquement |
| `airtime_accounting` | Coût cumulé des floods observés (tous relais inférés), part des relais, coûts par type de paquet, duty par répéteur et bande configurée |
| `evidence_layers` | Collections déclaré / mesuré / prédit avec champ `source` obligatoire ; référence à la grille `coverage.grid` |

Le PDR est **conditionnel** à une émission attestée par un autre observateur et à
l’activité du récepteur. Les transmissions manquées par tous les collecteurs ne
sont pas connues. Le PDR d’un émetteur agrège les opportunités par récepteur, sans
prétendre mesurer la livraison unique bout en bout. `delivery.paths` expose jusqu’à
250 chemins observés : leur fiabilité prédite est le produit des PDR directionnels
sous hypothèse d’indépendance des sauts ; un chemin dont un saut est inconnu n’est pas publié.
La redondance de récepteurs ne garantit pas des routes indépendantes.

Le temps d’antenne et le duty-cycle restent des **bornes inférieures observées**.
La part des relais mesure le surcoût de l’inondation ; les coûts par type distinguent
les catégories de trafic sans assimiler tout contrôle à du trafic utilisateur.
Un profil radio unique est comptabilisé par analyse. Sans fréquence connue, la
sous-bande reste inconnue, sans affectation automatique d’une limite réglementaire.

La carte permet d’activer séparément positions déclarées, mesures de terrain,
positions prédites et couverture prédite. Les positions prédites sont désactivées
par défaut. Les champs historiques restent compatibles ; `meta.field_sources` précise la provenance des métriques mélangées dans ces objets.
