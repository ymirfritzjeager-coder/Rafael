from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import urlsplit

import rafael_mcp

_pending: dict[str, dict] = {}
_lock = threading.RLock()
_GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def _url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("El servidor de autorización debe proporcionar una dirección HTTPS segura.")


def _json_request(url: str, data: dict | None = None, headers: dict | None = None) -> dict:
    _url(url)
    body = None if data is None else json.dumps(data).encode("utf-8")
    req_headers = {"Accept": "application/json", **(headers or {})}
    if body is not None:
        req_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=req_headers, method="GET" if data is None else "POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read(1_000_000).decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read(1200).decode("utf-8", "replace")
        raise RuntimeError(f"Autorización HTTP {error.code}: {detail[:400]}") from error


def _discover_resource_metadata(resource_url: str) -> tuple[dict, str | None]:
    parsed = urlsplit(resource_url)
    path = parsed.path.rstrip("/")
    candidates = []
    if path:
        candidates.append(urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/.well-known/oauth-protected-resource" + path, "", "")))
    candidates.append(urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/.well-known/oauth-protected-resource", "", "")))
    challenge_url = None
    try:
        request = urllib.request.Request(resource_url, data=b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"Rafael","version":"1.0"}}}', headers={"Content-Type":"application/json", "Accept": "application/json, text/event-stream"}, method="POST")
        with urllib.request.urlopen(request, timeout=12):
            pass
    except urllib.error.HTTPError as error:
        header = error.headers.get("WWW-Authenticate", "")
        for part in header.split(","):
            if "resource_metadata=" in part:
                challenge_url = part.split("resource_metadata=", 1)[1].strip().strip('"')
                break
    except Exception:
        pass
    if challenge_url:
        _url(challenge_url)
        candidates.insert(0, challenge_url)
    for candidate in candidates:
        try:
            metadata = _json_request(candidate)
            if metadata.get("authorization_servers"):
                return metadata, candidate
        except Exception:
            continue
    raise RuntimeError("Rafael no pudo descubrir el inicio de sesión de este servidor MCP. Comprueba su URL y que admita OAuth MCP.")


def _issuer_metadata(issuer: str) -> dict:
    _url(issuer)
    parsed = urlsplit(issuer.rstrip("/"))
    base_path = parsed.path.rstrip("/")
    candidates = [
        urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/.well-known/oauth-authorization-server" + base_path, "", "")),
        urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, base_path + "/.well-known/openid-configuration", "", "")),
        urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/.well-known/openid-configuration", "", "")),
    ]
    for candidate in candidates:
        try:
            metadata = _json_request(candidate)
            if metadata.get("authorization_endpoint") and metadata.get("token_endpoint"):
                return metadata
        except Exception:
            continue
    raise RuntimeError("El proveedor no publicó los puntos de autorización OAuth esperados.")


def start(provider: str, port: int, client_id: str = "", client_secret: str = "", server_url: str = "") -> dict:
    if provider not in {"notion", "gmail", "interactive_brokers"}:
        raise ValueError("Este servicio no usa inicio de sesión OAuth desde Rafael.")
    config = rafael_mcp._read_config()[provider]
    if server_url:
        rafael_mcp.save_connection(provider, server_url, "")
        config = rafael_mcp._read_config()[provider]
    if provider == "gmail" and not client_id:
        raise ValueError("Para Gmail, introduce el Client ID de Google Cloud. Registra exactamente la dirección de retorno que muestra Configuración.")
    callback = f"http://127.0.0.1:{int(port)}/oauth/callback"
    resource_meta, _ = _discover_resource_metadata(config["url"])
    issuer = resource_meta["authorization_servers"][0]
    metadata = _issuer_metadata(issuer)
    _url(metadata["authorization_endpoint"])
    _url(metadata["token_endpoint"])
    registered = {}
    if client_id:
        registered = {"client_id": client_id, "client_secret": client_secret}
    elif metadata.get("registration_endpoint"):
        registered = _json_request(metadata["registration_endpoint"], {
            "client_name": "Rafael · asistente local",
            "redirect_uris": [callback],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "application_type": "native",
        })
    else:
        raise RuntimeError("El servidor no permite registrar Rafael automáticamente. Indica el Client ID y crea esta URL de retorno en el proveedor OAuth.")
    client_id = registered.get("client_id") or client_id
    if not client_id:
        raise RuntimeError("El registro OAuth no devolvió un Client ID.")
    secret = registered.get("client_secret") or client_secret
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    scopes = _GMAIL_SCOPE if provider == "gmail" else ""
    query = {
        "response_type": "code", "client_id": client_id, "redirect_uri": callback,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "resource": resource_meta.get("resource") or config["url"],
    }
    if scopes:
        query["scope"] = scopes
    if provider == "gmail":
        query["access_type"] = "offline"
        query["prompt"] = "consent"
    with _lock:
        _pending[state] = {
            "provider": provider, "redirect_uri": callback, "verifier": verifier,
            "client_id": client_id, "client_secret": secret,
            "auth_endpoint": metadata["authorization_endpoint"],
            "token_endpoint": metadata["token_endpoint"],
            "token_auth_method": registered.get("token_endpoint_auth_method") or ("client_secret_post" if provider == "gmail" else ((metadata.get("token_endpoint_auth_methods_supported") or ["none"])[0])),
            "resource": resource_meta.get("resource") or config["url"],
            "url": config["url"], "created": time.time(),
        }
        for old_state, record in list(_pending.items()):
            if time.time() - record.get("created", 0) > 600:
                _pending.pop(old_state, None)
    return {"authorization_url": metadata["authorization_endpoint"] + "?" + urllib.parse.urlencode(query), "redirect_uri": callback}


def finish(state: str, code: str = "", error: str = "") -> str:
    with _lock:
        pending = _pending.pop(state, None)
    if not pending:
        raise ValueError("La autorización ha caducado. Iníciala otra vez desde Configuración.")
    if error:
        raise ValueError("El proveedor canceló la autorización: " + error[:200])
    if not code:
        raise ValueError("El proveedor no devolvió el código de autorización.")
    form = {
        "grant_type": "authorization_code", "code": code,
        "redirect_uri": pending["redirect_uri"], "client_id": pending["client_id"],
        "code_verifier": pending["verifier"],
        "resource": pending["resource"],
    }
    secret = pending.get("client_secret", "")
    method = pending.get("token_auth_method", "none")
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
    if secret and method == "client_secret_basic":
        headers["Authorization"] = "Basic " + base64.b64encode(f"{pending['client_id']}:{secret}".encode()).decode("ascii")
    elif secret and method == "client_secret_post":
        form["client_secret"] = secret
    request = urllib.request.Request(pending["token_endpoint"], data=urllib.parse.urlencode(form).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            tokens = json.loads(response.read(500_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(1200).decode("utf-8", "replace")
        raise RuntimeError(f"El proveedor no completó OAuth ({exc.code}): {detail[:400]}") from exc
    if not tokens.get("access_token"):
        raise RuntimeError("El proveedor no devolvió un token de acceso.")
    oauth = {
        "refresh_token": tokens.get("refresh_token", ""),
        "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
        "token_endpoint": pending["token_endpoint"],
        "token_auth_method": method,
        "client_id": pending["client_id"],
        "client_secret": secret,
    }
    rafael_mcp.save_oauth(pending["provider"], tokens["access_token"], oauth)
    return pending["provider"]