"""Pipeline orchestration service: runs the pipelines of the pipelines/ folder step by step.

    models.py        Pipeline -> Step -> Task (Databricks job, Lambda), RunStatus
    registry.py      loads pipelines/*.yaml (one file per pipeline)
    orchestrator.py  starts a run, executes its steps, records every state change
    executors.py     one executor per task type (Databricks job, Lambda)
    tracking.py      where runs are recorded: protocol + in-memory version
"""
