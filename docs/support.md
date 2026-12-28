# Support : l'équipe IA, la boîte mail et ce qui vous revient

Un visiteur écrit sur la page `/support` ou à l'adresse e-mail du site. Cinq agents IA lisent sa demande et y répondent seuls : **aucune réponse n'est relue par une personne avant de partir.** Si vous leur donnez un numéro, ils répondent aussi [au téléphone](#le-téléphone). Ce qu'ils ne peuvent ou ne doivent pas régler vous attend dans `/admin`. Sans l'équipe (elle est éteinte, ou Merle n'a pas de clé), toutes les demandes du site sont pour vous, et la boîte mail n'est pas lue.

L'installation, le mot de passe de la boîte, l'arrêt en ligne de commande et le journal sont dans [deploy/home/README.md](../deploy/home/README.md#léquipe-ia-et-la-boîte-mail). Le code est décrit dans [architecture.md](architecture.md), et les choix de départ dans le [dossier de conception](superpowers/specs/2026-12-28-support-team-design.md).

## L'essentiel

| Vous voulez | Faites |
|---|---|
| Tout arrêter, maintenant | `/admin`, « Demandes des visiteurs », coupez « L'équipe IA répond aux demandes » |
| Garder une lettre pour vous | ouvrez-la, marquez-la ou répondez-y avant l'équipe, qui relève la boîte chaque minute |
| Traiter vous-même une demande | ouvrez-la dans `/admin` et répondez, ou « Reprendre » |
| La rendre à l'équipe | « Rendre à l'équipe » |
| Savoir ce qui a été dépensé | la ligne sous l'interrupteur de l'équipe |

## Quelle demande va à l'équipe

Une demande est à l'équipe si son auteur a lu que des agents y répondraient :

- celle qu'il envoie depuis une page qui annonçait l'équipe, au travail ou en pause ;
- une lettre que l'équipe a prise dans la boîte mail ;
- celle que l'appelant a approuvée au téléphone : un message enregistré lui a dit que des IA répondent.

Toutes les autres sont à vous : celles d'avant la première mise en service, celles écrites pendant que l'équipe est éteinte dans `config.json`, et celles d'une ancienne page restée ouverte. Leur auteur a lu qu'une personne répondrait. « Rendre à l'équipe » en confie une aux agents.

## Qui fait quoi

| Agent | Tâche |
|---|---|
| Lotte, accueil | relève la boîte, écarte ce qui n'est pas du support, choisit le collègue |
| Bram, réseau et radio | pannes, répéteurs, couverture, réglages radio ; peut chercher sur internet |
| Inès, site et appli | installation, alertes, wardriving, utilisation ; peut chercher sur internet |
| Victor, vie privée et accès | données d'un nœud, preuve de propriété, clés |
| Nora, relecture | vérifie, corrige, renvoie une fois au collègue, envoie ou vous passe la demande |
| Merle | donne les chiffres du réseau : ses outils, en lecture seule |

Une demande va de Lotte à un collègue, puis à Nora. Avant elle, le code relève les chiffres, les dates et les liens qui ne sont pas dans les preuves, et les promesses ; après elle, il refuse un texte qui contient un lien hors liste, une clé, un code, une adresse e-mail ou un numéro de téléphone, ou qui se fait passer pour une personne. Aucun agent ne peut agir sur un nœud, un compte ou une autre demande. Si le visiteur écrit pendant le travail, rien ne part et le travail reprend avec son message.

Chaque étape est écrite dans la base, et la page `/support` la montre : en texte, et dans le bureau en 3D quand l'appareil le permet. La scène ne dit rien que le texte ne dise pas.

## D'où viennent les réponses

Dans cet ordre :

1. **Les documents du site et les chiffres du réseau.** Pour tout ce qui est belge (réglages radio, région, puissance), ils l'emportent.
2. **La documentation de MeshCore**, pour l'application, le firmware, les commandes et les radios. Une copie est livrée avec le site ([assistant.md](assistant.md#recherche-dans-tout-le-site)) : Merle la lit aussi.
3. **Internet**, en dernier recours, pour Bram et Inès seulement.

La recherche sur internet est tenue par le code, parce qu'une lettre ou une page peut être écrite pour tromper une IA :

- l'agent écrit une question générale, en anglais. C'est un appel à Claude à part, qui reçoit cette question et rien d'autre : ni la lettre, ni la conversation. Une page piégée n'y trouve donc rien à faire sortir ;
- la question ne part pas si le code y reconnaît une adresse, un numéro, un mot de passe, une clé, le nom d'un répéteur en `BE-…` ou des coordonnées. **Un nom de personne n'a pas de forme que le code puisse voir** : seules les consignes l'interdisent, comme elles interdisent de chercher une personne, un propriétaire ou un prix ;
- deux questions au plus chaque fois qu'un agent prend la demande. Une question coûte de 0,09 à 0,19 $ (trois essais), comptés dans la limite du passage et du mois ;
- l'agent reçoit quelques faits, chacun avec sa page. La réponse dit que cela vient d'internet et nomme le site. Elle ne donne de lien que vers les sites d'une liste fermée (`HOSTS` et `SHELVES` dans `meshinsight/team/guard.py`) : MeshCore, les fabricants de radios, l'IBPT, sans leurs forums ;
- si la recherche échoue, l'agent répond sans elle. L'erreur est dans `/admin`, sous « Erreurs depuis le démarrage », et commence par `web search`. `web search BadRequestError 400` veut dire en général que la recherche est désactivée pour votre organisation : vérifiez-la dans la [console d'Anthropic](https://platform.claude.com/settings/capabilities).

Pour l'éteindre : `"team": {"web": false}` dans `config.json`, puis recréez le conteneur. Les agents n'en entendent alors plus parler.

## Ce qui vous revient

L'équipe vous confie une demande, prévient le visiteur et n'y touche plus dans ces cas :

| Dans `/admin` | Quand |
|---|---|
| la personne veut un humain | elle le demande, ou répond « humain » (« mens », « human ») |
| question juridique | demande formelle de droits, plainte, courrier d'une autorité ou d'un avocat |
| question de sécurité | faille, incident, ou personne menacée ; ces demandes passent en tête de la liste |
| propriété à prouver | la preuve par la radio n'est pas possible |
| l'équipe n'a pas de réponse sûre | rien de vérifiable, ou trois essais en erreur |
| limite de l'équipe atteinte | dix réponses à la même demande, 1 $ pour un passage, ou la part du budget du jour d'une même personne ou du courrier ([limites](#réglages-coûts-et-limites)). « Rendre à l'équipe » passe outre |

Le visiteur lit alors que sa demande est chez l'éditeur, sans délai promis. Vous recevez une notification, si vous les avez activées. Dès que vous répondez, la demande reste à vous, y compris ses messages suivants, jusqu'à « Rendre à l'équipe ». Les signalements d'images et de descriptions sont toujours pour vous.

## La boîte mail

La boîte est aussi la vôtre. La règle est donc : **dans le doute, l'équipe n'y touche pas.** Un message laissé reste dans la boîte de réception, non lu et sans réponse.

### Ce qui reste à vous, sans appel au modèle

- une lettre déjà ouverte, marquée d'un drapeau, supprimée ou répondue par vous ;
- une réponse à un message que l'équipe n'a pas écrit, donc votre correspondance ;
- un message reçu par un alias, en copie ou en copie cachée : l'adresse de la boîte doit être dans « À » ;
- les messages automatiques, des listes, sans réponse possible, et ceux de votre propre domaine ;
- un expéditeur que le serveur de réception n'a pas authentifié (DMARC, ou DKIM ou SPF aligné) ;
- une lettre que le programme ne sait pas lire : elle n'arrête pas les suivantes ;
- au-delà de dix lettres d'une même adresse en 24 heures, de sa part du budget du jour, ou des [limites du courrier](#réglages-coûts-et-limites).

Tout ce qui était dans la boîte avant la première mise en service reste à vous aussi, de même que ce qui arrive quand elle n'est pas relevée pendant plus de trois jours : une notification vous le dit alors.

### Ce que Lotte lit

Les autres lettres partent chez Anthropic, sans nom, adresse ni en-têtes. Lotte dit si c'est du support. Sinon la lettre reste où elle est, non lue, et rien de son texte n'est gardé. **Une lettre juridique reste aussi dans la boîte de réception** et vous vaut une notification : répondez-y depuis votre messagerie.

Une vraie demande est rangée dans le dossier `Support` et apparaît dans `/admin`. La personne reçoit un accusé avec son lien privé, puis la réponse, dans le même fil. Pendant une pause ou un budget épuisé, les nouvelles lettres attendent dans la boîte de réception, et une notification vous le dit après dix minutes. L'accusé et les réponses ont leur copie dans le dossier des messages envoyés, comme les vôtres. Les pièces jointes ne sont jamais ouvertes : la réponse le dit. Au-delà de 2 000 caractères, une lettre est coupée, et les agents le savent.

Votre réponse à une demande venue par e-mail part de `/admin`, sans la mention d'IA, ou avec « Préparé avec l'IA, relu et envoyé par une personne » si elle vient d'un brouillon.

### Quand la boîte est éteinte

Sans adresse, sans mot de passe, ou avec l'équipe éteinte dans `config.json`, la boîte n'est plus relevée et rien n'en part. Une réponse à une demande venue par e-mail, de vous ou d'un agent, est gardée : la personne la lit par son lien privé, et la lettre part quand la boîte est rallumée. `/admin` le dit dans la demande. Pour répondre sans attendre, écrivez au contact depuis votre messagerie.

Les lettres d'une demande supprimée restent dans la boîte jusqu'à son retour. Si vous l'éteignez pour de bon, effacez-les vous-même du dossier `Support` et des messages envoyés : la page de vie privée promet qu'elles partent avec la demande.

### Lettres non remises et lettres à vérifier

Une lettre n'est jamais envoyée deux fois, même quand on ignore ce qu'elle est devenue. `/admin` les montre sous l'interrupteur de l'équipe, avec un bouton par demande.

| | Ce qui s'est passé | Que faire |
|---|---|---|
| **Non remise** | le serveur l'a refusée, elle est revenue, ou rien n'a marché pendant un jour | l'adresse est sans doute fausse ou pleine. La réponse reste lisible par le lien privé, si l'accusé est arrivé. Après un retour, les agents n'écrivent plus à cette adresse tant qu'elle n'a pas réécrit |
| **À vérifier** | la connexion a été coupée pendant l'envoi : arrivée ou non, personne ne le sait, et elle n'a pas de copie dans les messages envoyés | relisez la demande et envoyez une courte réponse depuis `/admin` : elle dit au moins où lire la suite |

Une demande quitte ces deux listes quand vous la fermez.

## Le téléphone

Un numéro belge mène aux mêmes agents, sans Nora : Lotte décroche, puis passe l'appel à Bram, Inès ou Victor. C'est une ligne d'aide technique sur MeshCore, le site et le réseau belge, en français, en néerlandais et en anglais. Elle est **fermée tant que `team.phone.number` est vide** : le site ne parle alors d'aucun téléphone. Ce qu'il faut faire avant de l'ouvrir, dans l'ordre, les appels d'essai et les coûts sont dans [deploy/phone/README.md](../deploy/phone/README.md#mise-en-service).

### Ce qu'entend l'appelant

1. **Le menu**, au clavier : 1 français, 2 néerlandais, 3 anglais. Il peut aussi taper le code à 6 chiffres que donne la page `/support` et qui sert une fois, pendant dix minutes, ou le numéro de dossier à 10 chiffres d'un appel d'avant.
2. **L'annonce** : des IA répondent, ElevenLabs met l'appel par écrit, aucun son n'est gardé. La touche 1 accepte, la touche 0 donne ses droits. Sans touche, l'appel s'arrête et rien n'a été écouté.
3. **La conversation**, six minutes au plus. Chaque phrase vient de notre serveur, et le code la contrôle avant qu'elle soit dite : elle n'est pas prononcée s'il y reconnaît un chiffre absent des preuves, une promesse ou un numéro inconnu. Personne ne relit, pas même Nora : ce que le code ne reconnaît pas ne tient qu'aux consignes. Pendant que notre serveur redémarre, un modèle Claude d'ElevenLabs prend sa place, avec pour seule consigne de faire répéter la question quelques secondes plus tard.
4. **La demande**, si les agents ne peuvent pas régler la question. L'agent la relit, l'appelant dit oui, et l'équipe la traite par écrit après l'appel. Sans un oui clair, il la relit et dit le mot à dire ; rien n'est noté dans le doute. Si le temps ou le budget finit avant, la ligne dit que la demande n'est pas notée, ou redonne le numéro de dossier de celle qui l'est.

L'appelant retrouve la réponse sur sa page s'il a tapé un code, sinon en rappelant avec son numéro de dossier. Personne ne rappelle jamais.

### Ce que le code décide seul

| L'appelant | La ligne |
|---|---|
| parle d'un danger ou d'une détresse | dit d'abord d'appeler le 112, ou le 0800 32 123 (1813 en néerlandais), et ne propose pas de noter une demande. Elle ne peut pas appeler elle-même. Si aucun mot n'est reconnu, c'est l'agent qui juge ; et toute phrase dite parce qu'aucune IA n'a répondu commence par le 112 |
| dit « humain » | explique que personne ne décroche, demande de quoi il s'agit, et vous confie la demande qu'il approuve |
| demande si c'est une IA | répond oui |
| dit qu'il est mineur | efface ce qu'il a dit et raccroche ; l'agent le signale quand les mots ne suffisent pas. Si elle vient de lui dire d'appeler le 112 ou une ligne d'écoute, elle ne raccroche pas : elle le redit |
| dit « effacez cet appel » | demande « Voulez-vous que j'efface tout cet appel ? ». Après un oui, efface ses paroles et sa demande, puis raccroche. Sans un oui clair, rien n'est effacé, et la ligne le dit |
| dit « annulez ma demande » | demande de confirmer. Après un oui, retire la demande de cet appel, qui continue |
| tape 9 après son numéro de dossier, puis encore 9 | efface cette demande |

« Mes données » seul ne raccroche pas : Victor demande de quoi il s'agit, car c'est souvent un nœud.

### Ce qui vous revient

- Une demande laissée au téléphone est dans `/admin` avec les autres, avec la mention « par téléphone ». Répondez-y comme aux autres : votre texte est lu à l'appelant quand il rappelle. Écrivez donc court, sans lien ni liste. Répondez avant de fermer : le numéro d'une demande fermée sans réponse n'est plus trouvé.
- Vous ne voyez pas le numéro de l'appelant, et le texte de l'appel n'est pas dans `/admin`.
- La ligne sous l'interrupteur de l'équipe dit si le téléphone est ouvert, sinon pourquoi, et combien de minutes ont servi ce mois-ci. Si elle ne parle pas de téléphone alors que vous avez réglé un numéro, la raison est dans le [journal](../deploy/home/README.md#la-ligne-téléphonique).

### Quand la ligne ne répond pas

| Raison dans `/admin` | Ce qui la rouvre |
|---|---|
| en communication | la fin de l'appel : une seule personne à la fois |
| l'équipe est en pause | l'interrupteur |
| sa part du budget est dépensée | le lendemain ou le mois suivant. Le téléphone ne prend pas plus de 40 % du budget de l'équipe ; au-delà, il ferme seul et le reste continue |
| les minutes du mois sont épuisées | le mois suivant, ou `monthly_minutes` |
| la base de données ne répond pas | rien à faire : la ligne revient avec elle |

Si c'est le modèle qui ne répond pas, la ligne **reste ouverte** : elle le compte dans les erreurs de `/admin`, relit la question à l'appelant et propose de la noter comme demande écrite.

Quand elle est fermée, l'appelant entend un message enregistré qui donne le 112, puis l'envoie vers la page Support ou l'e-mail. Un numéro de dossier donne encore sa réponse, et permet encore d'effacer sa demande, sauf en pause, pendant l'appel d'un autre ou sans la base de données.

Une personne ne peut pas occuper la ligne : 8 appels par jour et 40 minutes en 30 jours au plus. Un appel qui n'a entendu que « occupé » ou « fermé » ne compte pas. Les numéros masqués comptent ensemble pour une seule personne. « Bloquer 30 jours », sur une demande laissée au téléphone, refuse aussi les appels de ce numéro, au plus 35 jours après son dernier appel : ensuite nous n'avons plus son empreinte. Si l'appel avait commencé par un code, c'est le réseau de la page qui est bloqué.

### Régler

```json
"phone": {"number": "", "telnyx_key": "", "model": "", "max_minutes": 6, "monthly_minutes": 200, "daily_calls": 8}
```

`model` vide : celui de l'équipe. Il faut aussi `serve --support-phone` et le fichier `phone.key`. Pour fermer tout de suite, l'interrupteur de l'équipe, qui arrête aussi le courrier et la page ; pour fermer le téléphone seul, `"number": ""` puis recréez le conteneur, ou désactivez l'application « support-line » chez Telnyx.

### Ce qui est gardé d'un appel

| Qui | Quoi | Combien de temps |
|---|---|---|
| Nous | les paroles | le temps de l'appel |
| | la demande approuvée, et l'empreinte de son numéro de dossier | comme une demande écrite |
| | l'empreinte du numéro, l'heure, la durée, la langue ; l'empreinte et l'heure même si l'appelant n'a pas accepté | 35 jours |
| | la preuve de l'accord, sans numéro | 5 ans, comme le demande le contrat d'ElevenLabs |
| ElevenLabs | le texte de l'appel, jamais le son | 1 jour. Vous pouvez le lire dans son tableau de bord : c'est le seul endroit |
| Telnyx | le relevé des appels ; la facturation | 90 jours ; 7 ans |

Effacer un appel laisse l'empreinte du numéro et la preuve de l'accord : la ligne le dit. Si vous changez `support.retention_days`, le message enregistré de la touche 0, qui dit quatre-vingt-dix jours, devient faux : [refaites-le](../deploy/phone/README.md#changer-un-message-enregistré).

## La boîte de réception de `/admin`

La section « Demandes des visiteurs » est en tête. Viennent d'abord celles qui attendent, les vôtres avant celles de l'équipe, puis les répondues, puis les 50 dernières fermées.

| État | Comment on y arrive |
|---|---|
| Attend votre réponse | l'équipe vous l'a confiée, ou il n'y a pas d'équipe |
| Chez l'équipe | nouvelle demande, ou nouveau message du visiteur |
| Répondue | une réponse de l'équipe ou de vous ; la vôtre rouvre aussi une demande fermée |
| Fermée | par vous, par le visiteur, ou après `retention_days` jours sans message |

- **Répondre** affiche le texte tel quel chez le visiteur. Sur une demande que l'équipe traite, votre réponse passe devant : ce qu'elle écrivait ne part pas.
- **Note interne** reste chez vous. Elle n'est servie ni au visiteur, ni aux agents, ni à Merle.
- **Brouillon par IA** remplit le champ, sans rien envoyer. Le code retire du texte ce qu'il retire pour les agents ([plus bas](#ce-qui-est-gardé)). Relisez le brouillon : le texte du visiteur est écrit par un inconnu et peut chercher à tromper l'IA. Les points à contrôler sont marqués « [à vérifier : …] ». Une réponse partie d'un brouillon, même modifiée, le dit au visiteur. Videz le champ pour écrire la vôtre, présentée comme « Écrit par une personne ». Le coût est celui d'une question à Merle, sur son budget.
- **Enregistrer comme réponse connue** en tire une question et une réponse publiques, que Merle et les agents retrouvent aussitôt, dans les trois langues. C'est le meilleur moyen d'améliorer l'équipe. Une adresse, un numéro de téléphone ou une clé complète y sont refusés ; ôtez aussi les noms vous-même.
- **Bloquer 30 jours** ferme la demande et refuse les écritures de ce réseau, ou les lettres de cette adresse. Plusieurs personnes peuvent partager un réseau.
- La conversation jointe vient du navigateur du visiteur : il a pu la modifier.

L'interrupteur « Notifications sur ce navigateur » vous prévient de ce qui est pour vous, d'une lettre à voir et d'un mot de passe refusé par la boîte, six fois par minute au plus. Tant que l'équipe est arrêtée, il vous prévient de chaque demande. Quand l'argent l'arrête (budget du jour ou du mois, compte Anthropic à recharger), il vous le dit une fois, avec le nombre de demandes qui attendent. Il faut les clés VAPID déjà utilisées par les alertes. Une notification ne cite jamais un mot de la demande.

## Arrêter l'équipe

L'interrupteur de `/admin` agit en dix secondes au plus et survit aux redémarrages. Les demandes attendent, et le téléphone est fermé. La page le dit : les agents les lisent et y répondent à leur retour, sauf si vous répondez avant. Vos propres réponses partent toujours, par e-mail aussi. À la reprise, l'équipe traite ce qui attend. Un budget épuisé a le même effet, jusqu'au jour ou au mois suivant.

Pour l'éteindre tout à fait, mettez `"team": {"enabled": false}` dans `config.json` et recréez le conteneur : toutes les demandes sont pour vous, la page dit qu'une personne répond, et les textes du site ne parlent plus d'agents. Rallumée, l'équipe reprend les siennes, si vous n'y avez pas répondu ; celles où quelqu'un a écrit entre-temps vous restent. La pause de Merle n'arrête pas l'équipe, et l'inverse non plus : ils ont la même clé, mais chacun son budget.

### Revenir à une version d'avant la 2.89

Le déploiement remet seul l'image précédente quand le site ne répond pas bien après la mise à jour. L'ancien site lit la base, mais ne connaît pas les agents : leurs réponses y sont signées « Vous » chez le visiteur et « Merle » dans `/admin`, et les liens `/support` des lettres et des notifications donnent une erreur 404. Relisez alors dans `/admin` les demandes auxquelles l'équipe a répondu. Tout redevient normal à la mise à jour suivante, et les demandes écrites entre-temps restent à vous.

Les versions d'avant la 2.91 ne connaissent pas le téléphone : si `config.json` contient `phone` dans la section `team`, elles refusent ce réglage et éteignent toute l'équipe. Retirez-le avant d'y revenir.

## Réglages, coûts et limites

```json
"support": {"enabled": true, "retention_days": 90},
"team": {"enabled": true, "model": "opus-latest", "daily_usd": 5, "monthly_usd": 30, "case_usd": 1, "cases": 2, "web": true,
         "mail": {"address": "", "imap": "imap.hostinger.com", "smtp": "smtp.hostinger.com", "folder": "Support"}}
```

`cases` est le nombre de demandes traitées en même temps, `web` permet la recherche sur internet. `opus-latest` suit le modèle le plus récent, [comme pour Merle](assistant.md), mais l'équipe n'en prend un nouveau que si son prix est connu : sinon le journal demande de l'ajouter à `assistant.prices`. Une adresse vide laisse la boîte tranquille. Le tri des expéditeurs se fie au serveur de réception de Hostinger : avec une autre messagerie, aucune lettre n'est acceptée.

Une réponse a coûté 0,10 $ en médiane, de 0,02 à 0,17 $, et pris 10 à 35 secondes (27 réponses d'essai avec Claude Opus 5.6, le 28 décembre 2026). 30 $ par mois en paient donc environ 300. Avec une recherche sur internet, une réponse a coûté 0,32 $ (un seul essai). Lire une lettre qui n'est pas du support coûte moins d'un cent. Le coût au pire est réservé avant chaque appel. L'équipe s'arrête quand il ne reste plus de quoi finir une demande, donc un peu avant la limite ; les demandes attendent alors le jour ou le mois suivant, sauf si vous répondez avant. Si Anthropic refuse parce que le compte est vide, `/admin` montre aussi « le budget est atteint », et l'équipe réessaie toutes les quinze minutes.

Personne ne peut dépenser à soi seul le budget de tous. Chaque jour (UTC), **une même personne coûte au plus 15 % du budget du jour** (0,75 $ sur 5 $), et tout le courrier au plus la moitié, travail interrompu compris. Le téléphone a sa propre limite, [40 % du jour et du mois](#quand-la-ligne-ne-répond-pas) ; une demande laissée pendant un appel compte ensuite comme une demande écrite. La part est vérifiée avant chaque passage : le dernier peut la dépasser de son propre coût. Au-delà, l'équipe ne lui répond plus ce jour-là : sa demande est à vous, avec la raison « limite de l'équipe atteinte », et une nouvelle lettre reste dans la boîte de réception. Un redémarrage remet ce compte à zéro.

| Par réseau (IPv4, ou /56 en IPv6) | Par demande | Pour le site | Pour le courrier, à part |
|---|---|---|---|
| 3 demandes ouvertes, 5 nouvelles en 24 h, 3 créations et 10 écritures par minute | 10 messages de suite sans réponse, 100 en tout, 2 000 caractères chacun, 10 réponses de l'équipe | 200 demandes en attente, 100 nouvelles en 24 h | 100 demandes en attente, 50 nouvelles en 24 h |

Une avalanche de lettres ne ferme donc jamais la page. Par e-mail, l'adresse compte à la place du réseau. L'équipe envoie au plus 8 lettres par adresse et 60 en tout par 24 heures, accusés compris ; les suivantes attendent. Les vôtres ne sont pas limitées.

Sans clé Anthropic, le bouton mène toujours au formulaire. `"support": {"enabled": false}` retire la page et le menu. Les demandes déjà reçues restent dans la base : elles sont toujours fermées puis supprimées à leur terme, et `node erase` s'y applique toujours. Pour tout effacer aussitôt, videz les tables du schéma `support`.

## Ce que voit le visiteur

1. Il écrit sur `/support`, ou Merle lui prépare un brouillon qu'il relit. La page dit en tête que cinq agents IA répondent, que personne ne relit, et qu'il peut demander une personne. **Rien n'est envoyé avant qu'il appuie sur « Envoyer la demande ».**
2. Il suit sa demande de bureau en bureau, lit la réponse, écrit encore, demande une personne, ferme ou supprime. Il peut revoir le trajet une fois la réponse arrivée.
3. Son navigateur garde le secret de ses 30 dernières demandes. C'est la seule clé : pas de numéro à deviner, et seule son empreinte SHA-256 est dans la base. Un secret faux, absent ou supprimé donne toujours la même réponse. Le lien privé `/support#support=…` ouvre la demande sur un autre appareil ; qui a ce lien peut la lire et y répondre. Celui d'un e-mail porte aussi la langue de la lettre (`?lang=nl`).
4. Il peut demander une notification, qui dit seulement que l'équipe ou une personne a répondu.

Chaque réponse nomme l'agent et dit qu'une IA l'a écrite et envoyée sans relecture. Par e-mail, cette mention est en tête, et le lien privé au pied.

## Ce qui est gardé

Le schéma `support` contient les demandes, les messages, les étapes, les notes, les réponses connues, vos abonnements aux notifications, et une empreinte à clé du réseau ou de l'adresse, jamais le réseau lui-même. Pour une demande venue par e-mail s'y ajoutent l'adresse, le nom et l'objet, qu'il faut pour répondre. D'une lettre laissée dans la boîte, il ne garde qu'une empreinte, la date et la raison ; d'un appel, une empreinte du numéro et ses heures ([détail](#ce-qui-est-gardé-dun-appel)). Rien n'en sort vers le rapport, l'API, MCP ou les exports, sauf les réponses connues dans la recherche de Merle.

- Une demande se ferme après `retention_days` jours sans message, puis est supprimée `retention_days` jours plus tard, avec ses messages et ses étapes. Ses lettres et leurs copies envoyées quittent alors aussi la boîte, pour de bon, même rangées dans un autre dossier ; [boîte éteinte](#quand-la-boîte-est-éteinte), elles partent à son retour. Les sauvegardes la gardent jusqu'à 60 jours de plus.
- Un réseau ou une adresse bloqués sont oubliés après 30 jours, le compte des créations après 24 heures. Celui des dépenses par personne n'est qu'en mémoire, pour la journée.
- `node erase` remplace la clé d'un nœud par « […] » dans les demandes, les étapes et les réponses connues, et retire le répéteur du contexte.
- Anthropic reçoit le texte de la demande, les échanges précédents et la conversation jointe, avec ce que la personne avait à l'écran (vue, répéteur, province), sans le moyen de la joindre. Le code en retire avant l'envoi les adresses e-mail, les numéros de téléphone, les mots de passe, les codes et les clés privées qu'il reconnaît. Quand un agent cherche sur internet, Anthropic peut confier la question, et elle seule, à un moteur de recherche de sa [liste de sous-traitants](https://trust.anthropic.com/subprocessors). Hostinger garde les lettres.
- Les pages de vie privée décrivent tout cela selon ce qui est en service : l'équipe ou non, la boîte ou non, un numéro de téléphone ou non.

Si vous changez `BEMESH_COMPUTE_ADMIN_SECRET`, les lettres suivantes des demandes ouvertes n'ont plus de lien privé, et les limites et blocages repartent de zéro.

## Évaluer

`python3 -m meshinsight.team.evals` fait passer des demandes types par la vraie équipe et le vrai modèle, sans rien envoyer. La commande affiche son coût estimé et s'arrête, sauf avec `--yes`. Lancez-la après un changement de consignes ou de modèle, puis lisez les réponses : la note d'un modèle ne remplace pas votre avis.
