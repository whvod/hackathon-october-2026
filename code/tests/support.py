"""Helpers for building small synthetic datasets in a temp directory."""
import csv
import shutil
from pathlib import Path

ACTIVITY_HEADER = ["activity_id", "event_time", "event_type", "source_system", "target_system", "resource_id", "reported_result", "details"]
IDENTITY_HEADER = ["user_id", "name", "email", "phone", "email_hash", "updated_at"]
AUDIT_HEADER = ["audit_id", "user_id", "event_time", "field_name", "old_value", "new_value"]


def minimal_pdf(lines: list[str]) -> bytes:
    """A tiny valid one-page PDF whose text layer is `lines`, for exercising the PDF path without fixtures."""
    escaped = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines]
    content = "BT /F1 12 Tf 14 TL 72 720 Td " + " ".join(f"({line}) Tj T*" for line in escaped) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def write_dataset(root: Path, entries, activity_rows=(), identities=(), audit_rows=(), rules_from: Path | None = None, requests=()) -> Path:
    """entries: (file_id, relative path under the dataset, text or bytes, captured_at[, origin]); requests: dicts for deletion_requests.csv."""
    (root / "evidence").mkdir(exist_ok=True)
    with open(root / "evidence_files.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["file_id", "file_path", "origin", "captured_at"])
        for file_id, path, text, captured, *origin in entries:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            if isinstance(text, bytes):
                (root / path).write_bytes(text)
            else:
                (root / path).write_text(text, encoding="utf-8")
            writer.writerow([file_id, path, origin[0] if origin else "test", captured])
    for name, header, rows in (
        ("system_activity.csv", ACTIVITY_HEADER, activity_rows),
        ("user_identities.csv", IDENTITY_HEADER, identities),
        ("user_audit_log.csv", AUDIT_HEADER, audit_rows),
    ):
        with open(root / name, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            writer.writerows(rows)
    if requests:
        with open(root / "deletion_requests.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(requests[0]))
            writer.writeheader()
            writer.writerows(requests)
    if rules_from is not None:
        shutil.copy(rules_from, root / "deletion_rules.csv")
    return root
