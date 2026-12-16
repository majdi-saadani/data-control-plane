"""Databricks service: direct actions on Databricks jobs from the API (run, follow, cancel, rerun).

It goes through the same gateway as the orchestrator (framework/gateways/databricks/jobs_client.py).
Runs started here are not pipeline runs: they are not recorded in the tracking table
(Databricks keeps their history; use a one-step pipeline when a run must be tracked).
"""
