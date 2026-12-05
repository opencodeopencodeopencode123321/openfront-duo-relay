#!/usr/bin/env python3
"""Local duo relay for the OpenFront Solo AggroBot userscript.

The userscript POSTs to http://127.0.0.1:8767/duo every ~950ms with:
    {room, ownID, partnerID, match, auto, instance, state}
This server pairs two browser instances that share the same room code and
match fingerprint and returns:
    {partner: {id, state} | null, reason: "different-match" | "waiting-for-partner"}

Stdlib only. Binds to 127.0.0.1 (never exposed to the LAN).
Every request is logged to the console AND to relay.log next to this script.
"""
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = 8767
FRESH_SECONDS = 5.0    # a peer must have polled within this window to pair
PRUNE_SECONDS = 60.0   # inactive entries are dropped after this
ROOM_RE = re.compile(r"^[a-zA-Z0-9_-]{6,64}$")
ID_RE = re.compile(r"^[a-zA-Z0-9_.:@-]{1,128}$")
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "relay.log")
LOG_CAP = 2 * 1024 * 1024  # rotate relay.log when it exceeds 2 MB

registry = {}   # room -> {instance: {ownID, match, state, seen}}
lock = threading.Lock()
_log_lock = threading.Lock()
_seq = {"n": 0}


def log(msg):
    _seq["n"] += 1
    line = "%s #%d %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), _seq["n"], msg)
    print(line, flush=True)
    with _log_lock:
        try:
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > LOG_CAP:
                os.replace(LOG_FILE, LOG_FILE + ".old")
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def prune(now):
    for room in list(registry):
        alive = {k: v for k, v in registry[room].items()
                 if now - v["seen"] < PRUNE_SECONDS}
        if alive:
            registry[room] = alive
        else:
            del registry[room]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "aggrobot-duo-relay/1.1"

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "content-type")

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        log("OPTIONS %s from %s (cors preflight)"
            % (self.path, self.client_address[0]))
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        now = time.time()
        with lock:
            prune(now)
            rooms = {r: [{"id": e["ownID"],
                          "match": e["match"][:80],
                          "age": round(now - e["seen"], 1)}
                         for e in peers.values()]
                     for r, peers in registry.items()}
        log("GET %s from %s -> %s" % (path, self.client_address[0], rooms))
        if path != "/":
            self._json(404, {"error": "not found"})
            return
        self._json(200, {"ok": True, "rooms": rooms})

    def do_POST(self):
        path = self.path.split("?")[0]
        addr = self.client_address[0]
        if path != "/duo":
            log("POST %s from %s -> 404" % (path, addr))
            self._json(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n).decode("utf-8") or "{}"
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except Exception as e:
            log("POST /duo from %s -> 400 bad json (%s)" % (addr, e))
            self._json(400, {"error": "bad json"})
            return

        room = str(data.get("room") or "")
        own = str(data.get("ownID") or "")
        match = str(data.get("match") or "")
        inst = str(data.get("instance") or "")
        state = data.get("state") if isinstance(data.get("state"), (dict, list)) else None

        if not ROOM_RE.match(room):
            log('POST /duo from %s -> 400 bad room code "%s"'
                % (addr, room[:80]))
            self._json(400, {"error": "bad room code (6-64 chars a-zA-Z0-9_-)"})
            return
        if not ID_RE.match(own) or not ID_RE.match(inst):
            log("POST /duo from %s -> 400 bad id own=%r inst=%r" % (addr, own, inst))
            self._json(400, {"error": "bad id"})
            return

        state_preview = ""
        if isinstance(state, dict):
            preview = {k: state.get(k) for k in
                       ("id", "home", "incoming", "available", "spawn",
                        "candidate", "role", "needHelp", "allies", "gold")}
            state_preview = " state=%s" % json.dumps(preview, ensure_ascii=False)[:500]

        now = time.time()
        with lock:
            prune(now)
            peers = registry.setdefault(room, {})
            peers[inst] = {"ownID": own, "match": match, "state": state, "seen": now}
            partner = None
            reason = "waiting-for-partner"
            candidates = []
            for key, entry in peers.items():
                if key == inst:
                    continue
                age = round(now - entry["seen"], 1)
                fresh = now - entry["seen"] <= FRESH_SECONDS
                same_match = entry["match"] == match
                candidates.append("inst=%s id=%s age=%.1fs fresh=%s same_match=%s"
                                  % (key[:20], entry["ownID"][:40], age,
                                     fresh, same_match))
                if not fresh:
                    continue
                if not same_match:
                    reason = "different-match"
                    continue
                if entry["ownID"] == own:
                    continue
                partner = {"id": entry["ownID"], "state": entry["state"]}
                break

        detail = " | peers: " + ("; ".join(candidates) if candidates else "none")
        if partner:
            result = "200 PARTNER %s" % partner["id"]
        else:
            result = "200 no partner (%s)" % reason
        log('POST /duo from %s room="%s" id=%s inst=%s match=%s%s -> %s%s'
            % (addr, room, own, inst, match[:80], state_preview, result, detail))
        self._json(200, {"partner": partner, "reason": reason,
                         "server": "aggrobot-duo-relay", "at": now})

    def log_message(self, *args):
        pass  # default access log off; everything goes through log()


def main():
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    log("=" * 60)
    log("Duo relay v1.1 listening on http://%s:%d/duo" % (HOST, PORT))
    log("Full request log: %s" % LOG_FILE)
    log("Keep this window open. Same room code + same match in both browsers.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("stopped by user (Ctrl+C)")
    except Exception as e:
        log("FATAL: %r" % e)
        raise


if __name__ == "__main__":
    main()
