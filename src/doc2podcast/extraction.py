"""Bounded PDF extraction with page provenance and conservative layout heuristics."""

from __future__ import annotations

import hashlib
import re
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path

import pymupdf

from doc2podcast.errors import InputError
from doc2podcast.models import Paper, SourceChunk, normalize


@dataclass(frozen=True)
class ExtractionLimits:
    max_bytes: int = 20 * 1024 * 1024
    max_pages: int = 100
    max_characters: int = 300000
    chunk_characters: int = 5000
    max_chunks: int = 80

    def __post_init__(self) -> None:
        if any(v < 1 for v in asdict(self).values()) or self.chunk_characters < 100:
            raise ValueError("Extraction limits must be positive; chunk size must be at least 100.")


def read_pdf(path: Path, limits: ExtractionLimits) -> bytes:
    try:
        with path.open("rb") as stream:
            data = stream.read(limits.max_bytes + 1)
    except OSError:
        raise InputError("Cannot read input PDF. Check the path and file permissions.") from None
    if len(data) > limits.max_bytes:
        raise InputError(f"PDF exceeds the {limits.max_bytes // (1024 * 1024)} MiB limit.")
    if b"%PDF-" not in data[:1024]:
        raise InputError("Input is not a PDF (missing PDF header).")
    return data


def _heading(text: str, font_size: float, body_size: float) -> str | None:
    title = (
        re.sub(r"^(?:(?:\d+(?:\.\d+)*|[IVXLCDM]+)[.)]?\s+)", "", text, flags=re.IGNORECASE)
        .strip()
        .rstrip(":")
    )
    known = {
        "abstract",
        "introduction",
        "background",
        "related work",
        "literature review",
        "methods",
        "methodology",
        "materials and methods",
        "results",
        "discussion",
        "results and discussion",
        "conclusion",
        "conclusions",
        "limitations",
        "future work",
        "acknowledgments",
        "acknowledgements",
        "references",
        "bibliography",
        "citations",
        "references and notes",
    }
    if title.casefold() in known:
        return title
    numbered = title != text.rstrip(":")
    short = len(title.split()) <= 10 and len(title) <= 100 and not title.endswith((".", "?", "!"))
    if short and (numbered or font_size > body_size + 1):
        return title
    return None


def _lines(page: pymupdf.Page) -> tuple[list[tuple[str, float]], bool]:
    """Read ordinary one/two-column text blocks, honoring full-width separators.

    This is a heuristic, not a scientific table/equation parser. Keep that limitation
    visible in the extracted paper and in exported transcript warnings.
    """
    blocks = []
    for block in page.get_text("dict", sort=True)["blocks"]:
        if block["type"] != 0:
            continue
        lines = []
        for line in block["lines"]:
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            if text:
                lines.append((text, max(s["size"] for s in spans)))
        if lines:
            blocks.append((block["bbox"], lines))
    middle = page.rect.width / 2
    left = [b for b in blocks if b[0][2] < middle + 8]
    right = [b for b in blocks if b[0][0] > middle - 8]
    columns = (
        sum(len(t) for b in left for t, _ in b[1]) > 80
        and sum(len(t) for b in right for t, _ in b[1]) > 80
        and bool(left and right)
        and max(b[0][2] for b in left) + 12 < min(b[0][0] for b in right)
    )
    if not columns:
        return [
            line for b in sorted(blocks, key=lambda b: (b[0][1], b[0][0])) for line in b[1]
        ], False
    wide = [b for b in blocks if b not in left and b not in right]
    remaining = left + right
    ordered = []
    for separator in sorted(wide, key=lambda b: b[0][1]):
        before = [b for b in remaining if b[0][1] < separator[0][1]]
        for group in (left, right):
            ordered.extend(sorted([b for b in before if b in group], key=lambda b: b[0][1]))
        remaining = [b for b in remaining if b not in before]
        ordered.append(separator)
    for group in (left, right):
        ordered.extend(sorted([b for b in remaining if b in group], key=lambda b: b[0][1]))
    return [line for b in ordered for line in b[1]], True


def _split(text: str, size: int) -> list[str]:
    parts = []
    text = text.strip()
    while text:
        end = len(text)
        if end > size:
            end = text.rfind(" ", size // 2, size + 1)
            if end == -1:
                end = size
        parts.append(text[:end].strip())
        text = text[end:].strip()
    return parts


def extract_pdf(path: Path, limits: ExtractionLimits | None = None) -> Paper:
    limits = limits or ExtractionLimits()
    data = read_pdf(path, limits)
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except (RuntimeError, ValueError):
        raise InputError("PDF is corrupt or unsupported; export a fresh PDF and retry.") from None
    with document:
        if document.needs_pass:
            raise InputError("Password-protected PDFs are unsupported. Supply an unlocked copy.")
        if document.page_count > limits.max_pages:
            raise InputError(f"PDF exceeds the {limits.max_pages}-page limit.")
        chunks: list[SourceChunk] = []
        warnings = [
            "Extraction preserves page links, but complex tables, equations "
            "and layout need review.",
        ]
        section = "Preamble"
        stopped = False
        total = 0
        for number, page in enumerate(document, 1):
            lines, columns = _lines(page)
            if columns:
                warnings.append(f"Page {number}: applied a two-column reading-order heuristic.")
            text = normalize(" ".join(t for t, _ in lines))
            if not text:
                if page.get_images():
                    raise InputError(f"Page {number} has no extractable text. OCR is required.")
                warnings.append(f"Page {number} is blank and was skipped.")
                continue
            # Reject near-full-page scans with a small amount of overlaid text.
            image_coverage = sum(
                rect.get_area()
                for info in page.get_images()
                for rect in page.get_image_rects(info[0])
            ) / max(page.rect.get_area(), 1)
            if image_coverage > 0.7 and len(text) < 80:
                raise InputError(f"Page {number} appears scanned. OCR is required.")
            total += len(text)
            if total > limits.max_characters:
                raise InputError("Extracted text exceeds the configured character limit.")
            body_size = statistics.median(size for _, size in lines)
            buffer: list[str] = []

            def flush(current_section: str, buffer=buffer, number=number) -> None:
                for part in _split("\n".join(buffer), limits.chunk_characters):
                    chunks.append(
                        SourceChunk(
                            id=f"src_{len(chunks) + 1:04}",
                            section=current_section,
                            page=number,
                            text=part,
                        )
                    )
                    if len(chunks) > limits.max_chunks:
                        raise InputError("Paper needs too many chunks; reduce the input document.")
                buffer.clear()

            for text, size in lines:
                heading = _heading(text, size, body_size)
                if heading:
                    flush(section)
                    if heading.casefold() in {
                        "references",
                        "bibliography",
                        "citations",
                        "references and notes",
                    }:
                        stopped = True
                        warnings.append("References and subsequent material were excluded.")
                        break
                    section = heading
                else:
                    buffer.append(text)
            flush(section)
            if stopped:
                break
        if not chunks:
            raise InputError(
                "No research text was extracted. Supply a text-based paper or run OCR."
            )
        return Paper(
            filename=path.name,
            sha256=hashlib.sha256(data).hexdigest(),
            page_count=document.page_count,
            chunks=chunks,
            warnings=warnings,
        )
