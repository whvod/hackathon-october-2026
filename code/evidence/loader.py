"""Evidence store: reads the manifest, routes each file to its loader and indexes what comes back."""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Iterator

from vision.cache import Recording
from vision.schema import parse_reading

from .docsrc import PDF_AVAILABLE, extract_pdf_text, load_pdf
from .jsonsrc import load_json
from .logsrc import load_log
from .model import RESOURCE_MENTION_RE, USER_RE, Loaded, Observation, Scope, category_for, tokens_from
from .screensrc import Catalog, find_recording, load_screenshot, reading_text
from .sqlsrc import load_sql
from .textsrc import load_text

LOADERS = {".sql": load_sql, ".json": load_json, ".log": load_log, ".txt": load_text}
# PDFs need the optional pypdf dependency. Images are read by a vision model ahead of time (python code/vision/extract.py)
# and loaded from its recording; an image without one is left unread.
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}

LINK_RE = re.compile(
    r"(?:linked|confirmed)\s+(\S+)\s+\((.*?)\)\s+(?:to|belongs only to)\s+(\S+@\S+?)\s+and\s+(user_\d+)"
)


@dataclass(frozen=True)
class EvidenceFile:
    file_id: str
    path: Path
    origin: str
    captured_at: str

    @property
    def suffix(self) -> str:
        return self.path.suffix.lower()

    @property
    def is_screenshot(self) -> bool:
        return self.suffix in IMAGE_SUFFIXES

    @cached_property
    def recording(self) -> Recording | None:
        """The vision model's recorded reading of this image, if python code/vision/extract.py has made one."""
        return find_recording(self.path) if self.is_screenshot else None

    @property
    def supported(self) -> bool:
        return self.suffix in LOADERS or (self.suffix == ".pdf" and PDF_AVAILABLE) or self.recording is not None

    def text(self) -> str:
        """The file's text: the content itself, the text layer of a PDF, or the transcription of a screenshot."""
        if self.suffix == ".pdf":
            return extract_pdf_text(self.path)
        if self.recording is not None:
            return reading_text(parse_reading(self.recording.reading))
        return self.path.read_text(encoding="utf-8")


class EvidenceStore:
    def __init__(self, dataset_dir: Path):
        self.dataset_dir = Path(dataset_dir)
        with open(self.dataset_dir / "evidence_files.csv", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.files = {
            r["file_id"]: EvidenceFile(r["file_id"], self.dataset_dir / r["file_path"], r["origin"], r["captured_at"])
            for r in rows
        }
        self.link_rows = self._load_link_rows()
        # A document can name a record by the catalog's label for it (a statement number) instead of its id.
        # Labels that are only an identifier (a user reference, a resource id) are matched by the identifier paths instead.
        labels = {
            o.fields["label"]: o
            for o in self.link_rows
            if o.fields["label"] != o.resource_id
            and not USER_RE.fullmatch(o.fields["label"])
            and not RESOURCE_MENTION_RE.fullmatch(o.fields["label"])
        }
        self.loaded: dict[str, Loaded] = {}
        references = {o.fields["label"]: o for o in self.link_rows if USER_RE.fullmatch(o.fields["label"])}
        catalog = self.catalog = Catalog({o.resource_id: o for o in self.link_rows}, labels, references)
        for f in self.files.values():
            if f.suffix in LOADERS:
                self.loaded[f.file_id] = LOADERS[f.suffix](f.file_id, f.path, f.captured_at)
            elif f.recording is not None:
                self.loaded[f.file_id] = load_screenshot(f.file_id, f.recording, f.captured_at, catalog)
            elif f.supported:
                self.loaded[f.file_id] = load_pdf(f.file_id, f.path, f.captured_at, labels)

    def _load_link_rows(self) -> list[Observation]:
        """Rows of the activity stream that state which person a resource belongs to."""
        out = []
        with open(self.dataset_dir / "system_activity.csv", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row["event_type"] != "LINK_RESOURCE_IDENTITY":
                    continue
                match = LINK_RE.search(row["details"])
                if not match:
                    continue
                resource, label, email, user = match.groups()
                fields = {"label": label, "email": email, "user": user, "exclusive": "belongs only to" in row["details"]}
                category = "SUPPORT_ATTACHMENT" if fields["exclusive"] else category_for(resource)
                out.append(
                    Observation(
                        file_id=row["activity_id"],
                        system_id=row["target_system"],
                        resource_id=resource,
                        category=category,
                        state="PRESENT",
                        observed_at=row["event_time"],
                        captured_at=row["event_time"],
                        where="system_activity.csv",
                        fields=fields,
                        tokens=tokens_from(fields),
                    )
                )
        return out

    @cached_property
    def observations(self) -> list[Observation]:
        return [o for loaded in self.loaded.values() for o in loaded.observations] + self.link_rows

    @cached_property
    def scopes(self) -> list[Scope]:
        return [s for loaded in self.loaded.values() for s in loaded.scopes]

    @cached_property
    def by_resource(self) -> dict[str, list[Observation]]:
        index = defaultdict(list)
        for observation in self.observations:
            index[observation.resource_id].append(observation)
        return index

    @cached_property
    def by_file(self) -> dict[str, list[Observation]]:
        index = defaultdict(list)
        for observation in self.observations:
            index[observation.file_id].append(observation)
        return index

    @cached_property
    def listings(self) -> dict[tuple, set[str]]:
        """(file, system, collection, role, snapshot time) -> the resource ids that table or snapshot lists."""
        index = defaultdict(set)
        for o in self.observations:
            index[(o.file_id, o.system_id, o.collection, o.role, o.observed_at)].add(o.resource_id)
        return index

    @cached_property
    def copies_by_file_system(self) -> dict[tuple[str, str], set[str]]:
        """(file, system) -> the distinct database roles whose full dump of the system the file contains."""
        index = defaultdict(set)
        for s in self.scopes:
            if s.complete:
                index[(s.file_id, s.system_id)].add(s.role)
        return index

    def problems(self) -> dict[str, list[str]]:
        return {fid: l.problems for fid, l in self.loaded.items() if l.problems}

    def unsupported_files(self) -> list[EvidenceFile]:
        return [f for f in self.files.values() if not f.supported]

    def captured_at(self, evidence_id: str) -> str | None:
        if evidence_id in self.files:
            return self.files[evidence_id].captured_at
        return next((o.captured_at for o in self.link_rows if o.file_id == evidence_id), None)

    def covers(self, file_id: str, system_id: str) -> bool:
        """True when the file dumps a whole collection of the system, so a resource missing from it is absent."""
        return any(s.file_id == file_id and s.system_id == system_id and s.complete for s in self.scopes)

    def visible(self, audit_at: str, basis: str = "file") -> Iterator[Observation]:
        """Observations available at audit_at. basis='file' uses when the file was captured (strict, citable);
        basis='record' uses the record's own time, which also admits early snapshots from a later export."""
        for o in self.observations:
            if (o.captured_at if basis == "file" else o.observed_at) <= audit_at:
                yield o
