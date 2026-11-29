"""Prepare pinned upstream browser assets without executing package scripts.

Fetch only the four exact npm tarballs, verify SHA-512 before reading members,
copy explicit UMD files and top-level license notices; no archive extraction.
Run during CI, Docker build, or local development setup, never at runtime.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src/crosspost/web/frontend/vendor"
PACKAGES = (
    ("react", "18.3.1", "wS+hAgJShR0KhEvPJArfuPVN1+Hz1t0Y6n5jLrGQbkb4urgPE/0Rve+1kMB1v/oWgHgm4WIcV+i7F2pTVj+2iQ==",
     {"umd/react.production.min.js": "react.production.min.js"}),
    ("react-dom", "18.3.1", "5m4nQKp+rZRb09LNH59GM4BxTh9251/ylbKIbpe7TpGxfJ+9kv6BLkLBXIjjspbgbnIBNqlI23tRnTWT0snUIw==",
     {"umd/react-dom.production.min.js": "react-dom.production.min.js"}),
    ("preact", "10.24.3", "Z2dPnBnMUfyQfSQ+GBdsGa16hz35YmLmtTLhM169uW944hYL6xzTYkJjC07j+Wosz733pMWx0fgON3JNw1jJQA==",
     {"dist/preact.umd.js": "preact.umd.js", "hooks/dist/hooks.umd.js": "hooks.umd.js"}),
    ("htm", "3.1.1", "983Vyg8NwUE7JkZ6NmOqpCZ+sh1bKv2iYTlUkzlWmA5JD2acKoxd4KVxbMmxX/85mtfdnDmTFoNKcg5DGAvxNQ==",
     {"dist/htm.js": "htm.js"}),
)
MAX_BYTES = 16 * 1024 * 1024


def read_member(archive, path):
    member = archive.getmember(path)
    if not member.isfile() or not 0 < member.size <= MAX_BYTES:
        raise ValueError(f"Invalid tar member: {path}")
    with archive.extractfile(member) as stream:
        return stream.read()


def prepare():
    files = {}
    for name, version, digest, mapping in PACKAGES:
        url = f"https://registry.npmjs.org/{name}/-/{name}-{version}.tgz"
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or hashlib.sha512(data).digest() != base64.b64decode(digest):
            raise ValueError(f"Integrity mismatch: {name}@{version}")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            metadata = json.loads(read_member(archive, "package/package.json"))
            if metadata["name"] != name or metadata["version"] != version:
                raise ValueError(f"Unexpected package identity: {name}")
            for member, output in mapping.items():
                files[output] = read_member(archive, "package/" + member)
            notices = [
                m.name for m in archive.getmembers()
                if m.isfile() and m.name.count("/") == 1
                and Path(m.name).name.upper().split(".")[0] in {"LICENSE", "LICENCE", "NOTICE", "COPYING"}
            ]
            if not any(Path(n).name.upper().startswith(("LICENSE", "LICENCE", "COPYING")) for n in notices):
                raise ValueError(f"Missing upstream license: {name}")
            files[name + "-license.txt"] = b"\n\n".join(read_member(archive, n) for n in sorted(notices))
        print(f"Verified {name}@{version}")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        temporary = OUT / (name + ".tmp")
        temporary.write_bytes(data)
        temporary.replace(OUT / name)


if __name__ == "__main__":
    prepare()
