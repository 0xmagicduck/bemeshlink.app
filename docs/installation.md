# Installer et utiliser BeMeshLink

```
python3 -m meshinsight run --out site      # collecte incrémentale + analyse + rendu
python3 -m http.server -d site 8000        # puis http://localhost:8000
```

Les tuiles OpenStreetMap exigent une page servie en http(s). Ouverte directement depuis le disque (`file://`), la page fonctionne, mais la carte n'a pas de fond.

Le cœur n'utilise que la bibliothèque standard (Python ≥ 3.10), sans NumPy. Les extras optionnels (`mqtt`, `companion`, `push`, `fast`/`gpu`, `radio-fast`, `remote`, `postgres`, `assistant`) s'installent à la demande, voir `pyproject.toml`. La version courante et l'historique des versions sont dans [CHANGELOG.md](../CHANGELOG.md). Le tableau de bord est une application React compilée en une seule page (`frontend/`, voir [CONTRIBUTING.md](../CONTRIBUTING.md)), qui embarque son JavaScript, ses styles, ses polices et les données ; MapLibre GL JS et PMTiles (`meshinsight/web/vendor/`) sont servis à côté d'elle. Le fond de carte est un extrait vectoriel Protomaps auto-hébergé (`tiles/belgium.pmtiles`, données OpenStreetMap, construit par `scripts/build_basemap.sh`) ; sans lui, la carte charge les tuiles OpenStreetMap en ligne.

## Utilisation

```bash
# première exécution : remonte 24 h de paquets et 72 h d'annonces, puis analyse
python3 -m meshinsight run --out site

# ensuite, toutes les 10 à 15 minutes : ne récupère que la nouveauté
python3 -m meshinsight run --out site

python3 -m meshinsight status                    # état du magasin
python3 -m meshinsight analyze --window-hours 6  # réanalyse sans collecter
python3 -m meshinsight backfill --since 2026-12-01T00:00:00Z --until 2026-12-02T00:00:00Z  # historique CoreScope par tranches de 6 h (reprenable)
python3 -m meshinsight live                      # collecte continue pour le flux en direct (/api/v1/live)
python3 -m meshinsight memory-rebuild --days 7     # recompte la mémoire des liens du résolveur
python3 -m meshinsight locate "bru"                # position probable des répéteurs, dans ce terminal seulement
python3 -m meshinsight snapshot data/snapshots   # archive vérifiée du magasin (restore pour la relire)
python3 scripts/compare_original.py              # chiffres de l'audit
python3 scripts/run_tests.py                     # suite complète
```

### Dépendre moins d'ON8AR

Toutes les sources alimentent le même magasin et peuvent se compléter. Une réception que deux sources apportent (même paquet, même observateur, même chemin, même sens) n'est comptée qu'une fois : la seconde copie remplit seulement ce qui manquait à la première (SNR, RSSI, radio). `observer_sources` garde qui a fourni quel observateur, et `meta.sources` du rapport le résume.

```bash
# 1. sans l'annuaire ON8AR : les identités viennent uniquement des annonces signées
python3 -m meshinsight collect --no-seed

# 2. un broker MQTT meshcoretomqtt (pip install paho-mqtt)
MESHINSIGHT_MQTT_PASSWORD=… python3 -m meshinsight mqtt --host broker.example --user moi --tls

# 3. votre propre radio compagnon comme observateur (pip install meshcore)
python3 -m meshinsight companion --port /dev/ttyUSB0 --lat 50.85 --lon 4.35

# 4. n'importe quel journal brut : une ligne JSON avec raw_hex, snr, rssi, ts, observer
python3 -m meshinsight import capture.jsonl --observer mon-noeud
```

Pour ajouter une source ou désactiver ON8AR, modifiez `sources` dans la configuration. L'ordre est celui de la confiance : quand deux sources décrivent le même observateur ou le même nœud, la première l'emporte. `config.example.json` donne les entrées connues, toutes désactivées sauf ON8AR :

```bash
python3 -m meshinsight --config config.json run
```

- **`corescope`** : une autre instance CoreScope (`url`, `seed_nodes`, `interval_s`). Pendant la collecte continue (`live`), chaque source a son propre rythme et attend de plus en plus longtemps après une panne (15 minutes au plus), sans ralentir les autres.
- **`mqtt`** : un broker `meshcoretomqtt` lu par `live` à côté de CoreScope (`host`, `port`, `tls`, `websocket_path`, `topics`, `username_env`, `password_env` ; le mot de passe vient toujours d'une variable d'environnement). La clé publique du sujet dit qui a entendu le paquet, jamais le contenu du message ; une horloge d'observateur fausse est remplacée par l'heure d'arrivée. Les radios du pilote « Observateurs privés » sont écartées.
- **`meshcore_map`** : la carte publique MeshCore, lue une fois par jour par `python3 -m meshinsight map-sync`. Seules les annonces signées et valides de répéteurs belges sont gardées. Le rapport liste alors dans `unheard` ceux qu'aucun observateur n'a identifiés. Un répéteur qui ne relaie qu'avec des hachages d'un octet peut y figurer alors qu'il fonctionne.

Demandez l'accord de l'opérateur avant d'activer sa source : la page « Vie privée » la nomme alors d'elle-même (`label`, `link`, `controller`). LetsMesh ne se lit qu'avec un compte d'abonné et un accord écrit.

Un observateur placé là où le tableau de bord signale un « observateur le plus sollicité » ou des répéteurs entendus par un seul observateur améliore directement la vivacité et le modèle de signal.

### Automatisation

- **VPS**. [BeMeshLink](https://bemeshlink.app) est accessible via Cloudflare Tunnel. Le site et le calcul national tournent sur un VPS, la base PostgreSQL est chez PlanetScale à Francfort, les fichiers et les sauvegardes sont dans R2, et un worker GPU reste à la maison. Voir le [guide de déploiement](../deploy/vps/README.md).

- **GitHub Pages**. Les liens historiques pointent vers la carte Belgique.
- **En local (facultatif)** : cron `*/15 * * * * /chemin/meshinsight/scripts/run.sh` (journal dans `data/run.log`), ou systemd : copier `deploy/meshinsight.{service,timer}` dans `~/.config/systemd/user/`, adapter `WorkingDirectory`, puis lancer `systemctl --user enable --now meshinsight.timer`. Ce magasin local est indépendant de celui de production.
