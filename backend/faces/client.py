"""Talking to the ai service (ai/app/server.py) over the compose network."""
import base64
import json
import urllib.error
import urllib.request

import numpy as np
from django.conf import settings

TIMEOUT = 120


class Unreachable(Exception):
    """The service did not answer: nothing is wrong with the picture."""


class Refused(Exception):
    def __init__(self, status, code, detail=""):
        super().__init__(detail or code)
        self.status, self.code, self.detail = status, code, detail


class Client:
    def __init__(self, base=None):
        self.base = (base or settings.AI_URL).rstrip("/")

    def call(self, method, path, data=None, content_type="application/json", timeout=TIMEOUT):
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": content_type} if data is not None else {})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as failure:
            try:
                body = json.loads(failure.read())
            except ValueError:
                body = {}
            raise Refused(failure.code, body.get("error", ""), body.get("detail", "")) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as failure:
            raise Unreachable(str(failure)) from None

    def health(self):
        return self.call("GET", "/health", timeout=5)

    def models(self):
        return self.call("GET", "/models", timeout=5)

    def download(self, package):
        return self.call("POST", f"/models/{package}/download", data=b"", timeout=10)

    def analyze(self, package, jpeg):
        result = self.call("POST", f"/face/analyze?model={package}", data=jpeg, content_type="image/jpeg")
        for face in result["faces"]:
            face["embedding"] = np.frombuffer(base64.b64decode(face["embedding"]), dtype="<f4")
        return result
