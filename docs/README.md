# Documentation de BeMeshLink

Tout ce qui explique BeMeshLink, rangé par besoin. La présentation du projet est dans le [README](../README.md), l'historique des versions dans le [CHANGELOG](../CHANGELOG.md).

## Utiliser

| Guide | Ce qu'il couvre |
|---|---|
| [Installer et utiliser](installation.md) | Première exécution, commandes, configuration, sources de paquets, automatisation |
| [Le tableau de bord et ses pages](tableau-de-bord.md) | Les vues, les langues, les alertes et les pages facultatives |
| [API, serveur MCP et agents IA](api.md) | Les routes, le flux en direct, la configuration des clients MCP |
| [Home Assistant](home-assistant.md) | L'intégration, ses capteurs, ses automatisations |
| [Wardriving](wardriving.md) | Mesurer la couverture, envoyer ses relevés, retirer ses données |

## Comprendre les chiffres

| Guide | Ce qu'il couvre |
|---|---|
| [Méthode](methode.md) | Décodage, attribution des relais, vivacité, horloges, signal, modèle radio, topologie, planification et limites connues |
| [Le score de santé](score.md) | Les sept piliers, leurs poids, les fourchettes, les provinces |
| [Validation](validation.md) | Comment les prévisions sont notées, et ce que contiennent les sections publiques |
| [Relief, bâtiments et arbres](terrain.md) | Les grilles d'altitude et de bâti, et leur effet sur la couverture |
| [Modèle de production](modele-production.md) | Le modèle de couverture servi aujourd'hui, et comment il se réentraîne |

## Études

Des documents datés : ils disent ce qui a été mesuré ce jour-là, et ne suivent pas les versions.

| Étude | Date |
|---|---|
| [Audit de BruMesh Health](audit-brumeshhealth.md), le projet d'origine | 4 décembre 2026 |
| [Modèle radio : état de l'art et expériences](etude-modele-radio.md) | 7 au 26 décembre 2026 |

## Développer

| Guide | Ce qu'il couvre |
|---|---|
| [Contribuer](../CONTRIBUTING.md) | Mise en place, conventions, tests, commits, versions, pull requests |
| [Architecture](architecture.md) | La chaîne de traitement et le rôle de chaque module |
| [Identité visuelle](../DESIGN.md) | Couleurs, typographie, composants, mots de l'interface |
| [Calcul : plusieurs cœurs, GPU et machines distantes](performances.md) | Les moteurs facultatifs et ce qu'ils font gagner |
| [Consignes des agents de code](../AGENTS.md) | En anglais |
| [Licences des éléments tiers](licences-tierces.md) | Données, polices et bibliothèques embarquées |

`superpowers/` garde les plans et les dossiers de conception tels qu'ils ont été écrits avant le code. Ils ne sont pas tenus à jour.

## Exploiter un serveur

| Guide | Ce qu'il couvre |
|---|---|
| [Production sur VPS](../deploy/vps/README.md) | Où tourne le site : base, stockage, déploiement, seconde machine, sauvegardes |
| [Lanceur et configuration](../deploy/home/README.md) | `start.sh`, la configuration et chaque page facultative |
| [Calcul communautaire](../deploy/compute/README.md) | Le coordinateur, les workers de confiance ; [ouvrir aux bénévoles](../deploy/compute/COMMUNITY.md) ; [louer une carte graphique](../deploy/compute/vastai/README.md) |
| [Merle, l'assistant](assistant.md) | La clé, le budget, les limites, l'évaluation |
| [Support et équipe IA](support.md) | Ce que l'équipe traite seule, ce qui revient à l'éditeur |
| [Google Workspace](../deploy/google/README.md) · [Ligne téléphonique](../deploy/phone/README.md) | La mise en service de ces deux accès de l'équipe |
| [BBS MeshCore](../deploy/bbs/README.md) | Le tableau d'affichage, service à part |
| [Page de statut des services](../deploy/status/README.md) | Ce que mesure status.bemeshlink.app, son installation sur le second VPS |
| [Observateurs privés](observateurs-prives.md) | Le pilote qui compare vos observateurs à ON8AR |

Anciens déploiements, gardés pour l'histoire et pour les fichiers que l'image utilise encore : [DigitalOcean](../deploy/digitalocean/README.md), [Kubernetes](../deploy/doks/README.md).
