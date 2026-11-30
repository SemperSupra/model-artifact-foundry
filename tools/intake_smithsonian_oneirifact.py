#!/usr/bin/env python3
"""MAF bounded acquisition experiment for two official CC0 Smithsonian museum scans.

These are unapproved candidate bytes, not immutable published OCI catalog entries.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import urllib.parse
import urllib.request

from inspect_glb import inspect_bytes
from intake_glb import deterministic_archive

ROOT = Path(__file__).resolve().parents[1]
API = "https://3d-api.si.edu/api/v1.0/content/file/search"
HOST = "3d-api.si.edu"
MAX_RESPONSE = 1_000_000


def fetch(url: str, cap: int) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != HOST or parsed.username or parsed.password:
        raise ValueError("unapproved Smithsonian source host")
    if parsed.port not in (None, 443):
        raise ValueError("nonstandard port rejected")
    req = urllib.request.Request(url, headers={"User-Agent": "SemperSupra-MAF-Oneirifact-CC0-RDTE/1"})
    with urllib.request.urlopen(req, timeout=40) as response:
        final = urllib.parse.urlsplit(response.url)
        if final.scheme != "https" or final.hostname != HOST:
            raise ValueError("redirect outside allowed Smithsonian domain")
        if response.headers.get("Content-Length") and int(response.headers["Content-Length"]) > cap:
            raise ValueError("response exceeds declared limit")
        body = bytearray()
        while True:
            part = response.read(min(65536, cap + 1 - len(body)))
            if not part:
                break
            body.extend(part)
            if len(body) > cap:
                raise ValueError("response exceeds declared limit")
    return bytes(body)


def select_file(rows: list, package_id: str) -> dict:
    candidates = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        content = row.get("content") or {}
        if content.get("file_type") != "glb":
            continue
        # Smithsonian marks the browser preview GLBs draco=true, but its
        # separate Low_resolution downloadable resource omits this field.
        # Never silently admit positive/unknown compressed extension modes.
        if content.get("draco_compressed") not in (False, None, "false"):
            continue
        uri = content.get("uri")
        if not isinstance(uri, str):
            continue
        parsed = urllib.parse.urlsplit(uri)
        if (parsed.scheme != "https" or parsed.hostname != HOST
                or not parsed.path.startswith("/content/document/" + package_id + "/")
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            continue
        candidates.append({"uri": uri, "quality": content.get("quality", "unknown"),
                           "usage": content.get("usage", "unknown"), "file_type": "glb",
                           "title": row.get("title", "")})
    if not candidates:
        summary = []
        for row in rows[:8]:
            content = row.get("content") or {}
            uri = str(content.get("uri", ""))
            p = urllib.parse.urlsplit(uri)
            summary.append({"object": row.get("url"), "type": content.get("file_type"),
                            "draco": content.get("draco_compressed"),
                            "quality": content.get("quality"), "host": p.hostname,
                            "path_prefix": p.path[:100]})
        raise ValueError("no non-Draco GLB for pinned Smithsonian package: " +
                         json.dumps({"row_count": len(rows), "sample": summary}, sort_keys=True))
    # Prefer low-resolution, no decompression plugins or downstream executable extensions.
    candidates.sort(key=lambda c: (0 if "low" in str(c["quality"]).lower() else 1, c["uri"]))
    return candidates[0]


def prepare(name: str, dest: Path) -> dict:
    if name not in ("mammoth", "triceratops"):
        raise ValueError("museum specimen not on approved discovery allowlist")
    declaration = json.loads((ROOT / f"sources/oneirifact-smithsonian-{name}.json").read_text())
    source = declaration["source"]
    package_id = source["discovery_ref"]
    uuid = {"mammoth": "341c96cd-f967-4540-8ed1-d3fc56d31f12",
            "triceratops": "d8c623be-4ebc-11ea-b77f-2e728ce88125"}[name]
    if package_id != "3d_package:" + uuid:
        raise ValueError("source package identity changed")
    if declaration["license_policy"]["allowed_spdx_ids"] != ["CC0-1.0"]:
        raise ValueError("license policy changed")
    if declaration["artifact"]["format"] != "glb-2.0":
        raise ValueError("unsupported format")
    cap = min(declaration["artifact"]["max_unpacked_bytes"], 64_000_000)
    query = urllib.parse.urlencode({"model_url": package_id, "file_type": "glb", "rows": 100})
    metadata = json.loads(fetch(API + "?" + query, MAX_RESPONSE))
    if not isinstance(metadata, dict) or not isinstance(metadata.get("rows"), list):
        raise ValueError("Smithsonian API response missing rows")
    chosen = select_file(metadata["rows"], package_id)
    contents = fetch(chosen["uri"], cap)
    inspection = inspect_bytes(contents)
    filename = name + ".glb"
    if declaration["artifact"]["expected_file_patterns"] != [filename]:
        raise ValueError("source declaration output file mismatch")
    archive = deterministic_archive({filename: contents})
    digest = inspection["sha256"]
    manifest = {
        "schema_version": 1, "logical_id": declaration["logical_id"],
        "upstream": {"provider": "https", "repository": source["repository"],
                     "exact_revision": "sha256:" + digest},
        "source_package": package_id,
        "source_uri": chosen["uri"],
        "license": {"observed_spdx_id": "CC0-1.0", "redistribution_verified": True,
                    "evidence": [source["repository"]]},
        "format": {"family": "3d/museum-skeleton", "format": "glb-2.0"},
        "files": [{"path": filename, "size_bytes": len(contents), "sha256": digest}],
        "archive": {"path": "model.tar.gz", "size_bytes": len(archive),
                    "sha256": hashlib.sha256(archive).hexdigest()},
        "validation": {"profile": "glb-structural-v1", "status": "passed",
                       "claims": ["exact downloaded source bytes recorded by SHA-256",
                                  "GLB parse and structural/index validation only",
                                  "no anatomical completeness, pose, or biological fidelity assertion"],
                       "inspection": inspection}
    }
    receipt = {"schema_version": 1, "state": "candidate-unapproved",
               "oci_publication": "NOT_RUN", "catalog_promotion": "NOT_RUN",
               "logical_id": declaration["logical_id"], "source_package": package_id,
               "source_uri": chosen["uri"], "source_metadata": chosen,
               "file_sha256": digest, "archive_sha256": manifest["archive"]["sha256"],
               "inspection": inspection, "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
               "tool_revision": os.environ.get("GITHUB_SHA", "local-unqualified")}
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "model.tar.gz").write_bytes(archive)
    (dest / "bundle-manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
    (dest / "candidate.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    (dest / "NOTICE.txt").write_text(
        "Smithsonian Institution CC0 specimen, source: " + source["repository"] + "\n"
        "Model Artifact Foundry candidate only. No OCI/catalog approval or scientific accuracy claim.\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--specimen", choices=["mammoth", "triceratops"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    receipt = prepare(args.specimen, args.out)
    print(json.dumps({"logical_id": receipt["logical_id"], "file_sha256": receipt["file_sha256"],
                      "inspection": receipt["inspection"]}, sort_keys=True))


if __name__ == "__main__":
    main()
