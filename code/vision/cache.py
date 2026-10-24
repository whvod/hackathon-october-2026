"""Record/replay store for model answers.

An answer is recorded once (python code/vision/extract.py) and replayed by every later run, so the normal pipeline is
deterministic, free and needs no API key. A recording stays valid for an image only while the image bytes, the prompt
and the schema are unchanged.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from .prompt import PROMPT_VERSION
from .schema import SCHEMA_VERSION, ReadingError, parse_reading
from .usage import Usage

CACHE_DIR = Path(__file__).resolve().parent / "cache"


def image_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Recording:
    image: str  # file name, for people reading the cache
    image_sha256: str
    provider: str
    model: str
    prompt_version: str
    schema_version: int
    recorded_at: str
    attempts: int  # answers the model gave, repairs included; each one is billed
    latency_seconds: float
    usage: Usage  # summed over every attempt
    response_text: str  # the model's raw final answer, kept so validation can be re-run on it
    reading: dict  # the validated reading

    def to_json(self) -> dict:
        return {
            "image": self.image,
            "image_sha256": self.image_sha256,
            "provider": self.provider,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "schema_version": self.schema_version,
            "recorded_at": self.recorded_at,
            "attempts": self.attempts,
            "latency_seconds": self.latency_seconds,
            "usage": self.usage.to_json(),
            "response_text": self.response_text,
            "reading": self.reading,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Recording":
        parse_reading(data["reading"])  # a hand-edited or damaged recording must not reach the loader
        return cls(
            image=data["image"],
            image_sha256=data["image_sha256"],
            provider=data["provider"],
            model=data["model"],
            prompt_version=data["prompt_version"],
            schema_version=int(data["schema_version"]),
            recorded_at=data["recorded_at"],
            attempts=int(data["attempts"]),
            latency_seconds=float(data["latency_seconds"]),
            usage=Usage.from_json(data["usage"]),
            response_text=data["response_text"],
            reading=data["reading"],
        )


class Recordings:
    def __init__(self, directory: Path = CACHE_DIR):
        self.directory = Path(directory)

    def all(self) -> list[Recording]:
        """Every readable recording, oldest first. Unreadable files are skipped, never fatal."""
        found = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                found.append(Recording.from_json(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError, TypeError, ReadingError):
                continue
        return sorted(found, key=lambda r: r.recorded_at)

    def find(self, image_sha256: str) -> Recording | None:
        """The newest recording of exactly this image made with the current prompt and schema."""
        current = [
            r
            for r in self.all()
            if r.image_sha256 == image_sha256 and r.prompt_version == PROMPT_VERSION and r.schema_version == SCHEMA_VERSION
        ]
        return current[-1] if current else None

    def save(self, recording: Recording) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        stem = Path(recording.image).stem
        path = self.directory / f"{stem}.{recording.image_sha256[:12]}.{recording.model}.json"
        path.write_text(json.dumps(recording.to_json(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return path
