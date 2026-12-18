<!--
Titre en anglais, comme un commit : « <Domaine> <version>: <résumé> » pour un changement versionné,
sinon une phrase qui nomme la zone et le comportement. Voir CONTRIBUTING.md.
-->

## Summary

<!-- Ce qui change et pourquoi. Les chiffres publiés changent-ils ? Donnez une mesure avant/après. -->

-

## Checks

<!-- Commandes lancées et résultats. -->

- [ ] `python3 -m unittest discover -s tests` passe
- [ ] Tests ajoutés ou adaptés pour le comportement modifié
- [ ] Tableau de bord vérifié dans un navigateur (clair et sombre), captures ci-dessous *(si changement visible)*
- [ ] Chaînes visibles traduites dans `meshinsight/web/fr.json` et `nl.json` *(si changement d'interface)*
- [ ] Version incrémentée dans `meshinsight/__init__.py` et `pyproject.toml`, entrée dans `CHANGELOG.md` *(si changement versionné)*
- [ ] README ou `deploy/home/README.md` mis à jour *(si comportement ou déploiement modifié)*
- [ ] Aucune donnée locale ni aucun secret commité (`data/`, `site/`, `config.json`, `.env`, `*.tfstate`)

## Related

<!-- Closes #… -->
