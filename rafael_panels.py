from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

APP_DATA = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Rafael"
ITEMS_FILE = APP_DATA / "life_items.json"
_lock = threading.RLock()
_HEADERS = {"User-Agent": "RafaelPanels/1.0", "Accept": "application/json, application/rss+xml, application/atom+xml, application/xml, text/xml, */*"}


def _open(url: str, timeout: float = 12) -> bytes:
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(3_000_000)


def _read_items() -> dict:
    try:
        data = json.loads(ITEMS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    return {"tasks": data.get("tasks", [])[:500], "events": data.get("events", [])[:500]}


def _write_items(data: dict) -> None:
    APP_DATA.mkdir(parents=True, exist_ok=True)
    temp = ITEMS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, ITEMS_FILE)


def get_items() -> dict:
    with _lock:
        data = _read_items()
    return data


def update_items(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Acción no válida.")
    action = str(payload.get("action", ""))
    with _lock:
        data = _read_items()
        if action == "add_task":
            title = re.sub(r"\s+", " ", str(payload.get("title", ""))).strip()
            if not title or len(title) > 180:
                raise ValueError("Escribe una tarea de hasta 180 caracteres.")
            priority = payload.get("priority", "normal")
            if priority not in {"alta", "normal", "baja"}:
                priority = "normal"
            due = str(payload.get("due", "")).strip()
            if due and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2})?", due):
                raise ValueError("La fecha de la tarea no es válida.")
            data["tasks"].append({"id": os.urandom(8).hex(), "title": title, "priority": priority, "due": due, "done": False, "created": datetime.now().astimezone().isoformat(timespec="minutes")})
        elif action in {"toggle_task", "delete_task"}:
            item_id = str(payload.get("id", ""))
            item = next((x for x in data["tasks"] if x.get("id") == item_id), None)
            if not item:
                raise ValueError("No se encontró la tarea.")
            if action == "toggle_task":
                item["done"] = not bool(item.get("done"))
            else:
                data["tasks"].remove(item)
        elif action == "add_event":
            title = re.sub(r"\s+", " ", str(payload.get("title", ""))).strip()
            day = str(payload.get("day", "")).strip()
            start = str(payload.get("start", "")).strip()
            end = str(payload.get("end", "")).strip()
            if not title or len(title) > 180 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not re.fullmatch(r"\d{2}:\d{2}", start):
                raise ValueError("Indica el nombre, la fecha y la hora del evento.")
            if end and not re.fullmatch(r"\d{2}:\d{2}", end):
                raise ValueError("La hora final no es válida.")
            data["events"].append({"id": os.urandom(8).hex(), "title": title, "day": day, "start": start, "end": end})
        elif action == "delete_event":
            item_id = str(payload.get("id", ""))
            item = next((x for x in data["events"] if x.get("id") == item_id), None)
            if not item:
                raise ValueError("No se encontró el evento.")
            data["events"].remove(item)
        else:
            raise ValueError("Acción no reconocida.")
        _write_items(data)
        return data


def weather(location: str = "Maó") -> dict:
    location = re.sub(r"[^A-Za-zÀ-ÿ0-9 ,.'-]", "", str(location)).strip()[:80] or "Maó"
    normalized = location.casefold().translate(str.maketrans("áéíóú", "aeiou"))
    # Open-Meteo fuzzy search can resolve Maó to a different country; anchor Menorca explicitly.
    menorca_places = {
        "mao": (39.8885, 4.2658, "Maó, Menorca, España"),
        "mahon": (39.8885, 4.2658, "Maó, Menorca, España"),
        "menorca": (39.8885, 4.2658, "Maó, Menorca, España"),
        "ciutadella": (40.0011, 3.8414, "Ciutadella de Menorca, España"),
        "ciutadella de menorca": (40.0011, 3.8414, "Ciutadella de Menorca, España"),
    }
    local = menorca_places.get(normalized)
    if local:
        latitude, longitude, place_name = local
    else:
        geo_query = urllib.parse.urlencode({"name": location, "count": 1, "language": "es", "format": "json"})
        geo = json.loads(_open("https://geocoding-api.open-meteo.com/v1/search?" + geo_query).decode("utf-8"))
        results = geo.get("results") or []
        if not results:
            raise RuntimeError("No se encontró esa localidad.")
        place = results[0]
        latitude, longitude = place["latitude"], place["longitude"]
        place_name = ", ".join(x for x in [place.get("name"), place.get("admin1"), place.get("country")] if x)
    query = urllib.parse.urlencode({
        "latitude": latitude, "longitude": longitude,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto", "forecast_days": 1,
    })
    forecast = json.loads(_open("https://api.open-meteo.com/v1/forecast?" + query).decode("utf-8"))
    return {"location": place_name, "current": forecast.get("current", {}), "daily": forecast.get("daily", {}), "updated": datetime.now().astimezone().isoformat(timespec="minutes")}

def kraken_prices() -> dict:
    # Public market data only; no account key and no trading endpoints.
    query = urllib.parse.urlencode({"pair": "BTC/EUR,ETH/EUR,SOL/EUR", "assetVersion": "1"})
    payload = json.loads(_open("https://api.kraken.com/0/public/Ticker?" + query).decode("utf-8"))
    errors = payload.get("error") or []
    if errors:
        raise RuntimeError("; ".join(str(x) for x in errors))
    result = payload.get("result", {})
    symbols = {"BTC": "Bitcoin", "ETH": "Ethereum", "SOL": "Solana"}
    prices = []
    for pair, ticker in result.items():
        base = pair.split("/")[0].upper()
        prices.append({"symbol": base, "name": symbols.get(base, base), "pair": pair, "last": ticker.get("c", [""])[0], "high": ticker.get("h", [""])[1], "low": ticker.get("l", [""])[1], "change_pct": _change(ticker.get("o"), ticker.get("c", [""])[0])})
    return {"prices": prices, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "Kraken Spot REST · público"}


def _change(open_value, last_value) -> float | None:
    try:
        opening = float(open_value)
        last = float(last_value)
        return round((last / opening - 1) * 100, 2) if opening else None
    except (TypeError, ValueError):
        return None


def _google_news_url(domain: str) -> str:
    query = urllib.parse.urlencode({"q": "site:" + domain, "hl": "es", "gl": "ES", "ceid": "ES:es"})
    return "https://news.google.com/rss/search?" + query


NEWS_SOURCES = [
    ("Menorca · Es Diari", _google_news_url("menorca.info")),
    ("El Economista", _google_news_url("eleconomista.es")),
]


def _tag_text(node, name: str) -> str:
    found = node.find(name)
    return html.unescape(" ".join("".join(found.itertext()).split())) if found is not None else ""


def _feed(url: str, source: str) -> dict:
    root = ET.fromstring(_open(url))
    entries = root.findall(".//item")
    if not entries:
        entries = root.findall(".//{*}entry")
    items = []
    for entry in entries[:8]:
        title = _tag_text(entry, "title")
        link = _tag_text(entry, "link")
        if not link:
            link_node = entry.find("{*}link")
            if link_node is not None:
                link = link_node.attrib.get("href", "")
        summary = _tag_text(entry, "description") or _tag_text(entry, "{*}summary") or _tag_text(entry, "{*}content")
        summary = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(summary)).split())
        published = _tag_text(entry, "pubDate") or _tag_text(entry, "{*}published") or _tag_text(entry, "{*}updated")
        if title and link.startswith(("http://", "https://")):
            items.append({"title": title[:300], "link": link[:2048], "summary": summary[:400], "published": published[:100], "source": source})
    return {"source": source, "items": items}


def news() -> dict:
    feeds = []
    errors = []
    for source, url in NEWS_SOURCES:
        try:
            feeds.append(_feed(url, source))
        except Exception as error:
            errors.append({"source": source, "error": str(error)[:300]})
    return {"feeds": feeds, "errors": errors, "updated": datetime.now().astimezone().isoformat(timespec="minutes")}



def _unwrap_mcp(result: dict):
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    for block in result.get("content", []):
        if isinstance(block, dict) and block.get("type") == "text":
            text = str(block.get("text", ""))
            try:
                return json.loads(text)
            except ValueError:
                return {"text": text}
    return result


def notion_search(query: str) -> dict:
    import rafael_mcp
    query = re.sub(r"\\s+", " ", str(query)).strip()[:300]
    if not query:
        raise ValueError("Escribe qué quieres buscar en Notion.")
    tool_index = rafael_mcp.list_tools("notion")
    tool = next((x for x in tool_index["tools"] if x["name"] in {"notion-search", "search"} or x["name"].endswith("-search")), None)
    if not tool:
        raise RuntimeError("El servidor MCP de Notion no anuncia una herramienta de búsqueda.")
    props = (tool.get("inputSchema") or {}).get("properties", {})
    args = {"query": query} if "query" in props else {}
    if "filter_type" in props:
        args["filter_type"] = "page"
    elif "filter" in props and isinstance(props["filter"], dict):
        args["filter"] = {"property": "object", "value": "page"}
    result = rafael_mcp.call_tool("notion", tool["name"], args, approved=True)
    data = _unwrap_mcp(result)
    return {"query": query, "tool": tool["name"], "data": data}


def important_unread_mail() -> dict:
    import rafael_mcp
    result = rafael_mcp.call_tool("gmail", "search_threads", {
        "query": "is:unread is:important in:inbox",
        "pageSize": 10,
        "view": "THREAD_VIEW_MINIMAL",
    })
    data = _unwrap_mcp(result)
    threads = data.get("threads", []) if isinstance(data, dict) else []
    emails = []
    for thread in threads[:10]:
        if not isinstance(thread, dict):
            continue
        messages = thread.get("messages") or []
        recent = messages[-1] if messages and isinstance(messages[-1], dict) else {}
        subject = thread.get("subject") or recent.get("subject") or "(sin asunto)"
        sender = thread.get("sender") or recent.get("sender") or recent.get("from") or ""
        if isinstance(sender, dict):
            sender = sender.get("displayName") or sender.get("emailAddress") or sender.get("name") or ""
        if isinstance(sender, list):
            sender = ", ".join(str(x.get("displayName") or x.get("emailAddress") or x) if isinstance(x, dict) else str(x) for x in sender)
        emails.append({
            "sender": str(sender)[:250],
            "subject": str(subject)[:400],
            "snippet": str(thread.get("snippet") or recent.get("snippet") or "")[:500],
            "date": str(thread.get("date") or recent.get("date") or "")[:100],
            "url": str(thread.get("viewUrl") or recent.get("viewUrl") or "")[:2048],
            "unread": "UNREAD" in (thread.get("labelIds") or recent.get("labelIds") or []),
        })
    return {"emails": emails, "count": data.get("resultCountEstimate", len(emails)) if isinstance(data, dict) else len(emails), "updated": datetime.now().astimezone().isoformat(timespec="minutes")}

def ibkr_status() -> dict:
    # The official IBKR remote MCP uses OAuth; Rafael currently needs the user to authorize it.
    try:
        request = urllib.request.Request("https://api.ibkr.com/v1/api/mcp-public", headers={"Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(request, timeout=8) as response:
            return {"available": True, "status": "Servidor disponible; falta completar OAuth en Rafael.", "url": "https://api.ibkr.com/v1/api/mcp-public"}
    except Exception:
        return {"available": False, "status": "Requiere iniciar sesión y autorizar el servidor MCP de IBKR.", "url": "https://api.ibkr.com/v1/api/mcp-public"}

