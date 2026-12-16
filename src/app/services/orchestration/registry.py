"""Loads the pipeline definitions (one YAML file per pipeline) and serves them by name."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml
from pydantic import ValidationError

from app.framework.exceptions import ConfigurationError, NotFoundError
from app.services.orchestration.models import Pipeline

logger = logging.getLogger(__name__)


class PipelineRegistry:
    def __init__(self, pipelines: dict[str, Pipeline]) -> None:
        self._pipelines = pipelines

    @classmethod
    def from_directory(cls, path: str | Path) -> PipelineRegistry:
        """Every `*.yaml` of the folder is a pipeline named after its file (`daily.yaml` -> `daily`)."""
        folder = Path(path)
        if not folder.is_dir():
            raise ConfigurationError(f"pipelines folder not found: {folder}")
        pipelines = {}
        for file in sorted(folder.glob("*.yaml")):
            pipelines[file.stem] = cls._load_file(file)
        if not pipelines:
            raise ConfigurationError(f"no pipeline (*.yaml) found in {folder}")
        logger.info("Loaded %d pipeline(s) from %s", len(pipelines), folder)
        return cls(pipelines)

    @staticmethod
    def _load_file(file: Path) -> Pipeline:
        try:
            raw = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
            return Pipeline.model_validate({**raw, "name": file.stem})
        except (yaml.YAMLError, ValidationError, TypeError) as exc:
            raise ConfigurationError(f"invalid pipeline file {file}: {exc}") from exc

    def list(self) -> list[Pipeline]:
        return list(self._pipelines.values())

    def get(self, name: str) -> Pipeline:
        try:
            return self._pipelines[name]
        except KeyError:
            raise NotFoundError(f"pipeline '{name}' not found") from None
