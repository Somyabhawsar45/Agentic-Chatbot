"""A PDF keeps indexing on its own thread, and a question sent meanwhile waits for it."""
import threading

from src.langgraphagenticai.ui.streamlitui import pdf_upload


def test_question_waits_for_pdf_still_being_read(monkeypatch):
    release = threading.Event()
    calls = []

    def slow_index(data, cid, filename):
        calls.append(filename)
        release.wait(5)
        return 7, []

    monkeypatch.setattr(pdf_upload, "_index_bytes", slow_index)
    future = pdf_upload._start(b"%PDF", 991, "report.pdf")
    assert pdf_upload.indexing_in_progress(991) == "report.pdf"
    # the same file sent again joins the running job instead of indexing twice
    assert pdf_upload._start(b"%PDF", 991, "report.pdf") is future

    threading.Timer(0.2, release.set).start()
    assert pdf_upload.wait_for_pdf(991) is True
    assert calls == ["report.pdf"]
    assert pdf_upload.indexing_in_progress(991) is None


def test_nothing_running_means_no_wait():
    assert pdf_upload.indexing_in_progress(None) is None
    assert pdf_upload.wait_for_pdf(424242) is False


def test_failed_indexing_reports_false(monkeypatch):
    def broken(data, cid, filename):
        raise ValueError("No readable text found in this PDF.")

    monkeypatch.setattr(pdf_upload, "_index_bytes", broken)
    future = pdf_upload._start(b"%PDF", 992, "blank.pdf")
    try:
        future.result()
    except ValueError:
        pass
    # finished jobs are forgotten, so a later question is told to attach a PDF again
    assert pdf_upload.indexing_in_progress(992) is None
