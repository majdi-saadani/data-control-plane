# Pipelines

One YAML file = one pipeline. The pipeline name is the file name without `.yaml`
(`daily-energy.yaml` → `POST /pipelines/daily-energy/run`). Every file of this folder is loaded
at startup; `GET /pipelines` lists them. Files are copied into the Docker image, so a change here
needs a new image (`./scripts/deploy_image.sh` or a push to `develop`).

```yaml
description: free text
schedule: "cron(0 6 ? * MON *)"     # optional, AWS cron syntax (UTC). Informational for now:
                                    # no scheduler is deployed yet, runs are started with the API.
steps:                              # run in order; a step starts only if the previous one succeeded
  - name: <step-name>
    mode: sequential | parallel     # how the tasks of this step run (default: sequential)
    tasks:
      - name: <task-name>
        type: databricks_job
        job_name: <name shown in the Databricks UI>   # or job_id: 123
        parameters: {key: value}                      # job_parameters for run-now (optional)
        timeout_minutes: 60                           # optional, default from settings
      - name: <task-name>
        type: events                                  # generate events and publish them to Kinesis
        domain: energy                                # see GET /events/catalog
        count: 200                                    # entities (contracts, trips...), capped per domain
        types: [energy.measurement]                   # optional, default: every type of the domain
        inject_anomalies: true                        # optional (energy: duplicate / negative measurements)
        seed: 42                                      # optional, same seed = same values
      - name: <task-name>
        type: lambda
        function_name: <AWS Lambda name>
        payload: {key: value}                         # run_id and call_id are added automatically
```

Every `events` record carries the run's `call_id`. A `lambda` task only works for a function listed in
the Terraform variable `invokable_lambda_names` (empty by default), like `POST /lambdas/{name}/invoke`.

Schedule examples (AWS cron: minutes hours day-of-month month day-of-week year):

| When | `schedule` |
|---|---|
| Every day at 06:00 UTC | `cron(0 6 * * ? *)` |
| Every Monday at 06:00 UTC (start of week) | `cron(0 6 ? * MON *)` |
| First day of the month at 05:00 UTC | `cron(0 5 1 * ? *)` |
