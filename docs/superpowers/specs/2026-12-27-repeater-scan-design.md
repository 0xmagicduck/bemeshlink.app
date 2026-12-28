# Mon répéteur : le revendiquer, le décrire, le scanner en 3D

Demande du 27 décembre 2026 : supprimer le scan de rue ; à la place, chacun revendique son répéteur, indique ses caractéristiques et en envoie un scan 3D, qui remplace sur la carte le modèle commun à tous. « Tout doit être auto », et « pas de Modal, mais les workers communautaires ».

## Ce que voit le propriétaire

Une page, `/mon-repeteur` (`/mijn-repeater`, `/my-repeater`), en quatre temps :

1. **Trouver** son répéteur, par son nom ou sa clé publique.
2. **Prouver** qu'il est à lui, sans compte : le site donne un code `BML-…`, on le met quelques minutes dans le nom du répéteur et on envoie une annonce. La signature de l'annonce fait la preuve. Le code n'est jamais publié comme nom.
3. **Décrire** : matériel, antenne, gain, hauteur, puissance, alimentation, remarques. Ces valeurs s'affichent, rien d'autre : elles n'entrent pas dans le modèle radio.
4. **Scanner** : la caméra du téléphone guide un tour complet, refuse les images floues et montre les angles qui manquent. On peut aussi importer des photos ou une vidéo, si le répéteur est déjà en hauteur.

Le modèle paraît sur la carte, sur la fiche et sur la page du répéteur. S'il n'est pas assez bon, le modèle commun reste et la page dit quoi refaire.

## Règles

1. **La preuve est la clé.** La dernière preuve l'emporte : qui tient la radio aujourd'hui tient la page. Le jeton reçu avec le code sert ensuite de clé, dans le navigateur ou dans un lien privé vers son téléphone.
2. **Tout dépend de la preuve.** Une fiche ou un scan dont la clé n'a plus de propriétaire est effacé dans la minute. Effacer un nœud (`/noeud`) efface donc aussi le reste. Un nœud masqué ne montre rien.
3. **Personne ne reçoit les photos.** Elles arrivent sur le serveur du site, qui retire leurs métadonnées, calcule les positions de caméra et le détourage, puis les efface. Un ordinateur bénévole reçoit seulement des silhouettes en noir et blanc, sans nom, clé, date ni lieu. C'est le site qui pose les couleurs.
4. **Personne n'est cru sur parole.** Un bénévole dit seulement où se trouve la surface. Le site la recalcule à cet endroit, refuse la réponse à la moindre différence, fabrique le modèle lui-même et le compare à des photos que le bénévole n'a pas reçues. Aucun octet d'un bénévole n'est servi.
5. **Un signalement masque à la seconde** la fiche et le modèle. Le propriétaire du site peut les remettre, et un contenu vérifié ne peut plus être masqué par un signalement.
6. **Rien de tout cela n'est une mesure.** Ni la fiche ni le scan n'entrent dans `report.json`, dans l'analyse ou dans la note de santé.

## Approches

| | Calcul | Pour | Contre |
|---|---|---|---|
| **A, retenue** | Positions et détourage sur le serveur du site, modèle chez les bénévoles, contrôle sur le serveur | les photos ne sortent pas ; aucun coût ; marche avec les workers déjà installés | le serveur travaille quelques minutes par scan |
| B | Tout chez les bénévoles de confiance | serveur au repos | un bénévole verrait la maison derrière le répéteur ; deux machines seulement |
| Modal | Tout dans le cloud | rapide | écarté par le propriétaire |

Pour le modèle lui-même : la forme vient des silhouettes (l'intersection des cônes de vue), lissée puis simplifiée, et ses couleurs viennent des photos. Un réseau de neurones ou un nuage de gaussiennes demanderait une carte graphique récente et rendrait mal une antenne de deux centimètres ; les silhouettes la gardent.

## Morceaux

| Morceau | Rôle |
|---|---|
| `privacy.py`, `store.py` | action `claim`, table `owners`, un code reconnu même en minuscules ou entouré d'un nom |
| `repeaters.py` | page, fiches, scans, signalements, `/api/v1/repeaters` (`serve --repeaters-db`) |
| `scans.py` | où en est chaque scan, ses photos dans le seau, la tâche `scans` qui le fait avancer |
| `scanprep.py` | sur le serveur : positions (COLMAP sur processeur), détourage (réseau ONNX), paquet anonyme, contrôle du résultat et fichier publié |
| `repeatermesh.py`, `compute/mesh.py` | le noyau que calculent les workers, et sa file |
| `frontend/src/lib/engines/scanned.js`, `gl.js` | le modèle sur la carte, et seul dans une page |

Réglage : `"repeaters": {"enabled": false, "scans": false}` dans `config.json`. Le seau R2 et ses clés sont dans l'environnement (`BEMESH_SCAN_S3_*`) : un seau neuf, `bemeshlink-repeaters`, hors des sauvegardes comme celui des images partagées.

## Trois livraisons

1. **2.86.0** : le scan de rue disparaît (code, pages, tâches, ses trois scans et leurs photos).
2. **2.87.0** : revendiquer et décrire son répéteur.
3. **2.88.0** : le scanner, les workers, la carte.

## Mise en service, à la main

Les réglages sont éteints par défaut : fusionner ne montre rien. Ensuite, dans l'ordre : vider l'ancien seau et l'ancien schéma, réinstaller la sauvegarde, qui ne copie plus ce que reçoivent les bénévoles, créer le nouveau seau et poser ses clés, puis allumer `repeaters.enabled` et `repeaters.scans`.
