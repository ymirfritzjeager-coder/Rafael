from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
IMAGEGEN_HOME = Path(os.environ.get("RAFAEL_IMAGEGEN_ROOT", str(ROOT))).resolve()
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
UI_FILE = ROOT / "image_agent.html"
OVERRIDES_FILE = IMAGEGEN_HOME / "rafael_models.json"
COMFY_URL = "http://127.0.0.1:8188"
PORT = int(os.environ.get("RAFAEL_IMAGEGEN_PORT", "8769"))
MAX_REQUEST_BYTES = 18 * 1024 * 1024
STYLES = {
    "realista": "photorealistic image, natural light, realistic details, balanced color, professional composition",
    "anime": "anime illustration, clean line art, cel shading, expressive eyes, polished anime artwork",
    "ilustracion": "polished digital illustration, expressive shapes, refined brushwork, thoughtful composition",
    "fantasia": "fantasy concept art, cinematic atmosphere, imaginative details, dramatic soft lighting",
    "acuarela": "watercolor painting, soft pigment washes, subtle paper texture, delicate edges",
    "oleo": "oil painting, visible brush strokes, rich layered color, classical painterly texture",
    "pixel": "pixel art, crisp pixel clusters, limited color palette, clean retro game style",
    "3d": "high quality 3D render, detailed materials, soft studio lighting, appealing composition",
}
NEGATIVE_PROMPT = "low quality, blurry, bad anatomy, deformed hands, extra fingers, text, watermark"
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{host}" for host in ALLOWED_HOSTS}

# Familias de modelos que sabe manejar el generador. Cada checkpoint de
# models/checkpoints se asigna a una familia por su nombre de archivo (o por
# rafael_models.json) y hereda sus tamaños, pasos y ajustes del muestreador.
FAMILIES: dict[str, dict] = {
    "sd15": {
        "name": "Stable Diffusion 1.5",
        "sizes": [("512x512", "Cuadrado · 512 px"), ("384x512", "Vertical · 384 × 512"),
                  ("512x384", "Apaisado · 512 × 384")],
        "default_size": "512x512",
        "steps": [(14, "Rápido · 14 pasos"), (20, "Equilibrado · 20 pasos"), (24, "Más detalle · 24 pasos")],
        "default_steps": 20, "steps_range": (12, 24),
        "cfg": 7.0, "sampler": "euler", "scheduler": "normal", "guidance": None,
        "negative": True, "latent": "EmptyLatentImage", "reference_denoise": 0.52,
        "min_vram_mb": 4000, "rank": 2,
        "license": "Cada checkpoint tiene su licencia: revísala en su página de Hugging Face.",
    },
    "sdxl": {
        "name": "Stable Diffusion XL",
        "sizes": [("1024x1024", "Cuadrado · 1024 px"), ("832x1216", "Vertical · 832 × 1216"),
                  ("1216x832", "Apaisado · 1216 × 832")],
        "default_size": "1024x1024",
        "steps": [(20, "Rápido · 20 pasos"), (30, "Equilibrado · 30 pasos"), (40, "Más detalle · 40 pasos")],
        "default_steps": 30, "steps_range": (15, 50),
        "cfg": 7.0, "sampler": "dpmpp_2m", "scheduler": "karras", "guidance": None,
        "negative": True, "latent": "EmptyLatentImage", "reference_denoise": 0.55,
        "min_vram_mb": 8000, "rank": 3,
        "license": "SDXL base usa la licencia CreativeML Open RAIL++-M; otros checkpoints SDXL pueden tener la suya.",
    },
    "flux_schnell": {
        "name": "FLUX.1 schnell",
        "sizes": [("1024x1024", "Cuadrado · 1024 px"), ("768x1024", "Vertical · 768 × 1024"),
                  ("1024x768", "Apaisado · 1024 × 768")],
        "default_size": "1024x1024",
        "steps": [(2, "Muy rápido · 2 pasos"), (4, "Equilibrado · 4 pasos"), (8, "Más detalle · 8 pasos")],
        "default_steps": 4, "steps_range": (1, 8),
        "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "guidance": None,
        "negative": False, "latent": "EmptySD3LatentImage", "reference_denoise": 0.65,
        "min_vram_mb": 15500, "rank": 4,
        "license": "Licencia Apache 2.0: permite uso personal y comercial.",
    },
    "flux_dev": {
        "name": "FLUX.1 dev",
        "sizes": [("1024x1024", "Cuadrado · 1024 px"), ("768x1024", "Vertical · 768 × 1024"),
                  ("1024x768", "Apaisado · 1024 × 768")],
        "default_size": "1024x1024",
        "steps": [(15, "Rápido · 15 pasos"), (20, "Equilibrado · 20 pasos"), (28, "Más detalle · 28 pasos")],
        "default_steps": 20, "steps_range": (10, 40),
        "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "guidance": 3.5,
        "negative": False, "latent": "EmptySD3LatentImage", "reference_denoise": 0.65,
        "min_vram_mb": 15500, "rank": 1,
        "license": "Licencia no comercial de FLUX.1 dev: revisa si puedes usarlo en trabajos de pago.",
    },
}

_portable_cache: tuple[Path, Path] | None = None
_gpu_cache: tuple[str | None, int | None] | None = None
_start_lock = threading.Lock()
_comfy_process: subprocess.Popen | None = None


def discover_installation() -> tuple[Path, Path] | None:
    global _portable_cache
    if _portable_cache:
        return _portable_cache
    for portable in (IMAGEGEN_HOME / "ComfyUI_windows_portable", IMAGEGEN_HOME):
        comfy_dir = portable / "ComfyUI"
        python_exe = portable / "python_embeded" / "python.exe"
        if python_exe.is_file() and (comfy_dir / "main.py").is_file():
            _portable_cache = (portable, comfy_dir)
            return _portable_cache
    return None


def checkpoint_dir() -> Path | None:
    found = discover_installation()
    return found[1] / "models" / "checkpoints" if found else None


def checkpoints() -> list[str]:
    folder = checkpoint_dir()
    if not folder or not folder.is_dir():
        return []
    return sorted(p.name for p in folder.glob("*") if p.suffix.lower() in {".safetensors", ".ckpt"})


# --- Tarjeta gráfica -------------------------------------------------------

def gpu_info() -> tuple[str | None, int | None]:
    """Nombre y VRAM (MB) de la mayor GPU NVIDIA. Se calcula una vez."""
    global _gpu_cache
    if _gpu_cache is not None:
        return _gpu_cache
    name: str | None = None
    vram: int | None = None
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0:
            for line in result.stdout.strip().splitlines():
                parts = [part.strip() for part in line.rsplit(",", 1)]
                if len(parts) == 2 and parts[1].isdigit():
                    megabytes = int(parts[1])
                    if vram is None or megabytes > vram:
                        name, vram = parts[0], megabytes
    except (OSError, subprocess.SubprocessError):
        pass
    forced = os.environ.get("RAFAEL_IMAGEGEN_VRAM_MB", "").strip()
    if forced.isdigit():
        vram = int(forced)
    _gpu_cache = (name, vram)
    return _gpu_cache


def lowvram_wanted() -> bool:
    """--lowvram solo en tarjetas pequeñas; si no se detecta la VRAM se mantiene el modo seguro."""
    forced = os.environ.get("RAFAEL_IMAGEGEN_LOWVRAM", "").strip().lower()
    if forced in {"1", "true", "si", "sí", "yes"}:
        return True
    if forced in {"0", "false", "no"}:
        return False
    _, vram = gpu_info()
    return vram is None or vram < 6144


# --- Catálogo de modelos ---------------------------------------------------

def load_overrides() -> dict:
    try:
        data = json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def detect_family(filename: str) -> str:
    lower = filename.lower()
    if "flux" in lower:
        return "flux_schnell" if "schnell" in lower else "flux_dev"
    if "xl" in lower:
        return "sdxl"
    return "sd15"


def model_catalog() -> list[dict]:
    overrides = load_overrides()
    _, vram = gpu_info()
    catalog = []
    for filename in checkpoints():
        extra = overrides.get(filename)
        extra = extra if isinstance(extra, dict) else {}
        family = str(extra.get("family", ""))
        if family not in FAMILIES:
            family = detect_family(filename)
        fam = FAMILIES[family]
        catalog.append({
            "file": filename,
            "label": str(extra.get("label") or Path(filename).stem),
            "family": family,
            "family_name": fam["name"],
            "sizes": [{"value": value, "label": label} for value, label in fam["sizes"]],
            "default_size": fam["default_size"],
            "steps": [{"value": value, "label": label} for value, label in fam["steps"]],
            "default_steps": fam["default_steps"],
            "default_strength": fam["reference_denoise"],
            "min_vram_mb": fam["min_vram_mb"],
            "license": fam["license"],
            "fits": None if vram is None else vram >= fam["min_vram_mb"],
        })
    return catalog


def pick_default(catalog: list[dict]) -> str:
    """Modelo por defecto: el de mayor calidad que cabe en la tarjeta."""
    if not catalog:
        return ""
    wanted = os.environ.get("RAFAEL_IMAGEGEN_DEFAULT_MODEL", "")
    if any(item["file"] == wanted for item in catalog):
        return wanted
    _, vram = gpu_info()
    if vram is None:
        pool = [item for item in catalog if item["family"] == "sd15"]
    else:
        pool = [item for item in catalog if item["fits"]]
    pool = pool or catalog
    return max(pool, key=lambda item: FAMILIES[item["family"]]["rank"])["file"]


def status_payload() -> dict:
    catalog = model_catalog()
    name, vram = gpu_info()
    return {
        "models": [item["file"] for item in catalog],
        "catalog": catalog,
        "default_model": pick_default(catalog),
        "gpu": name,
        "vram_mb": vram,
    }


# --- ComfyUI ---------------------------------------------------------------

def start_comfyui() -> None:
    global _comfy_process
    with _start_lock:
        if _comfy_process and _comfy_process.poll() is None:
            return
        try:
            with _LOCAL_OPENER.open(f"{COMFY_URL}/system_stats", timeout=1):
                return
        except Exception:
            pass
        found = discover_installation()
        if not found:
            return
        portable, comfy_dir = found
        python_exe = portable / "python_embeded" / "python.exe"
        log_path = IMAGEGEN_HOME / "comfyui.log"
        log = log_path.open("a", encoding="utf-8")
        command = [str(python_exe), "-s", str(comfy_dir / "main.py"), "--windows-standalone-build",
                   "--listen", "127.0.0.1", "--port", "8188"]
        if os.environ.get("RAFAEL_COMFY_CPU", "0").strip().lower() in {"1", "true", "yes", "si"}:
            command.append("--cpu")
        elif lowvram_wanted():
            command.append("--lowvram")
        _comfy_process = subprocess.Popen(
            command,
            cwd=comfy_dir,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def comfy_request(path: str, payload: dict | None = None, timeout: float = 10) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        COMFY_URL + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with _LOCAL_OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def prompt_graph(prompt: str, style: str, model: str, family: str, width: int, height: int,
                 steps: int, seed: int, reference_name: str | None, strength: float | None = None) -> dict:
    fam = FAMILIES[family]
    style_text = STYLES.get(style, STYLES["ilustracion"])
    full_prompt = f"{prompt}, {style_text}, high quality"
    graph: dict[str, dict] = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": full_prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {
            "text": NEGATIVE_PROMPT if fam["negative"] else "",
            "clip": ["1", 1],
        }},
        "4": {"class_type": fam["latent"], "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": steps, "cfg": fam["cfg"], "sampler_name": fam["sampler"],
            "scheduler": fam["scheduler"], "denoise": 1.0, "model": ["1", 0],
            "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
        }},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "Rafael", "images": ["6", 0]}},
    }
    if fam["guidance"] is not None:
        graph["10"] = {"class_type": "FluxGuidance", "inputs": {
            "conditioning": ["2", 0], "guidance": fam["guidance"],
        }}
        graph["5"]["inputs"]["positive"] = ["10", 0]
    if reference_name:
        # La foto se reescala al tamaño elegido para no agotar la VRAM con fotos grandes.
        graph["7"] = {"class_type": "LoadImage", "inputs": {"image": reference_name, "upload": "image"}}
        graph["11"] = {"class_type": "ImageScale", "inputs": {
            "image": ["7", 0], "upscale_method": "lanczos", "width": width, "height": height, "crop": "center",
        }}
        graph["8"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["11", 0], "vae": ["1", 2]}}
        graph["5"]["inputs"]["latent_image"] = ["8", 0]
        graph["5"]["inputs"]["denoise"] = fam["reference_denoise"] if strength is None else strength
    return graph


def queue_and_wait(graph: dict) -> tuple[str, str]:
    queued = comfy_request("/prompt", {"prompt": graph}, timeout=30)
    prompt_id = queued.get("prompt_id")
    if not prompt_id:
        raise RuntimeError("ComfyUI no aceptó el flujo de generación.")
    for _ in range(360):
        time.sleep(2)
        history = comfy_request(f"/history/{urllib.parse.quote(prompt_id)}", timeout=20)
        item = history.get(prompt_id, {})
        outputs = item.get("outputs", {})
        for node_output in outputs.values():
            images = node_output.get("images", [])
            if images:
                image = images[0]
                return image["filename"], image.get("subfolder", "")
        if item.get("status", {}).get("status_str") == "error":
            raise RuntimeError("ComfyUI encontró un error al generar. Revisa comfyui.log.")
    raise TimeoutError("La generación sigue en curso. Espera un poco y revisa la cola de ComfyUI.")


class Handler(BaseHTTPRequestHandler):
    server_version = "RafaelImages/2.1"

    def log_message(self, fmt: str, *args: object) -> None:
        try:
            with (ROOT / "rafael_imagegen.log").open("a", encoding="utf-8") as log:
                log.write((fmt % args) + "\n")
        except OSError:
            return

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def guard(self) -> bool:
        """Solo atiende peticiones de la propia página del generador (evita que otra web use el servicio local)."""
        host = (self.headers.get("Host") or "").lower()
        origin = self.headers.get("Origin")
        if host not in ALLOWED_HOSTS or (origin is not None and origin.lower() not in ALLOWED_ORIGINS):
            self.send_json(403, {"error": "Petición rechazada: el generador solo acepta peticiones de su propia página en este PC."})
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
        path = urllib.parse.urlsplit(self.path)
        if path.path == "/":
            body = UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path.path == "/api/status":
            info = status_payload()
            try:
                start_comfyui()
                stats = comfy_request("/system_stats", timeout=3)
                self.send_json(200, {"comfy": True, "ready": bool(info["models"]), "stats": stats, **info})
            except Exception as error:
                self.send_json(503, {"comfy": False, "ready": False, "error": str(error), **info})
            return
        if path.path == "/api/image":
            query = urllib.parse.parse_qs(path.query)
            filename = Path(query.get("filename", [""])[0]).name
            subfolder = query.get("subfolder", [""])[0]
            found = discover_installation()
            if not found or not filename or subfolder not in {"", "output"}:
                self.send_json(404, {"error": "No se encontró la imagen."})
                return
            output = found[1] / "output"
            image_path = (output / subfolder / filename).resolve()
            if output.resolve() not in image_path.parents or not image_path.is_file():
                self.send_json(404, {"error": "No se encontró la imagen."})
                return
            body = image_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_json(404, {"error": "Ruta no encontrada."})

    def do_POST(self) -> None:
        if not self.guard():
            return
        if urllib.parse.urlsplit(self.path).path != "/api/generate":
            self.send_json(404, {"error": "Ruta no encontrada."})
            return
        reference_path: Path | None = None
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_REQUEST_BYTES:
                raise ValueError("La solicitud está vacía o supera los 18 MB.")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            prompt = str(payload.get("prompt", "")).strip()
            if not prompt or len(prompt) > 1500:
                raise ValueError("Escribe una descripción de hasta 1500 caracteres.")
            catalog = model_catalog()
            if not catalog:
                raise ValueError("No hay modelos en models/checkpoints de ComfyUI.")
            by_file = {item["file"]: item for item in catalog}
            model = str(payload.get("model") or "").strip() or pick_default(catalog)
            if model not in by_file:
                raise ValueError("No se encuentra el modelo seleccionado.")
            entry = by_file[model]
            family = entry["family"]
            fam = FAMILIES[family]
            sizes = {value: tuple(int(part) for part in value.split("x")) for value, _ in fam["sizes"]}
            width, height = sizes.get(str(payload.get("size", "")), sizes[fam["default_size"]])
            low, high = fam["steps_range"]
            steps = max(low, min(high, int(payload.get("steps", fam["default_steps"]))))
            style = str(payload.get("style", "ilustracion"))
            strength = None
            if payload.get("strength") not in (None, ""):
                try:
                    strength = max(0.2, min(0.95, float(payload["strength"])))
                except (TypeError, ValueError):
                    raise ValueError("La fuerza del cambio debe ser un número entre 0,2 y 0,95.") from None
            reference_name = None
            image_data = payload.get("reference")
            if image_data:
                if not isinstance(image_data, str) or len(image_data) > 15 * 1024 * 1024:
                    raise ValueError("La foto de referencia supera el límite de 10 MB.")
                encoded = image_data.split(",", 1)[-1]
                raw = base64.b64decode(encoded, validate=True)
                if len(raw) > 10 * 1024 * 1024:
                    raise ValueError("La foto de referencia supera el límite de 10 MB.")
                found = discover_installation()
                if not found:
                    raise RuntimeError("No se encontró ComfyUI.")
                ext = str(payload.get("reference_name", "")).lower().rsplit(".", 1)[-1]
                ext = ext if ext in {"png", "jpg", "jpeg", "webp"} else "png"
                reference_name = f"rafael-reference-{uuid.uuid4().hex}.{ext}"
                reference_path = found[1] / "input" / reference_name
                reference_path.parent.mkdir(parents=True, exist_ok=True)
                reference_path.write_bytes(raw)
            graph = prompt_graph(prompt, style, model, family, width, height, steps,
                                 secrets.randbelow(2**32), reference_name, strength)
            filename, subfolder = queue_and_wait(graph)
            self.send_json(200, {
                "filename": filename, "subfolder": subfolder, "model": model,
                "image_url": "/api/image?" + urllib.parse.urlencode({"filename": filename, "subfolder": subfolder}),
            })
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
        except Exception as error:
            self.send_json(502, {"error": f"Rafael no pudo generar la imagen: {error}"})
        finally:
            if reference_path:
                try:
                    reference_path.unlink(missing_ok=True)
                except OSError:
                    pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
