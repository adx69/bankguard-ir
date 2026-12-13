"""Versioned response policies and approved templates, all stored in the package."""

import tomllib
from functools import cache
from importlib import resources

from jinja2 import Environment, StrictUndefined

APPROVED_TEMPLATES = ("playbook.md.j2",)
TEMPLATE_VERSION = "templates-1.0.0"


@cache
def load_policy() -> dict:
    text = resources.files("bankguard.playbooks").joinpath("policies/disputed-payments.toml").read_text(encoding="utf-8")
    policy = tomllib.loads(text)
    ids = [s["id"] for s in policy["sections"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Policy section IDs must be unique")
    return policy


def section(section_id: str) -> dict | None:
    return next((s for s in load_policy()["sections"] if s["id"] == section_id), None)


def _md(value: object) -> str:
    """Neutralise Markdown and HTML in text that may come from a record."""
    text = " ".join(str(value).split())
    for ch in "\\`*_[]<>|#":
        text = text.replace(ch, "\\" + ch)
    return text


@cache
def _env() -> Environment:
    env = Environment(autoescape=False, undefined=StrictUndefined, keep_trailing_newline=True,  # noqa: S701  (Markdown output; values pass through |md)
                      trim_blocks=False, lstrip_blocks=False)
    env.filters["md"] = _md
    return env


def render(template: str, **values: object) -> str:
    if template not in APPROVED_TEMPLATES:
        raise ValueError(f"{template} is not an approved template")
    text = resources.files("bankguard.playbooks").joinpath(f"templates/{template}").read_text(encoding="utf-8")
    return _env().from_string(text).render(**values)
