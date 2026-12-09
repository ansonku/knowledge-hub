"""The models the service can use, where they come from, and downloading them.

Only the addresses written here are ever fetched: a request names a model, never a URL. Every archive and every
file taken from it is checked against its SHA-256 before it is used."""
import hashlib
import os
import shutil
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

INSIGHTFACE_LICENSE = (
    "InsightFace 的程式碼採用 MIT 授權，但它提供的預訓練模型只限非商業研究用途；"
    "商業使用需另外向 InsightFace 取得授權。"
)


@dataclass(frozen=True)
class Package:
    name: str
    title: str
    url: str
    sha256: str
    size: int
    # role -> (file name in the archive, its SHA-256)
    files: dict
    license: str
    source: str


PACKAGES = {
    "buffalo_l": Package(
        name="buffalo_l",
        title="InsightFace buffalo_l（SCRFD 10g＋ArcFace ResNet50）",
        url="https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
        sha256="80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f",
        size=288_621_354,
        files={
            "detector": ("det_10g.onnx", "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91"),
            "recognizer": ("w600k_r50.onnx", "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43"),
        },
        license=INSIGHTFACE_LICENSE,
        source="https://github.com/deepinsight/insightface",
    ),
}
CHUNK = 1 << 20


def root():
    return Path(os.environ.get("AI_MODELS", "/models"))


def folder(name):
    return root() / name


def file_path(name, role):
    return folder(name) / PACKAGES[name].files[role][0]


def downloaded(name):
    return all(file_path(name, role).is_file() for role in PACKAGES[name].files)


def digest(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


@dataclass
class Progress:
    state: str = "idle"  # idle, downloading, done, failed
    received: int = 0
    total: int = 0
    error: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def as_dict(self):
        return {"state": self.state, "received": self.received, "total": self.total, "error": self.error}


PROGRESS = {name: Progress() for name in PACKAGES}


def start_download(name, opener=urllib.request.urlopen):
    """Start downloading in the background; returns the progress. A second call while one runs changes nothing."""
    progress = PROGRESS[name]
    with progress.lock:
        if progress.state == "downloading":
            return progress
        if downloaded(name):
            progress.state, progress.error = "done", ""
            return progress
        progress.state, progress.received, progress.total, progress.error = "downloading", 0, PACKAGES[name].size, ""
    threading.Thread(target=download, args=(name, opener), daemon=True).start()
    return progress


def download(name, opener=urllib.request.urlopen):
    package, progress = PACKAGES[name], PROGRESS[name]
    progress.state, progress.received, progress.total, progress.error = "downloading", 0, package.size, ""
    root().mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{name}-", dir=root()))
    try:
        archive = work / "package.zip"
        hasher = hashlib.sha256()
        with opener(package.url, timeout=60) as response, open(archive, "wb") as output:
            for chunk in iter(lambda: response.read(CHUNK), b""):
                output.write(chunk)
                hasher.update(chunk)
                progress.received += len(chunk)
                if progress.received > package.size:
                    raise ValueError("下載的檔案比預期大")
        if hasher.hexdigest() != package.sha256:
            raise ValueError("下載的檔案和預期的不同（SHA-256 不符）")
        target = work / name
        target.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            for member, expected in package.files.values():
                with bundle.open(member) as source, open(target / member, "wb") as output:
                    shutil.copyfileobj(source, output, CHUNK)
                if digest(target / member) != expected:
                    raise ValueError(f"{member} 和預期的不同（SHA-256 不符）")
        archive.unlink()
        final = folder(name)
        if final.exists():
            shutil.rmtree(final)
        os.replace(target, final)
        progress.state = "done"
    except Exception as failure:  # reported through /models; the next request may try again
        progress.state, progress.error = "failed", str(failure)[:300]
    finally:
        shutil.rmtree(work, ignore_errors=True)


def describe(name):
    package = PACKAGES[name]
    return {
        "name": name, "title": package.title, "size": package.size, "license": package.license,
        "source": package.source, "downloaded": downloaded(name), "download": PROGRESS[name].as_dict(),
        "files": {role: f"{name}/{member}" for role, (member, _) in package.files.items()},
    }
