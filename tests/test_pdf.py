"""Generated PDFs only. Never open external or private documents."""

import json
import subprocess
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from launch import application
from public_ingest import _pdf_rows, source_files
from zhangheng import pdf


def make_pdf(*pages):
    """Use a built-in CID font so the test doesn't require installed system fonts."""
    pytest.importorskip("pypdf")
    pytest.importorskip("reportlab")
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    buf = BytesIO()
    doc = Canvas(buf, invariant=True)
    for lines in pages:
        doc.setFont("STSong-Light", 12)
        for n, line in enumerate(lines):
            if line is None:
                # An image without a searchable text layer.
                from PIL import Image

                doc.drawInlineImage(Image.new("RGB", (16, 16), "black"), 20, 20)
            else:
                doc.drawString(30, 720 - n * 24, line)
        doc.showPage()
    doc.save()
    return buf.getvalue()


def test_source_files_detect_pdf_without_importing_parser(tmp_path):
    good = tmp_path / "公告.PDF"
    good.touch()
    (tmp_path / ".备份.pdf").touch()
    assert source_files(tmp_path) == [good]


def test_cross_page_provision_references_and_exports(tmp_path):
    doc = tmp_path / "交流支出管理细则.pdf"
    doc.write_bytes(
        make_pdf(
            ["第一章 适用条件", "第一条 限额为100元。"], ["仅备案时有效。", "第二条 其他说明。"]
        )
    )
    with application(source=doc, temporary=True) as srv:
        assert srv.catalog[0]["group"] == "本地 PDF"
        opened = srv.agent.ask(doc.stem)
        answer = srv.agent.ask("第一条原文", session_id=opened["session_id"])
        assert answer["status"] == "answered" and answer["model_calls"] == 0
        citations = answer["citations"]
        assert [d["text"] for d in citations] == ["第一条 限额为100元。", "仅备案时有效。"]
        assert [d["locator"] for d in citations] == ["第2行（PDF 第1页）", "第3行（PDF 第2页）"]
        evidence = answer["context"]["evidence"]
        assert [(e["pdf_page"], e["pdf_line"]) for e in evidence] == [(1, 2), (2, 1)]
        assert evidence[1]["links"]["path"] == [1, 2]
        assert evidence[1]["span"] == [0, len("仅备案时有效。")]
        srv.notes.add(citations[1]["id"])
        with ZipFile(BytesIO(srv.notes.export("docx"))) as archive:
            assert citations[1]["locator"] in archive.read("word/document.xml").decode()


def test_no_text_or_mixed_scan_is_rejected_as_a_whole():
    for pages in [([None],), (["第一条 可读文字。"], [None, "第 2 页"])]:
        with pytest.raises(ValueError, match="OCR"):
            pdf.extract_pages(make_pdf(*pages))


def test_encrypted_and_blank_documents_are_rejected():
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=400, height=400)
    for encrypted in (False, True):
        if encrypted:
            writer.encrypt("fake-example")
        stream = BytesIO()
        writer.write(stream)
        with pytest.raises(ValueError, match="加密" if encrypted else "无可读正文"):
            pdf.extract_pages(stream.getvalue())


def test_malformed_and_large_input_rejected_before_subprocess(monkeypatch):
    with patch.object(subprocess, "run") as run:
        monkeypatch.setattr(pdf, "MAX_INPUT", 32)
        for payload in (b"not a PDF", b"%PDF-1.3", b"%PDF-1.3\n" + b"x" * 32 + b"%%EOF"):
            with pytest.raises(ValueError, match="异常"):
                pdf.extract_pages(payload)
        run.assert_not_called()


def test_invalid_data_inside_pdf_envelope():
    pytest.importorskip("pypdf")
    with pytest.raises(ValueError, match="PDF"):
        pdf.extract_pages(b"%PDF-1.4\nnot-a-real-page\n%%EOF")


def test_timeout_and_worker_environment(monkeypatch):
    monkeypatch.setenv("ZHIPU_API_KEY", "fake-example")
    with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 1)) as run:
        with pytest.raises(ValueError, match="超时"):
            pdf.extract_pages(b"%PDF-1.4\n%%EOF")
        assert run.call_args.kwargs["timeout"] == pdf.TIMEOUT
        assert "ZHIPU_API_KEY" not in run.call_args.kwargs["env"]


def test_normalized_offsets_and_long_line_splits():
    full = "甲" * 600
    pages = ["", "第二条  " + full + "\n第2页"]
    completed = subprocess.CompletedProcess(
        "worker", 0, stdout=json.dumps({"pages": pages}).encode()
    )
    with patch.object(subprocess, "run", return_value=completed):
        rows = _pdf_rows(b"%PDF-1.4\n%%EOF")
    assert [row["line"] for row in rows] == [1, 2, 3]
    assert [(row["pdf_page"], row["pdf_line"]) for row in rows] == [(2, 1), (2, 1), (2, 2)]
    assert [row["start"] for row in rows] == [0, 530, 0]
    for row in rows[:2]:
        assert ("第二条 " + full)[row["start"] : row["end"]] == row["text"]


def test_stream_budget(monkeypatch):
    raw = make_pdf(["第一条 该文件应在解析前触发单页内容流限制。"])
    monkeypatch.setattr(pdf, "MAX_PAGE_BYTES", 3)
    with pytest.raises(ValueError, match="内容流超限"):
        pdf._extract(raw)


def test_pdf_page_coordinates_survive_cache_and_update(tmp_path):
    from public_ingest import library

    directory = tmp_path / "documents"
    directory.mkdir()
    pdf_path = directory / "研讨办法.pdf"
    pdf_path.write_bytes(make_pdf(["第一条 本章适用本院成员。"], ["第二条 办理期为三日。"]))
    (directory / "其他文件.txt").write_text("第一条 应当提出申请。", encoding="utf8")
    cache = tmp_path / "cache"

    def index(name, folder=cache):
        return library(tmp_path / (name + ".sqlite3"), directory, cache_dir=folder)[1]

    initial = index("initial")
    with patch("public_ingest._pdf_rows", side_effect=AssertionError("parsed cached PDF")):
        warm = index("warm")
    assert warm.cache_stats["snapshot_hit"]
    assert initial.docs == warm.docs and initial.meta == warm.meta
    pdf_path.write_bytes(make_pdf(["第一条 本章适用本院成员。"], ["第二条 办理期为七日。"]))
    changed = index("partial")
    clean = index("plain", None)
    assert changed.cache_stats["documents_reused"] == 1
    assert changed.docs == clean.docs and changed.meta == clean.meta
    rows = [v for v in changed.meta.values() if "七日" in v["text"]]
    assert len(rows) == 1 and rows[0]["pdf_page"] == 2
