"""Write spec.js, the data index.html shows, from openapi.yaml. Run after editing the YAML:

    python3 docs/docs/api/build.py        (needs PyYAML)
"""
import json
from pathlib import Path

import yaml

here = Path(__file__).parent
spec = yaml.safe_load((here / "openapi.yaml").read_text(encoding="utf-8"))
paths = spec.pop("paths")


def line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


rows = ",\n".join(f"{line(path)}:{line(item)}" for path, item in paths.items())
(here / "spec.js").write_text(
    "// Generated from openapi.yaml by build.py. Do not edit.\n"
    f"window.SPEC = {line(spec)};\nwindow.SPEC.paths = {{\n{rows}\n}};\n", encoding="utf-8")
print(f"{len(paths)} paths written to spec.js")
