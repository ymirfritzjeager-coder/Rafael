from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

APP_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Rafael"
CONFIG_FILE = APP_DATA / "life_mcp.json"
DEFAULTS = {
    "notion": {"name": "Notion", "url": "https://mcp.notion.com/mcp"},
    "gmail": {"name": "Gmail", "url": "https://gmailmcp.googleapis.com/mcp/v1"},
    "obsidian": {"name": "Obsidian", "url": "http://127.0.0.1:27123/mcp"},
    "perplexity": {"name": "Perplexity", "url": "https://api.perplexity.ai/mcp"},
    "interactive_brokers": {"name": "Interactive Brokers", "url": "https://api.ibkr.com/v1/api/mcp-public"},
}
_PROTOCOL = "2025-03-26"
_lock = threading.RLock()
_ids = iter(range(1, 2**62))


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise RuntimeError("El almacenamiento seguro solo está habilitado en Windows.")
    source = ctypes.create_string_buffer(data)
    source_blob = _Blob(len(data), ctypes.cast(source, ctypes.POINTER(ctypes.c_byte)))
    result_blob = _Blob()
    crypt = ctypes.windll.crypt32
    if protect:
        ok = crypt.CryptProtectData(ctypes.byref(source_blob), "Rafael MCP", None, None, None, 0x1, ctypes.byref(result_blob))
    else:
        ok = crypt.CryptUnprotectData(ctypes.byref(source_blob), None, None, None, None, 0x1, ctypes.byref(result_blob))
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result_blob.pbData, result_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result_blob.pbData)


def _read_config() -> dict:
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    result = {}
    for key, default in DEFAULTS.items():
        entry = raw.get(key, {}) if isinstance(raw, dict) else {}
        token = ""
        encrypted = entry.get("token_dpapi", "") if isinstance(entry, dict) else ""
        if encrypted:
            try:
                token = _dpapi(base64.b64decode(encrypted), False).decode("utf-8")
            except Exception:
                token = ""
        oauth = {}
        oauth_blob = entry.get("oauth_dpapi", "") if isinstance(entry, dict) else ""
        if oauth_blob:
            try:
                oauth = json.loads(_dpapi(base64.b64decode(oauth_blob), False).decode("utf-8"))
            except Exception:
                oauth = {}
        result[key] = {"name": default["name"], "url": str(entry.get("url") or default["url"]), "token": token, "oauth": oauth if isinstance(oauth, dict) else {}}
    return result


def _save_config(config: dict) -> None:
    APP_DATA.mkdir(parents=True, exist_ok=True)
    stored = {}
    for key, default in DEFAULTS.items():
        entry = config[key]
        token = entry.get("token", "")
        oauth = entry.get("oauth", {})
        stored[key] = {
            "url": entry["url"],
            "token_dpapi": base64.b64encode(_dpapi(token.encode("utf-8"), True)).decode("ascii") if token else "",
            "oauth_dpapi": base64.b64encode(_dpapi(json.dumps(oauth, ensure_ascii=False).encode("utf-8"), True)).decode("ascii") if oauth else "",
        }
    temp = CONFIG_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, CONFIG_FILE)

def save_oauth(provider: str, token: str, oauth: dict) -> dict:
    if provider not in DEFAULTS or not token or not isinstance(oauth, dict):
        raise ValueError("Autorización no válida.")
    with _lock:
        config = _read_config()
        config[provider]["token"] = token
        config[provider]["oauth"] = oauth
        _save_config(config)
    return connection_status()

def _refresh_if_needed(provider: str, entry: dict) -> dict:
    oauth = entry.get("oauth") or {}
    refresh_token = oauth.get("refresh_token")
    expiry = float(oauth.get("expires_at") or 0)
    if not refresh_token or not expiry or expiry > time.time() + 90:
        return entry
    form = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": oauth.get("client_id", "")}
    if oauth.get("resource"):
        form["resource"] = oauth["resource"]
    secret = oauth.get("client_secret", "")
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    if secret and oauth.get("token_auth_method") == "client_secret_basic":
        headers["Authorization"] = "Basic " + base64.b64encode(f"{oauth['client_id']}:{secret}".encode()).decode("ascii")
    elif secret:
        form["client_secret"] = secret
    endpoint = urlsplit(oauth.get("token_endpoint", ""))
    if endpoint.scheme != "https" or not endpoint.hostname:
        raise RuntimeError("La dirección del proveedor OAuth no es segura; vuelve a conectar el servicio.")
    request = urllib.request.Request(oauth["token_endpoint"], data=urllib.parse.urlencode(form).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            refreshed = json.loads(response.read(500_000).decode("utf-8"))
    except Exception as error:
        raise RuntimeError(f"La autorización de {entry['name']} caducó. Vuelve a conectarla desde Configuración.") from error
    if not refreshed.get("access_token"):
        raise RuntimeError(f"{entry['name']} no devolvió un token de acceso renovado.")
    oauth["refresh_token"] = refreshed.get("refresh_token") or refresh_token
    oauth["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
    with _lock:
        config = _read_config()
        config[provider]["token"] = refreshed["access_token"]
        config[provider]["oauth"] = oauth
        _save_config(config)
        entry = config[provider]
    return entry

def connection_status() -> dict:
    with _lock:
        config = _read_config()
    statuses = {}
    for key, entry in config.items():
        is_oauth = bool(entry.get("oauth"))
        statuses[key] = {
            "name": entry["name"],
            "url": entry["url"],
            "configured": bool(entry["token"]),
            "auth_type": "OAuth" if is_oauth else ("Bearer" if entry["token"] else ""),
            "status": ("Conectado · OAuth" if is_oauth and entry["token"] else ("Credencial Bearer guardada · comprobar" if entry["token"] else "Requiere autorización")),
        }
    return {"providers": statuses, "mode": "Lectura y escritura con confirmación por acción"}


def save_connection(provider: str, url: str, token: str) -> dict:
    if provider not in DEFAULTS:
        raise ValueError("Proveedor desconocido.")
    url = (url or "").strip()
    token = (token or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password or len(url) > 2048:
        raise ValueError("Introduce una dirección HTTP o HTTPS válida.")
    if parts.scheme != "https" and parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Las conexiones externas deben usar HTTPS.")
    if len(token) > 16_384:
        raise ValueError("La credencial es demasiado larga.")
    with _lock:
        config = _read_config()
        if url != config[provider]["url"]:
            config[provider]["token"] = ""
            config[provider]["oauth"] = {}
        config[provider]["url"] = url
        if token:
            config[provider]["token"] = token
            config[provider]["oauth"] = {}
        _save_config(config)
    return connection_status()

def _parse_response(response) -> tuple[dict, str | None]:
    content_type = response.headers.get("Content-Type", "")
    body = response.read(4_000_000).decode("utf-8", "replace")
    session_id = response.headers.get("Mcp-Session-Id")
    if "text/event-stream" in content_type:
        events = []
        for line in body.splitlines():
            if line.startswith("data:"):
                data = line[5:].strip()
                if data and data != "[DONE]":
                    try:
                        events.append(json.loads(data))
                    except ValueError:
                        continue
        if not events:
            raise RuntimeError("El servidor MCP devolvió un evento vacío.")
        return events[-1], session_id
    if not body.strip():
        return {}, session_id
    try:
        return json.loads(body), session_id
    except ValueError as exc:
        raise RuntimeError("El servidor MCP devolvió una respuesta no válida.") from exc


def _post(entry: dict, payload: dict, session_id: str | None = None) -> tuple[dict, str | None]:
    url = entry["url"]
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if entry["token"]:
        headers["Authorization"] = f"Bearer {entry['token']}"
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if urlsplit(url).hostname in {"127.0.0.1", "localhost", "::1"} else urllib.request.build_opener()
        with opener.open(request, timeout=25) as response:
            return _parse_response(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read(1200).decode("utf-8", "replace")
        if exc.code in {401, 403}:
            raise RuntimeError("El servidor rechazó la autorización. Revisa la conexión y vuelve a autorizarla.") from exc
        raise RuntimeError(f"Error HTTP {exc.code} del servidor MCP: {detail[:500]}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"No se pudo alcanzar el servidor MCP: {exc.reason}") from exc


def _initialize(entry: dict) -> tuple[str | None, dict]:
    request_id = next(_ids)
    init = {
        "jsonrpc": "2.0", "id": request_id, "method": "initialize",
        "params": {"protocolVersion": _PROTOCOL, "capabilities": {}, "clientInfo": {"name": "Rafael", "version": "1.0"}},
    }
    result, session_id = _post(entry, init)
    if result.get("error"):
        raise RuntimeError(str(result["error"].get("message", "Falló la inicialización MCP.")))
    if not result.get("result"):
        raise RuntimeError("El servidor MCP no completó la inicialización.")
    _post(entry, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session_id)
    return session_id, result["result"]


def list_tools(provider: str) -> dict:
    if provider not in DEFAULTS:
        raise ValueError("Proveedor desconocido.")
    with _lock:
        entry = _read_config()[provider]
    entry = _refresh_if_needed(provider, entry)
    if not entry["token"] and provider != "obsidian":
        raise RuntimeError(f"{entry['name']} requiere configurar autorización MCP.")
    session_id, server = _initialize(entry)
    result, _ = _post(entry, {"jsonrpc": "2.0", "id": next(_ids), "method": "tools/list", "params": {}}, session_id)
    if result.get("error"):
        raise RuntimeError(str(result["error"].get("message", "No se pudieron listar las herramientas.")))
    tools = result.get("result", {}).get("tools", [])
    safe_tools = []
    for tool in tools[:100]:
        annotations = tool.get("annotations") or {}
        safe_tools.append({
            "name": str(tool.get("name", ""))[:160],
            "description": str(tool.get("description", ""))[:1000],
            "inputSchema": tool.get("inputSchema", {"type": "object", "properties": {}}),
            "readOnly": bool(annotations.get("readOnlyHint", False)),
            "destructive": bool(annotations.get("destructiveHint", False)),
        })
    return {"provider": provider, "name": entry["name"], "tools": safe_tools, "server": server.get("serverInfo", {})}


def call_tool(provider: str, name: str, arguments: dict, approved: bool = False) -> dict:
    if provider not in DEFAULTS:
        raise ValueError("Proveedor desconocido.")
    if not isinstance(name, str) or not name or len(name) > 160 or not isinstance(arguments, dict):
        raise ValueError("Llamada MCP no válida.")
    tool_index = list_tools(provider)
    tool = next((item for item in tool_index["tools"] if item["name"] == name), None)
    if not tool:
        raise ValueError("La herramienta no pertenece a la lista anunciada por el servidor.")
    if (not tool["readOnly"] or tool["destructive"]) and not approved:
        raise PermissionError("Confirma esta acción de escritura antes de ejecutarla.")
    with _lock:
        entry = _read_config()[provider]
    entry = _refresh_if_needed(provider, entry)
    session_id, _ = _initialize(entry)
    response, _ = _post(entry, {
        "jsonrpc": "2.0", "id": next(_ids), "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }, session_id)
    if response.get("error"):
        raise RuntimeError(str(response["error"].get("message", "Falló la llamada MCP.")))
    return response.get("result", {})

