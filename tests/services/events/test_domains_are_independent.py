"""The energy and mobility domains share nothing but the envelope: no cross imports, no common id prefix."""

import ast
import re
from pathlib import Path

import pytest

from app.services.events import GENERATORS

EVENTS_DIR = Path(__file__).parents[3] / "src" / "app" / "services" / "events"
DOMAINS = ("energy", "mobility")


def imported_modules(path: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


@pytest.mark.parametrize("domain", DOMAINS)
def test_a_domain_never_imports_the_other(domain):
    other = next(d for d in DOMAINS if d != domain)
    files = list((EVENTS_DIR / domain).glob("*.py"))
    assert files
    for path in files:
        for module in imported_modules(path):
            assert not module.startswith(f"app.services.events.{other}"), f"{path.name} imports {module}"


def test_base_module_imports_no_domain():
    for module in imported_modules(EVENTS_DIR / "base.py"):
        assert not any(module.startswith(f"app.services.events.{d}") for d in DOMAINS)


def test_no_id_prefix_is_used_by_both_domains():
    prefixes = {}
    for domain in DOMAINS:
        generator = GENERATORS[domain](seed=1)
        events = generator.generate(min(30, generator.max_count))
        prefixes[domain] = {
            re.match(r"([A-Z]+)-", value).group(1)
            for event in events
            for field, value in event.model_dump().items()
            if field.endswith("_id") and field != "event_id"
        }
    assert prefixes["energy"] and prefixes["mobility"]
    assert not prefixes["energy"] & prefixes["mobility"]
