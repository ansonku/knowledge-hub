import base64
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from dataclasses import replace
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import numpy as np

from app import catalog, server
from tests.test_face import FakeModels, jpeg


def bundle(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def fake_package(data, detector=b"detector", recognizer=b"recognizer"):
    sha = lambda value: hashlib.sha256(value).hexdigest()  # noqa: E731
    return replace(catalog.PACKAGES["buffalo_l"], sha256=sha(data), size=len(data), files={
        "detector": ("det_10g.onnx", sha(detector)), "recognizer": ("w600k_r50.onnx", sha(recognizer)),
    })


def opener_for(data):
    def opener(url, timeout):
        assert url == catalog.PACKAGES["buffalo_l"].url
        return io.BytesIO(data)
    return opener


class Storage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.models = folder.name
        environment = patch.dict(os.environ, {"AI_MODELS": folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        catalog.PROGRESS["buffalo_l"] = catalog.Progress()

    def use(self, package):
        patcher = patch.dict(catalog.PACKAGES, {"buffalo_l": package})
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self):
        data = bundle({"det_10g.onnx": b"detector", "w600k_r50.onnx": b"recognizer"})
        self.use(fake_package(data))
        catalog.download("buffalo_l", opener_for(data))


class DownloadTests(Storage):
    def test_download_checks_the_archive_and_keeps_only_the_two_models(self):
        data = bundle({"det_10g.onnx": b"detector", "w600k_r50.onnx": b"recognizer", "1k3d68.onnx": b"unused"})
        self.use(fake_package(data))
        catalog.download("buffalo_l", opener_for(data))
        self.assertEqual(catalog.PROGRESS["buffalo_l"].state, "done")
        self.assertTrue(catalog.downloaded("buffalo_l"))
        self.assertEqual(sorted(os.listdir(os.path.join(self.models, "buffalo_l"))), ["det_10g.onnx", "w600k_r50.onnx"])
        # No temporary folder is left behind.
        self.assertEqual(os.listdir(self.models), ["buffalo_l"])

    def test_a_changed_archive_or_model_is_refused_and_nothing_kept(self):
        data = bundle({"det_10g.onnx": b"detector", "w600k_r50.onnx": b"recognizer"})
        self.use(replace(fake_package(data), sha256="0" * 64))
        catalog.download("buffalo_l", opener_for(data))
        self.assertEqual(catalog.PROGRESS["buffalo_l"].state, "failed")
        self.assertIn("SHA-256", catalog.PROGRESS["buffalo_l"].error)
        tampered = bundle({"det_10g.onnx": b"other", "w600k_r50.onnx": b"recognizer"})
        self.use(fake_package(tampered, detector=b"detector"))
        catalog.download("buffalo_l", opener_for(tampered))
        self.assertIn("det_10g.onnx", catalog.PROGRESS["buffalo_l"].error)
        self.assertFalse(catalog.downloaded("buffalo_l"))
        self.assertEqual(os.listdir(self.models), [])

    def test_a_larger_download_than_announced_stops(self):
        data = bundle({"det_10g.onnx": b"detector", "w600k_r50.onnx": b"recognizer"})
        self.use(replace(fake_package(data), size=10))
        catalog.download("buffalo_l", opener_for(data))
        self.assertIn("比預期大", catalog.PROGRESS["buffalo_l"].error)

    def test_start_download_runs_once_and_reports_done_when_present(self):
        self.install()
        self.assertEqual(catalog.start_download("buffalo_l").state, "done")


class EngineTests(Storage):
    def test_models_load_on_use_and_unload_when_idle(self):
        clock = [0.0]
        loads = []
        engine = server.Engine(loader=lambda *paths: loads.append(paths) or FakeModels(), idle_seconds=600,
                               clock=lambda: clock[0])
        engine.analyze("buffalo_l", jpeg())
        engine.analyze("buffalo_l", jpeg())
        self.assertEqual(len(loads), 1)
        clock[0] = 599
        self.assertFalse(engine.unload_if_idle())
        clock[0] = 1200
        self.assertTrue(engine.unload_if_idle())
        self.assertEqual(engine.loaded, {})
        engine.analyze("buffalo_l", jpeg())
        self.assertEqual(len(loads), 2)


class ServerTests(Storage):
    def setUp(self):
        super().setUp()
        handler = type("TestHandler", (server.Handler,), {"engine": server.Engine(loader=lambda *paths: FakeModels())})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def call(self, path, data=None, method=None):
        request = urllib.request.Request(self.base + path, data=data, method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as failure:
            return failure.code, json.loads(failure.read())

    def test_health_and_models_before_download(self):
        status, body = self.call("/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["models"]["buffalo_l"], {"downloaded": False, "loaded": False})
        status, body = self.call("/models")
        self.assertEqual(body["default"], "buffalo_l")
        self.assertIn("非商業研究", body["models"][0]["license"])
        self.assertFalse(body["models"][0]["downloaded"])

    def test_analyze_needs_the_model_and_a_picture(self):
        self.assertEqual(self.call("/face/analyze", jpeg()), (409, {"error": "model_missing"}))
        self.install()
        self.assertEqual(self.call("/face/analyze?model=other", jpeg())[0], 404)
        self.assertEqual(self.call("/face/analyze", b"")[0], 400)
        status, body = self.call("/face/analyze", b"not a picture")
        self.assertEqual((status, body["error"]), (422, "bad_image"))
        self.assertEqual(self.call("/nothing")[0], 404)

    def test_analyze_returns_faces_with_base64_vectors(self):
        self.install()
        status, body = self.call("/face/analyze", jpeg(100, 80))
        self.assertEqual(status, 200)
        self.assertEqual(body["model"], {"detector": "buffalo_l/det_10g", "recognizer": "buffalo_l/w600k_r50"})
        self.assertEqual(len(body["faces"]), 2)
        vector = np.frombuffer(base64.b64decode(body["faces"][0]["embedding"]), "<f4")
        self.assertEqual(vector.shape, (512,))
        self.assertAlmostEqual(float(np.linalg.norm(vector)), 1.0, places=5)
        self.assertTrue(self.call("/health")[1]["models"]["buffalo_l"]["loaded"])

    def test_download_endpoint_only_takes_known_models(self):
        self.assertEqual(self.call("/models/http%3A%2F%2Fexample.test/download", b"")[0], 404)
        self.install()
        status, body = self.call("/models/buffalo_l/download", b"")
        self.assertEqual((status, body["state"]), (202, "done"))

    def test_large_bodies_are_refused_before_reading(self):
        with patch.object(server, "MAX_BODY", 10):
            self.assertEqual(self.call("/face/analyze", jpeg())[0], 413)

