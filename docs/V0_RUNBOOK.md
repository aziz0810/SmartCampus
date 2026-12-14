# V0 SmartCampus AI — lancement local

Commandes PowerShell, depuis la racine du dépôt. Le démarrage et l'indexation ne sont pas encore validés dans cet environnement : le moteur Docker est arrêté/inaccessible et les trois PDF officiels ne sont pas présents dans le dépôt. Ne présentez pas une base vide comme une preuve d'indexation.

## Lancer l'application et préparer les données

Dans `.env`, renseignez un `DEMO_USER_PASSWORD` de 16 caractères minimum. Gardez `.env` local. Démarrez Docker Desktop, puis :

```powershell
docker compose --profile apps up --build -d
docker compose ps
docker compose exec backend alembic upgrade head
docker compose exec backend alembic check
docker compose exec backend python -m seed.load_scraped_catalog --dry-run
docker compose exec backend python -m seed.load_scraped_catalog
docker compose exec backend python -m seed.load_demo_data --dry-run
docker compose exec backend python -m seed.load_demo_data
```

La commande de seed crée notamment le compte responsable de démonstration `admin.demo@example.com`; son mot de passe est la valeur locale de `DEMO_USER_PASSWORD`. Le catalogue IIT extrait du site reste marqué `needs_review`; les données de démonstration restent marquées comme fictives.

## Importer trois documents officiels

Utilisez trois PDF publiés par IIT/ISB (par exemple frais, admission et calendrier), que vous êtes autorisé à traiter. Remplacez les chemins ci-dessous par leurs emplacements locaux. Trouvez d'abord l'identifiant de l'établissement :

```powershell
docker compose exec db psql -U smartcampus_app -d smartcampus -c "SELECT id, code, name FROM institution ORDER BY code;"
```

Ce formulaire utilise `Invoke-RestMethod -Form` (PowerShell 7+). Connectez-vous une fois au compte de démonstration pour obtenir un jeton, puis créez chaque document en brouillon, publiez-le et laissez le worker l'indexer :

```powershell
$securePassword = Read-Host "Mot de passe local DEMO_USER_PASSWORD" -AsSecureString
$demoPassword = [System.Net.NetworkCredential]::new("", $securePassword).Password
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/login -ContentType "application/json" -Body (@{ email = "admin.demo@example.com"; password = $demoPassword } | ConvertTo-Json)
$headers = @{ Authorization = "Bearer $($login.access_token)" }
$institutionId = 1 # Remplacez par l'id IIT/ISB affiché par la requête SQL ci-dessus.
$documents = @(
  @{ Path = "C:\chemin\officiel\frais.pdf"; Title = "Frais officiels"; Category = "frais" },
  @{ Path = "C:\chemin\officiel\admission.pdf"; Title = "Conditions d'admission"; Category = "admission" },
  @{ Path = "C:\chemin\officiel\calendrier.pdf"; Title = "Calendrier officiel"; Category = "calendrier" }
)
foreach ($document in $documents) {
  $created = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/admin/documents -Headers $headers -Form @{
    file = (Get-Item $document.Path)
    title = $document.Title
    category = $document.Category
    institution_id = "$institutionId"
    language = "fr"
  }
  $id = $created.id
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/admin/documents/$id/publish" -Headers $headers | Out-Null
  Write-Host "Document $id publié; indexation en arrière-plan."
}
```

Vérifiez que les tâches sont terminées et que les passages existent :

```powershell
docker compose exec db psql -U smartcampus_app -d smartcampus -c "SELECT d.title, d.status, v.extraction_status, count(p.id) AS passages FROM document d JOIN document_version v ON v.document_id=d.id AND v.is_current JOIN document_passage p ON p.version_id=v.id GROUP BY d.id, v.id ORDER BY d.title;"
```

Attendez trois lignes avec `published`, une extraction `ok` ou `partial`, et au moins un passage chacune. Si les tâches sont encore `pending`/`running`, consultez `docker compose logs -f worker`.

## Vérifier le chat de bout en bout

Ouvrez `http://127.0.0.1:3000`, démarrez une session visiteur, puis posez les questions de démonstration ci-dessous. Pour rejouer les cinq requêtes et afficher réponses, sources et latence :

```powershell
python scripts/v0_smoke.py
```

Le script peut lire `API_ACCESS_TOKEN` depuis la configuration de l'application; sinon le jeton d'accès API n'est pas requis en développement local. Les cinq questions de démonstration sont listées dans `scripts/v0_smoke.py`.

## Résultat observé pendant l'implémentation

- `docker compose config --quiet` : configuration Compose parse correctement.
- `docker compose ps` : le moteur Docker ne répond pas (`npipe:////./pipe/docker_engine` absent); le démarrage Compose n'a donc pas pu aboutir.
- Seed, migration de la base locale, upload des trois PDF, indexation et chat réel : **à exécuter** après démarrage du moteur Docker et sélection des PDF officiels.
