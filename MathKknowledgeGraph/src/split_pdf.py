"""Copy PDFs into a staging folder, splitting big or long ones into parts.

Usage:  python split_pdfs.py SOURCE_FOLDER STAGING_FOLDER
Needs:  python -m pip install pypdf cryptography
Originals are never changed. Safe to re-run: finished files are skipped.
"""
import io
import json
import logging
import shutil
import sys
from pathlib import Path

from pypdf import PdfReader, PdfWriter

MIN_BYTES = 100 * 1024            # ignore PDFs smaller than this
MAX_BYTES = 15 * 1000 * 1000      # a little under the 16 MB Basic-tier limit
MAX_CHARS = 60_000                # extracted text per part, to avoid truncation
EXCLUDE_TOP = {"random documents"}  # top-level folders to leave out

logging.getLogger("pypdf").setLevel(logging.ERROR)


def render(reader, start, end):
    writer = PdfWriter()
    for i in range(start, end):
        writer.add_page(reader.pages[i])
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def page_ranges(lengths):
    """Group consecutive pages so each group stays within MAX_CHARS."""
    start, total = 0, 0
    for i, length in enumerate(lengths):
        if i > start and total + length > MAX_CHARS:
            yield start, i
            start, total = i, 0
        total += length
    if len(lengths) > start:
        yield start, len(lengths)


def fit(reader, start, end):
    """Yield PDF bytes for a page range, halving it until under MAX_BYTES."""
    data = render(reader, start, end)
    if len(data) <= MAX_BYTES:
        yield data
    elif end - start > 1:
        middle = (start + end) // 2
        yield from fit(reader, start, middle)
        yield from fit(reader, middle, end)
    else:
        raise ValueError(f"page {start + 1} alone is over the size limit")


def process(source, target):
    """Write target (or its parts) and return the paths written."""
    reader = PdfReader(source)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("password protected")
    lengths = [len(page.extract_text() or "") for page in reader.pages]
    target.parent.mkdir(parents=True, exist_ok=True)

    if source.stat().st_size <= MAX_BYTES and sum(lengths) <= MAX_CHARS:
        shutil.copy2(source, target)
        return [target]

    written = []
    for start, end in page_ranges(lengths):
        for data in fit(reader, start, end):
            part = target.with_name(f"{target.stem}__part{len(written) + 1:03d}.pdf")
            part.write_bytes(data)
            written.append(part)
    if not sum(lengths):
        print(f"  NOTE no text found (scanned?): {source.name}")
    return written


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.stdout.reconfigure(errors="replace")  # Greek names on Windows consoles
    source_root = Path(sys.argv[1]).resolve()
    staging = Path(sys.argv[2]).resolve()
    if not source_root.is_dir():
        sys.exit(f"Source folder not found: {source_root}")
    if staging == source_root or source_root in staging.parents:
        sys.exit("The staging folder must be outside the source folder.")
    staging.mkdir(parents=True, exist_ok=True)

    state_file = staging / "split_state.json"
    state = json.loads(state_file.read_text("utf-8")) if state_file.exists() else {}
    failed = []

    for source in sorted(source_root.rglob("*")):
        relative = source.relative_to(source_root)
        if not source.is_file() or source.suffix.lower() != ".pdf":
            continue
        if relative.parts[0].lower() in EXCLUDE_TOP or source.stat().st_size < MIN_BYTES:
            continue

        key = relative.as_posix()
        stamp = [source.stat().st_size, source.stat().st_mtime_ns]
        old = state.get(key)
        if old and old["stamp"] == stamp and all((staging / p).exists() for p in old["parts"]):
            continue

        print(f"Processing {key}", flush=True)
        try:
            for path in (old or {}).get("parts", []):
                (staging / path).unlink(missing_ok=True)
            written = process(source, staging / relative.with_suffix(".pdf"))
            state[key] = {"stamp": stamp, "parts": [p.relative_to(staging).as_posix() for p in written]}
            state_file.write_text(json.dumps(state), "utf-8")
            print(f"  {len(written)} file(s)")
        except Exception as error:  # one bad PDF must not stop the rest
            failed.append(f"{key}: {error}")
            print(f"  FAILED: {error}")

    print(f"\nDone. {len(failed)} failed.")
    for line in failed:
        print("  " + line)


if __name__ == "__main__":
    main()