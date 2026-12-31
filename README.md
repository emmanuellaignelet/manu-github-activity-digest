# Manu GitHub Activity Digest

Activité résumée de mon GitHUB.

Génère une synthèse Markdown en français de l'activité **publique** récente d'un utilisateur GitHub, via l'API REST officielle. Aucun service d'IA ni dépendance Python externe nécessaire.

## Démarrage (Python 3.11+)

```powershell
git clone https://github.com/emmanuellaignelet/manu-github-activity-digest.git
cd manu-github-activity-digest
python -m pip install -r requirements.txt
python src/main.py --user emmanuellaignelet --days 7 --output digest.md
```

Le fichier `digest.md` contient le nombre d'événements par type et par dépôt, ainsi que les 20 événements les plus récents. Les pushes sont comptés comme événements, pas comme commits individuels.

Options : `--user` (par défaut : emmanuellaignelet), `--days` (1 à 30, défaut : 7), `--output` (défaut : digest.md). L'authentification est facultative ; si la variable d'environnement `GITHUB_TOKEN` est définie, elle sert à authentifier les requêtes. Ne jamais coller de jeton dans le code ou le dépôt.

## GitHub Actions

Ouvrir **Actions → GitHub Activity Digest → Run workflow** pour lancer le rapport, ou attendre la planification quotidienne à 07:15 UTC (08:15 en hiver et 09:15 en été à Paris). Le workflow s'exécute aussi lors d'un push sur main. Il utilise le jeton éphémère fourni par GitHub Actions avec des permissions minimales (lecture du contenu), sans secret personnalisé à créer.

Le résultat se trouve dans le résumé du job et dans l'artefact `github-activity-digest`. Aucun rapport n'est commité automatiquement.

## Tests

```powershell
python -m unittest discover -s tests -v
```

## Limites et confidentialité

- Seuls les événements publics sont consultés (endpoint `/users/{username}/events/public`). Les dépôts privés ne sont pas inclus.
- L'API GitHub fournit jusqu'à 300 événements des 30 derniers jours et peut présenter un délai de quelques secondes à plusieurs heures. Le digest ne constitue pas un audit exhaustif.
- Les rapports d'un dépôt public peuvent être accessibles publiquement. Ne pas élargir le périmètre à des données privées sans mettre en place une destination privée et les autorisations appropriées.
- Les quotas ou erreurs réseau peuvent interrompre l'exécution ; le programme signale une erreur plutôt que de présenter un résultat incomplet comme un succès.

Documentation : https://docs.github.com/fr/rest/activity/events

## Workflow Mistral Studio (`studio-worker/`)

Ce dépôt héberge aussi un workflow Mistral Workflows (SDK v4, dossier `studio-worker/`) qui publie un digest d'activité d'un dépôt dans votre conversation Slack avec vous-même : les PRs fusionnées depuis une date et les PRs ouvertes hors brouillon avec leur statut de revue, chacune avec un résumé en une ligne en français et un lien.

### Utilisation

1. Déployer `studio-worker/` en déploiement managé Mistral Cloud (répertoire de build : `studio-worker`, Dockerfile : `Dockerfile`, déploiement **hardened** requis pour le mode on-behalf-of).
2. Lancer le workflow `github-activity-digest` depuis Studio avec une entrée comme :

   ```json
   {"repo": "owner/nom", "since": "2026-01-01"}
   ```

   `slack_user_id` est facultatif : sans lui, le workflow résout votre identifiant Slack et publie dans votre conversation avec vous-même.
3. Le workflow s'exécute en votre nom (on-behalf-of) : il utilise vos credentials personnels des connecteurs `github_app` et `slack`. Il ne peut donc pas être lancé par une planification.

### Tests du worker

```bash
cd studio-worker
python3 -m unittest discover -s tests -v
```
