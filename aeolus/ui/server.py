"""AG-UI Protocol Server & Visual Control Center for AEOLUS and PhantomLayer."""
from __future__ import annotations

import http.server
import json
import math
import os
import queue
import socketserver
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from ..config import Config
from ..llm import create_llm
from ..marshal import Marshal
from ..runtime import Runtime

# Try importing official ag_ui protocol library
try:
    from ag_ui._generated.models import (
        CustomEvent,
        EventType,
        RunFinishedEvent,
        RunStartedEvent,
        StepFinishedEvent,
        StepStartedEvent,
    )
    from ag_ui.encoder import EventEncoder
    AG_UI_AVAILABLE = True
except ImportError:
    AG_UI_AVAILABLE = False


STATIC_DIR = Path(__file__).parent / "static"


class SSEBroadcaster:
    """Manages active SSE subscriber queues and broadcasts AG-UI events with sequence tracking."""

    def __init__(self, buffer_size: int = 500):
        self._subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._buffer: list[tuple[int, str]] = []  # (event_id, payload)
        self._buffer_size = buffer_size
        if AG_UI_AVAILABLE:
            self._encoder = EventEncoder()
        else:
            self._encoder = None

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def broadcast(self, event_type: str, data: dict[str, Any]):
        with self._lock:
            self._seq += 1
            seq = self._seq

            if AG_UI_AVAILABLE and hasattr(EventType, event_type.upper()):
                try:
                    ev = CustomEvent(
                        type=EventType.CUSTOM,
                        name=event_type,
                        data=data
                    )
                    payload = self._encoder.encode(ev)
                except Exception:
                    payload = f"id: {seq}\nevent: {event_type}\ndata: {json.dumps(data)}\n\n"
            else:
                payload = f"id: {seq}\nevent: {event_type}\ndata: {json.dumps(data)}\n\n"

            # Cache in replay ring buffer
            self._buffer.append((seq, payload))
            if len(self._buffer) > self._buffer_size:
                self._buffer.pop(0)

            stale = []
            for q in self._subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    stale.append(q)
            for q in stale:
                self._subscribers.remove(q)

    def get_events_since(self, last_id: int) -> list[str]:
        """Returns payloads for all buffered events with sequence greater than last_id."""
        with self._lock:
            return [payload for seq, payload in self._buffer if seq > last_id]


broadcaster = SSEBroadcaster()


class PipelineManager:
    """Manages background pipeline execution with pause/stop/resume and double-start protection."""

    def __init__(self):
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {
            "status": "idle",  # "idle" | "running" | "paused" | "stopped"
            "release": None,
            "ticket": None,
            "stage": None,
            "progress": {"total": 0, "completed": 0, "merged": 0, "parked": 0},
            "started_at": 0.0,
            "error": None,
        }
        self.stop_requested = threading.Event()
        self.pause_requested = threading.Event()
        self.active_thread: threading.Thread | None = None

    def is_running(self) -> bool:
        with self._lock:
            return self.state["status"] == "running"

    def start(self, release: str, fn) -> tuple[bool, str]:
        with self._lock:
            if self.state["status"] == "running":
                return False, "A pipeline run is already in progress. Stop or wait for it to finish."
            self.state["status"] = "running"
            self.state["release"] = release
            self.state["ticket"] = None
            self.state["stage"] = "init"
            self.state["started_at"] = time.time()
            self.state["error"] = None
            self.stop_requested.clear()
            self.pause_requested.clear()

        def worker():
            try:
                fn()
            finally:
                with self._lock:
                    if self.state["status"] == "running":
                        self.state["status"] = "idle"
                    self.state["stage"] = "idle"
                    self.active_thread = None

        t = threading.Thread(target=worker, daemon=True, name=f"pipeline-{release}")
        self.active_thread = t
        t.start()
        return True, "Pipeline started"

    def stop(self) -> bool:
        with self._lock:
            if self.state["status"] not in ("running", "paused"):
                return False
            self.stop_requested.set()
            self.state["status"] = "stopped"
            return True

    def pause(self) -> bool:
        with self._lock:
            if self.state["status"] != "running":
                return False
            self.pause_requested.set()
            self.state["status"] = "paused"
            return True

    def resume(self) -> bool:
        with self._lock:
            if self.state["status"] != "paused":
                return False
            self.pause_requested.clear()
            self.state["status"] = "running"
            return True

    def reset(self) -> None:
        """Reset manager state and terminate any active worker thread."""
        with self._lock:
            self.stop_requested.set()
            thread = self.active_thread
            self.state = {
                "status": "idle",
                "release": None,
                "ticket": None,
                "stage": "idle",
                "started_at": None,
                "error": None
            }
            self.active_thread = None
        if thread and thread.is_alive() and thread != threading.current_thread():
            thread.join(timeout=1.0)


pipeline_mgr = PipelineManager()


def is_demo_project(project_path: Path, roadmap: dict | None = None) -> bool:
    """Check if the project is an explicit demo project (not a real roadmap project)."""
    if roadmap:
        rel_ids = {r.get("id", "") for r in roadmap.get("releases", [])}
        if any(rid in ("R0", "R1", "R2", "R3", "R4", "R5") for rid in rel_ids):
            return False
        if rel_ids and all(rid.startswith("DEMO") for rid in rel_ids):
            return True

    specs_dir = Path(project_path) / "specs"
    if (specs_dir / "IS-GPS-200N-excerpt.txt").exists():
        real_gps = specs_dir / "IS-GPS-200N.txt"
        if not real_gps.exists() or real_gps.stat().st_size < 20_000:
            return True

    return False


def check_llm_health(cfg: Config, project_path: Path, roadmap: dict | None = None) -> tuple[bool, str]:
    """Check if configured LLM backend is healthy or if running in an explicit demo project.
    
    Rule: Never treat 'scripted' or 'auto' as healthy for a non-demo project without a key.
    """
    is_demo = is_demo_project(project_path, roadmap)
    if is_demo:
        return True, "Demo project active (scripted backend allowed)"

    backend = getattr(cfg, "backend", "auto").lower()

    if backend in ("scripted", "mock"):
        return False, "Scripted backend is only permitted for explicit demo projects. A real roadmap build requires an active LLM API key."

    has_gemini = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    has_anthropic = bool(os.environ.get("ANTHROPIC_API_KEY"))
    has_openai = bool(os.environ.get("OPENAI_API_KEY"))

    if backend == "auto":
        if not (has_gemini or has_anthropic or has_openai):
            return False, "No LLM API key found in environment (GEMINI_API_KEY, ANTHROPIC_API_KEY, or OPENAI_API_KEY). Real roadmap execution requires an active API key."
        active = []
        if has_gemini: active.append("Gemini")
        if has_anthropic: active.append("Anthropic")
        if has_openai: active.append("OpenAI")
        return True, f"Auto-detected active backend ({', '.join(active)})"

    if backend == "gemini":
        if not has_gemini:
            return False, "GEMINI_API_KEY (or GOOGLE_API_KEY) is not set. Export your key to launch real builds."
        return True, "Gemini backend configured"

    if backend == "anthropic":
        if not has_anthropic:
            return False, "ANTHROPIC_API_KEY is not set. Export your key to launch real builds."
        return True, "Anthropic backend configured"

    if backend == "openai":
        if not has_openai:
            return False, "OPENAI_API_KEY is not set. Export your key to launch real builds."
        return True, "OpenAI backend configured"

    return False, f"Unknown or unconfigured backend '{backend}'"


def compute_phantom_sky_positions() -> list[dict]:
    """Calculate realistic satellite constellations (GPS PRN 01-32 + NavIC GEO/IGSO) for the Sky Radar.
    NOTE: Clearly marked as illustrative simulation until PhantomSky engine in R2 is merged.
    """
    now = time.time()
    sats = []

    # 1. GPS Constellation (MEO satellites, ~20,200 km altitude, 55 deg inclination)
    for prn in range(1, 33):
        orbit_plane = (prn % 6) * 60.0  # 6 orbital planes A-F
        mean_anomaly = ((now * 0.05 + prn * 37.5) % 360.0)
        rad = math.radians(mean_anomaly)
        
        elev = int(math.sin(rad) * 80 + 10)
        if elev < 5:
            continue  # Below horizon
        
        az = (orbit_plane + mean_anomaly * 0.8) % 360.0
        doppler_hz = round(math.cos(rad) * 4200.0, 1)
        # GPS L1 C/A minimum received RF power: -158.5 dBW at zenith
        # Sourced from IS-GPS-200N Section 3.3.1.6 (Table 3-Va, Page 35: Block IIR, IIR-M, IIF, GPS III, GPS IIIF,
        # Channel L1, Signal C/A: -158.5 dBW; and Table 3-Vb, Page 36: GPS III and GPS IIIF, 30.69 MHz bandwidth,
        # Channel L1, Signal C/A: -158.5 dBW; also Section 6.3.1, Page 70: -158.5 dBW at 3 dBi linearly polarized antenna).
        power_dbw = round(-158.5 - (90 - elev) * 0.03, 1)
        cn0 = round(44.0 + (elev / 90.0) * 8.0, 1)

        sats.append({
            "id": f"GPS-L1-{prn:02d}",
            "system": "GPS",
            "band": "L1 C/A (1575.42 MHz)",
            "prn": prn,
            "type": "MEO",
            "azimuth": round(az, 1),
            "elevation": round(elev, 1),
            "doppler_hz": doppler_hz,
            "power_dbw": power_dbw,
            "cn0": cn0,
            "healthy": True
        })

    # 2. NavIC (IRNSS) Constellation - GEO & IGSO
    navic_configs = [
        {"prn": 1, "type": "IGSO", "slot": "29° Inc", "phase": 0.0},
        {"prn": 2, "type": "IGSO", "slot": "29° Inc", "phase": 90.0},
        {"prn": 3, "type": "GEO",  "slot": "83.0° E", "fixed_az": 178.0, "fixed_el": 68.0},
        {"prn": 4, "type": "IGSO", "slot": "29° Inc", "phase": 180.0},
        {"prn": 5, "type": "GEO",  "slot": "131.5° E", "fixed_az": 115.0, "fixed_el": 38.0},
        {"prn": 6, "type": "GEO",  "slot": "32.5° E", "fixed_az": 248.0, "fixed_el": 41.0},
        {"prn": 7, "type": "IGSO", "slot": "29° Inc", "phase": 270.0},
    ]

    for n in navic_configs:
        prn = n["prn"]
        if n["type"] == "GEO":
            az, elev = n["fixed_az"], n["fixed_el"]
            doppler_hz = 0.0
        else:
            rad = math.radians((now * 0.03 + n["phase"]) % 360.0)
            elev = 45.0 + math.sin(rad) * 28.0
            az = (160.0 + math.cos(rad) * 35.0) % 360.0
            doppler_hz = round(math.sin(rad) * 1100.0, 1)

        # NavIC L5 SPS minimum received RF power: -159.0 dBW at zenith
        # Sourced from IRNSS-SPS-ICD Section 3.8.1 (Table 3-8 Minimum Levels, Page 18: Signal L5 SPS BPSK(1): -159.0 dBW).
        power_dbw = round(-159.0 - (90 - elev) * 0.025, 1)
        cn0 = round(45.5 + (elev / 90.0) * 7.5, 1)

        sats.append({
            "id": f"NavIC-L5-{prn:02d}",
            "system": "NavIC",
            "band": "L5 SPS (1176.45 MHz)",
            "prn": prn,
            "type": n["type"],
            "azimuth": round(az, 1),
            "elevation": round(elev, 1),
            "doppler_hz": doppler_hz,
            "power_dbw": power_dbw,
            "cn0": cn0,
            "healthy": True
        })

    return sats


class AEOLUSUIHandler(http.server.SimpleHTTPRequestHandler):
    """Handles REST and AG-UI Server-Sent Events requests with strict security."""

    project_dir: Path = Path(".")
    cfg: Config = None
    rt: Runtime = None
    roadmap: dict = {}
    session_token: str = ""
    server_port: int = 8080
    MAX_BODY_SIZE: int = 65536  # 64 KB

    def log_message(self, format, *args):
        # Suppress noisy HTTP access logs in console
        pass

    def _validate_request(self) -> bool:
        # 1. Validate Host header
        host = self.headers.get("Host", "")
        allowed_hosts = {
            "127.0.0.1", "localhost", f"127.0.0.1:{getattr(self, 'server_port', 8080)}",
            f"localhost:{getattr(self, 'server_port', 8080)}", "[::1]", f"[::1]:{getattr(self, 'server_port', 8080)}"
        }
        if host and host not in allowed_hosts:
            self.send_json({"error": "Bad Request: invalid Host header"}, status=400)
            return False

        # 2. Validate Origin header if present (block cross-origin requests)
        origin = self.headers.get("Origin")
        if origin:
            parsed_origin = urllib.parse.urlparse(origin)
            if parsed_origin.hostname not in ("127.0.0.1", "localhost", "::1"):
                self.send_json({"error": "Forbidden: cross-origin request rejected"}, status=403)
                return False
            if parsed_origin.port and parsed_origin.port != getattr(self, "server_port", 8080):
                self.send_json({"error": "Forbidden: cross-origin port mismatch"}, status=403)
                return False

        # 3. Validate Session Token for /api/* requests
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            token = self.headers.get("X-Aeolus-Token")
            if not token:
                qs = urllib.parse.parse_qs(parsed.query)
                token = qs.get("token", [""])[0]
            if getattr(self, "session_token", "") and token != self.session_token:
                self.send_json({"error": "Forbidden: invalid or missing session token"}, status=403)
                return False

        return True

    def _serve_static(self, rel_path: str):
        """Safely serve static files under STATIC_DIR with proper MIME types."""
        clean_path = rel_path.lstrip("/").replace("\\", "/")
        if clean_path.startswith("static/"):
            clean_path = clean_path[len("static/"):]
        if clean_path in ("", "index.html"):
            clean_path = "index.html"

        target = (STATIC_DIR / clean_path).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            self.send_json({"error": "Forbidden: invalid path"}, status=403)
            return

        if not target.exists() or not target.is_file():
            self.send_json({"error": "File Not Found"}, status=404)
            return

        mime_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".svg": "image/svg+xml",
            ".ico": "image/x-icon",
            ".txt": "text/plain; charset=utf-8",
        }
        content_type = mime_types.get(target.suffix.lower(), "application/octet-stream")

        try:
            content = target.read_bytes()
            if target.suffix.lower() == ".html":
                token_meta = f'<meta name="aeolus-token" content="{getattr(self, "session_token", "")}">'
                text = content.decode("utf-8")
                if "<head>" in text:
                    text = text.replace("<head>", f"<head>\n  {token_meta}")
                content = text.encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(content)
        except Exception:
            self.send_json({"error": "Internal Server Error"}, status=500)

    def do_GET(self):
        if not self._validate_request():
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # 1. Root or Static files
        if path in ("", "/"):
            self._serve_static("index.html")
            return
        elif path.startswith(("/static/", "/css/", "/js/")) or (STATIC_DIR / path.lstrip("/")).exists():
            self._serve_static(path)
            return

        # 2. Status Endpoint
        elif path == "/api/status":
            self.send_json(self.get_system_status())
            return

        # 3. Sky Constellation Endpoint (with illustrative tag)
        elif path == "/api/sky":
            self.send_json({
                "is_illustrative": True,
                "label": "ILLUSTRATIVE - not engine data",
                "note": "PhantomSky orbit engine is scheduled for R2. Simulated data shown for interface verification only.",
                "satellites": compute_phantom_sky_positions(),
                "ts": time.time(),
            })
            return

        # 4. Ticket Detail Drawer Endpoint
        elif path.startswith("/api/ticket/") or path == "/api/ticket":
            if path.startswith("/api/ticket/"):
                t_id = path.split("/")[-1].strip()
            else:
                query = urllib.parse.parse_qs(parsed.query)
                t_id = query.get("id", [""])[0]
            ticket = next((t for t in self.roadmap.get("tickets", []) if t["id"] == t_id), None)
            if not ticket:
                self.send_json({"error": f"Ticket '{t_id}' not found"}, status=404)
                return

            closed_map = {}
            if self.rt:
                for entry in self.rt.ledger.records():
                    if entry.get("kind") == "ticket_closed" and entry.get("ticket") == t_id:
                        closed_map = entry.get("data", {})

            # Ledger timeline for this ticket
            ticket_records = []
            if self.rt:
                ticket_records = self.rt.ledger.query(ticket=t_id)

            # Debugger diagnosis if parked
            debugger_diagnosis = None
            if self.rt:
                for item in self.rt.queue.items:
                    if t_id in item.blocks:
                        debugger_diagnosis = {
                            "kind": item.kind,
                            "title": item.title,
                            "detail": item.detail,
                            "recommendation": item.recommendation,
                            "status": item.status,
                        }
                        break

            # Find matching oracle tests
            oracle_tests = []
            if self.rt:
                oracle_tests = [name for name in self.rt.oracle.names() if t_id.lower().replace("-", "_") in name.lower()]

            self.send_json({
                "ticket": ticket,
                "status": closed_map.get("status", "pending"),
                "attempts": closed_map.get("attempts", ticket.get("attempts", 0)),
                "tokens": closed_map.get("tokens", 0),
                "ledger_events": ticket_records,
                "oracle_tests": oracle_tests,
                "debugger_diagnosis": debugger_diagnosis,
            })
            return

        # 5. Evidence Chain / Requirements Endpoint
        elif path == "/api/evidence":
            query = urllib.parse.parse_qs(parsed.query)
            req_id = query.get("req", [""])[0]
            if req_id and self.rt:
                chain = self.rt.ledger.evidence_chain(req_id)
                self.send_json({"requirement": req_id, "chain": chain})
            elif self.rt:
                # Return list of all available requirements from ledger and roadmap
                req_set = set()
                for rec in self.rt.ledger.records():
                    if rec.get("kind") == "requirement" and "id" in rec.get("data", {}):
                        req_set.add(rec["data"]["id"])
                # Fallback to standard roadmap requirements if empty
                if not req_set:
                    req_set = {
                        "REQ-R0-SIG-001", "REQ-R0-SIG-002", "REQ-R0-SIG-003", "REQ-R0-PWR-001", "REQ-R0-IQ-001",
                        "REQ-R1-MSG-001", "REQ-R1-SIGMF-001", "REQ-R2-NAV-001", "REQ-R3-RCV-001"
                    }
                self.send_json({"requirements": sorted(req_set)})
            else:
                self.send_json({"error": "Runtime unavailable"}, status=503)
            return

        # 6. Ledger Explorer Endpoint
        elif path == "/api/ledger":
            query = urllib.parse.parse_qs(parsed.query)
            t_filter = query.get("ticket", [None])[0]
            k_filter = query.get("kind", [None])[0]
            limit = int(query.get("limit", [100])[0])

            if self.rt:
                records = self.rt.ledger.query(kind=k_filter, ticket=t_filter)
                if limit > 0:
                    records = records[-limit:]
                self.send_json({
                    "total": self.rt.ledger._seq,
                    "count": len(records),
                    "head": self.rt.ledger.head,
                    "records": records
                })
            else:
                self.send_json({"error": "Runtime unavailable"}, status=503)
            return

        # 7. Playbooks Endpoint
        elif path == "/api/playbooks":
            rules = {}
            if self.rt:
                for role in sorted(self.rt.playbooks.charters):
                    role_data = self.rt.playbooks._role(role)
                    rules[role] = {
                        "version": self.rt.playbooks.version(role),
                        "rules": self.rt.playbooks.rules(role),
                        "history": role_data.get("history", []),
                        "baseline_charter": self.rt.playbooks.charters.get(role, "")[:200] + "..."
                    }
            self.send_json({"playbooks": rules})
            return

        # 8. Release Details & Candidate Endpoint
        elif path.startswith("/api/release/"):
            rel_id = path.split("/")[-1].strip()
            rel = next((r for r in self.roadmap.get("releases", []) if r["id"] == rel_id), None)
            if not rel:
                self.send_json({"error": f"Release '{rel_id}' not found"}, status=404)
                return

            candidate = {}
            if self.rt:
                cand_file = self.rt.cfg.state / "releases" / rel_id / "candidate.json"
                if cand_file.exists():
                    try:
                        candidate = json.loads(cand_file.read_text(encoding="utf-8"))
                    except Exception:
                        pass

            self.send_json({
                "release": rel,
                "candidate": candidate,
                "signing_instructions": {
                    "notice": "Never sign release candidates in the web UI.",
                    "command": f"aeolus release sign {rel_id} --key <founder_ed25519_key>",
                    "policy": "Requires offline air-gapped signature per Ambastion Research Charter."
                }
            })
            return

        # 9. Settings & Configuration Endpoint
        elif path == "/api/settings":
            cost_summary = self.rt.cost.summary() if hasattr(self.rt, "cost") and self.rt.cost else {}
            self.send_json({
                "backend": self.cfg.backend,
                "model": self.cfg.model,
                "model_hard": self.cfg.model_hard,
                "roles": getattr(self.cfg, "roles", {}),
                "budgets": {
                    "ticket_tokens": self.cfg.ticket_tokens,
                    "ticket_wall_s": self.cfg.ticket_wall_s,
                    "max_parallel": self.cfg.max_parallel,
                    "max_run_usd": getattr(self.cfg, "max_run_usd", 25.0),
                    "max_day_usd": getattr(self.cfg, "max_day_usd", 100.0),
                    "current_run_usd": getattr(self.rt.cost, "run_usd", 0.0) if hasattr(self.rt, "cost") else 0.0,
                    "current_day_usd": self.rt.cost.get_daily_usd() if hasattr(self.rt, "cost") else 0.0,
                    "kill_switch_active": self.rt.cost.is_kill_switch_active() if hasattr(self.rt, "cost") else False,
                },
                "key_status": {
                    "GEMINI_API_KEY": "CONFIGURED" if os.environ.get("GEMINI_API_KEY") else "NOT_SET",
                    "ANTHROPIC_API_KEY": "CONFIGURED" if os.environ.get("ANTHROPIC_API_KEY") else "NOT_SET",
                    "OPENAI_API_KEY": "CONFIGURED" if os.environ.get("OPENAI_API_KEY") else "NOT_SET",
                }
            })
            return

        # 10. AG-UI Server-Sent Events Endpoint
        elif path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            # Check Last-Event-ID header or query param for replay
            last_id_str = self.headers.get("Last-Event-ID")
            if not last_id_str:
                qs = urllib.parse.parse_qs(parsed.query)
                last_id_str = qs.get("last_id", [""])[0]

            last_id = int(last_id_str) if last_id_str and last_id_str.isdigit() else 0

            # Replay missed events if requested
            if last_id > 0:
                missed = broadcaster.get_events_since(last_id)
                for ev in missed:
                    try:
                        self.wfile.write(ev.encode("utf-8"))
                        self.wfile.flush()
                    except (ConnectionResetError, BrokenPipeError):
                        return

            q = broadcaster.subscribe()
            try:
                # Send initial handshake event
                handshake = json.dumps({"status": "connected", "ag_ui": AG_UI_AVAILABLE, "seq": broadcaster._seq})
                self.wfile.write(f"event: connected\ndata: {handshake}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=15.0)
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (ConnectionResetError, BrokenPipeError):
                pass
            finally:
                broadcaster.unsubscribe(q)
            return

        self.send_json({"error": "Not Found"}, status=404)

    def do_POST(self):
        if not self._validate_request():
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        ct = self.headers.get("Content-Type", "").lower()
        if "application/json" not in ct:
            self.send_json({"error": "Unsupported Media Type: Content-Type must be application/json"}, status=415)
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self.send_json({"error": "Bad Request: invalid Content-Length"}, status=400)
            return

        if length > self.MAX_BODY_SIZE:
            self.send_json({"error": "Payload Too Large: body exceeds maximum limit"}, status=413)
            return

        try:
            body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            data = json.loads(body)
        except Exception:
            self.send_json({"error": "Bad Request: malformed JSON payload"}, status=400)
            return

        # 1. Founder Decision Action (Approve / Reject / Approve & Continue)
        if path == "/api/action":
            item_id = data.get("id")
            approve = data.get("approve", True)
            resume_ticket = data.get("resume", False)
            note = data.get("note", "")
            if not item_id or not self.rt:
                self.send_json({"error": "id is required"}, status=400)
                return

            try:
                p = self.rt.queue.resolve(item_id, approve, note)
                m = Marshal(self.rt, self.roadmap)
                m.sync_queue()
                broadcaster.broadcast("queue_updated", {
                    "id": p.id,
                    "status": p.status,
                    "title": p.title,
                    "note": note,
                    "resumed": resume_ticket
                })

                # If Approve & Continue was requested, launch background pipeline for the unblocked release/ticket
                if approve and resume_ticket:
                    # Find ticket release
                    rel_id = "R0"
                    if p.blocks:
                        t = m.book.tickets.get(p.blocks[0])
                        if t:
                            rel_id = t.release
                    self._dispatch_run(rel_id, 2)

                self.send_json({
                    "success": True,
                    "id": p.id,
                    "status": p.status,
                    "title": p.title,
                    "resumed": resume_ticket
                })
            except Exception:
                self.send_json({"error": "Failed to resolve founder action"}, status=500)
            return

        # 2. Pipeline Launch Run (with double-start guard & LLM health pre-flight check)
        elif path == "/api/run":
            # Double-start guard: reject immediately if already running
            if pipeline_mgr.is_running():
                self.send_json({"error": "Pipeline run is already in progress"}, status=409)
                return

            release = data.get("release", "R0")
            parallel = data.get("parallel", 3)
            valid_releases = {r["id"] for r in (self.roadmap or {}).get("releases", [])} | {"all"}
            if release not in valid_releases:
                self.send_json({"error": f"Bad Request: unknown release '{release}'"}, status=400)
                return
            if not isinstance(parallel, int) or parallel < 1 or parallel > 8:
                self.send_json({"error": "Bad Request: parallel must be an integer between 1 and 8"}, status=400)
                return

            # Pre-flight LLM check: block run if no key and not demo
            healthy, reason = check_llm_health(self.cfg, self.project_dir, self.roadmap)
            if not healthy:
                self.send_json({
                    "error": f"Cannot launch build: {reason}",
                    "details": "Real roadmap execution requires an active LLM API key. Scripted fallback is restricted to demo tickets to prevent bogus failures."
                }, status=400)
                return

            ok, msg = self._dispatch_run(release, parallel)
            if not ok:
                self.send_json({"error": msg}, status=409)
                return

            self.send_json({"status": "started", "release": release, "parallel": parallel})
            return

        # 3. Stop Pipeline Endpoint
        elif path == "/api/stop":
            if pipeline_mgr.stop():
                broadcaster.broadcast("run_stopped", {"msg": "Pipeline execution stopped by user"})
                self.send_json({"status": "stopped"})
            else:
                self.send_json({"error": "No running pipeline to stop"}, status=400)
            return

        # 4. Pause Pipeline Endpoint
        elif path == "/api/pause":
            if pipeline_mgr.pause():
                broadcaster.broadcast("run_paused", {"msg": "Pipeline paused by user"})
                self.send_json({"status": "paused"})
            else:
                self.send_json({"error": "Cannot pause: pipeline is not running"}, status=400)
            return

        # 5. Resume Pipeline Endpoint
        elif path == "/api/resume":
            if pipeline_mgr.resume():
                broadcaster.broadcast("run_resumed", {"msg": "Pipeline resumed"})
                self.send_json({"status": "resumed"})
            else:
                self.send_json({"error": "Cannot resume: pipeline is not paused"}, status=400)
            return

        # 6. Playbook Rollback Endpoint
        elif path == "/api/playbooks/rollback":
            role = data.get("role")
            target_version = data.get("target_version", 0)
            if not role or not self.rt:
                self.send_json({"error": "role is required"}, status=400)
                return
            try:
                self.rt.playbooks.rollback(role, int(target_version))
                new_v = self.rt.playbooks.version(role)
                broadcaster.broadcast("playbook_updated", {"role": role, "version": new_v, "action": "rollback"})
                self.send_json({"success": True, "role": role, "version": new_v})
            except Exception as e:
                self.send_json({"error": f"Rollback failed: {e}"}, status=400)
            return

        # 7. Verification Endpoint (Ledger & Oracle)
        elif path == "/api/verify":
            if not self.rt:
                self.send_json({"error": "Runtime unavailable"}, status=503)
                return
            ledger_ok, ledger_bad = self.rt.ledger.verify()
            oracle_problems = self.rt.oracle.verify()
            self.send_json({
                "ledger": {
                    "ok": ledger_ok,
                    "bad_seq": ledger_bad,
                    "head": self.rt.ledger.head,
                    "records": self.rt.ledger._seq
                },
                "oracle": {
                    "ok": len(oracle_problems) == 0,
                    "problems": oracle_problems,
                    "manifest": self.rt.oracle.manifest_hash(),
                    "files": len(self.rt.oracle.names())
                }
            })
            return

        self.send_json({"error": "Not Found"}, status=404)

    def _dispatch_run(self, release: str, parallel: int) -> tuple[bool, str]:
        """Launches pipeline background execution under PipelineManager."""
        def job():
            broadcaster.broadcast("run_started", {"release": release, "msg": f"Dispatched {release} pipeline"})
            try:
                m = Marshal(self.rt, self.roadmap)
                rels = release.split(",") if release != "all" else None
                summary = m.run(rels, parallel)
                broadcaster.broadcast("run_finished", {"release": release, "summary": summary})
            except Exception as e:
                broadcaster.broadcast("run_error", {"release": release, "error": str(e)})

        return pipeline_mgr.start(release, job)

    def send_json(self, payload: dict, status: int = 200):
        data = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def get_system_status(self) -> dict:
        """Collect live status across roadmap, queue, ledger, oracle, cost, and dynamic agents."""
        if not self.rt:
            return {}

        queue_items = [vars(p) for p in self.rt.queue.open()]
        ledger_ok, ledger_bad = self.rt.ledger.verify()
        oracle_problems = self.rt.oracle.verify()

        # Count ticket outcomes from ledger
        closed_tickets = {}
        latest_actions: dict[str, dict] = {}
        for entry in self.rt.ledger.records():
            actor = entry.get("actor")
            if actor:
                latest_actions[actor] = entry
            if entry.get("kind") == "ticket_closed":
                t_id = entry.get("ticket")
                closed_tickets[t_id] = entry.get("data", {})

        # Compute releases progress
        releases = []
        all_tickets = self.roadmap.get("tickets", [])
        for rel in self.roadmap.get("releases", []):
            rel_tickets = [t for t in all_tickets if t.get("release") == rel["id"]]
            merged_count = sum(1 for t in rel_tickets if closed_tickets.get(t["id"], {}).get("status") == "merged")
            parked_count = sum(1 for t in rel_tickets if closed_tickets.get(t["id"], {}).get("status") == "parked")
            releases.append({
                "id": rel["id"],
                "name": rel["name"],
                "total": len(rel_tickets),
                "merged": merged_count,
                "parked": parked_count,
                "exit_tests": rel.get("exit_tests", []),
                "ready": (merged_count == len(rel_tickets) and len(rel_tickets) > 0)
            })

        # Cost summary from CostTracker
        cost_summary = self.rt.cost.summary() if hasattr(self.rt, "cost") and self.rt.cost else {}
        by_role_cost = cost_summary.get("by_role", {})

        # Blocked roles from open queue items
        blocked_roles = set()
        for q in self.rt.queue.open():
            if q.kind == "redline":
                blocked_roles.add("guardian")
            elif q.kind in ("spec_gap", "spec_missing"):
                blocked_roles.add("spec_analyst")
            elif q.kind == "arch_gap":
                blocked_roles.add("architect")
            elif q.kind == "legal":
                blocked_roles.add("reviewer")
            elif q.kind == "spend":
                blocked_roles.add("performance")
            elif q.kind == "stuck":
                blocked_roles.add("debugger")

        # Dynamic Agent Roster with REAL state
        is_running = pipeline_mgr.is_running()
        active_ticket = pipeline_mgr.state.get("ticket")
        active_stage = pipeline_mgr.state.get("stage")

        healthy, health_reason = check_llm_health(self.cfg, self.project_dir, self.roadmap)
        is_demo = is_demo_project(self.project_dir, self.roadmap)

        specs_dir = self.project_dir / "specs"
        has_specs = False
        if specs_dir.exists():
            from ..specs import is_valid_spec_file
            has_specs = any(
                f.is_file() and is_valid_spec_file(f, allow_demo_excerpt=True)
                for f in specs_dir.iterdir()
                if not f.name.endswith(".index.json") and not f.name.endswith(".index.txt")
            )

        roles_def = [
            ("marshal", "Marshal", "Release & Ticket Orchestration"),
            ("spec_analyst", "Spec Analyst", "ICD Ingestion & KAT Derivation"),
            ("architect", "Architect", "Interfaces & GPL Isolation"),
            ("builder", "Builder", "GPS L1 & NavIC L5 Synthesis"),
            ("signals", "Signals Builder", "GPS L1 & NavIC L5 DSP Synthesis"),
            ("sky", "Sky Builder", "PhantomSky & Space-Time Propagation"),
            ("gateway", "Gateway Builder", "SigMF, VITA 49, ZMQ Streaming"),
            ("checker", "Checker (Independent)", "Conformance & Determinism Gates"),
            ("guardian", "Red-Line Guardian", "Charter Red-Line Verification"),
            ("reviewer", "Reviewer", "Code Quality & License Audit"),
            ("performance", "Performance Eng.", "Real-time Execution Margin Gate"),
            ("debugger", "Debugger & Triage", "Bisection & Root Cause Analysis"),
            ("retro", "Retrospective", "Replay-Gated Playbook Learning"),
            ("watchdog", "Watchdog", "Deadlock & Stall Halts"),
        ]

        agent_roster = []
        for role, title, duty in roles_def:
            role_cost = by_role_cost.get(role, {})
            tokens_used = role_cost.get("tokens", 0)
            cost_unknown = role_cost.get("cost_unknown", False)
            cost_usd = role_cost.get("usd") if not cost_unknown else None

            # Determine real status
            if role in blocked_roles:
                status = "blocked"
            elif is_running and active_stage == role:
                status = f"working on {active_ticket or 'ticket'}"
            elif is_running and role == "marshal":
                status = "orchestrating"
            elif role == "guardian":
                status = "watching"
            elif role == "watchdog":
                status = "monitoring"
            elif tokens_used > 0 and not is_running:
                status = "idle"
            else:
                status = "idle"

            # Determine last action
            last_rec = latest_actions.get(role)
            if last_rec:
                kind = last_rec.get("kind", "")
                t_ref = last_rec.get("ticket", "")
                last_action = f"[{kind}] {t_ref}" if t_ref else f"[{kind}]"
            else:
                last_action = "Standby"

            agent_roster.append({
                "role": role,
                "title": title,
                "duty": duty,
                "status": status,
                "last_action": last_action,
                "tokens_used": tokens_used,
                "cost_usd": round(cost_usd, 4) if cost_usd is not None else None,
                "cost_unknown": cost_unknown,
            })

        # Watchdog status
        watchdog_alerts = []
        if hasattr(self.rt, "watchdog"):
            # Check watched tickets
            watched = list(getattr(self.rt.watchdog, "_active", {}).keys())
            if watched:
                watchdog_alerts.append(f"Watching {len(watched)} active ticket(s): {', '.join(watched)}")

        return {
            "project": str(self.project_dir),
            "backend": self.cfg.backend,
            "model": self.cfg.model,
            "model_hard": self.cfg.model_hard,
            "ledger": {"status": "intact" if ledger_ok else f"tampered at seq {ledger_bad}", "records": self.rt.ledger._seq},
            "oracle": {"status": "intact" if not oracle_problems else "tampered", "problems": oracle_problems, "files": len(self.rt.oracle.names())},
            "queue": queue_items,
            "releases": releases,
            "tickets": all_tickets,
            "closed_tickets": closed_tickets,
            "has_specs": has_specs,
            "agents": agent_roster,
            "pipeline": {
                "status": pipeline_mgr.state["status"],
                "release": pipeline_mgr.state["release"],
                "ticket": pipeline_mgr.state["ticket"],
                "stage": pipeline_mgr.state["stage"],
            },
            "cost": {
                "run_usd": getattr(self.rt.cost, "run_usd", 0.0) if hasattr(self.rt, "cost") else 0.0,
                "cost_unknown": getattr(self.rt.cost, "has_unknown_cost", False) if hasattr(self.rt, "cost") else False,
                "run_tokens": getattr(self.rt.cost, "run_tokens", 0) if hasattr(self.rt, "cost") else 0,
                "max_run_usd": getattr(self.cfg, "max_run_usd", 25.0),
                "day_usd": self.rt.cost.get_daily_usd() if hasattr(self.rt, "cost") else 0.0,
                "max_day_usd": getattr(self.cfg, "max_day_usd", 100.0),
                "kill_switch_active": self.rt.cost.is_kill_switch_active() if hasattr(self.rt, "cost") else False,
            },
            "watchdog": {
                "alerts": watchdog_alerts,
            },
            "llm_health": {
                "healthy": healthy,
                "reason": health_reason,
                "is_demo": is_demo
            },
            "ag_ui": AG_UI_AVAILABLE,
            "time": {
                "gps_week": 2341,
                "tow_nanoseconds": int(time.time() * 1e9) % 604800000000000,
                "wall_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
        }


class ReusableThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_ui_server(project_dir: str | Path = ".", port: int = 8080, open_browser: bool = True):
    """Launch the AEOLUS Visual Control Center web server."""
    project_path = Path(project_dir).resolve()
    cfg = Config(project=project_path)
    
    # Load roadmap
    data_dir = Path(__file__).parent.parent / "data"
    rm_path = cfg.state / "roadmap.json"
    if not rm_path.exists():
        rm_path = data_dir / "roadmap.json"
    roadmap = json.loads(rm_path.read_text(encoding="utf-8"))

    # Load runtime
    llm = create_llm(cfg)
    rt = Runtime.build(cfg, llm)

    def on_ledger_record(rec):
        broadcaster.broadcast("ledger_entry", rec)
        kind = rec.get("kind")
        ticket_id = rec.get("ticket")
        if kind == "ticket_opened":
            pipeline_mgr.state["ticket"] = ticket_id
            pipeline_mgr.state["stage"] = "spec"
            broadcaster.broadcast("ticket_started", {"ticket": ticket_id, "release": rec.get("data", {}).get("release")})
        elif kind == "requirement":
            pipeline_mgr.state["stage"] = "architect"
            broadcaster.broadcast("stage_progress", {"ticket": ticket_id, "stage": "architect"})
        elif kind == "interface":
            pipeline_mgr.state["stage"] = "builder"
            broadcaster.broadcast("stage_progress", {"ticket": ticket_id, "stage": "builder"})
        elif kind == "patch":
            pipeline_mgr.state["stage"] = "checker"
            broadcaster.broadcast("stage_progress", {"ticket": ticket_id, "stage": "checker"})
        elif kind == "oracle_audit":
            pipeline_mgr.state["stage"] = "reviewer"
            broadcaster.broadcast("stage_progress", {"ticket": ticket_id, "stage": "reviewer"})
        elif kind == "review":
            pipeline_mgr.state["stage"] = "performance"
            broadcaster.broadcast("stage_progress", {"ticket": ticket_id, "stage": "performance"})
        elif kind in ("ticket_closed", "parked"):
            pipeline_mgr.state["ticket"] = None
            pipeline_mgr.state["stage"] = "idle"
            broadcaster.broadcast("ticket_closed", {"ticket": ticket_id, "status": rec.get("data", {}).get("status", kind)})

    rt.ledger._listeners.append(on_ledger_record)

    import secrets
    session_token = secrets.token_hex(24)
    AEOLUSUIHandler.project_dir = project_path
    AEOLUSUIHandler.cfg = cfg
    AEOLUSUIHandler.rt = rt
    AEOLUSUIHandler.roadmap = roadmap
    AEOLUSUIHandler.session_token = session_token
    AEOLUSUIHandler.server_port = port

    # Find free port
    server = None
    target_port = port
    for p in range(target_port, target_port + 20):
        try:
            server = ReusableThreadingServer(("127.0.0.1", p), AEOLUSUIHandler)
            target_port = p
            AEOLUSUIHandler.server_port = target_port
            break
        except OSError:
            continue

    if not server:
        raise RuntimeError(f"Could not bind to any port in range {port}-{port+20}")

    url = f"http://127.0.0.1:{target_port}"
    print(f"\n" + "=" * 70)
    print(f"  ★ AMBASTION / PHANTOMLAYER RESEARCH — AEOLUS CONTROL CENTER ★")
    print(f"  AG-UI Protocol: {'ACTIVE' if AG_UI_AVAILABLE else 'FALLBACK SSE'}")
    print(f"  Target Project: {project_path}")
    print(f"  Local URL:      {url}")
    print(f"=" * 70 + "\n")

    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AEOLUS Control Center.")
        server.shutdown()
        server.server_close()
