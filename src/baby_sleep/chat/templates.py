"""Prompt templates: plain text files with {named} slots.

* The file name is the template's name; ``version`` adds a hash of the content, so an
  edit you forgot to rename still shows up as a different version in traces.
* ``render`` fails loudly on a missing or unexpected slot.
* Values are inserted as data: braces inside a parent's message can't break anything.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from string import Formatter

PROMPTS_DIR = Path(__file__).parent / "prompts"


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Template:
    name: str
    text: str
    version: str
    slots: frozenset[str]


@cache
def load_template(name: str, directory: Path = PROMPTS_DIR) -> Template:
    text = (directory / f"{name}.txt").read_text("utf-8")
    slots: set[str] = set()
    for _, field, spec, conv in Formatter().parse(text):
        if field is None:
            continue
        if not field.isidentifier() or spec or conv:
            raise TemplateError(f"{name}: slot {{{field}}} must be a plain name")
        slots.add(field)
    digest = hashlib.sha256(text.encode()).hexdigest()[:8]
    return Template(name=name, text=text, version=f"{name}@{digest}", slots=frozenset(slots))


def render(t: Template, values: Mapping[str, str]) -> str:
    missing = t.slots - values.keys()
    extra = values.keys() - t.slots
    if missing or extra:
        raise TemplateError(
            f"{t.name}: missing slots {sorted(missing)}, unexpected slots {sorted(extra)}"
        )
    return t.text.format_map(dict(values))
