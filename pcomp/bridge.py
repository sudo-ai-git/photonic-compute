"""P4 — RPC + zero-copy IPC bridge between Hermes and the simulated phase
registers.

Two channels over one mmap-backed PhaseRegisters file:
  * ZERO-COPY (primary): the phase register array is an mmap of `regs.path`.
    Any process that opens the same path sees another writer's update
    immediately — no serialization, no RPC round-trip.  Hermes' read path for a
    token step can open the file once and memmap it.
  * RPC (control/ergonomics): a loopback HTTP/JSON server that reads/writes the
    SAME mmap via GET/POST.  Used for one-shot commands (reset, set a register,
    read status) and as the explicit programmatic surface when a caller does not
    want to manage an mmap handle.

Endpoints (127.0.0.1):
  GET  /status             -> {ok, path, n, step, uptime}
  GET  /registers          -> full snapshot list
  GET  /register?idx=k     -> one register
  POST /set   {"idx":k,"theta":..,"phi":..,"step":..,"token":..}
  POST /reset              -> zero all registers, step=0
  POST /step  {"delta":1}  -> advance server step counter (returns new step)
All writes go through the shared mmap, so an mmap reader on the same path sees
them with zero-copy.  Loopback-only by construction (bind 127.0.0.1).
"""
from __future__ import annotations
import json as _json
import threading as _threading
import time as _time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .phase_registers import PhaseRegisters  # noqa

__all__ = ["Bridge", "BridgeClient"]


class _H(BaseHTTPRequestHandler):
    server_version = "PhaseBridge/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = _json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(ln) if ln else b"{}"
        try:
            return _json.loads(raw or b"{}")
        except _json.JSONDecodeError:
            return {}

    def _regs(self):
        return self.server.regs

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        p = urlparse(self.path)
        regs = self._regs()
        if p.path == "/status":
            self._send(200, {"ok": True, "path": regs.path, "n": regs.n,
                             "step": self.server.step,
                             "uptime_s": round(_time.time() - self.server.t0, 3)})
        elif p.path == "/registers":
            self._send(200, {"ok": True, "registers": regs.as_list(),
                             "step": self.server.step})
        elif p.path == "/register":
            q = parse_qs(p.query)
            idx = int(q.get("idx", ["0"])[0])
            if 0 <= idx < regs.n:
                self._send(200, {"ok": True, **regs.get(idx)})
            else:
                self._send(404, {"ok": False, "error": "reg index out of range"})
        else:
            self._send(404, {"ok": False, "error": "unknown route"})

    def do_POST(self):
        from urllib.parse import urlparse
        p = urlparse(self.path)
        regs = self._regs()
        data = self._read_json()
        if p.path == "/set":
            idx = int(data.get("idx", 0))
            if not (0 <= idx < regs.n):
                self._send(404, {"ok": False, "error": "reg index out of range"})
                return
            kw = {k: data[k] for k in ("theta", "phi", "step", "token") if k in data}
            self._send(200, {"ok": True, **regs.set(idx, **kw)})
        elif p.path == "/reset":
            regs.arr["theta"] = 0.0; regs.arr["phi"] = 0.0
            regs.arr["step"] = 0; regs.arr["token"] = -1
            regs.mmap.flush()
            self.server.step = 0
            self._send(200, {"ok": True, "step": 0})
        elif p.path == "/step":
            d = int(data.get("delta", 1))
            self.server.step += d
            self._send(200, {"ok": True, "step": self.server.step})
        else:
            self._send(404, {"ok": False, "error": "unknown route"})


class Bridge:
    """Context-managed loopback RPC bridge over a phase-register mmap."""

    def __init__(self, n=8, path=None, port=0):
        self.regs = PhaseRegisters(n=n, path=path)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), _H)
        self._httpd.regs = self.regs
        self._httpd.step = 0
        self._httpd.t0 = _time.time()
        self.host, self.port = self._httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._th = _threading.Thread(target=self._httpd.serve_forever,
                                     daemon=True)
        self._th.start()

    def stop(self):
        try:
            self._httpd.shutdown()
            self._httpd.server_close()
        finally:
            self.regs.close()


class BridgeClient:
    """Minimal HTTP JSON client for Bridge."""

    def __init__(self, base_url, timeout=3.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _req(self, method, path, data=None):
        import urllib.request
        url = self.base_url + path
        body = _json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return _json.loads(r.read().decode())

    def status(self):
        return self._req("GET", "/status")

    def registers(self):
        return self._req("GET", "/registers")["registers"]

    def set(self, idx, **kw):
        return self._req("POST", "/set", {"idx": idx, **kw})

    def reset(self):
        return self._req("POST", "/reset")

    def step(self, delta=1):
        return self._req("POST", "/step", {"delta": delta})
