# Data Control Plane

FastAPI control plane for a big-data platform on AWS + Databricks: it launches pipelines
(Databricks jobs and AWS Lambdas, step by step, in parallel or in sequence), tracks every run
in DynamoDB, and ships with the real-time ingestion path it feeds (Kinesis → Lambda → DynamoDB).
Everything is provisioned with Terraform and deployed by GitHub Actions to ECS Fargate.

> Learning-in-public project: production-grade patterns (IaC, least-privilege IAM,
> idempotent writes, OIDC CI/CD, cost-bounded infra) applied to a realistic energy use case.

## Architecture

```mermaid
flowchart LR
    subgraph CI["GitHub Actions (OIDC role)"]
        T[pytest + terraform validate] --> B[docker build] --> P[push ECR] --> D[ecs update-service]
    end

    subgraph AWS["AWS eu-west-1 (Terraform, -dev suffix)"]
        subgraph VPC["VPC energy-vpc-dev (public subnets, no NAT)"]
            API["ECS Fargate Spot<br/>energy-control-plane-api-dev<br/>FastAPI :8000"]
        end
        ECR[(ECR<br/>energy-control-plane-dev)] -.-> API
        SM[Secrets Manager<br/>energy/dev/databricks-token] -.-> API

        API -->|PutItem / UpdateItem / Query| TRACK[(DynamoDB<br/>energy-pipeline-runs-dev<br/>run_id + sk)]
        API -->|put_records<br/>envelope call_id| K[Kinesis<br/>energy-sensor-events-dev<br/>1 shard]
        K -->|batch 100| CONS[Lambda consumer<br/>energy-events-consumer-dev<br/>unwrap + dedup + filter]
        CONS -->|batch_writer| MEAS[(DynamoDB<br/>energy-measurements-dev<br/>sensor_id + event_timestamp)]
    end

    API -->|Jobs API 2.1<br/>run-now / runs/get| DBX["Databricks (free edition)<br/>bronze → silver → gold jobs"]
    U[You / curl / Swagger] -->|security group: your IP only| API
```

**A pipeline run** (`POST /pipelines/energy-medallion/run`):

```mermaid
sequenceDiagram
    participant C as Client
    participant API as FastAPI
    participant T as DynamoDB tracking
    participant K as Kinesis
    participant DBX as Databricks

    C->>API: POST /pipelines/energy-medallion/run (X-Request-ID = call_id)
    API->>T: RUN PENDING + one TASK item per task
    API-->>C: 202 {run_id}
    Note over API: background thread
    API->>T: step generate -> RUNNING
    API->>K: events task: generate 200 measurements, put_records (call_id of the run)
    API->>T: task SUCCESS {generated, sent}
    API->>DBX: bronze: jobs/list(name) -> run-now (tasks in parallel)
    loop every POLL_INTERVAL_S
        API->>DBX: runs/get
        API->>T: external_ref, status
    end
    API->>DBX: silver, then gold (only if previous step SUCCESS)
    API->>T: RUN SUCCESS / FAILED (failed step -> next steps SKIPPED)
    C->>API: GET /runs/{run_id}
    API-->>C: run + tasks (status, run_page_url, error...)
```

## What this demonstrates

- **Orchestration**: pipelines declared in YAML (`pipelines/`, one file per pipeline), steps in order,
  tasks in parallel or sequence, one active run per pipeline, every state change persisted
- **Traceability**: every published record carries the `call_id` of the API request or
  Lambda invocation that produced it (envelope `{call_id, type, emitted_at, data}`)
- **Streaming ingestion**: at-least-once delivery handled with intra-batch dedup
  (Lambda) + idempotent writes (DynamoDB composite key); poison-pill protection
- **Infrastructure as Code**: reusable Terraform modules, one-command teardown
- **Security**: least-privilege IAM (per-resource ARNs), OIDC for CI (no AWS keys in GitHub),
  Databricks token in AWS Secrets Manager, API reachable from your IP only
- **Cost**: Fargate Spot 0.25 vCPU, no ALB, no NAT, on-demand DynamoDB, 7-day logs;
  `terraform destroy` removes everything including the VPC

## Project structure

```
src/
  app/                          # FastAPI control plane (Docker image)
    main.py                     # create_app(): middleware, error handlers, routers
    cli.py                      # publish events from the command line
    api/                        # what the application exposes
      endpoints/                # health, events, databricks, pipelines (+ runs)
      middleware/               # request id (= call_id) + access log
      models/                   # request/response bodies (Swagger contract)
      router.py                 # registers all routers
      dependencies.py           # wiring: Settings -> gateways -> services
    services/                   # one feature = one folder
      orchestration/            # run the pipelines
        models.py               #   Pipeline / Step / Task, RunStatus
        registry.py             #   loads pipelines/*.yaml
        orchestrator.py         #   runs steps/tasks, updates the tracking table
        executors.py            #   Databricks job (run-now + poll), events (generate + publish), Lambda (invoke)
        tracking.py             #   where runs are recorded: protocol + in-memory version
      events/                   # generate and publish events
        service.py, publisher.py, envelope.py, base.py
        energy/  mobility/      #   one folder per domain (models, reference data, generator)
      databricks/               # direct actions on jobs: run by id / name, status, cancel, rerun
      lambdas/                  # invoke a Lambda by name (sync or async)
    framework/                  # technical building blocks, no business logic
      config.py, logging.py, exceptions.py
      gateways/                 # implementation of every external component, by provider
        aws/                    #   Kinesis, Lambda (boto3), DynamoDB tracking repository
        databricks/             #   Jobs API 2.1 (httpx)
  lambdas/                      # run in AWS Lambda, each handler zipped alone by Terraform
    consumer/handler.py         # Kinesis -> DynamoDB
config/dev.env                  # settings of the dev environment (no secrets), picked by APP_ENV
pipelines/                      # one YAML file = one pipeline (see pipelines/README.md)
tests/                          # mirrors src/: api/, services/orchestration/, services/events/, lambdas/
deployment/terraform/
  envs/dev/                   # main.tf (wiring), iam.tf (policies), variables, outputs
  modules/                    # kinesis, dynamodb, lambda, network, ecr, ecs_service, github_oidc
.github/workflows/ci-cd.yml   # tests + terraform checks, build/push/deploy on develop
Dockerfile                    # multi-stage, Poetry, non-root
```

## Quickstart (local)

```bash
poetry install
cp .env.example .env                  # TRACKING_BACKEND=memory works without AWS

poetry run pytest                     # unit tests (no AWS / Databricks calls)
poetry run uvicorn app.main:app --app-dir src --reload   # http://localhost:8000/docs
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness |
| `GET /pipelines` · `GET /pipelines/{name}` | Pipelines of the `pipelines/` folder |
| `POST /pipelines/{name}/run` | Start a run (202, returns `run_id`); 409 if one is already active |
| `GET /runs/{run_id}` | Run status with every task (external_ref, run_page_url, error) |
| `GET /pipelines/{name}/runs` | Recent runs of a pipeline, newest first |
| `POST /events/<domain>` (`energy`, `mobility`) | One route per registered domain: generate the linked events of `count` contracts and sensor measurements (energy) or trips (mobility), and publish them to Kinesis. `types` filters what is published; `inject_anomalies` adds duplicate / negative sensor measurements |
| `GET /events/catalog` | Domains, event types, partition keys and the JSON schema of each payload |
| `POST /databricks/jobs/{job_id}/run` · `POST /databricks/jobs/by-name/{job_name}/run` | Trigger a Databricks job by id or by name (202, returns `run_id`) |
| `GET /databricks/runs/{run_id}` | State of a Databricks run (life cycle, result, link to the run page) |
| `POST /databricks/runs/{run_id}/cancel` | Stop an active run (409 if already finished) |
| `POST /databricks/runs/{run_id}/rerun` | Re-run the failed tasks of a finished run, same `run_id` (409 if running or succeeded) |
| `POST /lambdas/{function_name}/invoke` | Invoke a Lambda by name: `{payload, wait}`; 200 with its result, 202 if `wait=false`. Only functions in Terraform's `invokable_lambda_names` |

### Declaring a pipeline

One file per pipeline, named after it: `pipelines/energy-medallion.yaml` (format in
[pipelines/README.md](pipelines/README.md)).

```yaml
description: "Generate events, then bronze -> gold"
schedule: "cron(0 6 * * ? *)"     # optional, informational until a scheduler is deployed
steps:
  - name: generate
    tasks:
      - {name: generate-events, type: events, domain: energy, count: 200, types: [energy.measurement], inject_anomalies: true}
  - name: bronze
    mode: parallel                # tasks of this step run at the same time
    tasks:
      - {name: ingest, type: databricks_job, job_name: energy_bronze_ingestion, timeout_minutes: 30}
  - name: gold
    mode: sequential              # default
    tasks:
      - {name: kpis, type: databricks_job, job_id: 123}
```

## Deploy (dev)

Step-by-step guide (French), from an empty account to a test from the browser and teardown:
[docs/deployment.md](docs/deployment.md).

```bash
# 1. Infrastructure (Kinesis, consumer Lambda, DynamoDB x2, VPC, ECR, ECS, deploy role)
cd deployment/terraform/envs/dev
cp terraform.tfvars.example terraform.tfvars      # allowed_cidrs = your IP, databricks_host
export TF_VAR_databricks_token=dapi...             # stored in Secrets Manager (energy/dev/databricks-token)
terraform init && terraform apply

# 2. First image (afterwards the CI does it on every push to develop)
aws ecr get-login-password | docker login --username AWS --password-stdin $(terraform output -raw ecr_repository_url | cut -d/ -f1)
docker build -t $(terraform output -raw ecr_repository_url):latest ../../../..
docker push $(terraform output -raw ecr_repository_url):latest
aws ecs update-service --cluster $(terraform output -raw ecs_cluster_name) --service $(terraform output -raw ecs_service_name) --force-new-deployment

# 3. GitHub: Settings -> Secrets and variables -> Actions -> Variables
#    AWS_DEPLOY_ROLE_ARN = $(terraform output -raw github_deploy_role_arn)

# 4. Find the API (no load balancer): terraform output api_public_ip_command, then http://<ip>:8000/docs

# 5. Stop paying
terraform apply -var api_desired_count=0        # pause the API only
terraform destroy                               # remove everything (VPC included)
```

### Cost (24/7, eu-west-1, approximate)

| Resource | ~ per month |
|---|---|
| Kinesis 1 provisioned shard | 14 € |
| Fargate Spot 0.25 vCPU / 0.5 GB + public IPv4 | 6 € |
| DynamoDB on-demand, Lambda, ECR, CloudWatch (7 days) | < 1 € at this volume |
| Secrets Manager (1 secret, prorated) | 0.40 € |

Around 20 € if left running all month; the intent is `terraform destroy` after each test session.

## Roadmap
- [x] Hot path: Kinesis → Lambda → DynamoDB
- [x] Control plane: pipelines (Databricks jobs, event generation, Lambdas), tracking table, ECS deployment, CI/CD
- [ ] Endpoint authorization (API key / scopes)
- [ ] Second environment (prod) and remote Terraform state
- [ ] Kubernetes deployment variant
- [ ] Cold path: Firehose → S3 → Databricks (Delta medallion)
