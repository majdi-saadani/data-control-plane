"""The registry loads one pipeline per YAML file of the pipelines folder."""

import pytest

from app.framework.exceptions import ConfigurationError, NotFoundError
from app.services.orchestration.registry import PipelineRegistry

DAILY = """
description: daily run
schedule: "cron(0 6 * * ? *)"
steps:
  - name: generate
    tasks:
      - {name: gen, type: lambda, function_name: fn}
"""


def test_the_file_name_is_the_pipeline_name(tmp_path):
    (tmp_path / "daily-energy.yaml").write_text(DAILY, encoding="utf-8")
    (tmp_path / "README.md").write_text("ignored", encoding="utf-8")

    registry = PipelineRegistry.from_directory(tmp_path)

    pipeline = registry.get("daily-energy")
    assert pipeline.description == "daily run"
    assert pipeline.schedule == "cron(0 6 * * ? *)"
    assert [p.name for p in registry.list()] == ["daily-energy"]
    with pytest.raises(NotFoundError):
        registry.get("weekly")


def test_a_typo_in_a_pipeline_file_fails_at_startup(tmp_path):
    (tmp_path / "broken.yaml").write_text(DAILY.replace("steps:", "step:"), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="broken.yaml"):
        PipelineRegistry.from_directory(tmp_path)


def test_missing_or_empty_folder_is_a_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError):
        PipelineRegistry.from_directory(tmp_path / "nope")
    with pytest.raises(ConfigurationError):
        PipelineRegistry.from_directory(tmp_path)


def test_the_repository_pipelines_load():
    names = {p.name for p in PipelineRegistry.from_directory("pipelines").list()}
    assert {"energy-medallion", "generate-only", "tester-control-plan"} <= names
