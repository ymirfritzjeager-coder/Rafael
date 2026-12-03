from __future__ import annotations

import importlib.util
import json
import html
import ctypes
from ctypes import wintypes
import io
import time
import os
import re
import shutil
import sys
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import rafael_mcp

import rafael_oauth
import rafael_panels


ROOT = Path(__file__).resolve().parent
UI_FILE = ROOT / "voice_ui.html"
WHISPER_EXE = ROOT / ".venv-whisper" / "Scripts" / "whisper.exe"
PYTHON_EXE = ROOT / ".venv-whisper" / "Scripts" / "python.exe"
FFMPEG_BIN = next((candidate for candidate in (ROOT / "tools" / "ffmpeg" / "bin", ROOT / "tools" / "FFmpeg" / "ffmpeg-master-latest-win64-gpl-shared" / "bin") if (candidate / "ffmpeg.exe").is_file()), ROOT / "tools" / "ffmpeg" / "bin")
MODEL_DIR = ROOT / "models" / "whisper"
TEMP_DIR = ROOT / ".rafael-temp"
OLLAMA_API = os.environ.get("RAFAEL_OLLAMA_API", "http://127.0.0.1:11434/api").rstrip("/")
DEFAULT_MODEL = os.environ.get("RAFAEL_MODEL", "rafael-qwen3.5:4b")


def configured_port() -> int:
    """8768 es el puerto de RafaelVoz.cmd y del README. Un valor inválido no tumba el arranque."""
    raw = os.environ.get("RAFAEL_PORT", "").strip()
    if not raw:
        return 8768
    try:
        port = int(raw)
    except ValueError:
        return 8768
    if not 1 <= port <= 65535:
        return 8768
    return port


PORT = configured_port()
MAX_AUDIO_BYTES = 100 * 1024 * 1024
MAX_YOUTUBE_SECONDS = 60 * 60
MAX_YOUTUBE_BYTES = 250 * 1024 * 1024
MAX_CHAT_BODY_BYTES = 1_500_000
MAX_CHAT_MESSAGE_CHARS = 250_000
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
ALLOWED_EXTENSIONS = {"webm", "ogg", "wav", "mp3", "m4a", "mp4", "flac", "mpeg", "mpga"}
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
MAX_DOCUMENT_CHARS = 1_000_000
TEXT_DOC_EXTENSIONS = {"txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm", "srt", "vtt"}
IMAGE_DOC_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"}
DOCUMENT_EXTENSIONS = TEXT_DOC_EXTENSIONS | IMAGE_DOC_EXTENSIONS | {"pdf", "docx"}
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{host}" for host in ALLOWED_HOSTS}


_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", _ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def _send_unicode_text(user32, text: str) -> None:
    encoded = text.encode("utf-16-le")
    units = [int.from_bytes(encoded[i:i + 2], "little") for i in range(0, len(encoded), 2)]
    inputs = []
    for code in units:
        inputs.append(_INPUT(type=1, union=_INPUTUNION(ki=_KEYBDINPUT(0, code, 0x0004, 0, 0))))
        inputs.append(_INPUT(type=1, union=_INPUTUNION(ki=_KEYBDINPUT(0, code, 0x0004 | 0x0002, 0, 0))))
    batch = (_INPUT * len(inputs))(*inputs)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    if user32.SendInput(len(inputs), batch, ctypes.sizeof(_INPUT)) != len(inputs):
        raise RuntimeError("Windows no pudo escribir todo el texto seleccionado.")

@contextmanager
def _hide_rafael_window():
    """Muestra brevemente la ventana que estaba detrás de Rafael para enviarle una acción aprobada."""
    if os.name != "nt":
        raise RuntimeError("El control de pantalla solo está disponible en Windows.")
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    window = user32.GetForegroundWindow()
    if not window:
        raise RuntimeError("No se encontró la ventana de Rafael.")
    user32.ShowWindow(window, 6)
    time.sleep(0.4)
    try:
        yield user32, window
    finally:
        user32.ShowWindow(window, 9)
        user32.SetForegroundWindow(window)

def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


# Páginas de PDF que se leen con OCR como máximo, y contexto (tokens) que se envía a Ollama.
# RAFAEL_NUM_CTX vacío o 0 = no se envía y Ollama usa el suyo.
OCR_MAX_PAGES = env_int("RAFAEL_OCR_MAX_PAGES", 30)
NUM_CTX = env_int("RAFAEL_NUM_CTX", 0)

_desktop_lock = __import__("threading").Lock()
TEMP_DIR.mkdir(exist_ok=True)
MODEL_DIR.mkdir(parents=True, exist_ok=True)


# Bypass system proxies for local services.
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def local_urlopen(url_or_request, timeout: float):
    return _LOCAL_OPENER.open(url_or_request, timeout=timeout)


def ollama_models() -> list[str]:
    with local_urlopen(f"{OLLAMA_API}/tags", timeout=5) as response:
        data = json.loads(response.read().decode("utf-8"))
    return [model["name"] for model in data.get("models", []) if model.get("name")]


def validate_youtube_url(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ValueError("Pega un enlace válido de YouTube.")
    parsed = urlsplit(value.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"https", "http"} or host not in YOUTUBE_HOSTS or parsed.username or parsed.password or parsed.port not in {None, 80, 443}:
        raise ValueError("Usa un enlace público de youtube.com o youtu.be.")
    video_id = re.compile(r"^[A-Za-z0-9_-]{11}$")
    if host == "youtu.be":
        if not video_id.fullmatch(parsed.path.strip("/")):
            raise ValueError("El enlace de YouTube no contiene un vídeo.")
        return value.strip()
    if parsed.path == "/watch":
        ids = parse_qs(parsed.query).get("v") or []
        if not ids or not video_id.fullmatch(ids[0]):
            raise ValueError("El enlace de YouTube no contiene un vídeo.")
        return value.strip()
    if re.fullmatch(r"/(?:shorts|embed|live)/[A-Za-z0-9_-]{11}/?", parsed.path):
        return value.strip()
    raise ValueError("El enlace no parece apuntar a un vídeo de YouTube.")


def remove_prefix_overlap(previous: str, current: str, max_words: int = 16) -> str:
    previous_words = list(re.finditer(r"[\w]+(?:['’][\w]+)*", previous, flags=re.UNICODE))
    current_words = list(re.finditer(r"[\w]+(?:['’][\w]+)*", current, flags=re.UNICODE))
    if len(current_words) < 3:
        return current
    previous_tokens = [m.group().casefold() for m in previous_words]
    current_tokens = [m.group().casefold() for m in current_words]
    limit = min(max_words, len(previous_tokens), len(current_tokens))
    for overlap in range(limit, 2, -1):
        if previous_tokens[-overlap:] == current_tokens[:overlap]:
            remainder = current[current_words[overlap - 1].end():]
            return remainder.lstrip(" \t,.;:!?¡¿—–-…")
    return current


def timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def vtt_seconds(value: str) -> float:
    parts = value.split(":")
    if len(parts) == 2:
        parts.insert(0, "0")
    hours, minutes, seconds = parts
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def transcribe_file(audio_path: Path, outdir: Path, env: dict[str, str]) -> str:
    outdir.mkdir(exist_ok=True)
    command = [
        str(PYTHON_EXE), "-m", "whisper", str(audio_path), "--model", "base", "--language", "Spanish", "--device", "cpu",
        "--model_dir", str(MODEL_DIR), "--output_format", "json", "--output_dir", str(outdir),
    ]
    result = subprocess.run(
        command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "Error desconocido")[-1800:]
        raise RuntimeError(detail)
    transcript_file = outdir / f"{audio_path.stem}.json"
    result_data = json.loads(transcript_file.read_text(encoding="utf-8"))
    segments = result_data.get("segments") or []
    if not segments:
        return result_data.get("text", "").strip()
    cues: list[str] = []
    previous_text = ""
    previous_end = -1.0
    for segment in segments:
        segment_text = re.sub(r"\s+", " ", str(segment.get("text", ""))).strip()
        start = float(segment.get("start", 0))
        end = float(segment.get("end", start))
        cleaned = remove_prefix_overlap(previous_text, segment_text) if start <= previous_end + 0.75 else segment_text
        cleaned = re.sub(r"\b(\w+)(?:\s+\1){2,}\b", r"\1", cleaned, flags=re.IGNORECASE)
        if cleaned:
            cues.append(f"[{timestamp(start)}] {cleaned}")
        previous_text = segment_text
        previous_end = end
    return "\n".join(cues).strip()


def parse_vtt(path: Path) -> str:
    content = path.read_text(encoding="utf-8-sig", errors="replace")
    blocks = re.split(r"\n\s*\n", content)
    cues: list[str] = []
    seen: set[tuple[str, str]] = set()
    previous_text = ""
    previous_end = -1.0
    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        timing_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if timing_index is None:
            continue
        start = lines[timing_index].split("-->", 1)[0].strip().split(" ", 1)[0]
        if not re.match(r"^(?:\d{2}:)?\d{2}:\d{2}\.\d{3}$", start):
            continue
        if start.count(":") == 1:
            start = "00:" + start
        end = lines[timing_index].split("-->", 1)[1].strip().split(" ", 1)[0]
        if end.count(":") == 1:
            end = "00:" + end
        text = " ".join(lines[timing_index + 1:])
        text = html.unescape(re.sub(r"<[^>]*>", "", text)).strip()
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"\b(\w+)(?:\s+\1){2,}\b", r"\1", text, flags=re.IGNORECASE)
        if not text or (start, text) in seen:
            continue
        start_seconds = vtt_seconds(start)
        end_seconds = vtt_seconds(end)
        cleaned = remove_prefix_overlap(previous_text, text) if start_seconds <= previous_end + 0.75 else text
        previous_end = end_seconds
        if not cleaned:
            previous_text = text
            continue
        seen.add((start, text))
        cues.append(f"[{start}] {cleaned}")
        previous_text = text
    return "\n".join(cues)


def fetch_youtube_captions(url: str, workdir: Path, env: dict[str, str]) -> tuple[str, str] | None:
    pattern = str(workdir / "captions.%(ext)s")
    command = [
        str(PYTHON_EXE), "-m", "yt_dlp", "--ignore-config", "--no-warnings", "--no-progress",
        "--no-playlist", "--js-runtimes", "node", "--skip-download", "--write-subs",
        "--write-auto-subs", "--sub-langs", "es,es-orig", "--sub-format", "vtt",
        "--output", pattern, url,
    ]
    try:
        subprocess.run(
            command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    preferred = ["captions.es.vtt", "captions.es-orig.vtt", "captions.es-en-US.vtt"]
    candidates = [workdir / name for name in preferred if (workdir / name).is_file()]
    candidates.extend(p for p in sorted(workdir.glob("captions.es*.vtt")) if p not in candidates)
    for caption_file in candidates:
        transcript = parse_vtt(caption_file)
        if transcript:
            return transcript, caption_file.name.removeprefix("captions.").removesuffix(".vtt")
    return None


# --- Documentos -------------------------------------------------------------

class MissingDependency(RuntimeError):
    """Falta un programa o paquete opcional; el mensaje explica cómo instalarlo."""


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


_tesseract_langs: dict[str, set[str]] = {}


def find_tesseract() -> str | None:
    candidates = [os.environ.get("RAFAEL_TESSERACT", ""), shutil.which("tesseract") or "",
                  str(ROOT / "tools" / "Tesseract-OCR" / "tesseract.exe"),
                  r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                  r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def tesseract_languages(exe: str) -> set[str]:
    if exe not in _tesseract_langs:
        result = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, errors="replace", timeout=30,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = (result.stdout + "\n" + result.stderr).splitlines()
        _tesseract_langs[exe] = {line.strip() for line in lines
                                 if line.strip() and not line.startswith("List of") and " " not in line.strip()}
    return _tesseract_langs[exe]


def ocr_available() -> bool:
    return bool(find_tesseract()) or Path(__file__).with_name("rafael_ocr.ps1").is_file()


def pdf_ocr_available() -> bool:
    return ocr_available() and module_available("pypdfium2") and module_available("PIL")


def ocr_image(path: Path) -> tuple[str, list[str]]:
    exe = find_tesseract()
    if not exe:
        return windows_ocr_image(path)
    languages = tesseract_languages(exe)
    used = [lang for lang in ("spa", "eng") if lang in languages]
    if not used:
        raise MissingDependency("Tesseract no tiene instalado el idioma español (spa) ni el inglés (eng).")
    result = subprocess.run([exe, str(path), "stdout", "-l", "+".join(used)], capture_output=True, timeout=300,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-800:] or "Tesseract falló.")
    return result.stdout.decode("utf-8", errors="replace").strip(), used


def windows_ocr_image(path: Path) -> tuple[str, list[str]]:
    """Usa el OCR integrado de Windows cuando Tesseract no está instalado."""
    script = Path(__file__).with_name("rafael_ocr.ps1")
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not script.is_file() or not powershell:
        raise MissingDependency("Falta Tesseract y el OCR de Windows no está disponible.")
    result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise MissingDependency((result.stderr or result.stdout or "OCR de Windows no pudo leer la imagen.").strip()[-800:])
    text = result.stdout.strip()
    if not text:
        raise ValueError("OCR de Windows no encontró texto en la imagen.")
    return text, ["windows-ocr"]

def decode_text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


class _HtmlText(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in {"script", "style"}:
            self.skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HtmlText()
    parser.feed(markup)
    return re.sub(r"\n\s*\n+", "\n\n", "".join(parser.parts)).strip()


def extract_docx(path: Path) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > 100 * 1024 * 1024:
                raise ValueError("El documento Word es demasiado grande para leerlo.")
            root = ET.fromstring(archive.read(info))
    except (zipfile.BadZipFile, KeyError):
        raise ValueError("El archivo no parece un documento Word (.docx) válido.") from None
    lines = []
    for paragraph in root.iter(ns + "p"):
        pieces = []
        for node in paragraph.iter():
            if node.tag == ns + "t":
                pieces.append(node.text or "")
            elif node.tag == ns + "tab":
                pieces.append("\t")
            elif node.tag in (ns + "br", ns + "cr"):
                pieces.append("\n")
        lines.append("".join(pieces))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def pdf_page_texts(path: Path) -> list[str]:
    if not module_available("pypdf"):
        raise MissingDependency("Falta pypdf para leer PDFs. Instálalo con: .venv-whisper\\Scripts\\pip install pypdf")
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception:
            unlocked = 0
        if not unlocked:
            raise ValueError("El PDF está protegido con contraseña y no se puede leer.")
    texts = []
    for page in reader.pages:
        try:
            texts.append((page.extract_text() or "").strip())
        except Exception:
            texts.append("")
    return texts


def ocr_pdf_pages(path: Path, indexes: list[int], workdir: Path) -> dict[int, str]:
    import pypdfium2 as pdfium
    results: dict[int, str] = {}
    pdf = pdfium.PdfDocument(str(path))
    try:
        for index in indexes:
            image_path = workdir / f"pagina-{index + 1}.png"
            pdf[index].render(scale=2.5).to_pil().save(image_path)
            results[index], _ = ocr_image(image_path)
            image_path.unlink(missing_ok=True)
    finally:
        pdf.close()
    return results


def document_to_text(path: Path, ext: str, workdir: Path) -> dict:
    warnings: list[str] = []
    pages: int | None = None
    if ext in TEXT_DOC_EXTENSIONS:
        text = decode_text(path.read_bytes())
        if ext in {"html", "htm"}:
            text = html_to_text(text)
        method = "texto"
    elif ext == "docx":
        text, method = extract_docx(path), "Word"
    elif ext in IMAGE_DOC_EXTENSIONS:
        text, languages = ocr_image(path)
        method = "OCR"
        if "spa" not in languages and "windows-ocr" not in languages:
            warnings.append("Tesseract no tiene el idioma español: los acentos y la ñ pueden salir mal.")
    else:
        texts = pdf_page_texts(path)
        pages = len(texts)
        method = "texto"
        blank = [i for i, page_text in enumerate(texts) if len(page_text) < 20]
        if blank and pdf_ocr_available():
            todo = blank[:OCR_MAX_PAGES]
            for index, page_text in ocr_pdf_pages(path, todo, workdir).items():
                texts[index] = page_text
            method = "OCR" if len(todo) == pages else "texto y OCR"
            if len(blank) > len(todo):
                warnings.append(f"Solo se leyeron con OCR {len(todo)} de {len(blank)} páginas escaneadas.")
        elif blank:
            warnings.append(
                f"{len(blank)} de {pages} páginas no tienen texto (parecen escaneos). Para leerlas instala Tesseract "
                "y los paquetes pypdfium2 y pillow.")
        if pages > 1:
            text = "\n\n".join(f"[Página {i + 1}]\n{page_text}" for i, page_text in enumerate(texts) if page_text)
        else:
            text = texts[0] if texts else ""
    text = text.strip()
    if not text:
        raise ValueError("No se encontró texto en el documento." + (" " + warnings[0] if warnings else ""))
    truncated = len(text) > MAX_DOCUMENT_CHARS
    if truncated:
        text = text[:MAX_DOCUMENT_CHARS]
        warnings.append("El texto era muy largo y se ha cortado al límite de un millón de caracteres.")
    return {"text": text, "method": method, "pages": pages, "chars": len(text), "warnings": warnings}


def service_listening(port: int) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


_LOG_LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server_version = "RafaelVoice/2.0"

    def log_message(self, fmt: str, *args: object) -> None:
        try:
            line = (fmt % args) + "\n"
            with _LOG_LOCK:
                with (ROOT / "rafael_voice.log").open("a", encoding="utf-8") as log:
                    log.write(line)
        except OSError:
            return

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def guard(self) -> bool:
        """Solo atiende peticiones de la propia página de Rafael (evita que otra web use los servicios locales)."""
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if host not in ALLOWED_HOSTS or (origin is not None and origin.lower() not in ALLOWED_ORIGINS):
            self.send_json(403, {"error": "Petición rechazada: Rafael solo acepta peticiones de su propia página en este PC."})
            return False
        return True

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self.guard():
            return
        path = urlsplit(self.path).path
        if path == "/oauth/callback":
            self.oauth_callback()
            return
        if path == "/api/life":
            self.send_json(200, rafael_mcp.connection_status())
            return
        if path == "/api/life/tools":
            try:
                provider = (parse_qs(urlsplit(self.path).query).get("provider") or [""])[0]
                self.send_json(200, rafael_mcp.list_tools(provider))
            except Exception as error:
                self.send_json(502, {"error": str(error)})
            return
        if path == "/api/panels/weather":
            try:
                location = (parse_qs(urlsplit(self.path).query).get("location") or ["Maó"])[0]
                self.send_json(200, rafael_panels.weather(location))
            except Exception as error:
                self.send_json(502, {"error": str(error)})
            return
        if path == "/api/panels/markets":
            try:
                self.send_json(200, rafael_panels.kraken_prices())
            except Exception as error:
                self.send_json(502, {"error": str(error)})
            return
        if path == "/api/panels/news":
            self.send_json(200, rafael_panels.news())
            return
        if path == "/api/panels/notion":
            try:
                query = (parse_qs(urlsplit(self.path).query).get("query") or ["tareas agenda calendario"])[0]
                self.send_json(200, rafael_panels.notion_search(query))
            except Exception as error:
                self.send_json(502, {"error": str(error)})
            return
        if path == "/api/panels/mail":
            try:
                self.send_json(200, rafael_panels.important_unread_mail())
            except Exception as error:
                self.send_json(502, {"error": str(error)})
            return
        if path == "/api/panels/ibkr":
            self.send_json(200, rafael_panels.ibkr_status())
            return
        if path == "/api/health":
            self.health()
            return
        if path == "/api/desktop/screen":
            if self.require_desktop_approval():
                self.desktop_screen()
            return
        if path == "/":
            try:
                body = UI_FILE.read_bytes()
            except OSError:
                self.send_json(500, {"error": "No se pudo leer voice_ui.html junto a rafael_voice.py."})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/models":
            try:
                models = ollama_models()
                default = DEFAULT_MODEL if DEFAULT_MODEL in models else (models[0] if models else "")
                self.send_json(200, {"models": models, "default": default})
            except Exception as error:
                self.send_json(503, {"error": f"No se pudo conectar con Ollama: {error}"})
            return
        self.send_json(404, {"error": "Ruta no encontrada"})

    def do_POST(self) -> None:
        if not self.guard():
            return
        path = urlsplit(self.path).path
        if path == "/api/panels/perplexity":
            self.panel_perplexity()
        elif path == "/api/life/auth/start":
            self.life_auth_start()
        elif path == "/api/system/imagegen/start":
            self.system_imagegen_start()
        elif path == "/api/life/config":
            self.life_config()
        elif path == "/api/life/call":
            self.life_call()
        elif path == "/api/transcribe":
            self.transcribe()
        elif path == "/api/document":
            self.document()
        elif path == "/api/chat":
            self.chat()
        elif path == "/api/youtube":
            self.youtube()
        elif path == "/api/desktop":
            self.desktop()
        else:
            self.send_json(404, {"error": "Ruta no encontrada"})

    def panel_tasks(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 40_000:
                raise ValueError("La tarea no es válida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            self.send_json(200, rafael_panels.update_items(payload))
        except Exception as error:
            self.send_json(400, {"error": str(error)})

    def panel_perplexity(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 20_000:
                raise ValueError("La consulta no es válida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            query = str(payload.get("query", "")).strip()
            if not query or len(query) > 1000:
                raise ValueError("Escribe una pregunta de hasta 1000 caracteres.")
            result = rafael_mcp.call_tool("perplexity", "perplexity_search", {"query": query, "search_type": "fast"})
            self.send_json(200, {"result": result})
        except Exception as error:
            self.send_json(502, {"error": str(error)})

    def life_auth_start(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 20_000:
                raise ValueError("Datos de autorización no válidos.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = rafael_oauth.start(
                str(payload.get("provider", "")), PORT,
                str(payload.get("client_id", "")).strip(),
                str(payload.get("client_secret", "")).strip(),
                str(payload.get("url", "")).strip(),
            )
            self.send_json(200, result)
        except Exception as error:
            self.send_json(400, {"error": str(error)})

    def oauth_callback(self) -> None:
        query = parse_qs(urlsplit(self.path).query)
        state = (query.get("state") or [""])[0]
        code = (query.get("code") or [""])[0]
        error = (query.get("error_description") or query.get("error") or [""])[0]
        try:
            provider = rafael_oauth.finish(state, code, error)
            title, message = "Conexión completada", f"Rafael ya puede consultar {provider}. Puedes cerrar esta pestaña."
            status = 200
        except Exception as exc:
            title, message, status = "No se pudo conectar", str(exc), 400
        body = ("<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content='width=device-width'><title>" + html.escape(title) + " · Rafael</title><body style='font:16px Segoe UI,system-ui;max-width:640px;margin:12vh auto;padding:24px;background:#0c111b;color:#eaf0fa'><h1>" + html.escape(title) + "</h1><p>" + html.escape(message) + "</p><p>Puedes volver a la pestaña de Rafael.</p></body></html>").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def system_imagegen_start(self) -> None:
        port = int(os.environ.get("RAFAEL_IMAGEGEN_PORT", "8769"))
        if service_listening(port):
            self.send_json(200, {"started": False, "listening": True, "url": f"http://127.0.0.1:{port}/"})
            return
        script = ROOT / "rafael_imagegen.py"
        if not script.is_file():
            self.send_json(404, {"error": "No se encontró el generador de imágenes."})
            return
        try:
            log = (ROOT / "rafael_imagegen.log").open("ab")
            env = os.environ.copy()
            env["RAFAEL_IMAGEGEN_ROOT"] = str(ROOT)
            subprocess.Popen([sys.executable, str(script)], cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.send_json(202, {"started": True, "listening": False, "url": f"http://127.0.0.1:{port}/", "message": "Iniciando generador. La primera carga puede tardar."})
        except Exception as error:
            self.send_json(500, {"error": f"No se pudo iniciar el generador: {error}"})
    def life_config(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 40_000:
                raise ValueError("Configuración no válida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = rafael_mcp.save_connection(
                str(payload.get("provider", "")), str(payload.get("url", "")), str(payload.get("token", ""))
            )
            self.send_json(200, result)
        except Exception as error:
            self.send_json(400, {"error": str(error)})

    def life_call(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("Llamada MCP no válida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            approved = self.headers.get("X-Rafael-Approved") == "yes"
            result = rafael_mcp.call_tool(
                str(payload.get("provider", "")), str(payload.get("name", "")),
                payload.get("arguments", {}), approved=approved
            )
            self.send_json(200, {"result": result})
        except PermissionError as error:
            self.send_json(403, {"error": str(error)})
        except Exception as error:
            self.send_json(502, {"error": str(error)})
    def require_desktop_approval(self) -> bool:
        if self.headers.get("X-Rafael-Approved") != "yes":
            self.send_json(403, {"error": "Confirma la acción en Rafael antes de continuar."})
            return False
        if self.headers.get("Origin", "").lower() not in ALLOWED_ORIGINS:
            self.send_json(403, {"error": "Las acciones del PC solo aceptan peticiones de Rafael."})
            return False
        return True

    def desktop_screen(self) -> None:
        if os.name != "nt":
            self.send_json(501, {"error": "El control de pantalla solo está disponible en Windows."})
            return
        try:
            from PIL import ImageGrab
            with _desktop_lock, _hide_rafael_window() as (user32, browser):
                image = ImageGrab.grab()
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
            body = buffer.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except Exception as error:
            self.send_json(500, {"error": f"No se pudo capturar la pantalla: {error}"})

    def desktop(self) -> None:
        """Control local limitado. Solo acepta acciones aprobadas desde la interfaz."""
        if not self.require_desktop_approval():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16_384:
                raise ValueError("La acción no es válida o supera el límite permitido.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("La acción no es válida.")
            action = payload.get("action")
            if action == "open":
                apps = {"notepad": ("notepad.exe", []), "calculator": ("calc.exe", []), "files": ("explorer.exe", [str(Path.home())])}
                name = payload.get("app")
                if name not in apps:
                    raise ValueError("Aplicación no permitida.")
                executable, args = apps[name]
                path = shutil.which(executable)
                if not path:
                    raise ValueError(f"No se encontró {executable}.")
                subprocess.Popen([path, *args], cwd=str(ROOT), close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.send_json(200, {"opened": name})
                return
            if action not in {"click", "select", "type", "copy", "paste", "key"}:
                raise ValueError("Acción del PC no permitida.")
            text = payload.get("text", "")
            if action == "type" and (not isinstance(text, str) or not text or len(text) > 1000):
                raise ValueError("El texto debe tener entre 1 y 1000 caracteres.")
            key_names = {"backspace": 0x08, "delete": 0x2E, "enter": 0x0D, "tab": 0x09, "escape": 0x1B}
            key_action = payload.get("key")
            if action == "key" and key_action not in {*key_names, "undo", "redo"}:
                raise ValueError("Tecla no permitida.")
            user32 = ctypes.windll.user32
            user32.SetProcessDPIAware()
            width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
            x, y = payload.get("x"), payload.get("y")
            x2, y2 = payload.get("x2", x), payload.get("y2", y)
            if action in {"click", "select"}:
                values = (x, y, x2, y2)
                if any(not isinstance(value, int) or isinstance(value, bool) for value in values):
                    raise ValueError("Selecciona un punto válido de la captura.")
                if any(value < 0 for value in values) or x >= width or x2 >= width or y >= height or y2 >= height:
                    raise ValueError("El punto está fuera de la pantalla capturada.")
            with _desktop_lock, _hide_rafael_window() as (user32, browser):
                if action in {"click", "select"}:
                    user32.SetCursorPos(x, y)
                    user32.mouse_event(0x0002, 0, 0, 0, 0)
                    if action == "select":
                        steps = 20
                        for step in range(1, steps + 1):
                            px = x + (x2 - x) * step // steps
                            py = y + (y2 - y) * step // steps
                            user32.SetCursorPos(px, py)
                            time.sleep(0.01)
                    else:
                        time.sleep(0.04)
                    user32.mouse_event(0x0004, 0, 0, 0, 0)
                elif action == "type":
                    _send_unicode_text(user32, text)
                elif action == "key":
                    if key_action in {"undo", "redo"}:
                        user32.keybd_event(0x11, 0, 0, 0)
                        vk = 0x5A if key_action == "undo" else 0x59
                        user32.keybd_event(vk, 0, 0, 0)
                        user32.keybd_event(vk, 0, 0x0002, 0)
                        user32.keybd_event(0x11, 0, 0x0002, 0)
                    else:
                        vk = key_names[key_action]
                        user32.keybd_event(vk, 0, 0, 0)
                        user32.keybd_event(vk, 0, 0x0002, 0)
                elif action in {"copy", "paste"}:
                    key = 0x43 if action == "copy" else 0x56
                    user32.keybd_event(0x11, 0, 0, 0)
                    user32.keybd_event(key, 0, 0, 0)
                    user32.keybd_event(key, 0, 0x0002, 0)
                    user32.keybd_event(0x11, 0, 0x0002, 0)
                    time.sleep(0.15)
                else:
                    raise ValueError("Acción del PC no permitida.")
            response = {"action": action}
            if action == "copy":
                kernel32 = ctypes.windll.kernel32
                user32.GetClipboardData.restype = ctypes.c_void_p
                kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
                kernel32.GlobalLock.restype = ctypes.c_void_p
                kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
                if user32.OpenClipboard(None):
                    try:
                        handle = user32.GetClipboardData(13)
                        pointer = kernel32.GlobalLock(handle) if handle else None
                        if pointer:
                            try:
                                response["text"] = ctypes.wstring_at(pointer)[:10_000]
                            finally:
                                kernel32.GlobalUnlock(handle)
                        else:
                            response["text"] = ""
                    finally:
                        user32.CloseClipboard()
                else:
                    response["text"] = ""
            self.send_json(200, response)
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except Exception as error:
            self.send_json(500, {"error": f"No se pudo completar la acción: {error}"})
    def read_body(self) -> bytes:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_AUDIO_BYTES:
            raise ValueError("El archivo está vacío o supera el límite de 100 MB.")
        return self.rfile.read(length)

    def health(self) -> None:
        ollama: dict = {"ok": False, "api": OLLAMA_API}
        try:
            models = ollama_models()
            ollama.update(ok=True, models=models, default=DEFAULT_MODEL if DEFAULT_MODEL in models else (models[0] if models else ""))
        except Exception as error:
            ollama["error"] = str(error)
        tesseract = find_tesseract()
        languages: list[str] = []
        if tesseract:
            try:
                languages = sorted(tesseract_languages(tesseract))
            except Exception:
                pass
        self.send_json(200, {
            "server": "ok",
            "ollama": ollama,
            "num_ctx": NUM_CTX or None,
            "whisper": {
                "exe": PYTHON_EXE.is_file() and module_available("whisper"),
                "ffmpeg": (FFMPEG_BIN / "ffmpeg.exe").is_file() or shutil.which("ffmpeg") is not None,
            },
            "youtube": {"yt_dlp": module_available("yt_dlp")},
            "documents": {
                "pypdf": module_available("pypdf"),
                "pdf_ocr": pdf_ocr_available(),
                "tesseract": tesseract,
                "windows_ocr": Path(__file__).with_name("rafael_ocr.ps1").is_file() and bool(shutil.which("powershell") or shutil.which("pwsh")),
                "ocr_languages": languages,
            },
            "imagegen": {"listening": service_listening(int(os.environ.get("RAFAEL_IMAGEGEN_PORT", "8769")))},
        })

    def document(self) -> None:
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_DOCUMENT_BYTES:
                raise ValueError("El documento está vacío o supera el límite de 50 MB.")
            data = self.rfile.read(length)
            query = parse_qs(urlsplit(self.path).query)
            name = query.get("name", ["documento"])[0].replace("\\", "/").rsplit("/", 1)[-1][:200] or "documento"
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in DOCUMENT_EXTENSIONS:
                raise ValueError("Formato no admitido. Sube un PDF, un Word (.docx), una imagen (PNG, JPG, WEBP, BMP, TIFF) "
                                 "o un archivo de texto (TXT, MD, CSV, JSON, HTML, SRT...).")
            with tempfile.TemporaryDirectory(prefix="doc-", dir=TEMP_DIR) as work:
                workdir = Path(work)
                path = workdir / f"documento.{ext}"
                path.write_bytes(data)
                result = document_to_text(path, ext, workdir)
            self.send_json(200, {"name": name, **result})
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except MissingDependency as error:
            self.send_json(501, {"error": str(error)})
        except Exception as error:
            self.send_json(500, {"error": f"No se pudo leer el documento: {error}"})

    def transcribe(self) -> None:
        try:
            audio = self.read_body()
            query = parse_qs(urlsplit(self.path).query)
            ext = query.get("ext", ["webm"])[0].lower().lstrip(".")
            if ext not in ALLOWED_EXTENSIONS:
                ext = "webm"
            env = os.environ.copy()
            env["PATH"] = str(FFMPEG_BIN) + os.pathsep + env.get("PATH", "")
            env["PYTHONUTF8"] = "1"
            with tempfile.TemporaryDirectory(prefix="audio-", dir=TEMP_DIR) as work:
                workdir = Path(work)
                audio_path = workdir / f"audio.{ext}"
                outdir = workdir / "out"
                outdir.mkdir()
                audio_path.write_bytes(audio)
                transcript = transcribe_file(audio_path, outdir, env)
            self.send_json(200, {"text": transcript})
        except Exception as error:
            self.send_json(500, {"error": f"Whisper no pudo transcribir el audio: {error}"})

    def youtube(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 8192:
                raise ValueError("Pega un enlace válido de YouTube.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            url = validate_youtube_url(payload.get("url", ""))
            env = os.environ.copy()
            env["PATH"] = str(FFMPEG_BIN) + os.pathsep + env.get("PATH", "")
            env["PYTHONUTF8"] = "1"
            base = [str(PYTHON_EXE), "-m", "yt_dlp", "--ignore-config", "--no-warnings", "--no-progress", "--no-playlist", "--js-runtimes", "node"]
            metadata = subprocess.run(
                base + ["--skip-download", "--dump-single-json", url], cwd=ROOT, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if metadata.returncode != 0:
                detail = (metadata.stderr or metadata.stdout or "No se pudo abrir el vídeo.")[-1200:]
                raise RuntimeError(detail)
            info = json.loads(metadata.stdout)
            duration = info.get("duration")
            if isinstance(duration, (int, float)) and duration > MAX_YOUTUBE_SECONDS:
                raise ValueError("Este Rafael admite vídeos de hasta 60 minutos.")
            title = str(info.get("title") or "Vídeo de YouTube")[:300]
            with tempfile.TemporaryDirectory(prefix="youtube-", dir=TEMP_DIR) as work:
                workdir = Path(work)
                captions = fetch_youtube_captions(url, workdir, env)
                if captions:
                    transcript, caption_track = captions
                    self.send_json(200, {
                        "title": title, "text": transcript, "source": "subtítulos",
                        "language": caption_track,
                    })
                    return
                result = subprocess.run(
                    base + ["--format", "bestaudio/best", "--max-filesize", str(MAX_YOUTUBE_BYTES),
                            "--output", str(workdir / "source.%(ext)s"), url],
                    cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode != 0:
                    detail = (result.stderr or result.stdout or "No se pudo descargar el audio.")[-1200:]
                    raise RuntimeError(detail)
                files = [p for p in workdir.glob("source.*") if p.is_file() and not p.name.endswith(".part")]
                if not files:
                    raise RuntimeError("YouTube no entregó un archivo de audio compatible.")
                audio_path = files[0]
                if audio_path.stat().st_size > MAX_YOUTUBE_BYTES:
                    raise ValueError("El audio supera el límite de 250 MB.")
                transcript = transcribe_file(audio_path, workdir / "out", env)
            self.send_json(200, {"title": title, "text": transcript, "source": "Whisper"})
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except Exception as error:
            self.send_json(502, {"error": f"No se pudo transcribir el vídeo: {error}"})

    def chat(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_CHAT_BODY_BYTES:
                raise ValueError("La conversación enviada no es válida.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            model = str(payload.get("model", DEFAULT_MODEL))
            messages = payload.get("messages", [])
            available = ollama_models()
            if model not in available:
                raise ValueError("Selecciona uno de los modelos locales disponibles.")
            if not isinstance(messages, list) or not messages or len(messages) > 40:
                raise ValueError("La conversación está vacía o es demasiado larga.")
            clean_messages = []
            for message in messages:
                if not isinstance(message, dict):
                    raise ValueError("La conversación contiene un mensaje no válido.")
                role = message.get("role")
                content = message.get("content")
                if role not in {"user", "assistant", "system"} or not isinstance(content, str):
                    raise ValueError("La conversación contiene un mensaje no válido.")
                clean_messages.append({"role": role, "content": content[:MAX_CHAT_MESSAGE_CHARS]})
            body = {
                "model": model,
                "messages": clean_messages,
                "stream": False,
                "think": False,
                "keep_alive": "10m",
            }
            # Keep chat on CPU to avoid CUDA/PTX crashes on the GTX 970.
            # Image generation remains isolated in its own ComfyUI process.
            body["options"] = {"num_gpu": 0}
            if NUM_CTX > 0:
                body["options"]["num_ctx"] = NUM_CTX
            request_data = json.dumps(body).encode("utf-8")
            request = urllib.request.Request(
                f"{OLLAMA_API}/chat", data=request_data,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with local_urlopen(request, timeout=600) as response:
                result = json.loads(response.read().decode("utf-8"))
            answer = result.get("message", {}).get("content", "").strip()
            self.send_json(200, {"text": answer})
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[-1200:]
            self.send_json(502, {"error": f"Ollama devolvió un error: {detail}"})
        except Exception as error:
            self.send_json(502, {"error": f"No se pudo obtener respuesta de Ollama: {error}"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.serve_forever()





















