# Guide de déploiement (dev)

Ce guide reprend **tout depuis zéro** : compte AWS vide, puis API en ligne, test depuis Chrome
et destruction. À suivre dans l'ordre. Comptez environ 20 minutes la première fois.

> Les commandes sont à lancer dans **Git Bash** (pas PowerShell), depuis la racine du repo
> `C:\git_projects\data-control-plane`, sauf indication contraire.

---

## 0. Prérequis (une seule fois)

| Outil | Vérification | Remarque |
|---|---|---|
| AWS CLI | `aws sts get-caller-identity` | doit afficher le compte `537124958791` |
| Terraform ≥ 1.10 | `terraform version` | |
| Docker Desktop | `docker info` | **doit être démarré** avant l'étape 3 |
| Poetry | `poetry --version` | seulement pour les tests en local |

Côté Databricks (workspace Free Edition) :

1. **URL du workspace** : c'est l'adresse de votre navigateur une fois connecté, par exemple
   `https://dbc-1234abcd-5678.cloud.databricks.com`.
2. **Token** : *Settings → Developer → Access tokens → Generate new token*. Copiez la valeur
   (`dapi...`), elle ne s'affiche qu'une fois.
3. **Job de test `tester-control-plan`** :
   - *Workspace → Create → Notebook*, nommé par exemple `tester_control_plan`, avec une seule cellule :
     ```python
     print("control plane test OK")
     ```
   - *Jobs & Pipelines → Create job*, nom **exactement** `tester-control-plan`, une tâche de
     type *Notebook* qui pointe sur ce notebook (compute *Serverless*).
   - Lancez-le une fois à la main avec *Run now* pour vérifier qu'il passe.

---

## 1. Renseigner les variables

Fichier `deployment/terraform/envs/dev/terraform.tfvars` (ignoré par git) :

```hcl
allowed_cidrs   = ["<votre IP>/32"]                              # curl https://checkip.amazonaws.com
databricks_host = "https://dbc-xxxxxxxx-xxxx.cloud.databricks.com" # URL de votre workspace
```

- `allowed_cidrs` : seule cette IP pourra joindre l'API (security group). **Votre IP change
  de temps en temps** : si Chrome n'arrive plus à joindre l'API, c'est la première chose à vérifier.
- Le **token Databricks n'est jamais écrit dans un fichier**. Il passe par une variable
  d'environnement, uniquement dans le terminal en cours :

```bash
export TF_VAR_databricks_token="dapi..."    # à refaire à chaque nouveau terminal
```

Terraform le range ensuite dans **AWS Secrets Manager** sous le nom
`energy/dev/databricks-token`. Au démarrage, ECS l'injecte dans le conteneur sous forme de
variable `DATABRICKS_TOKEN`. Il n'apparaît donc ni dans l'image Docker, ni dans la task
definition, ni dans git.

> ⚠️ Le token est aussi présent en clair dans `terraform.tfstate` (fichier local, ignoré par
> git). Ne partagez jamais ce fichier.

---

## 2. Créer l'infrastructure (Terraform)

```bash
cd deployment/terraform/envs/dev
terraform init                 # une seule fois (ou après un changement de module)
terraform plan                 # lecture seule : vérifiez "Plan: 38 to add"
terraform apply                # tapez "yes"
```

Ce qui est créé (38 ressources, toutes avec le suffixe `-dev`) :

| Bloc | Ressources |
|---|---|
| Réseau | VPC `energy-vpc-dev`, 2 sous-réseaux publics, internet gateway, table de routage. **Pas de NAT gateway** (~32 $/mois), **pas de load balancer** (~18 $/mois) : le conteneur reçoit une IP publique. Le VPC, les sous-réseaux et l'IGW sont gratuits. |
| API | ECR `energy-control-plane-dev`, cluster et service ECS Fargate **Spot** 0,25 vCPU / 512 Mo, security group (port 8000, votre IP seulement), rôles IAM |
| Secret | Secrets Manager `energy/dev/databricks-token` (supprimé immédiatement au destroy) |
| Ingestion | Kinesis `energy-sensor-events-dev` (1 shard), Lambda `energy-events-consumer-dev` (les événements sont générés par l'API elle-même), DynamoDB `energy-measurements-dev` |
| Suivi | DynamoDB `energy-pipeline-runs-dev` |
| CI/CD | Fournisseur OIDC GitHub + rôle `energy-github-deploy-dev` |

À ce stade, le service ECS tourne en boucle sans pouvoir démarrer : l'image n'existe pas
encore dans ECR. **C'est normal**, l'étape suivante règle ça.

---

## 3. Construire et pousser l'image Docker

Docker Desktop doit être démarré.

```bash
cd ../../../..                 # retour à la racine du repo
./scripts/deploy_image.sh
```

Le script :
1. se connecte à ECR (`aws ecr get-login-password | docker login`) ;
2. construit l'image et la tague avec le sha git **et** `latest` ;
3. pousse les deux tags ;
4. force un redéploiement ECS et attend que le service soit stable (1 à 3 minutes) ;
5. affiche l'URL du Swagger : `Swagger: http://<IP>:8000/docs`.

Pour vérifier que l'image est bien dans ECR :

```bash
aws ecr describe-images --repository-name energy-control-plane-dev --query "imageDetails[].imageTags"
```

> Ensuite, c'est la CI qui fait cette étape à chaque push sur `develop` (voir étape 6).

---

## 4. Tester depuis Chrome

Notez l'IP affichée par le script. Si vous l'avez perdue :

```bash
cd deployment/terraform/envs/dev
terraform output -raw api_public_ip_command | bash
```

> L'IP change à chaque redéploiement de la tâche (pas de load balancer). Refaites cette
> commande après chaque déploiement.

### 4.1 Health

Dans Chrome : `http://<IP>:8000/health`
Réponse attendue : un JSON avec le statut `ok`.

### 4.2 Lancer le job `tester-control-plan`

Chrome ne sait pas envoyer un `POST` depuis la barre d'adresse, on passe donc par le Swagger :

1. Ouvrez `http://<IP>:8000/docs`.
2. `GET /pipelines` → *Try it out* → *Execute* : `tester-control-plan` doit figurer dans la liste.
3. `POST /pipelines/{name}/run` → *Try it out* → `name` = `tester-control-plan` → *Execute*.
   Réponse **202** avec un `run_id`.
4. `GET /runs/{run_id}` avec ce `run_id`, à relancer toutes les 15 à 30 secondes. Le statut
   passe de `PENDING` à `RUNNING`, puis `SUCCESS`. La tâche contient un `run_page_url` :
   ouvrez-le pour voir l'exécution dans Databricks.

Le statut peut aussi se consulter directement dans Chrome (c'est un `GET`) :
`http://<IP>:8000/runs/<run_id>`

### Si ça ne marche pas

| Symptôme | Cause probable | Que faire |
|---|---|---|
| Chrome tourne puis timeout | IP publique changée | mettre à jour `allowed_cidrs`, puis `terraform apply` |
| Run `FAILED`, erreur « job not found » | nom du job différent dans Databricks | le nom doit être exactement `tester-control-plan` |
| 503 sur les endpoints Databricks | host ou token manquant | vérifier `databricks_host` et `TF_VAR_databricks_token`, puis `terraform apply` et `./scripts/deploy_image.sh` |
| 409 au lancement | un run de ce pipeline est déjà actif | attendre la fin, ou consulter `GET /pipelines/tester-control-plan/runs` |
| Le service ne démarre pas | voir les logs | `aws logs tail /ecs/energy-control-plane-api-dev --follow` |

---

## 5. Arrêter de payer

```bash
cd deployment/terraform/envs/dev
terraform destroy              # tapez "yes" : supprime TOUT, VPC compris
```

Pour une simple pause (on garde tout sauf le conteneur) : `terraform apply -var api_desired_count=0`.
Attention : **Kinesis coûte environ 0,50 €/jour même en pause**. Après une session de test,
préférez `destroy`.

Pour vérifier qu'il ne reste rien :

```bash
aws ecs list-clusters
aws kinesis list-streams
aws ecr describe-repositories
```

| Coût indicatif (eu-west-1) | 24/7 | session de 2 h |
|---|---|---|
| Kinesis 1 shard | ~14 €/mois | ~0,04 € |
| Fargate Spot + IPv4 publique | ~6 €/mois | ~0,02 € |
| Secrets Manager (1 secret) | 0,40 €/mois | ~0 € |
| DynamoDB, Lambda, ECR, logs | < 1 € | ~0 € |

---

## 6. CI/CD (optionnel, une seule fois après le premier apply)

Pour que GitHub Actions déploie tout seul à chaque push sur `develop` :

```bash
terraform output -raw github_deploy_role_arn
```

GitHub → *Settings → Secrets and variables → Actions → Variables* → ajoutez
`AWS_DEPLOY_ROLE_ARN` avec cette valeur. Aucune clé AWS n'est stockée dans GitHub (OIDC).

> Après un `destroy` puis un nouvel `apply`, l'ARN reste le même (même nom de rôle) : pas besoin
> de modifier la variable GitHub. En revanche, tant que l'infra est détruite, l'étape `deploy`
> de la CI échouera. C'est attendu.

---

## 7. Après une modification

| Je modifie… | Ce qu'il faut faire |
|---|---|
| Code Python (`src/app/`), un pipeline (`pipelines/*.yaml`) ou la config (`config/dev.env`) | `poetry run pytest -q`, puis soit `./scripts/deploy_image.sh`, soit commit + `git push origin develop` (la CI teste, construit, pousse et redéploie) |
| Terraform (`deployment/terraform/`) | `terraform fmt -recursive ../..`, `terraform plan` (relire les lignes destroy/replace), `terraform apply`. La CI ne fait jamais d'`apply`. |
| Une Lambda (`src/lambdas/*/handler.py`) | `terraform apply` suffit (Terraform re-zippe le fichier) |
| Le token Databricks | `export TF_VAR_databricks_token=...`, `terraform apply`, puis `./scripts/deploy_image.sh` (ECS ne lit le secret qu'au démarrage d'une tâche) |

> ⚠️ Sans `export TF_VAR_databricks_token=...` dans le terminal, un `terraform apply` considère
> le token comme vide et **supprime le secret**. Vérifiez le `plan` avant de taper `yes`.

Test local sans AWS :
`TRACKING_BACKEND=memory poetry run uvicorn app.main:app --app-dir src --reload` → `http://localhost:8000/docs`

---

## Récapitulatif express (sessions suivantes)

```bash
# Git Bash, Docker Desktop démarré
export TF_VAR_databricks_token="dapi..."
cd deployment/terraform/envs/dev && terraform apply && cd ../../../..
./scripts/deploy_image.sh                       # → http://<IP>:8000/docs
# ... tests ...
cd deployment/terraform/envs/dev && terraform destroy
```
