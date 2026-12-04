"""Versioned prompt templates loaded from prompts/<template_id>/<version>.yaml (never hard-coded in functions)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from guardrails import PROMPT_CANARY
from settings import settings


@dataclass(frozen=True)
class PromptTemplate:
    id: str
    version: str
    description: str
    output_format: str                 # "json" | "text"
    system: str
    user_template: str
    few_shot: tuple = field(default_factory=tuple)
    parameters: dict = field(default_factory=dict)

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def messages(self, **values) -> list[dict]:
        msgs = [{"role": "system", "content": self.system.replace("{canary}", PROMPT_CANARY)}]
        for shot in self.few_shot:
            msgs.append({"role": "user", "content": shot["user"]})
            msgs.append({"role": "assistant", "content": shot["assistant"]})
        msgs.append({"role": "user", "content": self.user_template.format(**values)})
        return msgs


@lru_cache(maxsize=32)
def load(template_id: str, version: str) -> PromptTemplate:
    path = os.path.join(settings.prompts_dir, template_id, f"{version}.yaml")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Prompt template {template_id}@{version} not found at {path}")
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if str(raw.get("version")) != version or raw.get("id") != template_id:
        raise ValueError(f"Prompt file {path} declares {raw.get('id')}@{raw.get('version')}, expected {template_id}@{version}")
    return PromptTemplate(id=raw["id"], version=str(raw["version"]), description=raw.get("description", ""),
                          output_format=raw.get("output_format", "json"), system=raw["system"],
                          user_template=raw["user_template"],
                          few_shot=tuple(raw.get("few_shot") or ()), parameters=raw.get("parameters") or {})


def available() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if os.path.isdir(settings.prompts_dir):
        for tid in sorted(os.listdir(settings.prompts_dir)):
            d = os.path.join(settings.prompts_dir, tid)
            if os.path.isdir(d):
                out[tid] = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".yaml"))
    return out
