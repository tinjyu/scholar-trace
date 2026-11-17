"""Load the locally curated guideline rules from rules/*.json."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from apps.contracts import ProjectType, RuleRef, WorkType


class RuleFileError(ValueError):
    pass


class Rule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=255)
    usage_level: str = Field(default="", max_length=80)
    text: str = Field(min_length=1)
    source_ref: str = Field(min_length=1)
    applies_to_work_types: list[WorkType] = Field(default_factory=list)
    applies_to_project_types: list[ProjectType] = Field(default_factory=list)
    notes: str = ""

    @field_validator("rule_id", "title", "source_ref")
    @classmethod
    def _nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    def applies_to_project(self, project_type: Optional[str]) -> bool:
        return not self.applies_to_project_types or project_type in self.applies_to_project_types


class RuleSet(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rule_set_id: str = Field(min_length=1)
    version: str = Field(min_length=1, max_length=64)
    source_title: str = ""
    source_url: str = ""
    rules: list[Rule] = Field(default_factory=list)


@dataclass
class CatalogEntry:
    rule: Rule
    rule_set: RuleSet

    def ref(self) -> RuleRef:
        return RuleRef(
            rule_id=self.rule.rule_id,
            rule_version=self.rule_set.version,
            title=self.rule.title,
            usage_level=self.rule.usage_level,
            text=self.rule.text,
            source_ref=self.rule.source_ref,
            source_url=self.rule_set.source_url,
        )


@dataclass
class RuleCatalog:
    rule_sets: list[RuleSet] = field(default_factory=list)
    entries: dict[str, CatalogEntry] = field(default_factory=dict)

    @property
    def rule_set_id(self) -> str:
        return "+".join(s.rule_set_id for s in self.rule_sets) or "none"

    @property
    def version(self) -> str:
        if len(self.rule_sets) == 1:
            return self.rule_sets[0].version
        return ";".join(f"{s.rule_set_id}@{s.version}" for s in self.rule_sets) or "none"

    def get(self, rule_id: str) -> Optional[CatalogEntry]:
        return self.entries.get(rule_id)

    def for_project(self, project_type: Optional[str]) -> list[CatalogEntry]:
        return [e for e in self.entries.values() if e.rule.applies_to_project(project_type)]

    def refs(self, project_type: Optional[str] = None) -> dict[str, RuleRef]:
        entries = self.entries.values() if project_type is None else self.for_project(project_type)
        return {e.rule.rule_id: e.ref() for e in entries}


def parse_rule_sets(sets: Iterable[tuple[str, dict]]) -> RuleCatalog:
    catalog = RuleCatalog()
    for name, data in sets:
        try:
            rule_set = RuleSet.model_validate(data)
        except ValidationError as exc:
            raise RuleFileError(f"{name}: {exc}") from exc
        catalog.rule_sets.append(rule_set)
        for rule in rule_set.rules:
            if rule.rule_id in catalog.entries:
                raise RuleFileError(f"{name}: duplicate rule_id {rule.rule_id}")
            catalog.entries[rule.rule_id] = CatalogEntry(rule, rule_set)
    return catalog


_cache_lock = threading.Lock()
_cache: dict[str, tuple[tuple, RuleCatalog]] = {}


def default_rules_dir() -> Path:
    from django.conf import settings

    return Path(settings.SCHOLAR_TRACE_RULES_DIR)


def load_catalog(directory: Optional[Path] = None) -> RuleCatalog:
    """Load every *.json file in the rules directory, cached by mtime."""
    import json

    directory = Path(directory or default_rules_dir())
    files = sorted(directory.glob("*.json")) if directory.is_dir() else []
    key = tuple((str(p), p.stat().st_mtime_ns) for p in files)
    with _cache_lock:
        cached = _cache.get(str(directory))
        if cached and cached[0] == key:
            return cached[1]
    loaded = []
    for path in files:
        try:
            loaded.append((path.name, json.loads(path.read_text(encoding="utf-8"))))
        except json.JSONDecodeError as exc:
            raise RuleFileError(f"{path.name}: {exc}") from exc
    catalog = parse_rule_sets(loaded)
    with _cache_lock:
        _cache[str(directory)] = (key, catalog)
    return catalog
