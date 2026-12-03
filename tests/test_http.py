"""Pruebas que levantan el servidor de verdad y un Ollama falso.

No sustituyen las funciones que comprueban. Si el chat no llama a Ollama,
si una URL de YouTube sin vídeo pasa, o si un .exe se acepta como documento,
fallan.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import rafael_imagegen as img  # noqa: E402
import rafael_mcp  # noqa: E402
import rafael_voice as voice  # noqa: E402

CALLS: list[dict] = []


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


OLLAMA_PORT = _free_port()


class _Ollama(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _send(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/tags":
            self._send(200, json.dumps({"models": [{"name": "rafael-test:1"}]}).encode())
            return
        self._send(404, b"{}")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        payload = json.loads(self.rfile.read(length).decode()) if length else {}
        CALLS.append(payload)
        user = ""
        for message in payload.get("messages") or []:
            if message.get("role") == "user":
                user = message.get("content") or ""
        self._send(200, json.dumps({"message": {"content": "RESP:" + user}}).encode())


_http = None


def setUpModule() -> None:
    global _http
    voice.OLLAMA_API = f"http://127.0.0.1:{OLLAMA_PORT}/api"
    _http = ThreadingHTTPServer(("127.0.0.1", voice.PORT), voice.Handler)
    threading.Thread(target=_http.serve_forever, daemon=True).start()
    ollama = ThreadingHTTPServer(("127.0.0.1", OLLAMA_PORT), _Ollama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    _http.ollama = ollama  # type: ignore[attr-defined]


def tearDownModule() -> None:
    if _http is not None:
        _http.shutdown()
        _http.ollama.shutdown()  # type: ignore[attr-defined]


def http_json(method: str, path: str, payload: dict | None = None, headers: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json"} if data is not None else {}
    if headers:
        hdrs.update(headers)
    url = f"http://127.0.0.1:{voice.PORT}{path}"
    request = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


class TestPortAndYoutube(unittest.TestCase):
    def test_default_port_without_env(self) -> None:
        env = {key: value for key, value in os.environ.items() if not key.startswith("RAFAEL_")}
        result = subprocess.run(
            [sys.executable, "-c", "import rafael_voice; print(rafael_voice.PORT)"],
            cwd=ROOT, env=env, text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "8768")

    def test_invalid_port_falls_back(self) -> None:
        env = {key: value for key, value in os.environ.items() if key != "RAFAEL_PORT"}
        env["RAFAEL_PORT"] = "no-es-puerto"
        result = subprocess.run(
            [sys.executable, "-c", "import rafael_voice; print(rafael_voice.PORT)"],
            cwd=ROOT, env=env, text=True, capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "8768")

    def test_youtube_matrix(self) -> None:
        good = [
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
            "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        ]
        for url in good:
            with self.subTest(url=url):
                self.assertEqual(voice.validate_youtube_url(url), url)
        bad = [
            "https://www.youtube.com/watch",
            "https://www.youtube.com/watch?v=",
            "https://www.youtube.com/watch?v=short",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ/extra",
            "https://youtu.be/",
            "https://example.com/watch?v=dQw4w9WgXcQ",
            "https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ",
            "",
            None,
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    voice.validate_youtube_url(url)


class TestHttp(unittest.TestCase):
    def setUp(self) -> None:
        CALLS.clear()

    def test_home_is_the_file_on_disk(self) -> None:
        status, body = http_json("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body, (ROOT / "voice_ui.html").read_bytes())
        self.assertIn(b"Rafael", body)

    def test_foreign_origin_rejected(self) -> None:
        status, body = http_json("GET", "/api/health", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("error", json.loads(body))

    def test_chat_returns_ollama_text_and_forces_cpu(self) -> None:
        status, body = http_json("POST", "/api/chat", {
            "model": "rafael-test:1",
            "messages": [{"role": "user", "content": "marcador-unico"}],
        })
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["text"], "RESP:marcador-unico")
        self.assertEqual(len(CALLS), 1)
        self.assertEqual(CALLS[0]["options"]["num_gpu"], 0)
        self.assertFalse(CALLS[0]["stream"])
        self.assertEqual(CALLS[0]["messages"][-1]["content"], "marcador-unico")

    def test_unknown_model_is_400_and_does_not_call_chat(self) -> None:
        status, body = http_json("POST", "/api/chat", {
            "model": "no-such",
            "messages": [{"role": "user", "content": "x"}],
        })
        self.assertEqual(status, 400)
        self.assertIn("modelos", json.loads(body)["error"])
        self.assertEqual(CALLS, [])

    def test_bad_message_is_400(self) -> None:
        status, _body = http_json("POST", "/api/chat", {
            "model": "rafael-test:1",
            "messages": ["no-es-objeto"],
        })
        self.assertEqual(status, 400)
        self.assertEqual(CALLS, [])

    def test_document_text_and_rejected_extension(self) -> None:
        request = urllib.request.Request(
            f"http://127.0.0.1:{voice.PORT}/api/document?name=" + urllib.request.quote("../../secret.txt"),
            data="canción".encode(),
            headers={"Content-Type": "application/octet-stream"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read())
        self.assertEqual(response.status, 200)
        self.assertIn("canción", data["text"])
        self.assertEqual(data["name"], "secret.txt")
        self.assertFalse((ROOT / "secret.txt").exists())

        bad = urllib.request.Request(
            f"http://127.0.0.1:{voice.PORT}/api/document?name=virus.exe",
            data=b"MZ",
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(bad, timeout=10)
        self.assertEqual(caught.exception.code, 400)

    def test_bad_youtube_is_400(self) -> None:
        status, body = http_json("POST", "/api/youtube", {"url": "https://example.com/watch?v=x"})
        self.assertEqual(status, 400)
        self.assertIn("youtube", json.loads(body)["error"].lower())

    def test_html_strips_script(self) -> None:
        text = voice.html_to_text("<script>SECRETO</script><p>visible</p>")
        self.assertIn("visible", text)
        self.assertNotIn("SECRETO", text)

    def test_docx_roundtrip(self) -> None:
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<?xml version="1.0"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Informe de prueba Rafael</w:t></w:r></w:p></w:body></w:document>",
            )
        path_dir = ROOT / ".rafael-temp"
        path_dir.mkdir(exist_ok=True)
        doc = path_dir / "nota-test.docx"
        doc.write_bytes(buffer.getvalue())
        try:
            self.assertIn("Informe de prueba Rafael", voice.extract_docx(doc))
        finally:
            doc.unlink(missing_ok=True)


class TestMcpAndImages(unittest.TestCase):
    def test_dpapi_refuses_to_pretend_on_linux(self) -> None:
        if os.name == "nt":
            self.skipTest("en Windows DPAPI es el camino real")
        with self.assertRaises(RuntimeError):
            rafael_mcp._dpapi(b"secreto", True)

    def test_pick_default_order(self) -> None:
        catalog = [
            {"file": "flux1-dev.safetensors", "family": "flux_dev", "fits": True},
            {"file": "sd_xl.safetensors", "family": "sdxl", "fits": True},
            {"file": "v1-5.safetensors", "family": "sd15", "fits": True},
            {"file": "flux1-schnell.safetensors", "family": "flux_schnell", "fits": True},
        ]
        from unittest import mock
        with mock.patch.object(img, "gpu_info", return_value=("Test", 16000)):
            self.assertEqual(img.pick_default(catalog), "flux1-schnell.safetensors")
        with mock.patch.object(img, "gpu_info", return_value=(None, None)):
            self.assertEqual(img.pick_default(catalog), "v1-5.safetensors")


if __name__ == "__main__":
    unittest.main()
