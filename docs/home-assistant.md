# BeMeshLink dans Home Assistant

L'intégration `bemeshlink` amène dans [Home Assistant](https://www.home-assistant.io/) la santé du réseau MeshCore belge, l'état de vos répéteurs, les pannes et la prévision tropo. Elle lit l'API publique de [bemeshlink.app](https://bemeshlink.app) (ou d'un autre serveur BeMeshLink), sans compte ni clé, et n'écrit rien. Les textes existent en français, néerlandais et anglais.

Ce guide sert à l'installer, à connaître ses entités, et à écrire des automatisations, une carte ou un script. Il faut Home Assistant 2026.8 ou plus récent.

## Installer

Deux étapes : copiez les fichiers, avec HACS ou à la main, puis ajoutez l'intégration dans Home Assistant.

### Avec HACS

Dans HACS, menu ⋮ → **Dépôts personnalisés**, ajoutez `https://github.com/0xmagicduck/bemeshlink.app` avec le type **Intégration**. Téléchargez **BeMeshLink**, puis redémarrez Home Assistant.

### À la main

Copiez le dossier `custom_components/bemeshlink` de ce dépôt dans le dossier `custom_components` de votre configuration, puis redémarrez.

### Ajouter l'intégration et choisir quoi suivre

**Paramètres → Appareils et services → Ajouter une intégration → BeMeshLink**. Gardez l'adresse proposée, puis, sur la page de l'intégration :

- **Ajouter un répéteur** : les plus proches de chez vous viennent en premier. On peut aussi taper un nom ou le début d'une clé publique, y compris pour un nœud d'un pays voisin.
- **Ajouter un lieu** : vos chances de joindre le mesh depuis un endroit, dans la rue, à une fenêtre et sur le toit.
- **Configurer** : régions et provinces à suivre, pannes sur la carte, flux en direct.

## Ce que vous obtenez

| Appareil | Entités |
|---|---|
| Le réseau | État, score de santé et ses piliers, répéteurs actifs, connus et en panne, pannes commencées et terminées en 24 h, disponibilité sur 7 jours, habitants couverts, relais, trafic, charge du canal, indice tropo, pic à venir et son heure, liens lointains, problème, baisse inhabituelle, ouverture tropo, événement **Panne** |
| Une région ou une province | Score de santé, répéteurs actifs, connus et en panne, baisse inhabituelle, charge du canal (provinces et Bruxelles) |
| Un répéteur | En ligne, état, probabilité d'être actif, dernière activité, en panne depuis, relais, observateurs qui l'entendent, temps d'antenne, SNR médian, disponibilité, pannes, importance, voisins, horloge, réglages conseillés (#BEmesh), point de passage unique, événement **Annonce entendue** (flux en direct) |
| Un lieu | Accès depuis la rue, une fenêtre et le toit, meilleur répéteur, indice et pic tropo à cet endroit |

Les chiffres entrent dans les statistiques à long terme. Avec le flux en direct, le réseau reçoit aussi l'entité **Flux en direct**, qui dit s'il est connecté.

### Entités désactivées au départ

Activez-les depuis la page de l'appareil :

- **réseau** : construction du réseau, les sept piliers du score, répéteurs incertains, durée médiane de réparation, territoire couvert, réceptions de la dernière minute (avec le flux en direct) ;
- **région ou province** : état actuel ;
- **répéteur** : temps d'antenne sur 1 h, disponibilité sur 30 jours, portée estimée, temps depuis la dernière annonce, décalage d'horloge.

### À savoir

- **Une panne n'est pas annoncée à la seconde.** Le serveur publie une analyse toutes les 30 minutes environ et ne déclare une panne qu'après un silence anormal pour ce répéteur. L'intégration interroge le serveur toutes les deux minutes, par une requête sans contenu tant que rien n'a changé.
- **« En ligne » reste allumé quand l'état est « incertain »** : le répéteur est plus silencieux que d'habitude, mais pas assez pour conclure. L'entité **État** donne le détail.
- **Certains répéteurs sont entendus trop rarement pour être jugés.** Comme le site, l'intégration n'annonce jamais leur panne : leur silence se lit « Silencieux, rarement entendu », **En ligne** devient inconnu, et leur disponibilité n'est pas donnée. Ils ne comptent ni dans les répéteurs en panne, ni dans la part de répéteurs actifs.
- **« En panne depuis » donne le dernier signe de vie**, comme le site. Le serveur déclare la panne plus tard, souvent d'une demi-journée.
- **Le flux en direct** signale une annonce au relevé qui suit sa réception par un observateur, en général en moins de cinq minutes. Il occupe une connexion permanente, et le serveur en a un nombre limité (200 par défaut) pour tous ses visiteurs : il est désactivé au départ.
- **Une coupure de moins de 15 minutes** (un déploiement, par exemple) ne rend rien indisponible. L'entité **Analyse en retard** s'allume quand la dernière analyse a plus d'une heure.
- **Un répéteur silencieux depuis une semaine** n'est plus publié : ses entités deviennent indisponibles et un avis apparaît dans **Corrections**.
- **Après un redémarrage de Home Assistant**, « En ligne » garde le dernier état connu jusqu'à la première lecture, deux minutes au plus : une panne ou un retour survenus entre-temps déclenchent ainsi vos automatisations. L'événement **Panne** rattrape de même les dernières 24 heures.
- **Vie privée.** La position de votre maison ne quitte pas Home Assistant : les distances sont calculées chez vous. La position d'un **lieu** suivi, arrondie à une dizaine de mètres, est envoyée au serveur à chaque nouvelle analyse ; il ne la journalise pas. Les diagnostics à joindre à un bug ne contiennent pas vos lieux.

## Automatisations

Deux blueprints sont prêts à importer (**Paramètres → Automatisations et scènes → Blueprints → Importer un blueprint**) :

- [Répéteur en panne](https://github.com/0xmagicduck/bemeshlink.app/blob/main/blueprints/automation/bemeshlink/repeater_alert.yaml) : prévient quand un de vos répéteurs tombe, puis quand il revient.
- [Ouverture tropo](https://github.com/0xmagicduck/bemeshlink.app/blob/main/blueprints/automation/bemeshlink/tropo_alert.yaml) : prévient quand la prévision à trois jours dépasse un seuil.

### Réagir à une panne dans tout le pays

Sans blueprint, l'événement **Panne** couvre tout le pays. Cet exemple ne garde que les pannes du Brabant flamand qui isolent d'autres répéteurs. Les identifiants dépendent de la langue de votre Home Assistant : reprenez les vôtres.

```yaml
mode: queued     # plusieurs pannes peuvent arriver avec la même analyse
max: 50
triggers:
  - trigger: state
    entity_id: event.bemeshlink_belgique_panne
    not_from: unavailable
    not_to: unavailable
conditions:
  - "{{ trigger.to_state.attributes.event_type == 'outage_started' }}"
  - "{{ trigger.to_state.attributes.area == 'be-vbr' and trigger.to_state.attributes.cuts_off > 0 }}"
actions:
  - action: notify.notify
    data:
      message: "{{ trigger.to_state.attributes.name }} est en panne et isole {{ trigger.to_state.attributes.cuts_off }} répéteur(s)."
```

Attributs de l'événement : `event_type` (`outage_started`, `outage_ended`), `name`, `public_key`, `area`, `area_name`, `tracked` (un de vos répéteurs), `importance`, `cuts_off`, `cause`, `action`, `started_at` (dernier signe de vie), `declared_at`, `ended_at`.

## Tableau de bord

Vos répéteurs et les pannes du pays sur une carte (option **Afficher les pannes sur la carte**) :

```yaml
type: map
geo_location_sources:
  - bemeshlink
entities:
  - binary_sensor.be_bru_mon_repeteur_en_ligne
```

Les pannes en cours, de la plus importante à la moins importante (20 au plus) :

```yaml
type: markdown
content: |
  {% for o in state_attr('sensor.bemeshlink_belgique_repeteurs_en_panne', 'outages') or [] %}
  - **{{ o.name }}** ({{ o.area }}), depuis le {{ as_local(as_datetime(o.since)).strftime('%d/%m à %H:%M') }}
  {% endfor %}
```

## Actions

Elles renvoient des données (`response_variable`) aux scripts, aux modèles et aux assistants vocaux. Un répéteur se désigne par son nom ou le début de sa clé publique.

| Action | Paramètres (**obligatoires** en gras) | Réponse |
|---|---|---|
| `bemeshlink.search_repeaters` | `query`, `status`, `limit` | Les répéteurs de la région, par nom ou par état |
| `bemeshlink.get_repeater` | **`repeater`** | Tout sur un répéteur, avec ses voisins et son horloge |
| `bemeshlink.get_history` | **`repeater`** | Sa disponibilité sur 30 jours et 168 heures, et ses pannes |
| `bemeshlink.get_receptions` | **`repeater`**, `limit` | Qui a entendu ses annonces ces 7 derniers jours |
| `bemeshlink.get_outages` | `area`, `open`, `limit` | Les pannes, par zone, en cours ou terminées |
| `bemeshlink.get_packets` | `repeater`, `type`, `limit` | Les derniers paquets, par répéteur ou par type |
| `bemeshlink.check_coverage` | **`location`**, `device` | Les chances de joindre le mesh depuis une position |
| `bemeshlink.suggest_prefix` | **`location`**, `prefix`, `limit` | Les préfixes libres pour un nouveau répéteur |

- `status` : `up`, `uncertain`, `likely-down`, `down`, `idle` ou `retired`.
- `area` : le code d'une zone, par exemple `be-vbr`.
- `device` : `street` (par défaut), `window` ou `roof`.
- `limit` : de 1 à 200, 25 par défaut ; pour `suggest_prefix`, de 1 à 32, 8 par défaut.
- `location` : une latitude et une longitude, arrondies à une dizaine de mètres avant de partir vers le serveur.
- `config_entry_id` : à donner si vous suivez plusieurs serveurs BeMeshLink.

```yaml
- action: bemeshlink.check_coverage
  data:
    location: { latitude: 50.85, longitude: 4.35 }
    device: window
  response_variable: ici
- action: notify.notify
  data:
    message: "{{ (ici.p * 100) | round }} % de chances depuis une fenêtre."
```

## Développer

Le code est dans `custom_components/bemeshlink/`. Il ne partage rien avec `meshinsight` et n'a aucune dépendance. Sa version est celle de `manifest.json`, indépendante de celle du site : augmentez-la à chaque changement de l'intégration. Une fois sur `main`, une nouvelle version est publiée sur GitHub par `.github/workflows/home-assistant-release.yml` : c'est elle que HACS propose aux utilisateurs.

| Fichier | Rôle |
|---|---|
| `api.py`, `tropo.py` | Client HTTP de l'API, lecture de `tropo.json` |
| `coordinator.py` | Un instantané par analyse, partagé par toutes les entités |
| `stream.py` | Flux en direct (Server-Sent Events) |
| `entity.py` | Réseau, zone, répéteur et lieu : appareils et disponibilité |
| `sensor.py`, `binary_sensor.py`, `event.py`, `geo_location.py` | Les entités, décrites par des tables |
| `config_flow.py`, `services.py` | Configuration dans l'interface, actions |

### Lancer les tests

Les tests font tourner l'intégration dans un vrai cœur Home Assistant, face à un petit serveur local. Ils demandent Python 3.14 :

```bash
uv venv --python 3.14 .venv-ha
uv pip install --python .venv-ha/bin/python pytest-homeassistant-custom-component==0.13.375 \
  -c https://raw.githubusercontent.com/home-assistant/core/2026.10.4/homeassistant/package_constraints.txt
.venv-ha/bin/python -m pytest -c tests/home_assistant/pytest.ini --rootdir . tests/home_assistant -n auto
```

`tests/test_home_assistant_contract.py`, dans la suite ordinaire, compare les champs de `tests/home_assistant/sample.json` à ceux d'un rapport réellement calculé : renommer un champ lu par l'intégration le fait échouer.
