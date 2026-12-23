# Écrire à une personne : les demandes et leur boîte dans /admin

Un visiteur peut vous écrire depuis la bulle du site, sans compte. Vous répondez dans `/admin`, et il lit votre réponse sur le site. Aucun e-mail n'est envoyé, ni à lui, ni à vous.

## Mise en service

Le service est allumé par défaut là où quelqu'un peut répondre, c'est-à-dire là où `/admin` est configuré (`BEMESH_COMPUTE_ENABLED=1` et `BEMESH_COMPUTE_ADMIN_SECRET`). `deploy/home/run.py` passe toujours `--support-db`. Sans `/admin`, le service écrit une ligne dans son journal et n'apparaît nulle part.

```json
"support": {"enabled": true, "retention_days": 90}
```

Il ne dépend pas de Merle : sans clé Anthropic, le bouton mène directement au formulaire. Pour l'éteindre, mettez `"enabled": false` et redémarrez l'origine. Les demandes déjà reçues restent dans la base : elles sont toujours fermées puis supprimées après `retention_days` jours, même sans `/admin`, et `node erase` s'y applique toujours. Pour tout effacer aussitôt, videz les tables du schéma `support`.

## Ce que voit le visiteur

1. Il écrit, ou Merle lui prépare un brouillon. Il choisit un sujet et peut laisser un moyen de le joindre.
2. L'aperçu montre ce qui partira. Il peut retirer la conversation avec Merle et le contexte de l'écran. **Rien n'atteint la route des demandes avant qu'il confirme.**
3. Son navigateur garde le secret de la demande. C'est la seule clé : pas de numéro à deviner, et seule l'empreinte SHA-256 du secret est dans la base. Un secret faux, absent ou supprimé donne toujours la même réponse. Le lien privé `#support=…` ouvre la demande sur un autre appareil ; qui a ce lien peut la lire.
4. Il peut demander une notification, écrire encore, fermer, ou supprimer sa demande tout de suite.

## La boîte de réception

La section « Demandes des visiteurs » est en tête de `/admin`. Les demandes en attente viennent d'abord, la plus ancienne en premier, puis les répondues, puis les 50 dernières fermées. Le bandeau de `/admin` compte celles qui attendent.

| État | Comment on y arrive |
|---|---|
| En attente | nouvelle demande, ou nouveau message du visiteur |
| Répondue | votre réponse ; elle rouvre aussi une demande fermée |
| Fermée | par vous, par le visiteur, ou après `retention_days` jours sans message |

- **Répondre** affiche le texte tel quel chez le visiteur, sans mise en forme.
- **Note interne** reste chez vous. Elle n'est jamais servie au visiteur ni envoyée à Merle.
- **Brouillon par IA** remplit le champ, sans rien envoyer. Relisez-le : le texte du visiteur est écrit par un inconnu et peut chercher à tromper Merle. Les points à contrôler sont marqués « [à vérifier : …] ». Une réponse partie d'un brouillon, même modifiée, est enregistrée comme telle : le visiteur lit « Préparé avec l'IA, relu et envoyé par une personne ». Videz le champ pour écrire la vôtre, présentée comme « Écrit par une personne ». Le coût est celui d'une question.
- **Enregistrer comme réponse connue** en tire une question et une réponse publiques, que Merle retrouve aussitôt, dans les trois langues. Une adresse, un numéro de téléphone ou une clé complète y sont refusés ; ôtez aussi les noms vous-même.
- **Bloquer 30 jours** ferme la demande et refuse les écritures de ce réseau. Plusieurs personnes peuvent partager un réseau.
- La conversation jointe vient du navigateur du visiteur : il a pu la modifier.

Une réponse en cours d'écriture survit au rafraîchissement de la page, pas à sa fermeture.

## Notifications

L'interrupteur « Notifications sur ce navigateur » vous prévient d'une demande ou d'un message, six fois par minute au plus. Il faut les clés VAPID déjà utilisées par les alertes. Une notification ne donne que le sujet, jamais un mot de la demande. Celle du visiteur dit seulement qu'une personne a répondu.

## Limites

| Par réseau (IPv4, ou /56 en IPv6) | Par demande | Pour le site |
|---|---|---|
| 3 demandes ouvertes, 5 nouvelles en 24 h, 3 créations et 10 écritures par minute | 10 messages de suite sans réponse, 100 en tout, 2 000 caractères chacun | 200 demandes ouvertes, 100 nouvelles en 24 h |

Au-delà, le formulaire le dit et donne l'adresse e-mail des mentions légales. Le délai habituel de réponse n'est affiché qu'après cinq demandes répondues en 90 jours.

## Ce qui est gardé

Le schéma `support` contient les demandes, les messages, les notes, les réponses connues, vos abonnements aux notifications, et une empreinte à clé du réseau, jamais l'adresse. Rien n'en sort vers le rapport, l'API, MCP ou les exports, sauf les réponses connues dans la recherche de Merle.

- Une demande fermée est supprimée avec ses messages après `retention_days` jours. Un réseau bloqué est oublié après 30 jours, le compte des créations après 24 heures.
- `node erase` remplace la clé d'un nœud par « […] » dans les demandes et les réponses connues, et retire le répéteur du contexte.
- Les pages de vie privée décrivent tout cela tant que le service est actif.
