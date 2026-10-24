"""Plain-text handover loader: lines of `- time | system | resource | CATEGORY | RESULT | subject`."""
from __future__ import annotations

from pathlib import Path

from .model import Loaded, Observation, normalize_state, tokens_from


def load_text(file_id: str, path: Path, captured_at: str) -> Loaded:
    loaded = Loaded()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("- "):
            continue
        parts = [p.strip() for p in line[2:].split(" | ")]
        if len(parts) != 6:
            loaded.problems.append(f"line {number}: expected 6 fields, got {len(parts)}")
            continue
        observed_at, system, resource, category, result, subject = parts
        fields = {"subject": subject, "result": result}
        loaded.observations.append(
            Observation(
                file_id=file_id,
                system_id=system,
                resource_id=resource,
                category=category,
                state=normalize_state(result),
                observed_at=observed_at,
                captured_at=captured_at,
                where=f"line {number}",
                raw_state=result,
                fields=fields,
                tokens=tokens_from(fields),
            )
        )
    return loaded
