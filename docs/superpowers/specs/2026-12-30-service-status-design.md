# État des services, sur une machine à part

Demande : sur le second VPS, une page de surveillance des services aux couleurs de BeMeshLink, d'une finition digne des meilleures pages de statut.

## Décisions de l'éditeur (30 décembre 2026)

| Point | Choix |
| --- | --- |
| Page | Publique, en trois langues : une dalle noire où se lisent les mesures des 24 dernières heures, puis 90 jours par service, puis les incidents. |
| Adresse | `status.bemeshlink.app`, par un tunnel Cloudflare propre à la page. Aucun port ouvert. |
| BBS | Ni affichée ni comptée. |

## Approches

1. **Un petit service Python sans dépendance (retenu).** La page est la nôtre, et rien de tiers ne tourne à côté du worker.
2. Uptime Kuma ou Gatus. Installés plus vite, mais leur page ressemble à toutes les autres.
3. Un Worker Cloudflare. Ne tourne pas sur le VPS demandé.

## Règles

- Tout est mesuré de l'extérieur, par les adresses publiques. Aucun secret de production n'est sur cette machine.
- Une panne est déclarée après deux mauvaises mesures de suite, chacune déjà essayée deux fois.
- Une minute sans mesure est « non mesurée » : jamais bonne, jamais mauvaise. Si la machine de mesure perd elle-même Internet, la minute n'est pas comptée.
- Si les mesures s'arrêtent, la page le dit au lieu de garder son dernier « Tout fonctionne ».

## Écarté

Alertes par Telegram ou e-mail, abonnement, API publique, état de Merle (le vérifier vraiment coûterait un appel payant par mesure).
