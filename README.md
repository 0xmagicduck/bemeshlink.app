<div align="center">

<img src="meshinsight/web/favicon.svg" alt="" width="88" height="88">

# BeMeshLink

**L'état réel du réseau MeshCore belge, reconstruit paquet par paquet.**

[Site](https://bemeshlink.app) ([nl](https://bemeshlink.app/nl), [en](https://bemeshlink.app/en)) · [Rejoindre le réseau](https://bemeshlink.app/rejoindre) · [Documentation](docs/README.md) · [API](https://bemeshlink.app/api.html) · [Nouveautés](CHANGELOG.md) · [Contribuer](CONTRIBUTING.md)

[![CI](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/ci.yml/badge.svg)](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/ci.yml)
[![Déploiement](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/deploy.yml/badge.svg)](https://github.com/0xmagicduck/bemeshlink.app/actions/workflows/deploy.yml)
[![Version](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2F0xmagicduck%2Fbemeshlink.app%2Fmain%2Fpyproject.toml&query=%24.project.version&label=version&color=fdda24)](CHANGELOG.md)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](docs/installation.md)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/accueil-sombre.webp">
  <img src="docs/screenshots/accueil-clair.webp" alt="Accueil de BeMeshLink : l'état du réseau, les pannes qui comptent et la carte de la Belgique en 3D" width="100%">
</picture>

</div>

> **In English.** BeMeshLink measures the health of the Belgian [MeshCore](https://meshcore.io) mesh from raw radio packets: which repeaters are alive, who relays what, where a handheld gets through. The site speaks French, Dutch and English; this documentation is in French. Issues and pull requests in English are welcome.

[MeshCore](https://github.com/meshcore-dev/MeshCore) envoie des messages texte par radio LoRa, sans internet ni réseau mobile, grâce à des répéteurs posés par des bénévoles. Personne ne voit ce réseau en entier : quelques observateurs captent une partie du trafic, chacun avec son antenne et son horizon.

BeMeshLink récupère ces **paquets bruts**, les redécode, vérifie leurs signatures et en déduit l'état du réseau, avec son incertitude. Un répéteur n'est pas déclaré en panne parce que l'observateur qui l'entendait s'est tu, et une bonne antenne d'observateur ne passe pas pour un bon répéteur.

## Ce que vous y trouvez

| Vue ou outil | Ce qu'il dit |
|---|---|
| **Pannes et disponibilité** | Quels répéteurs sont en service, depuis quand les autres se taisent, et ce que leur perte coupe du réseau |
| **« Puis-je me connecter ici ? »** | La probabilité de joindre le réseau à un endroit donné, dans la rue, à une fenêtre ou sur un toit |
| **« Suis-je entendu ? »** | Les réceptions de votre propre nœud par les observateurs, en direct |
| **Score de santé** | Une note par région et par province, avec ses composantes et sa fourchette |
| **Planification** | Où un nouveau répéteur rendrait le plus service, en habitants couverts et en chemins de secours |
| **Wardriving** | Mesurer la couverture depuis le navigateur ou MeshMapper, et confronter le modèle au terrain |
| **API, MCP et Home Assistant** | Les mêmes chiffres pour vos outils, vos agents IA et votre maison |

Le site propose aussi une prévision tropo, une aide au placement des panneaux solaires, la lecture des canaux publics et Merle, un assistant qui répond à partir des chiffres publiés. [Toutes les pages](docs/tableau-de-bord.md).

<table>
<tr>
<td width="50%"><img src="docs/screenshots/carte.webp" alt="Carte en 3D : répéteurs, liaisons et observateurs"><br><sub><b>Carte et topologie</b> · qui relaie, qui tient le réseau</sub></td>
<td width="50%"><img src="docs/screenshots/provinces.webp" alt="Répéteurs en panne par province"><br><sub><b>Provinces</b> · là où des répéteurs sont en panne</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/radio.webp" alt="Probabilité de liaison selon la distance"><br><sub><b>Radio et signal</b> · la portée, une fois retiré l'effet des observateurs</sub></td>
<td><img src="docs/screenshots/planification.webp" alt="Emplacements proposés pour un nouveau répéteur"><br><sub><b>Planification</b> · le prochain répéteur utile</sub></td>
</tr>
</table>

## Démarrage rapide

Python 3.10 ou plus récent suffit : le cœur n'a aucune dépendance.

```bash
git clone https://github.com/0xmagicduck/bemeshlink.app.git
cd bemeshlink.app
python3 -m meshinsight run --out site      # collecte les paquets, analyse, écrit le site
python3 -m meshinsight serve               # tableau de bord et API sur http://127.0.0.1:8081
```

La première exécution remonte 24 heures de paquets et dure quelques minutes ; les suivantes ne prennent que la nouveauté. La configuration par défaut décrit Bruxelles. Pour une autre région, vos propres sources ou les extras (MQTT, radio compagnon, GPU…), voyez [Installer et utiliser](docs/installation.md).

Le paquet Python et sa commande s'appellent `meshinsight` ; `bemeshlink` est un synonyme une fois le paquet installé.

### Sans rien installer

L'API publique est ouverte, en lecture seule et sans clé :

```bash
curl 'https://bemeshlink.app/api/v1/nodes?region=true&status=up&limit=10'
```

Et un agent IA peut interroger le réseau par le serveur MCP :

```bash
claude mcp add --transport http bemeshlink https://bemeshlink.app/api/v1/mcp
```

[Routes, flux en direct et autres clients](docs/api.md).

## Comment ça marche

```mermaid
flowchart LR
    S["<b>Sources</b><br>CoreScope · MQTT<br>radio compagnon · JSONL"] -->|paquets bruts| D["<b>Décodeur</b><br>hachage recalculé<br>signatures Ed25519"]
    D --> M[("<b>Magasin</b><br>SQLite ou<br>PostgreSQL")]
    M --> A["<b>Analyse</b><br>relais · vivacité · radio<br>couverture · score"]
    A -->|mémoire des liens| M
    W["<b>Wardriving</b><br>navigateur · MeshMapper"] --> A
    A --> R["<b>report.json</b>"]
    R --> T["Tableau de bord<br>FR · NL · EN"]
    R --> P["API · MCP<br>Home Assistant"]
```

1. **Décoder.** Chaque paquet est relu octet par octet et son hachage recalculé ; un écart le fait rejeter.
2. **Attribuer.** Un saut ne porte que 1 à 3 octets de la clé du relais. L'arbre de propagation de chaque paquet donne la probabilité de chaque candidat, au lieu d'un comptage par préfixe.
3. **Débiaiser.** Le silence se compte en temps d'écoute des observateurs, et le signal est séparé entre émetteur, récepteur et distance.
4. **Confronter.** Les prévisions sont figées, puis notées sur des mesures faites après elles. [Les résultats sont publiés](docs/validation.md), bons ou mauvais.

Les hypothèses et les limites de chaque modèle sont dans [Méthode](docs/methode.md) et [Le score de santé](docs/score.md).

## Documentation

| Vous voulez… | Lisez |
|---|---|
| installer, configurer, automatiser | [Installer et utiliser](docs/installation.md) |
| connaître chaque vue et chaque page | [Le tableau de bord et ses pages](docs/tableau-de-bord.md) |
| comprendre un chiffre | [Méthode](docs/methode.md) · [Score](docs/score.md) · [Validation](docs/validation.md) |
| brancher un outil | [API, MCP et agents IA](docs/api.md) · [Home Assistant](docs/home-assistant.md) |
| mesurer sur le terrain | [Wardriving](docs/wardriving.md) |
| lire ou modifier le code | [Architecture](docs/architecture.md) · [Contribuer](CONTRIBUTING.md) |
| exploiter un serveur | [Production sur VPS](deploy/vps/README.md) · [Lanceur et configuration](deploy/home/README.md) |

L'[index complet](docs/README.md) liste aussi les études et les guides de déploiement.

## Aider le réseau

Le code n'est pas la seule façon de contribuer :

- **Mesurer la couverture** en marchant ou en roulant, avec une radio compagnon et la vue [Mesurer](https://bemeshlink.app/#wardrive) ([guide](docs/wardriving.md)).
- **Installer un observateur** là où peu de répéteurs sont entendus : c'est ce qui améliore le plus les chiffres ([sources](docs/installation.md)).
- **Prêter du calcul** pour la carte nationale : `curl -fsSL https://bemeshlink.app/worker-install | sh` ([ce que fait le worker](deploy/compute/COMMUNITY.md)).
- **Signaler un chiffre douteux** ou proposer une idée, par une [issue](https://github.com/0xmagicduck/bemeshlink.app/issues/new/choose) ou sur la page [Idées et bugs](https://bemeshlink.app/idees).

Pour le code, commencez par [CONTRIBUTING.md](CONTRIBUTING.md) : mise en place, conventions, tests et pull requests. Chacun respecte le [code de conduite](CODE_OF_CONDUCT.md).

## Contact et sécurité

Une question sur le site ou sur votre répéteur : [bemeshlink.app/support](https://bemeshlink.app/support) ou [support@bemeshlink.app](mailto:support@bemeshlink.app). Une faille se signale en privé, comme l'explique [SECURITY.md](SECURITY.md).

## Licence et remerciements

Code sous [licence MIT](LICENSE). Les données, polices et bibliothèques embarquées gardent [leur licence et leur attribution](docs/licences-tierces.md).

BeMeshLink est né d'une refonte de [BruMesh Health](https://github.com/01010101001/brumeshhealth.github.io) ([audit de l'original](docs/audit-brumeshhealth.md)). Il doit ses paquets à l'analyseur d'ON8AR et aux observateurs, ses mesures à MeshMapper et aux wardrivers, et tout le reste aux bénévoles qui posent les répéteurs. Le projet est indépendant de MeshCore.
