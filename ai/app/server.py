"""The ai service's HTTP interface (docs/docs/AI_SERVICE_PLAN.md, ai 服務的介面).

Reachable only on the compose network; it keeps no data. One picture is analysed at a time; models are loaded on
the first request and unloaded after AI_IDLE_SECONDS without one, to give the memory back."""
import base64
import json
import os
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import catalog, face

MAX_BODY = 20 * 1024 * 1024
DEFAULT_PACKAGE = "buffalo_l"


def resident_bytes():
    try:
        with open("/proc/self/statm") as handle:
            return int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return None


class Engine:
    """Loads a package's models when needed and drops them when idle."""

    def __init__(self, loader=face.Models, idle_seconds=None, clock=time.monotonic):
        self.loader = loader
        self.idle_seconds = idle_seconds if idle_seconds is not None else int(os.environ.get("AI_IDLE_SECONDS", "600"))
        self.clock = clock
        self.lock = threading.Lock()
        self.loaded = {}
        self.used_at = 0.0

    def models(self, name):
        if name not in self.loaded:
            # Only one package stays in memory.
            self.loaded = {name: self.loader(catalog.file_path(name, "detector"), catalog.file_path(name, "recognizer"))}
        self.used_at = self.clock()
        return self.loaded[name]

    def analyze(self, name, data):
        with self.lock:
            result = face.analyze(self.models(name), data)
            self.used_at = self.clock()
            return result

    def unload_if_idle(self):
        with self.lock:
            if self.loaded and self.clock() - self.used_at >= self.idle_seconds:
                self.loaded = {}
                return True
        return False


ENGINE = Engine()


def encode(result, name):
    package = catalog.PACKAGES[name]
    for item in result["faces"]:
        item["embedding"] = base64.b64encode(item["embedding"].astype("<f4").tobytes()).decode()
    return {
        "model": {role: f"{name}/{member.removesuffix('.onnx')}" for role, (member, _) in package.files.items()},
        **result,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "knowledge-hub-ai"
    engine = ENGINE

    def log_message(self, format, *args):  # noqa: A002 - keep the access log quiet, errors still print
        pass

    def reply(self, status, body):
        payload = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def package(self, name):
        if name not in catalog.PACKAGES:
            self.reply(HTTPStatus.NOT_FOUND, {"error": "unknown_model"})
            return None
        return name

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self.reply(HTTPStatus.OK, {
                "status": "ok",
                "models": {name: {"downloaded": catalog.downloaded(name), "loaded": name in self.engine.loaded}
                           for name in catalog.PACKAGES},
                "memory_bytes": resident_bytes(),
            })
        elif path == "/models":
            self.reply(HTTPStatus.OK, {"default": DEFAULT_PACKAGE,
                                       "models": [catalog.describe(name) for name in catalog.PACKAGES]})
        else:
            self.reply(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    def do_POST(self):
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "models" and parts[2] == "download":
            if self.package(parts[1]):
                self.reply(HTTPStatus.ACCEPTED, catalog.start_download(parts[1]).as_dict())
            return
        if url.path != "/face/analyze":
            self.reply(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        name = self.package(parse_qs(url.query).get("model", [DEFAULT_PACKAGE])[0])
        if not name:
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self.reply(HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length else HTTPStatus.BAD_REQUEST, {"error": "bad_size"})
            return
        data = self.rfile.read(length)
        if not catalog.downloaded(name):
            self.reply(HTTPStatus.CONFLICT, {"error": "model_missing"})
            return
        try:
            result = self.engine.analyze(name, data)
        except face.BadImage as failure:
            self.reply(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "bad_image", "detail": str(failure)})
            return
        self.reply(HTTPStatus.OK, encode(result, name))


def idle_watch(engine, every=30):
    while True:
        time.sleep(every)
        engine.unload_if_idle()


def main():
    threading.Thread(target=idle_watch, args=(ENGINE,), daemon=True).start()
    port = int(os.environ.get("AI_PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"ai 服務已啟動，埠 {port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
