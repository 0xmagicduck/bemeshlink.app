# Licences et attributions des éléments tiers

Les éléments tiers embarqués gardent leur propre licence et leur attribution :

| Élément | Fichier | Source et licence |
|---|---|---|
| Leaflet 1.9.4 | `meshinsight/web/vendor/` | © Vladimir Agafonkin, CloudMade, licence BSD-2-Clause |
| MapLibre GL JS 5.24.2 | `meshinsight/web/vendor/maplibre-*` | © contributeurs MapLibre, licence BSD-3-Clause (`maplibre-LICENSE.txt`) |
| PMTiles 4.5.0 | `meshinsight/web/vendor/pmtiles-4.5.0.js` | © Protomaps, licence BSD-3-Clause (`pmtiles-LICENSE.txt`) |
| Sol de la carte en 3D | `meshinsight/web/vendor/belgium-ground-1.bin` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen ; SPW, Relief de la Wallonie 2021-2022 ; Copernicus EU-DEM v1.1 |
| Éoliennes, moulins, églises, phares et beffrois de la carte en 3D | `meshinsight/web/vendor/landmarks-1.bin` | © les contributeurs d'OpenStreetMap, ODbL |
| three.js 0.188.0 | `meshinsight/web/app/office.js` | © les auteurs de three.js, licence MIT (`meshinsight/web/vendor/three-LICENSE.txt`) |
| Documentation de MeshCore (FAQ et commandes), lue par Merle et par l’équipe de support | `meshinsight/assistant/meshcore/` | © Scott Powell / rippleradios.com, [MeshCore](https://github.com/meshcore-dev/MeshCore), licence MIT (`LICENSE` à côté) |
| Bureau en 3D de la page Support | `meshinsight/web/vendor/office-*` | CC0 : Poly Haven et ambientCG (pièce), MakeHuman et Mesh2Motion (personnes), détail dans [CREDITS.md](../scripts/blender/office/CREDITS.md) ; le reste est fait par nos scripts. Carte au mur : Statbel |
| Messages enregistrés de la ligne téléphonique | `meshinsight/web/vendor/phone-*.mp3` | Voix de synthèse ElevenLabs, faites avec un abonnement payant qui permet l'usage commercial (`deploy/phone/record.py`) |
| Polices Archivo, B612 Mono | `meshinsight/web/vendor/*.woff2` | SIL Open Font License 1.1 (`*-OFL.txt`) |
| Relief de Bruxelles | `meshinsight/brussels-eudem.json` | Copernicus EU-DEM v1.1, programme Copernicus de l'Union européenne, via Open Topo Data |
| Bâti et végétation | `meshinsight/brussels-clutter.json` | Digitaal Hoogtemodel Vlaanderen II, Digitaal Vlaanderen |
| Population | `meshinsight/belgium-population.json.gz` | Kontur Population 2023-11-01, CC BY 4.0 |
| Frontières de la page tropo | `meshinsight/web/tropo.html` | [Natural Earth](https://www.naturalearthdata.com/), domaine public |
| Météo de la carte en 3D (`sky`, rien d'embarqué) | `/api/v1/sky` | [Open-Meteo](https://open-meteo.com/), CC BY 4.0 |
| Avions de la carte en 3D (`sky`, rien d'embarqué) | `/api/v1/sky` | [adsb.lol](https://adsb.lol/), ODbL 1.0 |
| Limites administratives | `meshinsight/belgium-boundaries.json` | Statbel, via [belgium-topojson](https://github.com/bmesuere/belgium-topojson) |
| Fond vectoriel Protomaps (PMTiles auto-hébergé ; tuiles OpenStreetMap en ligne à défaut) | `tiles/belgium.pmtiles` | © les contributeurs d'OpenStreetMap, ODbL |

Si vous redistribuez ces fichiers de données, conservez leur attribution.
