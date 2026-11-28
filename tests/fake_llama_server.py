"""A stand-in for llama.cpp's llama-server, for tests: same routes, same key check."""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

args = sys.argv[1:]


def arg(name, default=None):
    return args[args.index(name) + 1] if name in args else default


PORT = int(arg("--port"))
KEY = arg("--api-key")
EMBED = "--embeddings" in args
Path(f"{Path(arg('-m')).parent}/args-seen.json").write_text(json.dumps(args))
WORDS = ["storm", "flood", "budget"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            return self.send(200, {"status": "ok"})
        self.send(404, {"error": {"message": "not found"}})

    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {KEY}":
            return self.send(401, {"error": {"message": "Invalid API Key"}})
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/v1/embeddings":
            if not EMBED:
                return self.send(501, {"error": {"message": "This server does not support embeddings."}})
            data = [{"index": i, "embedding": [1.0 if w in t.lower() else 0.0 for w in WORDS] or [0.0]}
                    for i, t in enumerate(body["input"])]
            return self.send(200, {"data": data, "model": "fake-embed", "usage": {"prompt_tokens": 3}})
        if self.path == "/v1/chat/completions":
            content = body["messages"][-1]["content"]
            text = "I see a picture." if isinstance(content, list) else "echo: " + content[:40]
            return self.send(200, {"choices": [{"message": {"content": text}}], "model": "fake-chat",
                                   "usage": {"prompt_tokens": 5, "completion_tokens": 3}})
        self.send(404, {"error": {"message": "not found"}})


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
