from dataclasses import replace

import pymupdf
import pytest

from doc2podcast.errors import InputError
from doc2podcast.extraction import ExtractionLimits, extract_pdf


@pytest.mark.parametrize(
    "heading",
    [
        "References",
        "1. References",
        "IV. REFERENCES",
        "2 Bibliography",
        "Citations",
        "References and Notes",
    ],
)
def test_reference_boundaries(pdf_factory, heading):
    path = pdf_factory(
        [
            "Introduction\nA substantial paragraph of scientific context appears here.\n"
            f"{heading}\nThis citation must not reach the extracted research text."
        ]
    )
    paper = extract_pdf(path)
    assert "scientific context" in " ".join(c.text for c in paper.chunks)
    assert "citation must not" not in " ".join(c.text for c in paper.chunks)


def test_preamble_title_case_and_duplicate_headings(pdf_factory):
    paper = extract_pdf(
        pdf_factory(
            [
                "Opening context should be retained before any heading.\nIntroduction\n"
                "The earlier introduction contains useful information.\nIntroduction\n"
                "The later introduction should not overwrite earlier information.",
            ]
        )
    )
    assert paper.chunks[0].section == "Preamble"
    assert "Opening context" in paper.chunks[0].text
    introductions = [c for c in paper.chunks if c.section == "Introduction"]
    assert len(introductions) == 2
    assert "earlier introduction" in introductions[0].text
    assert "later introduction" in introductions[1].text
    assert len({c.id for c in paper.chunks}) == len(paper.chunks)


def test_unstructured_paper_falls_back_to_body(pdf_factory):
    paper = extract_pdf(
        pdf_factory(
            [
                "This paragraph has no headings but contains important findings. "
                "It must remain available for summarization."
            ]
        )
    )
    assert len(paper.chunks) == 1
    assert "important findings" in paper.chunks[0].text


def test_page_provenance_and_bounded_chunks(pdf_factory):
    text = "This is source evidence with a bounded and recoverable reading order. " * 50
    paper = extract_pdf(
        pdf_factory([text, text]), replace(ExtractionLimits(), chunk_characters=200)
    )
    assert {c.page for c in paper.chunks} == {1, 2}
    assert all(len(c.text) <= 200 for c in paper.chunks)
    for page in (1, 2):
        assert " ".join(c.text for c in paper.chunks if c.page == page).split() == text.split()


def test_common_two_column_order(tmp_path):
    path = tmp_path / "columns.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        left = "LEFT_COLUMN " + "A complete left column is read before the right column. " * 8
        right = (
            "RIGHT_COLUMN "
            + "A complete right column follows the left column in this fixture. " * 8
        )
        assert page.insert_textbox(pymupdf.Rect(40, 90, 275, 740), left, fontsize=11) > 0
        assert page.insert_textbox(pymupdf.Rect(325, 90, 555, 740), right, fontsize=11) > 0
        document.save(path)
    paper = extract_pdf(path)
    combined = " ".join(c.text for c in paper.chunks)
    assert combined.index("LEFT_COLUMN") < combined.index("RIGHT_COLUMN")
    assert combined.split() == (left + " " + right).split()
    assert any("two-column" in warning for warning in paper.warnings)


def test_corrupt_non_pdf_and_encrypted_inputs(tmp_path, pdf_factory):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a PDF")
    with pytest.raises(InputError, match="header"):
        extract_pdf(path)
    path.write_bytes(b"%PDF-1.7\ncorrupt body")
    with pytest.raises(InputError, match="corrupt"):
        extract_pdf(path)
    source = pdf_factory(["This is a locked research paper with enough text to summarize."])
    encrypted = tmp_path / "encrypted.pdf"
    with pymupdf.open(source) as doc:
        doc.save(
            encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="password", owner_pw="owner"
        )
    with pytest.raises(InputError, match="Password"):
        extract_pdf(encrypted)


def test_empty_and_scanned_documents(pdf_factory, tmp_path):
    with pytest.raises(InputError, match="No research text"):
        extract_pdf(pdf_factory([""]))
    scanned = tmp_path / "scan.pdf"
    with pymupdf.open() as document:
        page = document.new_page()
        image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 64, 64))
        image.clear_with(255)
        page.insert_image(page.rect, pixmap=image)
        document.save(scanned)
    with pytest.raises(InputError, match="OCR"):
        extract_pdf(scanned)


def test_partial_scan_is_rejected_not_silently_skipped(pdf_factory, tmp_path):
    source = pdf_factory(["A selectable first page must not hide a later scanned page."])
    mixed = tmp_path / "mixed.pdf"
    with pymupdf.open(source) as document:
        page = document.new_page()
        image = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 32, 32))
        image.clear_with(255)
        page.insert_image(page.rect, pixmap=image)
        document.save(mixed)
    with pytest.raises(InputError, match="Page 2.*OCR"):
        extract_pdf(mixed)


@pytest.mark.parametrize(
    "change,expected",
    [
        ({"max_bytes": 100}, "MiB"),
        ({"max_pages": 1}, "page"),
        ({"max_characters": 10}, "character"),
        ({"max_chunks": 1, "chunk_characters": 100}, "chunks"),
    ],
)
def test_resource_limits(research_pdf, change, expected):
    with pytest.raises(InputError, match=expected):
        extract_pdf(research_pdf, replace(ExtractionLimits(), **change))
