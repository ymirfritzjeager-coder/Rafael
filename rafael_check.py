#!/usr/bin/env python3
"""Comprueba que Rafael funciona en este PC: chat, audio, documentos, OCR,
paneles Vida/Mercados/Noticias, conexiones MCP y generación de imágenes.

Rafael debe estar abierto (RafaelVoz.cmd). Ejecútalo con el mismo Python de Rafael:

    .venv-whisper\\Scripts\\python.exe rafael_check.py            (prueba rápida)
    .venv-whisper\\Scripts\\python.exe rafael_check.py --generar  (genera de verdad una imagen y una edición)

No necesita instalar nada. Cada prueba termina en OK, AVISO (funciona a medias o falta algo
opcional) o FALLO (no funciona), con una explicación de qué hacer.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import struct
import sys
import time
import urllib.error
import urllib.request
import wave
import zipfile
import zlib

VOICE = os.environ.get("RAFAEL_URL") or f"http://127.0.0.1:{os.environ.get('RAFAEL_PORT', '8768')}"
IMAGE = os.environ.get("RAFAEL_IMAGEGEN_URL") or f"http://127.0.0.1:{os.environ.get('RAFAEL_IMAGEGEN_PORT', '8769')}"
RESULTS: list[tuple[str, str, str]] = []
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def report(name: str, status: str, detail: str = "") -> None:
    RESULTS.append((name, status, detail))
    print(f"[{status}] {name}" + (f": {detail}" if detail else ""), flush=True)


def call(method: str, base: str, path: str, body: bytes | None = None, content_type: str | None = None,
         timeout: float = 30) -> tuple[int | None, bytes]:
    request = urllib.request.Request(base + path, data=body, method=method,
                                     headers={"Content-Type": content_type} if content_type else {})
    try:
        with _LOCAL_OPENER.open(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, OSError) as error:
        return None, str(error).encode("utf-8", errors="replace")


def call_json(method: str, base: str, path: str, payload: dict | None = None, timeout: float = 30) -> tuple[int | None, dict]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    status, raw = call(method, base, path, body, "application/json" if body else None, timeout)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        data = {"error": raw.decode("utf-8", errors="replace")[:300]}
    return status, data if isinstance(data, dict) else {"error": "respuesta inesperada"}


# --- Archivos de prueba generados aquí mismo (sin librerías) ------------------

def make_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / 16000)))
                                 for i in range(24000)))
    return buffer.getvalue()


def make_docx(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buffer.getvalue()


def make_pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


GLYPHS = {
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
    "0": ["01110", "10001", "10011", "10101", "11001", "10001", "01110"],
    "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
    " ": ["00000"] * 7,
}


def make_text_png(text: str = "HOLA 2026", scale: int = 12) -> bytes:
    try:
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGB", (600, 140), "white")
        ImageDraw.Draw(image).text((24, 24), text, fill="black", font=ImageFont.truetype("arial.ttf", 64))
        output = io.BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()
    except (ImportError, OSError):
        pass
    cells = 4 + len(text) * 6 + 4
    width, height = cells * scale, (7 + 8) * scale
    rows = []
    for y in range(height):
        row = bytearray(b"\xff" * width)
        cell_y = y // scale - 4
        if 0 <= cell_y < 7:
            for index, char in enumerate(text):
                pattern = GLYPHS[char][cell_y]
                for cell_x, bit in enumerate(pattern):
                    if bit == "1":
                        x0 = (4 + index * 6 + cell_x) * scale
                        row[x0:x0 + scale] = b"\x00" * scale
        rows.append(bytes(row))
    raw = b"".join(b"\x00" + row for row in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


# --- Pruebas ---------------------------------------------------------------

def check_server() -> dict | None:
    status, health = call_json("GET", VOICE, "/api/health")
    if status != 200:
        report("Servidor de Rafael", "FALLO",
               f"no responde en {VOICE}. Abre Rafael con RafaelVoz.cmd y vuelve a probar. ({health.get('error', '')[:120]})")
        return None
    report("Servidor de Rafael", "OK", VOICE)
    return health


def check_llm(health: dict, quick: bool) -> None:
    ollama = health.get("ollama", {})
    if not ollama.get("ok"):
        report("LLM (Ollama)", "FALLO", f"Rafael no conecta con Ollama en {ollama.get('api')}: {str(ollama.get('error', ''))[:150]}. "
               "Cierra y abre RafaelVoz.cmd, que lo arranca.")
        return
    models = ollama.get("models", [])
    if not models:
        report("LLM (Ollama)", "FALLO", "Ollama funciona pero no tiene modelos descargados.")
        return
    model = ollama.get("default") or models[0]
    if quick:
        report("LLM (Ollama)", "OK", f"conectado, {len(models)} modelo(s); por defecto {model} (respuesta no probada con --rapido)")
        return
    started = time.time()
    status, data = call_json("POST", VOICE, "/api/chat", {"model": model, "messages": [
        {"role": "user", "content": "Responde solo con la palabra: listo"}]}, timeout=900)
    elapsed = time.time() - started
    if status == 200 and data.get("text"):
        report("LLM (Ollama)", "OK", f"{model} respondió en {elapsed:.0f} s: «{data['text'][:60]}»")
    else:
        report("LLM (Ollama)", "FALLO", f"{model} no respondió: {data.get('error', 'respuesta vacía')[:200]}")


def check_whisper(health: dict, quick: bool, youtube_url: str | None) -> None:
    whisper = health.get("whisper", {})
    if not whisper.get("exe"):
        report("Transcripción de audio (Whisper)", "FALLO", "no se encuentra .venv-whisper\\Scripts\\whisper.exe")
    elif not whisper.get("ffmpeg"):
        report("Transcripción de audio (Whisper)", "FALLO", "falta FFmpeg (tools\\FFmpeg\\...\\bin\\ffmpeg.exe)")
    elif quick:
        report("Transcripción de audio (Whisper)", "OK", "Whisper y FFmpeg instalados (transcripción no probada con --rapido)")
    else:
        started = time.time()
        status, raw = call("POST", VOICE, "/api/transcribe?ext=wav", make_wav(), "audio/wav", timeout=1800)
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}") if raw[:1] == b"{" else {"error": raw.decode("utf-8", errors="replace")[:300]}
        if status == 200:
            report("Transcripción de audio (Whisper)", "OK",
                   f"procesó un audio de prueba en {time.time() - started:.0f} s (un tono sin voz suele dar texto vacío)")
        else:
            report("Transcripción de audio (Whisper)", "FALLO", str(data.get("error", ""))[:300])
    if health.get("youtube", {}).get("yt_dlp"):
        if youtube_url:
            status, data = call_json("POST", VOICE, "/api/youtube", {"url": youtube_url}, timeout=1800)
            if status == 200 and data.get("text"):
                report("Transcripción de YouTube", "OK", f"«{data.get('title', '')[:60]}» vía {data.get('source')}")
            else:
                report("Transcripción de YouTube", "FALLO", str(data.get("error", ""))[:300])
        else:
            report("Transcripción de YouTube", "OK", "yt-dlp instalado (usa --youtube ENLACE para probar un vídeo)")
    else:
        report("Transcripción de YouTube", "AVISO", "falta yt-dlp en el entorno de Rafael")


def post_document(name: str, data: bytes) -> tuple[int | None, dict]:
    status, raw = call("POST", VOICE, "/api/document?name=" + urllib.request.quote(name), data, "application/octet-stream", timeout=300)
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, {"error": raw.decode("utf-8", errors="replace")[:300]}


def check_documents(health: dict) -> None:
    docs = health.get("documents", {})
    status, data = post_document("prueba.txt", "Prueba de texto con acentos: canción y año.".encode("utf-8"))
    ok = status == 200 and "canción" in data.get("text", "")
    report("Documentos: texto (TXT, MD, CSV...)", "OK" if ok else "FALLO", "" if ok else str(data.get("error", data))[:200])
    status, data = post_document("prueba.docx", make_docx("Informe de prueba Rafael"))
    ok = status == 200 and "Informe de prueba Rafael" in data.get("text", "")
    report("Documentos: Word (.docx)", "OK" if ok else "FALLO", "" if ok else str(data.get("error", data))[:200])
    if not docs.get("pypdf"):
        report("Documentos: PDF con texto", "AVISO", "falta pypdf. Instálalo con: .venv-whisper\\Scripts\\pip install pypdf")
    else:
        status, data = post_document("prueba.pdf", make_pdf("Prueba de PDF Rafael"))
        ok = status == 200 and "Prueba de PDF Rafael" in data.get("text", "")
        report("Documentos: PDF con texto", "OK" if ok else "FALLO", "" if ok else str(data.get("error", data))[:200])
    if not docs.get("tesseract") and not docs.get("windows_ocr"):
        report("Documentos: imágenes y PDFs escaneados (OCR)", "AVISO",
               "falta Tesseract OCR: instálalo desde https://github.com/UB-Mannheim/tesseract/wiki y copia spa.traineddata en su carpeta tessdata.")
        return
    status, data = post_document("prueba.png", make_text_png())
    text = "".join(data.get("text", "").upper().split())
    if status == 200 and "HOLA" in text:
        if docs.get("windows_ocr") and not docs.get("tesseract"):
            report("Documentos: imágenes y PDFs escaneados (OCR)", "OK", "OCR integrado de Windows leyó la imagen de prueba")
            return
        extra = ""
        if "spa" not in docs.get("ocr_languages", []):
            extra = " (aviso: falta el idioma español spa.traineddata; los acentos pueden salir mal)"
            report("Documentos: imágenes y PDFs escaneados (OCR)", "AVISO", "El OCR lee la imagen de prueba" + extra)
        elif not docs.get("pdf_ocr"):
            report("Documentos: imágenes y PDFs escaneados (OCR)", "AVISO",
                   "las imágenes se leen, pero los PDFs escaneados necesitan: .venv-whisper\\Scripts\\pip install pypdfium2 pillow")
        else:
            report("Documentos: imágenes y PDFs escaneados (OCR)", "OK", f"Tesseract con {', '.join(docs.get('ocr_languages', []))}")
    else:
        report("Documentos: imágenes y PDFs escaneados (OCR)", "FALLO", f"Tesseract no leyó la imagen de prueba: {str(data.get('error', data.get('text', '')))[:200]}")


def check_panels() -> None:
    status, raw = call("GET", VOICE, "/", timeout=15)
    ui = raw.decode("utf-8", errors="replace")
    expected = ("Configuración", "Estado del sistema", "Tareas, agenda y calendario de Notion", "Correo importante sin leer", "Kraken", "TradingView")
    missing = [name for name in expected if name not in ui]
    report("Ajustes, Sistema y paneles", "OK" if status == 200 and not missing else "FALLO",
           "secciones nuevas disponibles" if not missing else "faltan: " + ", ".join(missing))

    status, weather = call_json("GET", VOICE, "/api/panels/weather?location=Ma%C3%B3", timeout=25)
    correct_place = "menorca" in weather.get("location", "").casefold()
    report("Panel Vida · tiempo", "OK" if status == 200 and correct_place else "AVISO",
           weather.get("location", weather.get("error", "No se pudo comprobar el tiempo"))[:180])

    status, markets = call_json("GET", VOICE, "/api/panels/markets", timeout=25)
    pairs = len(markets.get("prices", []))
    report("Panel Mercados · Kraken", "OK" if status == 200 and pairs else "AVISO",
           f"{pairs} cotización(es) públicas" if pairs else markets.get("error", "sin datos"))

    status, news = call_json("GET", VOICE, "/api/panels/news", timeout=30)
    feeds = [feed for feed in news.get("feeds", []) if feed.get("items")]
    report("Panel Noticias · RSS", "OK" if status == 200 and feeds else "AVISO",
           f"{len(feeds)} fuente(s) con titulares" if feeds else "No se pudieron consultar las fuentes.")

    status, connections = call_json("GET", VOICE, "/api/life", timeout=10)
    providers = connections.get("providers", {})
    required = ("notion", "gmail", "obsidian", "perplexity", "interactive_brokers")
    unconfigured = [providers[key].get("name", key) for key in required if key in providers and not providers[key].get("configured")]
    if status != 200:
        report("Conexiones MCP", "AVISO", "Abre Sistema y Configuración para revisar los conectores.")
    elif unconfigured:
        report("Conexiones MCP", "AVISO", "Pendientes de autorización desde Configuración: " + ", ".join(unconfigured))
    else:
        report("Conexiones MCP", "OK", "las conexiones requeridas tienen credenciales guardadas")


def smallest(options: list[dict]) -> str:
    return min(options, key=lambda option: int(option["value"].split("x")[0]) * int(option["value"].split("x")[1]))["value"]


def check_images(generate: bool) -> None:
    deadline = time.time() + 150
    status, data = call_json("GET", IMAGE, "/api/status", timeout=20)
    if status is None:
        report("Generador de imágenes", "FALLO", f"no responde en {IMAGE}. RafaelVoz.cmd lo arranca; revisa rafael_imagegen.log.")
        return
    while not data.get("comfy") and time.time() < deadline:
        print("      esperando a que arranque ComfyUI…", flush=True)
        time.sleep(5)
        status, data = call_json("GET", IMAGE, "/api/status", timeout=20)
    if not data.get("comfy"):
        report("Generador de imágenes", "FALLO", "ComfyUI no arrancó en 2,5 minutos. Revisa comfyui.log en la carpeta del generador.")
        return
    catalog = data.get("catalog", [])
    if not catalog:
        report("Generador de imágenes", "FALLO", "ComfyUI funciona pero no hay modelos en ComfyUI\\models\\checkpoints.")
        return
    gpu = f"{data.get('gpu') or 'tarjeta NVIDIA'} ({data.get('vram_mb')} MB)" if data.get("vram_mb") else "tarjeta no detectada (se usa el modo de poca memoria)"
    report("Generador de imágenes (motor)", "OK", f"{len(catalog)} modelo(s); {gpu}; por defecto {data.get('default_model')}")
    if not generate:
        report("Texto a imagen y edición de imagen", "AVISO", "no probados. Usa --generar para generar de verdad una imagen y una edición.")
        return
    entry = next((m for m in catalog if m["file"] == data.get("default_model")), catalog[0])
    size = smallest(entry["sizes"])
    steps = min(option["value"] for option in entry["steps"])
    base = {"prompt": "una manzana roja sobre una mesa de madera", "model": entry["file"], "style": "ilustracion",
            "size": size, "steps": str(steps)}
    started = time.time()
    status, result = call_json("POST", IMAGE, "/api/generate", base, timeout=2400)
    if status != 200:
        report("Texto a imagen", "FALLO", f"{entry['file']}: {str(result.get('error', ''))[:250]}")
        return
    status, png = call("GET", IMAGE, result["image_url"], timeout=60)
    if status != 200 or not png.startswith(b"\x89PNG"):
        report("Texto a imagen", "FALLO", "ComfyUI dijo que terminó, pero la imagen no se puede descargar.")
        return
    open("rafael_check_imagen.png", "wb").write(png)
    report("Texto a imagen", "OK", f"{entry['file']} generó {size} en {time.time() - started:.0f} s → rafael_check_imagen.png")
    started = time.time()
    status, edited = call_json("POST", IMAGE, "/api/generate", {
        **base, "prompt": "la misma manzana en acuarela", "style": "acuarela", "strength": 0.5,
        "reference": "data:image/png;base64," + base64.b64encode(png).decode(), "reference_name": "rafael_check_imagen.png"}, timeout=2400)
    if status != 200:
        report("Edición de imagen", "FALLO", str(edited.get("error", ""))[:250])
        return
    status, png2 = call("GET", IMAGE, edited["image_url"], timeout=60)
    if status == 200 and png2.startswith(b"\x89PNG"):
        open("rafael_check_edicion.png", "wb").write(png2)
        report("Edición de imagen", "OK", f"a partir de la foto, en {time.time() - started:.0f} s → rafael_check_edicion.png (mira que se parezca a la original)")
    else:
        report("Edición de imagen", "FALLO", "no se pudo descargar la imagen editada.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Comprueba que Rafael funciona en este PC.")
    parser.add_argument("--rapido", action="store_true", help="no pide respuestas reales al LLM ni a Whisper")
    parser.add_argument("--generar", action="store_true", help="genera de verdad una imagen y una edición (tarda)")
    parser.add_argument("--youtube", metavar="ENLACE", help="prueba también la transcripción de un vídeo de YouTube")
    args = parser.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    print(f"Comprobando Rafael en {VOICE} y el generador en {IMAGE}\n")
    health = check_server()
    if health:
        check_llm(health, args.rapido)
        check_whisper(health, args.rapido, args.youtube)
        check_documents(health)
        check_panels()
    check_images(args.generar)
    failures = [r for r in RESULTS if r[1] == "FALLO"]
    warnings = [r for r in RESULTS if r[1] == "AVISO"]
    print(f"\nResumen: {len(RESULTS) - len(failures) - len(warnings)} OK, {len(warnings)} aviso(s), {len(failures)} fallo(s).")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())




