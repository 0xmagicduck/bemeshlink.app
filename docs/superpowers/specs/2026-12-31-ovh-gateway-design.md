# Une ligne OVH à la place de Telnyx

Demande du 31 décembre 2026 : un numéro OVH devient celui de l'équipe IA. Choix de l'éditeur le même jour : « la passerelle, OVH à la place de Telnyx ». Remplace la partie Telnyx de `2026-12-28-support-phone-design.md` ; tout le reste (voix, limites, sécurité, demandes) ne change pas.

## Pourquoi une passerelle

OVH donne un compte SIP auquel un appareil reste enregistré (`sip-domain.io`, UDP). ElevenLabs refuse l'enregistrement et l'UDP, et rien ne doit écouter avant la touche 1. Il faut donc un appareil à nous.

## Approches

| | Pour | Contre | |
|---|---|---|---|
| Passerelle Asterisk à nous | un intermédiaire de moins, aucun prix à la minute, son chiffré vers ElevenLabs | un service de plus à entretenir | **choisie** |
| Renvoi d'OVH vers Telnyx | presque aucun code | deux lignes payées, numéro Telnyx non validé | écartée |
| OVH directement vers ElevenLabs | | impossible, et sans touche 1 | écartée |

## Ce qui est construit

- `deploy/phone/` : une image Asterisk, dans son propre conteneur sur le VPS, déployée à la main. Un programme Python (AGI) y joue le menu. Le site décide toujours tout ; la passerelle pose les mêmes questions que Telnyx et exécute la réponse (`Play`, `Gather`, `Say`, `Dial`, `Reject`, `Hangup`).
- **Signature.** Chaque requête porte un HMAC de l'heure et du corps, avec un secret tiré de `phone.key`. Une requête sans signature n'obtient rien : plus de secret dans l'adresse, plus de `telnyx_key`.
- **Numéro de l'appelant.** Il ne quitte pas la passerelle : le site, et Cloudflare en chemin, n'en reçoivent qu'une empreinte à clé. Un numéro masqué est vide.
- **Messages enregistrés.** Ils sont dans l'image, plus sur le site. Le site nomme leur version ; si la passerelle n'a pas ce fichier, elle dit « fermé » et raccroche : personne n'accepte une annonce qu'il n'a pas entendue.
- **Une touche ne compte que pour ce qui a commencé à être joué** : une touche tapée avant l'annonce n'est pas un accord.
- **Site absent** (déploiement, panne) : la passerelle dit « fermé » elle-même. Une conversation en cours continue.
- **Réponse relue** à qui rappelle avec son numéro de dossier : voix de synthèse locale ; le texte ne sort pas du VPS.
- **Rien n'est gardé** par la passerelle : ni son, ni relevé, ni numéro dans ses journaux.
- Vie privée, message des droits, `SECURITY.md` et guides : OVH à la place de Telnyx.

## Hors de ce travail

Appel sortant, transfert vers l'éditeur, deuxième passerelle, déploiement automatique. L'ouverture au public reste une décision à part, après les appels d'essai (`deploy/phone/README.md`).
