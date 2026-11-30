#!/usr/bin/env python3
"""MAF RDT&E: admit exact-revision, CC0, self-contained rigged GLBs as candidates.

Bounded acquisition only. Never approves, publishes OCI, or promotes a catalog entry.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import urllib.request

from inspect_glb import inspect_bytes

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "Ariescar/gobkit-free-assets"
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
GIT_BLOB_RE = re.compile(r"^[0-9a-f]{40}$")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect not admitted in pinned-source acquisition")


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\x00" + data).hexdigest()


def acquire(upstream_commit: str, path: str, cap: int) -> bytes:
    if not COMMIT_RE.fullmatch(upstream_commit):
        raise ValueError("source revision must be full commit SHA")
    if not path or path.startswith("/") or ".." in path.split("/") or any(x in path for x in ("\x00", "\\", "?")):
        raise ValueError("unsafe source path")
    url = f"https://raw.githubusercontent.com/{UPSTREAM}/{upstream_commit}/{path}"
    request = urllib.request.Request(url, headers={"User-Agent": "SemperSupra-MAF-oneirifact-rdte/1"})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
        length = response.headers.get("Content-Length")
        if length and int(length) > cap:
            raise ValueError("source Content-Length exceeds admission cap")
        data = bytearray()
        while True:
            chunk = response.read(min(65536, cap + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > cap:
                raise ValueError("source exceeds declared cap")
    return bytes(data)


def verify_source(blob: bytes, entry: dict) -> None:
    if len(blob) != entry["size_bytes"]:
        raise ValueError("source byte size changed")
    if not GIT_BLOB_RE.fullmatch(entry["git_blob_sha1"]):
        raise ValueError("source lock missing exact git blob")
    if git_blob_sha1(blob) != entry["git_blob_sha1"]:
        raise ValueError("source Git blob identity mismatch")


def deterministic_archive(files: dict[str, bytes]) -> bytes:
    memory = io.BytesIO()
    with gzip.GzipFile(fileobj=memory, mode="wb", filename="", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            for name in sorted(files):
                if "/" in name or name in {".", ".."}:
                    raise ValueError("only simple file names allowed")
                data = files[name]
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mtime = 0
                info.mode = 0o644
                info.uid = info.gid = 0
                archive.addfile(info, io.BytesIO(data))
    return memory.getvalue()


def prepare(lock_path: Path, name: str, dest: Path) -> dict:
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if lock["schema_version"] != 1 or lock["source_repository"] != UPSTREAM:
        raise ValueError("unapproved lock/source namespace")
    rev = lock["source_commit"]
    if not COMMIT_RE.fullmatch(rev):
        raise ValueError("invalid pinned revision")
    if name not in ("corgi", "hippo"):
        raise ValueError("fixture not on admitted allowlist")
    entry = lock["assets"][name]
    declaration = json.loads((ROOT / entry["declaration"]).read_text(encoding="utf-8"))
    source = declaration["source"]
    if source != {"provider": "https", "repository": "https://github.com/" + UPSTREAM, "discovery_ref": rev}:
        raise ValueError("source declaration identity mismatch")
    if declaration["license_policy"] != {
        "allowed_spdx_ids": ["CC0-1.0"], "require_redistributable": True,
        "allow_custom": False, "allow_gated": False
    }:
        raise ValueError("license policy mismatch")
    if declaration["artifact"]["format"] != "glb-2.0":
        raise ValueError("unsupported format")
    filename = Path(entry["path"]).name
    if declaration["artifact"]["expected_file_patterns"] != [filename]:
        raise ValueError("declared file name mismatch")
    if filename.lower() != name + ".glb":
        raise ValueError("asset path/name mismatch")
    max_size = min(int(declaration["artifact"]["max_unpacked_bytes"]), 200000)
    if entry["size_bytes"] > max_size:
        raise ValueError("source exceeds declared byte cap")

    license_entry = lock["license"]
    if license_entry["spdx_id"] != "CC0-1.0" or license_entry["path"] != "LICENSE":
        raise ValueError("license lock mismatch")
    license_bytes = acquire(rev, license_entry["path"], 4096)
    verify_source(license_bytes, license_entry)
    if b"CC0 1.0 Universal" not in license_bytes:
        raise ValueError("license text does not match expected CC0 source")

    model_bytes = acquire(rev, entry["path"], max_size)
    verify_source(model_bytes, entry)
    inspection = inspect_bytes(model_bytes)
    if not inspection["rigged"] or not inspection["animated"]:
        raise ValueError("expected rig and animation missing")
    if not inspection["meshes"] or not inspection["animation_channels"]:
        raise ValueError("expected mesh and animation channels missing")

    original_files = {filename: model_bytes, "LICENSE": license_bytes}
    archive = deterministic_archive(original_files)
    files = [{"path": key, "size_bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()}
             for key, value in sorted(original_files.items())]
    upstream = {"provider": "https", "repository": "https://github.com/" + UPSTREAM,
                "exact_revision": rev}
    manifest = {
        "schema_version": 1,
        "logical_id": declaration["logical_id"],
        "upstream": upstream,
        "license": {"observed_spdx_id": "CC0-1.0", "redistribution_verified": True,
                    "evidence": ["https://github.com/" + UPSTREAM + "/blob/" + rev + "/LICENSE"]},
        "format": {"family": declaration["artifact"]["family"], "format": "glb-2.0"},
        "files": files,
        "archive": {"path": "model.tar.gz", "size_bytes": len(archive),
                    "sha256": hashlib.sha256(archive).hexdigest()},
        "validation": {"profile": "glb-structural-v1", "status": "passed",
                       "claims": ["exact upstream Git blob identities and sizes verified",
                                  "embedded GLB 2.0 syntax, index bounds and presence of rig/animation validated",
                                  "no anatomical or rendered animation quality claim"],
                       "inspection": inspection},
    }
    receipt = {
        "schema_version": 1, "state": "candidate-unapproved", "catalog_promotion": "NOT_RUN",
        "oci_publication": "NOT_RUN", "logical_id": declaration["logical_id"],
        "upstream": upstream, "source_path": entry["path"],
        "expected_git_blob_sha1": entry["git_blob_sha1"],
        "file_sha256": inspection["sha256"],
        "license_git_blob_sha1": license_entry["git_blob_sha1"],
        "archive_sha256": manifest["archive"]["sha256"],
        "inspection": inspection,
        "tool_revision": os.environ.get("GITHUB_SHA", "local-unqualified"),
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
    }
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "model.tar.gz").write_bytes(archive)
    (dest / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (dest / "candidate.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    (dest / "NOTICE.txt").write_text(
        f"Model Artifact Foundry Oneirifact RDT&E candidate only.\nSource: {UPSTREAM}@{rev}\n"
        "Source license: CC0 1.0. No OCI publication or approved catalog promotion.\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=ROOT / "sources/oneirifact-gobkit-lock.json")
    parser.add_argument("--name", choices=("corgi", "hippo"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    receipt = prepare(args.lock, args.name, args.out)
    print(json.dumps({"logical_id": receipt["logical_id"], "sha256": receipt["file_sha256"],
                      "rigged": receipt["inspection"]["rigged"],
                      "animated": receipt["inspection"]["animated"],
                      "state": receipt["state"]}, sort_keys=True))


if __name__ == "__main__":
    main()
