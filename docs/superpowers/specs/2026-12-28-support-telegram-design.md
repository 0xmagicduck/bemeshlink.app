# Telegram pour l'éditeur : une demande a besoin d'une personne

Version visée : 2.92.0, sur la ligne téléphonique (2.91.0). Suite prévue, hors de cette version : le transfert d'un appel vers l'éditeur (dernière section).

## Ce que veut l'éditeur

Quand une demande a besoin d'un humain, un agent lui écrit sur Telegram, et il répond depuis Telegram sans ouvrir `/admin`. Ses choix du 28 décembre 2026 :

| Sujet | Choix |
|---|---|
| Messagerie | Telegram, par un bot. WhatsApp demande un compte professionnel validé par Meta |
| Contenu | le texte de la demande, sans nom, adresse ni numéro, avec un résumé ; il répond dans Telegram et cela part à la personne |
| Sujets sensibles | juridique, sécurité, détresse : une alerte et un lien, sans un mot de la demande |
| Téléphone | un iPhone |

## Approches

| Approche | Pour | Contre |
|---|---|---|
| **Le serveur interroge Telegram (`getUpdates`), retenue** | rien d'ouvert sur internet, aucun filtre Cloudflare à régler, bibliothèque standard | une seule machine à la fois peut lire le bot |
| Telegram appelle notre serveur (`setWebhook`) | réponse un peu plus rapide | une adresse publique et un secret de plus, un filtre Cloudflare à ouvrir |
| Un service tiers entre les deux | aucun code | un destinataire de plus pour les demandes |

`/admin` reste la référence : tout ce qui passe par Telegram s'y voit, et rien n'est perdu quand Telegram ne répond pas.

## Mise en service

- `"support": {"telegram": true}` dans `config.json`, faux par défaut : c'est ce que suivent les pages (vie privée).
- La clé du bot dans un fichier `telegram.key`, monté comme `mail.key` (`/etc/brumesh/telegram.key`, `MESHINSIGHT_TELEGRAM_KEY_FILE`), jamais en répétition. L'API est lancée avec `--support-telegram`. Marche aussi sans l'équipe IA : toute demande est alors pour l'éditeur.
- **Relier son compte** : dans `/admin`, « Relier Telegram » donne un lien `https://t.me/<bot>?start=<code>`, valable dix minutes, une fois. Le premier compte qui l'ouvre dans une conversation privée devient l'éditeur. « Délier » l'oublie. Un seul compte à la fois ; en relier un autre remplace le premier, qui en est averti.
- Le bot ne répond à personne d'autre : ni à un inconnu, ni dans un groupe, ni à un message transféré par un canal. Aucune trace de ces messages n'est gardée.

## Ce que l'éditeur reçoit

Un message par demande qui passe à lui (étape `person` et qui attend une réponse), puis un par nouveau message de la personne :

> **Demande n° 12 pour vous** · Données du réseau
> Elle veut parler à une personne. Reçue par e-mail, en néerlandais.
>
> **Résumé de Lotte.** Son répéteur a disparu de la carte depuis hier…
>
> **Son message**
> « … »
>
> *Répondez à ce message : votre réponse part à la personne.*
> [Ouvrir dans /admin] [Rendre à l'équipe]

- **Le résumé** : un seul appel de Lotte, deux phrases en français quelle que soit la langue de la demande, payé par le budget de l'équipe, contrôlé par `guard.py`. Pas de résumé quand l'équipe est fermée, sans budget, ou quand le modèle échoue : le message part quand même. Lotte écrit pour l'éditeur ; elle ne reçoit que le texte déjà filtré.
- **Le texte** : passé par `guard.scrub` comme pour l'équipe, sans contact ni notes, coupé à la longueur de Telegram (4 096 caractères) avec le lien vers la suite.
- **Un sujet sensible** (catégorie ou raison : juridique, sécurité, signalement, propriété à prouver, détresse, danger, mineur) : le numéro, le sujet, la raison et le lien. Rien de ce que la personne a écrit, pas de résumé. La raison prend la place du sujet dans le titre, que la notification montre d'abord. L'éditeur peut quand même y répondre.
- Les autres avis d'aujourd'hui (budget épuisé, lettre non remise, signalement) arrivent aussi, en une ligne avec le lien.
- L'envoi suit l'état de la base, pas une file en mémoire : après une panne ou un redémarrage, ce qui attend encore et n'a pas été dit est dit une fois. S'il y en a plus de cinq d'un coup, un seul message les compte.
- Les notifications du navigateur restent telles quelles.

## Ce que l'éditeur fait

- **Répondre à un message du bot** : le texte part à la personne comme une réponse de `/admin` (« Une personne a répondu »), par e-mail ou sur sa page. Le bot remplace le message par « Envoyé à la personne n° 12 » et le texte. La limite est plus haute que dans `/admin` (quatre messages de Telegram au lieu de `REPLY`) : l'application coupe elle-même un long texte en plusieurs messages, et un morceau refusé laisserait partir les autres sans lui.
- Une photo, un vocal, un message écrit sans répondre à une demande, une demande supprimée entre-temps : rien ne part. Le bot dit pourquoi, avec le son (qui répond depuis la notification ne regarde pas la conversation), et efface le message resté là après un jour : il peut nommer quelqu'un. Un message corrigé après l'envoi ne corrige rien ; le bot le dit.
- **Le bouton « Rendre à l'équipe »** fait ce que fait celui de `/admin`.
- `/absent` : les messages arrivent sans son. `/dispo` : avec. `/aide` : ces phrases. Au transfert d'appel, `/absent` voudra dire que le téléphone ne sonne pas.
- Deux fois la même mise à jour de Telegram ne fait partir qu'une réponse, même si le serveur s'arrête entre les deux.

## Vie privée

- Telegram est un destinataire : son nom paraît dans la page Vie privée (fr, nl, en) quand `support.telegram` est vrai, avec ce qu'il reçoit, ce qu'il ne reçoit pas, et pour combien de temps. Une conversation avec un bot n'est pas chiffrée de bout en bout. Telegram dit garder les données des comptes ouverts dans l'EEE aux Pays-Bas ; il en est lui-même responsable, avec un représentant dans l'UE (EDPO, Bruxelles).
- **Effacer** : un bot ne peut supprimer un message que pendant 48 heures, mais il peut modifier les siens ensuite. Quand une demande est supprimée (par son auteur, par l'éditeur ou à la fin de la durée de conservation), le bot remplace donc le texte de tous ses messages sur elle par « Demande n° 12 supprimée ». Pour que les réponses de l'éditeur s'effacent aussi, il supprime son message dès l'envoi et le reprend dans un message à lui. Ce qui a échoué est repris plus tard.
- La base garde, par message envoyé : le numéro du message Telegram, celui de la demande, l'heure. Aucun texte de la demande. Les lignes partent avec la demande, une fois le message vidé.
- `node erase` couvre ces messages comme le reste d'une demande.

## Sécurité

- La clé du bot est dans l'adresse de chaque requête à Telegram : aucune erreur, trace ou ligne de journal ne la montre.
- Le compte est reconnu par son numéro (`from.id` et `chat.id`, conversation privée), jamais par son nom.
- Le code de liaison : 128 bits, haché dans la base, dix minutes, une fois.
- Ce que quelqu'un a écrit est envoyé en texte brut, avec des entités calculées par nous, jamais avec `parse_mode` : personne ne peut y mettre un faux bouton ou un faux lien. Les aperçus de liens sont coupés.
- Une phrase d'un visiteur ne peut pas passer pour une phrase du bot : elle est toujours dans la citation.

## Le transfert d'appel (version suivante, après les premiers appels d'essai)

Décidé avec l'éditeur, à construire quand la ligne est ouverte :

1. La personne demande un humain, ou l'agent ne peut pas aider. L'agent dit qu'il essaie de joindre quelqu'un.
2. L'éditeur reçoit le résumé sur Telegram, et une application d'appel sonne sur son iPhone (Linphone, poste SIP). Son numéro personnel n'intervient jamais, et aucun deuxième numéro n'est acheté.
3. Il décroche : les deux se parlent, sans IA ni texte.
4. Il ne décroche pas en 20 secondes, refuse, ou est `/absent` : l'agent reprend l'appel, avec ce qui a été dit, et propose de noter une demande.

À prouver par un essai : `<Dial><Sip>` de Telnyx vers une adresse SIP extérieure qui réveille l'iPhone. Un renvoi vers son numéro de GSM est écarté : l'éditeur n'en veut pas, et l'arrêté royal du 12 mai 2024 limite les numéros belges montrés par un appel venu de l'étranger.
