# Licences et attributions des éléments tiers

Le code de BeMeshLink est sous [licence MIT](../LICENSE). Il embarque aussi des bibliothèques, des polices, des données et des images venues d'ailleurs, qui gardent leur propre licence et leur attribution. Cette page les recense, fichier par fichier, pour qui réutilise le dépôt ou y ajoute un élément.

**Si vous redistribuez ces fichiers, conservez leur attribution et le fichier de licence placé à côté.** Attention aux données OpenStreetMap et adsb.lol : leur licence, l'ODbL, demande aussi de partager une base dérivée sous la même licence.

## Bibliothèques du navigateur

### Fichiers à part

| Élément | Fichier | Source et licence |
|---|---|---|
| Leaflet 1.9.4 (répertoire des régions belges) | `meshinsight/web/vendor/leaflet.js`, `leaflet.css` | © Vladimir Agafonkin, CloudMade, licence BSD-2-Clause |
| MapLibre GL JS 5.24.2 | `meshinsight/web/vendor/maplibre-*` ; une partie de sa feuille de style est recopiée dans `frontend/src/design/tokens.css` | © contributeurs MapLibre, licence BSD-3-Clause (`maplibre-LICENSE.txt`) |
| PMTiles 4.5.0 | `meshinsight/web/vendor/pmtiles-4.5.0.js` | © Protomaps, licence BSD-3-Clause (`pmtiles-LICENSE.txt`) |
| esptool-js 0.7.1 (installation du firmware T-Deck) | `meshinsight/web/vendor/esptool-js-0.7.1.js` | [Espressif](https://github.com/espressif/esptool-js), licence Apache-2.0 (`esptool-js-LICENSE.txt`) ; contient pako 2.1.0, licences MIT et Zlib |
| three.js 0.188.0 | `meshinsight/web/app/office.js` | © les auteurs de three.js, licence MIT (`meshinsight/web/vendor/three-LICENSE.txt`) |

### Compilées dans le tableau de bord

Ces paquets npm sont fondus dans `meshinsight/web/app/index.html` par la construction de `frontend/`. Versions et licences viennent de `frontend/package-lock.json`.

| Paquet | Usage | Licence |
|---|---|---|
| react, react-dom 19.3.1, scheduler 0.28.0 | interface | MIT |
| radix-ui 1.9.1 et `@radix-ui/*` | menus, panneaux, onglets, dialogues | MIT |
| `@floating-ui/*` | placement des menus et des bulles | MIT |
| react-remove-scroll 2.7.2, react-remove-scroll-bar 2.3.9, react-style-singleton 2.2.3, use-callback-ref 1.3.3, use-sidecar 1.1.3, get-nonce 1.0.1, detect-node-es 1.1.0 | dépendances de Radix | MIT |
| tslib 2.9.1 | dépendance de Radix | 0BSD |
| `@tanstack/react-table`, `table-core` 9.3.1, `react-store` 0.11.4, `store` 0.11.3 | tableaux | MIT |
| `@tanstack/react-virtual`, `virtual-core` 3.13.23 | longues listes | MIT |
| use-sync-external-store 1.7.0 | dépendance des précédents | MIT |
| motion, framer-motion, motion-dom 15.0.3, motion-utils 15.0.0 | mouvements | MIT |
| cmdk 1.1.1 | palette de recherche | MIT |
| lucide-react 1.94.0 | icônes | ISC |
| class-variance-authority 0.7.1 | variantes des composants | Apache-2.0 |
| clsx 2.1.1, tailwind-merge 3.7.3 | classes CSS | MIT |
| Tailwind CSS 4.3.5 | feuille de style générée | MIT |

L'intégration Home Assistant (`custom_components/bemeshlink/`) n'embarque aucun élément tiers et ne demande aucun paquet.

## Polices

| Élément | Fichier | Source et licence |
|---|---|---|
| Archivo, ses extraits `archivo-text` et `archivo-titles` | `meshinsight/web/vendor/archivo*.woff2`, et les lettres dessinées de `meshinsight/web/preview-glyphs.png` | © 2020 The Archivo Project Authors, SIL Open Font License 1.1 (`archivo-OFL.txt`) |
| B612 Mono | `meshinsight/web/vendor/b612-mono.woff2` | © 2012 The B612 Project Authors, SIL Open Font License 1.1 (`b612-mono-OFL.txt`) |

## Données géographiques

| Élément | Fichier | Source et licence |
|---|---|---|
| Relief de Bruxelles | `meshinsight/brussels-eudem.json` | Copernicus EU-DEM v1.1, programme Copernicus de l'Union européenne, via Open Topo Data |
| Bâti et végétation de Bruxelles | `meshinsight/brussels-clutter.json` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen |
| Population | `meshinsight/belgium-population.json.gz` | Kontur Population 2023-11-01, CC BY 4.0 |
| Limites administratives | `meshinsight/belgium-boundaries.json` | Statbel, via [belgium-topojson](https://github.com/bmesuere/belgium-topojson) |
| Sol de la carte en 3D | `meshinsight/web/vendor/belgium-ground-1.bin` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen ; SPW, Relief de la Wallonie 2021-2022 ; Copernicus EU-DEM v1.1 |
| Éoliennes, moulins, églises, phares et beffrois de la carte en 3D | `meshinsight/web/vendor/landmarks-1.bin` | © les contributeurs d'OpenStreetMap, ODbL |
| Frontières de la page tropo | `meshinsight/web/tropo.html` | [Natural Earth](https://www.naturalearthdata.com/), domaine public |

La liste des régions (`meshinsight/belgium-regions.json`) est la nôtre.

La grille nationale de relief et de bâti, `belgium-landscape.json.gz`, n'est pas dans le dépôt : elle se construit sur le serveur, à partir des mêmes sources que le sol de la carte en 3D ([terrain.md](terrain.md)).

## Images, sons et objets 3D

| Élément | Fichier | Source et licence |
|---|---|---|
| Film « le voyage d'un message » | `meshinsight/web/vendor/message-journey*` | CC0 : objets numérisés de Poly Haven (image), enregistrements de freesound.org (son) ; le reste est fait par nos scripts (`scripts/blender/`) |
| Décor, véhicules, fêtes et répéteur de la carte en 3D | `meshinsight/web/vendor/scenery-1.bin`, `movers-1.bin`, `festive-1.bin`, `repeater-1.bin` | Faits par nos scripts (`scripts/blender/`) |
| Bureau en 3D de la page Support | `meshinsight/web/vendor/office-*` | CC0 : Poly Haven et ambientCG (pièce), MakeHuman et Mesh2Motion (personnes), détail dans [CREDITS.md](../scripts/blender/office/CREDITS.md) ; le reste est fait par nos scripts. Carte au mur : Statbel |
| Messages enregistrés de la ligne téléphonique | `meshinsight/web/vendor/phone-*.mp3` | Voix de synthèse ElevenLabs, faites avec un abonnement payant qui permet l'usage commercial (`deploy/phone/record.py`) |

## Textes

| Élément | Fichier | Source et licence |
|---|---|---|
| Documentation de MeshCore (FAQ et commandes), lue par Merle et par l’équipe de support | `meshinsight/assistant/meshcore/` | © Scott Powell / rippleradios.com, [MeshCore](https://github.com/meshcore-dev/MeshCore), licence MIT (`LICENSE` à côté) |

## Services consultés par le site

Rien n'est embarqué dans le dépôt, mais le site affiche leurs données et doit les citer.

| Élément | Où | Source et licence |
|---|---|---|
| Fond vectoriel Protomaps (PMTiles auto-hébergé ; tuiles OpenStreetMap en ligne à défaut) | `tiles/belgium.pmtiles` | © les contributeurs d'OpenStreetMap, ODbL |
| Prévision de la page tropo | `tropo.py` | [Open-Meteo](https://open-meteo.com/), CC BY 4.0 |
| Météo de la carte en 3D (`sky`) | `/api/v1/sky` | [Open-Meteo](https://open-meteo.com/), CC BY 4.0 |
| Avions de la carte en 3D (`sky`) | `/api/v1/sky` | [adsb.lol](https://adsb.lol/), ODbL 1.0 |

## Modèles téléchargés dans l'image de production

Ils ne sont pas dans le dépôt. `deploy/doks/Dockerfile` les ajoute à l'image Docker de l'origine.

| Modèle | Usage | Licence |
|---|---|---|
| BiRefNet v2 lite | découper un répéteur dans les photos d'un scan ; aussi dans l'image d'un worker [équipé pour les photos](../deploy/compute/README.md#préparer-les-photos-des-scans) | MIT ; son réseau de base est sous licence DINOv3 |
| `paraphrase-multilingual-MiniLM-L12-v2` | recherche de Merle dans la documentation | voir la fiche du modèle, `sentence-transformers` sur Hugging Face |

## Ajouter un élément tiers

1. Vérifier que sa licence permet l'usage prévu et la redistribution.
2. Placer le texte de la licence à côté du fichier, par exemple `nom-LICENSE.txt` dans `meshinsight/web/vendor/`.
3. Ajouter une ligne à cette page dans la même contribution.
