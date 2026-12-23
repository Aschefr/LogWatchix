# CLAUDE.md

Règles de travail pour les agents. Les règles propres au projet, plus bas, l'emportent en cas de conflit.

## 1. Décider ou demander

- Lire les règles du projet (sections suivantes) avant de planifier ou d'écrire du code.
- Quand le code, la documentation ou ces règles donnent la réponse, décider seul et signaler le choix dans le compte rendu.
- Demander avant un changement visible qui n'était pas demandé, une action risquée ou irréversible, ou quand deux lectures de la demande mèneraient à des résultats vraiment différents.
- Si une approche plus simple existe, le dire.

## 2. Rester simple

- Écrire le code le plus simple qui répond entièrement au besoin, sans abstraction ni option « au cas où ».
- Gérer les erreurs qui peuvent réellement arriver, pas les cas impossibles.
- Suivre le style du code existant et ne pas reformater ce qu'on ne modifie pas.

## 3. Améliorer au passage

- Dans le code déjà touché, corriger directement les petits défauts (bug évident, doublon, code mort), à part du changement demandé : dans un commit séparé, selon les règles de commit du projet.
- Ailleurs, ou si c'est plus gros, ne pas y toucher : le proposer.
- Terminer par trois améliorations utiles au maximum, chacune avec son intérêt concret, sans les faire d'office. Ne rien proposer si rien n'en vaut la peine.

## 4. Vérifier

- Pour un bug, écrire un test qui le reproduit, puis le corriger. Pour une réorganisation du code, les tests passent avant et après.
- Continuer jusqu'à ce que le résultat soit vérifié, puis dire ce qui a été vérifié et ce qui ne l'a pas été.

---

## 5. Internationalisation (i18n)

**Toutes les clés de traduction doivent toujours être synchronisées et traduites dans tous les fichiers de langue (`fr.json`, `en.json`...).**

- Ne livrez jamais une version sans vérifier que la structure des fichiers de langue est identique.
- Assurez-vous que les clés ajoutées dans une langue sont également ajoutées et traduites dans les autres langues avant tout commit, push ou publication.

---

## 6. Changelog

- Le Changelog (`CHANGELOG.md`) doit **toujours** être rédigé en anglais pour les nouvelles versions.
