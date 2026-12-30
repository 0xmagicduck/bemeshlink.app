# Page de statut des services

[status.bemeshlink.app](https://status.bemeshlink.app) dit si les services de BeMeshLink fonctionnent. Ce guide sert à l'installer, à la mettre à jour et à comprendre ce qu'elle mesure. L'état des **répéteurs** est une autre page, [bemeshlink.app/statut](https://bemeshlink.app/statut).

Elle tourne sur le second VPS, à côté du worker de calcul, pour rester lisible quand la machine du site tombe. Le code est dans `status/` : Python standard, SQLite, aucune dépendance. Aucun secret de production n'est sur cette machine : tout est mesuré par les adresses publiques.

## Ce qui est mesuré

Une fois par minute (`status/probes.py`) :

| Service | Question posée | Va bien si |
| --- | --- | --- |
| Site web | `GET /`, premiers 16 Ko | la page est celle de BeMeshLink |
| Direct | `GET /api/v1/live`, premier événement | le flux s'ouvre sur les derniers paquets |
| Réception des paquets | l'heure du dernier paquet de ce même événement | moins de 15 minutes ; en panne après 2 heures |
| Analyse du réseau | `GET /healthz` | l'analyse a moins que l'âge permis par le site (1 heure) |
| Fond de carte | les 127 premiers octets de `/tiles/belgium.pmtiles` | c'est bien un fichier PMTiles |
| API, MCP | `GET /api/v1`, puis un `ping` MCP | la réponse est celle attendue |
| Support | `GET /api/v1/support` | la réponse est celle attendue ; elle passe par la base de données |
| Entrée MQTT | ouverture d'un WebSocket sur `mqtt.bemeshlink.app/mqtt` | le broker l'accepte |
| Calcul partagé | `GET /api/compute/v1/bootstrap` sur `workers.bemeshlink.app` | la réponse est celle attendue |

- Une réponse juste mais en plus de 3 secondes est « au ralenti ».
- Une mesure qui échoue est refaite 11 secondes plus tard avant de compter. Un incident commence après deux mauvaises minutes de suite, daté de la première, et finit à la première bonne. Il ne s'aggrave, lui aussi, qu'après deux minutes de suite. Un arrêt des mesures n'allonge pas une panne.
- Si la machine de mesure n'a plus Internet ou plus de DNS elle-même, la minute n'est pas comptée. Une minute non mesurée n'est ni bonne ni mauvaise.
- La disponibilité est la part des minutes mesurées qui ne sont pas en panne. Elle est arrondie vers le bas : un jour avec une panne n'affiche jamais 100 %.
- Si les mesures s'arrêtent, la page affiche « Les mesures sont arrêtées » après trois minutes.

Ne sont pas mesurés : la BBS (choix de l'éditeur) et Merle, dont une vraie vérification coûterait un appel payant par minute.

## Installer

En `ops` sur la machine, avec Docker et Compose :

1. Copiez le code depuis la racine du dépôt :

   ```sh
   git archive HEAD status deploy/status meshinsight/web/favicon.svg meshinsight/web/vendor/archivo-text.woff2 \
       meshinsight/web/vendor/archivo-titles.woff2 meshinsight/web/vendor/archivo-OFL.txt |
     ssh ops@VPS2 'rm -rf ~/bemeshlink-status && mkdir ~/bemeshlink-status && tar -xf - -C ~/bemeshlink-status'
   ```

2. Dans Cloudflare Zero Trust, créez le tunnel `bemeshlink-status` et sa route `status.bemeshlink.app` vers `http://status:8795`. Écrivez son jeton dans `~/.config/bemeshlink-status/tunnel.token`, en mode 0600. L'UID de `ops` doit être 1001, sinon donnez-le par `STATUS_UID`.
3. Démarrez :

   ```sh
   cd ~/bemeshlink-status/deploy/status && docker compose --profile public up -d --build
   ```

Sans `--profile public`, la page n'est lisible que par SSH : `ssh -L 8795:127.0.0.1:8795 ops@VPS2`, puis `http://127.0.0.1:8795`.

## Exploiter

- **Mettre à jour** : refaites les étapes 1 et 3. Rien ne se déploie tout seul au push sur `main`. La coupure dure quelques secondes.
- **Vérifier** : `docker compose --profile public ps` et `curl https://status.bemeshlink.app/healthz`, qui répond `503` si les mesures sont arrêtées.
- **Lire les pannes vues** : `docker compose logs status`. Une ligne n'y paraît que si quelque chose ne va pas.
- **Données** : le volume `bemeshlink-status_data`. Chaque mesure est gardée 7 jours, le compte de chaque jour et les incidents pour de bon. Il n'est pas sauvegardé : le perdre efface l'historique, rien d'autre. `docker compose down -v` l'effacerait.
- **Ajouter un service** : une fonction dans `status/probes.py`, son nom dans `SERVICES` et `CHECKS`, ses mots dans les trois langues de `status/words.json`.

## Limites

- Les deux VPS sont chez le même hébergeur, et la page passe par Cloudflare comme le site. Une panne de l'un des deux peut couper les deux pages.
- Si le second VPS [reprend le site](../vps/README.md#deux-machines), la page de statut tourne sur la machine qu'elle surveille.
- Elle n'envoie aucune alerte.
