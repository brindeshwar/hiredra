"""The PDF copy of a Word file, and its page count.

The .docx is the document of record; the PDF is what a form upload wants. Conversion needs a program that can lay
out a Word file, and it uses the first one this machine has:

1. LibreOffice (``soffice``), free and available on every platform;
2. Microsoft Word, on Windows, driven through its own automation interface.

Starting Word takes about 7 seconds, a conversion about 0.3: inside ``with word_kept_open():`` one Word does them all.

With neither, ``to_pdf`` raises ``PdfUnavailable``: the .docx is still written, and the packet is marked as having
no PDF. ``page_count`` reads the PDF with pypdf, which is what the page-fit step measures.
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path

from pypdf import PdfReader

_SOFFICE_PATHS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/usr/bin/soffice",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
)
#: Word's own "export as PDF" (17 = wdExportFormatPDF), opened read-only and never shown. One "source|target" a line
#: (no Windows path holds a "|"), one answer a line. When the lines end, also because this process died, Word quits.
_WORD_LOOP = (
    "$ErrorActionPreference = 'Stop'; $in = New-Object IO.StreamReader([Console]::OpenStandardInput(), [Text.Encoding]::UTF8); "
    "$w = New-Object -ComObject Word.Application; "
    "try { $w.Visible = $false; $w.DisplayAlerts = 0; while ($null -ne ($line = $in.ReadLine())) { "
    "$src, $dst = $line.Split('|'); try { $d = $w.Documents.Open($src, $false, $true); "
    "try { $d.ExportAsFixedFormat($dst, 17) } finally { $d.Close($false) }; [Console]::WriteLine('ok') } "
    "catch { [Console]::WriteLine('error ' + ($_.Exception.Message -replace '\\s+', ' ')) } } } finally { $w.Quit() }"
)


class PdfUnavailable(RuntimeError):
    """No program on this machine can turn a Word file into a PDF, or the conversion failed."""


class _Word:
    """One hidden Word, driven through a PowerShell that reads what to convert from its input."""

    def __init__(self) -> None:
        self._answers: queue.Queue[str] = queue.Queue()
        self._ps = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", _WORD_LOOP],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
        )  # fmt: skip
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        assert self._ps.stdout is not None
        said = ""
        for line in self._ps.stdout:
            if not line.strip():
                continue
            said = line.strip()
            if said == "ok" or said.startswith("error "):
                self._answers.put(said)
        self._answers.put(f"error Word stopped: {said}")

    def convert(self, src: Path, dst: Path, timeout: int) -> None:
        """Raises ``OSError`` with Word's own words, or ``TimeoutExpired``."""
        assert self._ps.stdin is not None
        self._ps.stdin.write(f"{src}|{dst}\n")
        self._ps.stdin.flush()
        try:
            answer = self._answers.get(timeout=timeout)
        except queue.Empty:
            self._ps.kill()
            raise subprocess.TimeoutExpired("Word", timeout) from None
        if answer != "ok":
            raise OSError(answer.removeprefix("error "))

    @property
    def alive(self) -> bool:
        return self._ps.poll() is None

    def close(self) -> None:
        """Ends the input: Word quits by itself."""
        try:
            self._ps.communicate(timeout=30)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            self._ps.kill()


_keep = False  # inside ``word_kept_open``
_word: _Word | None = None


@contextmanager
def word_kept_open() -> Iterator[None]:
    """Every conversion inside uses one Word, started at the first of them and closed at the end."""
    global _keep
    _keep = True
    try:
        yield
    finally:
        _keep = False
        _close_word()


def _close_word() -> None:
    global _word
    if _word is not None:
        _word.close()
        _word = None


def _word_to_pdf(src: Path, dst: Path, timeout: int) -> None:
    global _word
    if _word is None or not _word.alive:
        _word = _Word()
    try:
        _word.convert(src, dst, timeout)
    finally:
        if not _keep:
            _close_word()


def _soffice() -> str | None:
    return shutil.which("soffice") or next((p for p in _SOFFICE_PATHS if Path(p).exists()), None)


@cache
def converter() -> str | None:
    """Which converter this machine has: ``libreoffice``, ``word`` or None."""
    if _soffice():
        return "libreoffice"
    if sys.platform == "win32" and shutil.which("powershell"):
        probe = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[bool](Get-ItemProperty 'HKLM:\\SOFTWARE\\Classes\\Word.Application' -ErrorAction SilentlyContinue)"],
            capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        if probe.stdout.strip().lower() == "true":
            return "word"
    return None


def to_pdf(docx_path: Path | str, pdf_path: Path | str | None = None, *, timeout: int = 180) -> Path:
    """Convert ``docx_path`` to a PDF beside it (or at ``pdf_path``)."""
    src = Path(docx_path).resolve()
    dst = Path(pdf_path).resolve() if pdf_path else src.with_suffix(".pdf")
    which = converter()
    if which is None:
        raise PdfUnavailable("no LibreOffice or Microsoft Word on this machine: the .docx is kept, no PDF is made")
    try:
        if which == "libreoffice":
            subprocess.run(
                [_soffice(), "--headless", "--convert-to", "pdf", "--outdir", str(dst.parent), str(src)],
                check=True, capture_output=True, timeout=timeout,
            )  # fmt: skip
            made = dst.parent / (src.stem + ".pdf")
            if made != dst:
                made.replace(dst)
        else:
            _word_to_pdf(src, dst, timeout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
        detail = getattr(exc, "stderr", b"") or b""
        raise PdfUnavailable(
            f"{which} could not convert {src.name}: {detail.decode(errors='replace')[:300] or exc}"
        ) from exc
    if not dst.exists():
        raise PdfUnavailable(f"{which} reported success but wrote no PDF for {src.name}")
    return dst


def page_count(pdf_path: Path | str) -> int:
    return len(PdfReader(str(pdf_path)).pages)
