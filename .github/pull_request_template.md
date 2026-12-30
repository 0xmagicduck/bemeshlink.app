<!--
Titre en anglais, comme un commit : « <Domaine> <version>: <résumé> » pour un changement versionné,
sinon une phrase qui nomme la zone et le comportement. Voir CONTRIBUTING.md.
-->

## Summary

<!-- Ce qui change et pourquoi. Les chiffres publiés changent-ils ? Donnez une mesure avant/après. -->

-

## Checks

<!-- Commandes lancées et résultats. -->

- [ ] `python3 scripts/run_tests.py` et `ruff check` passent
- [ ] Tests ajoutés ou adaptés pour le comportement modifié
- [ ] Tableau de bord vérifié dans un navigateur (clair et sombre), captures ci-dessous *(si changement visible)*
- [ ] Chaînes visibles traduites dans `meshinsight/web/fr.json` et `nl.json` *(si changement d'interface)*
- [ ] `npm --prefix frontend test` passe et les fichiers de `npm --prefix frontend run build` sont versionnés *(si `frontend/` modifié)*
- [ ] Version incrémentée dans `meshinsight/__init__.py` et `pyproject.toml`, entrée dans `CHANGELOG.md` *(si changement versionné)*
- [ ] Guide concerné mis à jour dans `docs/` ou `deploy/`, `python3 -m unittest tests.test_docs` passe *(si comportement ou déploiement modifié ; tableau dans CONTRIBUTING.md, « Documentation »)*
- [ ] Aucune donnée locale ni aucun secret commité (`data/`, `site/`, `config.json`, `.env`, `*.tfstate`)

## Related

<!-- Closes #… -->
