# Un numéro de téléphone pour l'équipe de support

Demande du 28 décembre 2026 : l'équipe IA doit avoir « son propre numéro de téléphone avec Telnyx et ElevenLabs ». Suite de `2026-12-28-support-team-design.md`, livrée à part.

## Choix de l'éditeur

| Question | Choix |
|---|---|
| Numéro | un seul pour l'équipe : un numéro belge, en cours de validation |
| Voix | abonnement ElevenLabs Creator, déjà payé (275 minutes par mois) |
| Plafond | 200 minutes par mois, 40 minutes en 30 jours par appelant ; Claude et Telnyx sont pris sur les 30 $ de l'équipe, 40 % au plus : au-delà, le téléphone seul ferme, l'équipe continue par écrit |
| Ouverture | dès que les appels d'essai passent. L'éditeur sait que le contrat de protection des données d'ElevenLabs vise des organisations |
| Jamais | d'appel sortant, de SMS, de transfert vers son téléphone |
| But | une ligne d'aide technique MeshCore, reliée à BeMeshLink : radio, répéteur, application, réseau belge |
| Voix | choisies et approuvées après écoute, une par agent et par langue (ci-dessous) |

## Les voix

Modèle `eleven_v4_turbo`. Bibliothèque publique, usage commercial, prix normal, préavis de retrait d'un an au moins.

| | Français | Néerlandais (Flandre) | Anglais |
|---|---|---|---|
| Lotte | Aurélie `qaBJ6hBx6hjpiLFDX16U` | Elenor `4Q02te4SdfFsVbcIKmbk` | Lucy `lcMyyd2HUfFzxdCaC4Ta` |
| Bram | Logan `fbG3vSol1gca9q1gLOwR` | Hans Claesen `FpLGR2n1CcG1v7SHJFsa` | Callum `wNrcUqZN35sbTl2vAQU2` |
| Inès | Léa `ICk609TItINMseDpChFt` | Emma `Wv1hZ5Jt6dT5uCu90v9Y` | Katie X `MzqUf1HbJ8UmQ0wUsx2p` |
| Victor | Alain `c21jLBggoCD9R3AJ2nTU` | Luc `4SZMuFG3NOs5lWy1q5Wf` | Grandfather Joe `0lp4RIz96WD1RUtvEu3Q` |

## Le trajet d'un appel

1. **La grille**, sans IA : Telnyx joue des messages enregistrés et lit les touches ; notre serveur répond en TeXML. Langue (1, 2, 3), puis l'annonce : ce sont des IA, pour qui elles parlent, ce qui est gardé, 112 pour une urgence. La touche 1 accepte. Rien n'écoute avant.
2. Qui tape le **code à 6 chiffres** de la page saute le choix de la langue : son appel est lié à sa page.
3. **Lotte** décroche. Elle répond, ou passe l'appel à **Bram, Inès ou Victor**, dans la même conversation, chacun avec sa voix. Qui prend la parole dit son nom et qu'il est une IA.
4. ElevenLabs ne fait qu'entendre et parler. Chaque phrase vient de notre serveur (« custom LLM ») : mêmes consignes, mêmes outils en lecture seule, mêmes garde-fous que par écrit. Une phrase où le code trouve un chiffre, un nom, un lien ou une affirmation sans source n'est pas dite : la question est transmise. Il n'y a pas de Nora en ligne, et le code ne voit que ce que ses listes de mots connaissent : le reste repose sur les consignes des agents.
5. Une question simple a sa réponse à voix haute. Le reste devient une **lettre**, que la personne approuve à voix haute, et qui prend au raccrochage le trajet normal (spécialiste, Nora, page). Seul un oui sans rien d'autre, dit après la question « C'est bien cela ? » entendue jusqu'à son point d'interrogation, la dépose ; au moindre doute, elle est relue ou corrigée, et la deuxième lecture dit le mot à dire (« Dites simplement oui, ou ce qu'il faut changer »). Qui répond par-dessus ce conseil a bien entendu la question ; qui parle avant le point d'interrogation ne l'a pas entendue, et elle est reposée. Si ElevenLabs renvoyait un texte sans ponctuation, un mot du conseil prouverait aussi que la question a été entendue : la lettre serait seulement lue deux fois. « Annulez ma demande » la reprend, jusqu'au raccrochage, après un oui à « Voulez-vous que j'annule votre demande ? ».
6. Sans la page : un **numéro de dossier à 10 chiffres**, dit deux fois. En rappelant et en le tapant, la personne entend la réponse entière, sans IA, même quand elle n'a plus de minutes ou que la ligne est fermée par le budget ou les minutes du mois : le menu joue alors encore, et ne sert qu'à cela. En pause, ou pendant l'appel d'un autre, il ne joue pas. Tant que la demande attend, un message dit que la réponse n'est pas prête ; fermée sans réponse, elle ne se trouve plus. Une voix lui propose ensuite d'effacer cette demande : 9, puis 9 encore. Ou elle écrit à l'adresse de l'équipe.

## D'abord la sécurité

Une personne en danger ou en détresse entend toujours la bonne phrase, en premier, quel que soit l'état de la ligne : budget atteint, pause, dernière minute, appel effacé, base en panne. Cette phrase est dite par le code, sans modèle : le 112 pour un danger ; le 0800 32 123 (français) ou le 1813 (néerlandais) pour une détresse. On ne lui propose ni lettre, ni collègue, et la question qui attendait un oui tombe : son « oui » suivant ne dépose, n'efface et n'annule rien. Si elle se tait ensuite, la phrase est redite. Si la ligne ferme ensuite (budget, pause, durée, base en panne), un adulte l'entend une dernière fois au début de l'adieu, puis la ligne raccroche ; un enfant n'entend qu'elle, et la ligne reste.

Des listes de mots ne couvrent jamais la façon dont les gens parlent, et chaque motif ajouté attrape aussi un innocent. Quatre règles en découlent :

- le code ne garde par des mots que ce qui ne doit pas dépendre d'un modèle et dont l'erreur est sans gravité ;
- ce qui ne se défait pas (effacer, annuler) est demandé d'abord, et fait sur un oui entier. Un mot de satisfaction (« c'est bon, merci », « parfait ») n'est pas un oui : il sert aussi à refuser. « Annulez » n'est un oui qu'à la question d'annuler : après celle d'effacer, il veut dire de ne pas effacer. Sans oui entier, personne ne doit croire que c'est fait : l'agent le sait et le dit ; quand aucun modèle ne répond, la question est reposée une fois, puis la ligne dit que rien n'a été effacé (ou annulé). Seul le code peut dire « c'est effacé » ;
- ce que seul un modèle peut juger est écrit dans ses consignes : les autres façons de dire un danger, un âge, une promesse ;
- ce qui est dit parce qu'aucun modèle n'a répondu (ligne qui ferme, panne, doute, durée atteinte) commence par « Si quelqu'un est en danger, raccrochez et appelez le 112. », sauf pour qui a déjà reçu l'ordre d'appeler : il l'entend de nouveau, à cette place. Les messages enregistrés « fermé » et « occupé » le disent aussi.

Une exclamation (« au secours, mon répéteur ne marche plus ») ou une question technique qui contient « pompiers » ou « 112 » reçoit la phrase une seule fois par appel, suivie de sa réponse. Si le modèle tombe ensuite en panne, elle n'ordonne plus d'appeler : la ligne dit « Si quelqu'un est en danger… » et demande de le dire autrement. Un danger ou une détresse, ou une exclamation que l'agent a jugée telle, garde l'ordre d'appeler.

Une phrase fixe (« je suis une IA », les questions avant d'effacer et d'annuler) ne suffit que si la personne n'a rien dit d'autre. Le code retire de sa phrase les mots reconnus, les salutations et les petits mots ; s'il reste un seul mot, l'agent répond aussi (« Vous êtes un robot ? J'ai du mal à respirer »), et la question qui attend un oui revient en dernier. Sans modèle, la phrase fixe commence par « Si quelqu'un est en danger… ». Un mot absent de cette liste ne coûte qu'une réponse de plus.

Un enfant qui a entendu où appeler, dans cet appel, l'entend de nouveau à chaque phrase et à chaque silence. La ligne ne prend pas congé, ne raccroche pas, même quand la base est en panne, efface ce qu'il a dit et ne note rien. Le garde-fou laisse passer les trois numéros à côté d'un verbe d'appel seulement : « 112 voisins » demande une preuve, comme tout chiffre.

## Dans le bureau

Trois étapes de plus, toutes vraies : `ring` (le téléphone de Lotte sonne), `talk` (l'agent nommé est en ligne ; un second `talk` d'un autre agent est un passage d'appel), `hangup` (la lettre est sur le bureau). `ask` sert quand Merle cherche. Aucune étape ne porte un mot de l'appel.

## Décidé par le code, jamais par le modèle

La touche et ce qu'elle ouvre, la preuve de l'accord, les codes et leurs essais, l'ouverture, la durée et la fin d'un appel, une ligne à la fois, les minutes par mois et par appelant, 8 appels par jour et par appelant (ceux qui ont passé le menu : une ligne occupée ne se paie pas), le budget, la pause, le oui qui dépose une lettre, efface un appel ou annule une demande, les phrases fixes (danger et détresse, « êtes-vous humain », « humain », les questions avant d'effacer et d'annuler, l'adieu à un mineur, ce que la ligne dit avant de fermer), ce qui est gardé. Le modèle propose : des mots, une langue, un collègue, une lettre, un au revoir ; il signale aussi un mineur que les mots n'ont pas reconnu, et le code efface alors l'appel et y met fin, sauf si cet enfant a entendu où appeler.

## Vie privée

Aucun son gardé, pas d'empreinte vocale, pas d'analyse d'émotion. Le numéro de l'appelant n'est gardé que haché, 35 jours, pour limiter les abus, partout où l'appel l'avait mis (demande et blocage compris) : il peut être falsifié et ne prouve rien. Le numéro de dossier, haché lui aussi, dure autant que sa demande : après 35 jours il ne reste de l'appel que ce haché et sa demande, sans l'identifiant de Telnyx, ni l'heure, ni la durée, ni le lien vers la preuve d'accord. « Effacez cet appel » se confirme d'un oui, qui efface l'appel en cours et ce qu'il a déposé, puis la ligne prend congé ; une demande d'un autre appel s'efface aux touches. « Mes données » seul va à Victor. ElevenLabs garde la transcription un jour, aux États-Unis ; Telnyx garde ses relevés d'appels 90 jours. La preuve d'accord (sans numéro) est gardée 5 ans. Les textes de vie privée sont en ligne avant le numéro.

## Pannes

Un message enregistré à chaque fois : redémarrage (page de secours chez Telnyx), pause, plafond ou budget atteint, ligne occupée, ElevenLabs en panne. Il donne le 112, la page et l'adresse e-mail. Quand le budget ou les minutes ferment la ligne, il vient après le menu, où le numéro de dossier marche encore ; les touches 1, 2 et 3 le jouent dans leur seule langue. Un modèle qui ne répond pas ne ferme pas la ligne : elle propose une demande écrite à l'équipe.

Un appel en cours que le budget, la pause ou la durée arrêtent finit par ce que la personne doit savoir : que rien n'a été effacé si elle l'avait demandé, que la demande lue n'est pas notée si elle ne l'a pas approuvée, et son numéro de dossier, redit une fois.

Au raccrochage, une demande où quelqu'un d'autre a écrit pendant l'appel (l'éditeur, ou son visiteur sur la page) n'est ni effacée ni fermée : elle reste à qui la suit. Un appelant bloqué pendant l'appel ne dépose rien, et sa lettre est oubliée.

## Coût

Numéro 4 $ par mois ; appel de 4 minutes : 0,07 $ de ligne au plus (Telnyx demande au plus 0,014 $ la minute, le code en compte 0,0175 $, par prudence), 0,15 à 0,30 $ de Claude selon le modèle ; voix comprises jusqu'à 275 minutes. Hors taxes, estimé avant tout appel. Le modèle se choisit après mesure : première phrase en moins de 3 secondes.

## Approches écartées

- **L'agent d'ElevenLabs seul** : environ 100 lignes de moins, mais hors de notre budget, de nos garde-fous et du bouton d'arrêt.
- **Le son jusqu'à notre serveur** : deux fois plus de code, et chaque déploiement couperait les appels.
