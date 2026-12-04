"""Offline OCR with Tesseract (English and Spanish), run asynchronously so the UI stays responsive."""

import io
import re
import shutil
import subprocess
from typing import Callable

import cairo
import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

PREFERRED_LANGUAGES = ("eng", "spa")
OCR_TIMEOUT_MS = 30_000

_cached_langs: str | None = None


class OcrError(Exception):
    pass


def installed_languages() -> set[str]:
    if shutil.which("tesseract") is None:
        raise OcrError("Tesseract is not installed. Run the dshot installer again, or install "
                       "'tesseract' with your package manager.")
    out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=15)
    # First line is a header ("List of available languages ...").
    return {line.strip() for line in out.stdout.splitlines()[1:] if line.strip()}


def ocr_languages() -> str:
    # The installed set does not change while dshot runs, so look it up once and reuse it.
    global _cached_langs
    if _cached_langs is not None:
        return _cached_langs
    langs = [lang for lang in PREFERRED_LANGUAGES if lang in installed_languages()]
    if not langs:
        raise OcrError("No English or Spanish OCR data found. Install tesseract-data-eng/-spa "
                       "(Arch, CachyOS) or tesseract-ocr-eng/-spa (Mint, Ubuntu).")
    _cached_langs = "+".join(langs)
    return _cached_langs


def prepare(image: cairo.ImageSurface) -> bytes:
    """PNG bytes for Tesseract; small captures are upscaled, which noticeably improves accuracy."""
    if image.get_height() < 400:
        factor = 2 if image.get_height() >= 100 else 3
        scaled = cairo.ImageSurface(cairo.FORMAT_RGB24, image.get_width() * factor, image.get_height() * factor)
        cr = cairo.Context(scaled)
        cr.scale(factor, factor)
        cr.set_source_surface(image, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BEST)
        cr.paint()
        image = scaled
    buffer = io.BytesIO()
    image.write_to_png(buffer)
    return buffer.getvalue()


def clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\f", "").splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


class OcrJob:
    """Runs `tesseract stdin stdout` in the background; calls on_done(text) or on_failed(message)."""

    def __init__(self, image: cairo.ImageSurface, on_done: Callable[[str], None],
                 on_failed: Callable[[str], None]):
        self._image = image
        self._on_done = on_done
        self._on_failed = on_failed
        self._process: Gio.Subprocess | None = None
        self._cancellable = Gio.Cancellable()
        self._timeout_id = 0
        self._cancelled = False

    def start(self) -> None:
        try:
            langs = ocr_languages()
            self._process = Gio.Subprocess.new(
                ["tesseract", "stdin", "stdout", "-l", langs, "--psm", "3"],
                Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        except (OcrError, OSError, subprocess.SubprocessError) as exc:
            GLib.idle_add(self._fail, str(exc))
            return
        except GLib.Error as exc:
            GLib.idle_add(self._fail, f"Could not start Tesseract: {exc.message}")
            return
        self._timeout_id = GLib.timeout_add(OCR_TIMEOUT_MS, self._on_timeout)
        self._process.communicate_async(GLib.Bytes.new(prepare(self._image)), self._cancellable, self._on_finished)

    def cancel(self) -> None:
        """Stop a running recognition (e.g. the user closed the capture); reports nothing."""
        self._cancelled = True
        self._stop_timer()
        self._cancellable.cancel()
        if self._process is not None:
            self._process.force_exit()

    def _stop_timer(self) -> None:
        if self._timeout_id:
            GLib.source_remove(self._timeout_id)
            self._timeout_id = 0

    def _fail(self, message: str) -> bool:
        if not self._cancelled:
            self._on_failed(message)
        return False

    def _on_timeout(self) -> bool:
        self._timeout_id = 0
        if not self._cancelled:
            self.cancel()
            self._on_failed("Tesseract timed out.")
        return False

    def _on_finished(self, process: Gio.Subprocess, result) -> None:
        self._stop_timer()
        if self._cancelled:
            return
        try:
            _, out, err = process.communicate_finish(result)
        except GLib.Error as exc:
            self._on_failed(f"Tesseract failed: {exc.message}")
            return
        if not process.get_if_exited():
            self._on_failed("Tesseract crashed.")
            return
        if process.get_exit_status() != 0:
            message = bytes(err.get_data() or b"").decode(errors="replace").strip() if err else ""
            self._on_failed(f"Tesseract failed: {message or process.get_exit_status()}")
            return
        text = bytes(out.get_data() or b"").decode(errors="replace") if out else ""
        self._on_done(clean(text))
