"""Optional benchmark defaults. A repository can never authorize provider access."""

import argparse
import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from forge.execution.harbor import PROVIDERS


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tasks: int = Field(default=20, ge=1)
    trials: int = Field(default=1, ge=1)
    models: dict[str, str] = Field(default_factory=dict)


def configure(args: argparse.Namespace) -> argparse.Namespace:
    args = argparse.Namespace(**vars(args))
    path = (args.repo or Path.cwd()) / ".forge/benchmark.yaml"
    settings = Settings()
    if path.is_file():
        if path.is_symlink() or path.parent.is_symlink() or path.stat().st_size > 16384:
            raise ValueError("expected a small local .forge/benchmark.yaml")
        try:
            settings = Settings.model_validate(yaml.safe_load(path.read_text()))
        except yaml.YAMLError as exc:
            raise ValueError(f"invalid {path}") from exc
    args.limit = args.limit if args.limit is not None else settings.tasks
    args.trials = args.trials if args.trials is not None else settings.trials
    if args.agents:
        labels = []
        for label in args.agents.split(","):
            if label in PROVIDERS:
                key = "FORGE_" + label.upper().replace("-", "_") + "_MODEL"
                model = os.environ.get(key) or settings.models.get(label)
                if not model:
                    raise ValueError(f"set {key} or use {label}=MODEL")
                label += f"={model}"
            labels.append(label)
        args.agents = ",".join(labels)
    return args
