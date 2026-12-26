# Prévision tropo : conception courte

Statut : validé le 26 décembre 2026.

## Pourquoi

Certains jours, l'air courbe les ondes vers le sol et des nœuds s'entendent bien plus loin que d'habitude. BeMeshLink n'en dit rien. La demande : « un truc du genre » de la carte tropo de DX Info Centre, avec des données gratuites.

Mesure du 20 novembre au 18 décembre 2026 (27 jours, météo en cinq points belges) : 0,4 lien intermittent de plus de 60 km par heure quand l'indice est sous 80, 2,6 à partir de 100. Corrélation horaire de 0,26, portée par peu d'épisodes : l'indice indique une tendance, pas une certitude.

## Ce que voit le visiteur

Une page « Tropo » à part, en français, néerlandais et anglais, liée depuis le menu :

- une carte de la Belgique et de ses voisins (49 à 52,5° N, 1 à 8° E), colorée en quatre niveaux ;
- un curseur sur 3 jours, par pas de 3 heures, à l'heure locale ;
- le nombre de liens inhabituels de plus de 60 km entendus ces dernières 24 h, sans nommer les nœuds ;
- l'heure du calcul, la source (Open-Meteo, CC BY 4.0) et une phrase sur les limites.

Niveaux, en unités N par km : faible (moins de 80), moyen (80 à 100), fort (100 à 157), conduit possible (157 et plus, seuil physique où l'onde suit la courbure de la Terre). Les seuils 80 et 100 viennent de la mesure ci-dessus. Chaque niveau a aussi un libellé : la couleur ne porte pas seule l'information.

## Comment

- `meshinsight/tropo.py`, bibliothèque standard seulement : lit température, humidité et altitude au sol et à six niveaux de pression, calcule la réfractivité (UIT-R P.453), puis la plus forte baisse avec l'altitude dans les 1 600 premiers mètres.
- Grille de 0,5°, soit 120 points. Quatre mises à jour par jour. Coût estimé : 1 000 appels par jour, si chaque point compte séparément, pour 10 000 permis.
- `analyze` met à jour la prévision quand elle a plus de 6 heures, la garde dans `model_state` et publie `tropo.json` et les trois pages. Le navigateur n'appelle jamais Open-Meteo.
- Si Open-Meteo ne répond pas, l'analyse continue avec la dernière prévision, affichée avec son heure. Une prévision entièrement passée n'est plus affichée.
- Un lien inhabituel : une paire à plus de 60 km, entendue sur un tiers des jours connus au plus, avec un émetteur identifié sans ambiguïté.
- Désactivé par défaut (`"tropo": {"enabled": false}`), comme les autres sources externes ; la production l'active dans sa configuration.
- Tests sans réseau : formule contre des valeurs connues, réponse incomplète, panne du service, prévision périmée, règle des liens, traductions.

## Hors périmètre

Modifier la couverture ou le modèle radio, envoyer des alertes, couvrir toute l'Europe, reprendre les images de DX Info Centre.

## Approches

1. **Page de prévision à part (retenue par l'utilisateur ; la page à part est un choix technique).** Le tableau de bord pèse 349,6 Ko pour une limite de 350 Ko : une vue React n'y tient pas.
2. Corriger le modèle selon la météo : trop peu d'épisodes pour le régler. Reste possible plus tard, Open-Meteo fournissant la météo passée.
3. Reprendre DX Info Centre : réservé à l'usage personnel, sans API trouvée.
