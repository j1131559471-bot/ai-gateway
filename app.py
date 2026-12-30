#!/usr/bin/env python3
"""AI employee gateway: OpenAI-compatible proxy to AMD Token Factory + OpenRouter.
Env: GATEWAY_TOKEN (required), AMD_KEY, OPENROUTER_KEY, PORT.
Routing: model names containing '/' or ending ':free' -> OpenRouter, else AMD.
Prefix 'or/' forces OpenRouter, 'amd/' forces AMD (prefix stripped).
"""
import json, os, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = os.environ.get("GATEWAY_TOKEN", "")
UPSTREAMS = {
    "amd": ("https://developer.amd.com.cn/radeon/api/v1", os.environ.get("AMD_KEY", "")),
    "or": ("https://openrouter.ai/api/v1", os.environ.get("OPENROUTER_KEY", "")),
}

def route(model):
    if model.startswith("or/"):
        return "or", model[3:]
    if model.startswith("amd/"):
        return "amd", model[4:]
    if "/" in model or model.endswith(":free"):
        return "or", model
    return "amd", model

def call(up, path, payload=None):
    base, key = UPSTREAMS[up]
    if not key:
        return 503, {"error": {"message": f"{up} key not configured"}}
    req = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}",
                 "User-Agent": "Mozilla/5.0"},
        method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {"error": {"message": "upstream error"}}
    except Exception as e:
        return 502, {"error": {"message": str(e)[:200]}}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def authed(self):
        return TOKEN and self.headers.get("Authorization", "") == f"Bearer {TOKEN}"
    def do_GET(self):
        if self.path in ("/", "/health"):
            return self.send_json(200, {"ok": True, "service": "ai-gateway"})
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            if not self.authed():
                return self.send_json(401, {"error": {"message": "unauthorized"}})
            data = []
            for up in ("amd", "or"):
                code, d = call(up, "/models")
                if code == 200:
                    for m in d.get("data", []):
                        if up == "or" and not str(m.get("id", "")).endswith(":free"):
                            continue
                        data.append(m)
            return self.send_json(200, {"object": "list", "data": data})
        return self.send_json(404, {"error": {"message": "not found"}})
    def do_POST(self):
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            return self.send_json(404, {"error": {"message": "not found"}})
        if not self.authed():
            return self.send_json(401, {"error": {"message": "unauthorized"}})
        try:
            payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        except Exception:
            return self.send_json(400, {"error": {"message": "bad json"}})
        payload.pop("stream", None)
        up, model = route(str(payload.get("model", "")))
        payload["model"] = model
        code, d = call(up, "/chat/completions", payload)
        return self.send_json(code, d)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"ai-gateway on :{port}, amd={'yes' if UPSTREAMS['amd'][1] else 'no'}, "
          f"or={'yes' if UPSTREAMS['or'][1] else 'no'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
