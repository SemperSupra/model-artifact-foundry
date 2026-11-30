#!/usr/bin/env python3
"""Read-only, bounded structural inspection of binary glTF 2.0 (GLB).

Does not evaluate embedded content, invoke Blender, or claim anatomical accuracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import struct

MAX_FILE = 64 * 1024 * 1024
MAX_JSON = 16 * 1024 * 1024
MAX_ELEMENTS = 100000


def fail(message: str) -> None:
    raise ValueError(message)


def unique_pairs(items: list[tuple[str, object]]) -> dict:
    out = {}
    for key, value in items:
        if key in out:
            fail("duplicate JSON key: " + key)
        out[key] = value
    return out


def checked_index(value: object, size: int, label: str) -> None:
    if type(value) is not int or value < 0 or value >= size:
        fail("invalid " + label + " index")


def checked_array(doc: dict, key: str) -> list:
    arr = doc.get(key, [])
    if not isinstance(arr, list) or len(arr) > MAX_ELEMENTS:
        fail("invalid or oversized " + key)
    return arr


def inspect_bytes(data: bytes) -> dict:
    if len(data) < 20 or len(data) > MAX_FILE:
        fail("invalid GLB size")
    magic, version, declared = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or declared != len(data):
        fail("GLB header/version/length mismatch")
    offset, json_blob, bin_blob = 12, None, None
    while offset < len(data):
        if len(data) - offset < 8:
            fail("truncated GLB chunk header")
        length, kind = struct.unpack_from("<I4s", data, offset)
        offset += 8
        if length % 4 or length > len(data) - offset:
            fail("invalid GLB chunk length")
        part = data[offset:offset + length]
        offset += length
        if kind == b"JSON" and json_blob is None and bin_blob is None:
            if length > MAX_JSON:
                fail("oversized JSON")
            json_blob = part
        elif kind == b"BIN\x00" and json_blob is not None and bin_blob is None:
            bin_blob = part
        else:
            fail("unsupported or duplicate GLB chunk")
    if json_blob is None:
        fail("missing JSON chunk")
    try:
        doc = json.loads(json_blob.decode("utf-8").rstrip(" \x00"), object_pairs_hook=unique_pairs)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid glTF JSON") from exc
    if not isinstance(doc, dict) or doc.get("asset", {}).get("version") != "2.0":
        fail("unsupported glTF asset version")

    buffers = checked_array(doc, "buffers")
    if len(buffers) != 1 or not isinstance(buffers[0], dict) or "uri" in buffers[0]:
        fail("GLB requires exactly one embedded buffer")
    declared_bin = buffers[0].get("byteLength")
    if type(declared_bin) is not int or declared_bin < 0 or bin_blob is None:
        fail("missing or invalid binary buffer")
    if len(bin_blob) < declared_bin or len(bin_blob) - declared_bin > 3:
        fail("binary buffer size mismatch")
    for image in checked_array(doc, "images"):
        if not isinstance(image, dict) or "uri" in image:
            fail("external/image data URI is not admitted for this GLB profile")

    views = checked_array(doc, "bufferViews")
    for view in views:
        if not isinstance(view, dict):
            fail("invalid buffer view")
        checked_index(view.get("buffer"), len(buffers), "buffer")
        start, length = view.get("byteOffset", 0), view.get("byteLength")
        if type(start) is not int or type(length) is not int or start < 0 or length < 0 or start + length > declared_bin:
            fail("buffer view out of bounds")

    accessors = checked_array(doc, "accessors")
    for accessor in accessors:
        if not isinstance(accessor, dict):
            fail("invalid accessor")
        count = accessor.get("count")
        if type(count) is not int or count < 0 or count > MAX_ELEMENTS * 100:
            fail("invalid accessor count")
        if "bufferView" in accessor:
            checked_index(accessor["bufferView"], len(views), "accessor bufferView")

    nodes = checked_array(doc, "nodes")
    meshes = checked_array(doc, "meshes")
    skins = checked_array(doc, "skins")
    anims = checked_array(doc, "animations")
    for node in nodes:
        if not isinstance(node, dict):
            fail("invalid node")
        if "mesh" in node:
            checked_index(node["mesh"], len(meshes), "node mesh")
        if "skin" in node:
            checked_index(node["skin"], len(skins), "node skin")
        children = node.get("children", [])
        if not isinstance(children, list) or len(set(str(x) for x in children)) != len(children):
            fail("invalid or duplicate node children")
        for child in children:
            checked_index(child, len(nodes), "node child")

    state = [0] * len(nodes)
    def visit(i: int) -> None:
        if state[i] == 1:
            fail("cyclic node hierarchy")
        if state[i] == 2:
            return
        state[i] = 1
        for child in nodes[i].get("children", []):
            visit(child)
        state[i] = 2
    for i in range(len(nodes)):
        visit(i)

    for mesh in meshes:
        if not isinstance(mesh, dict) or not isinstance(mesh.get("primitives"), list):
            fail("invalid mesh primitives")
        for primitive in mesh["primitives"]:
            attributes = primitive.get("attributes", {})
            if not isinstance(attributes, dict) or "POSITION" not in attributes:
                fail("primitive missing POSITION")
            for accessor in attributes.values():
                checked_index(accessor, len(accessors), "attribute")
            if "indices" in primitive:
                checked_index(primitive["indices"], len(accessors), "indices")

    total_joints = 0
    for skin in skins:
        joints = skin.get("joints")
        if not isinstance(joints, list) or not joints or len(set(joints)) != len(joints):
            fail("invalid skin joints")
        for joint in joints:
            checked_index(joint, len(nodes), "skin joint")
        if "skeleton" in skin:
            checked_index(skin["skeleton"], len(nodes), "skin root")
        if "inverseBindMatrices" in skin:
            index = skin["inverseBindMatrices"]
            checked_index(index, len(accessors), "inverse bind matrices")
            if accessors[index]["count"] != len(joints):
                fail("inverse bind matrix/joint count mismatch")
        total_joints += len(joints)

    channels = 0
    for anim in anims:
        samplers = anim.get("samplers", [])
        tracks = anim.get("channels", [])
        if not isinstance(samplers, list) or not isinstance(tracks, list):
            fail("invalid animation")
        for sampler in samplers:
            checked_index(sampler.get("input"), len(accessors), "animation input")
            checked_index(sampler.get("output"), len(accessors), "animation output")
        for channel in tracks:
            checked_index(channel.get("sampler"), len(samplers), "animation sampler")
            target = channel.get("target", {})
            checked_index(target.get("node"), len(nodes), "animation node")
            if target.get("path") not in {"translation", "rotation", "scale", "weights"}:
                fail("invalid animation channel path")
        channels += len(tracks)

    return {
        "schema_version": 1,
        "profile": "glb-structural-v1",
        "claim": "non-executing structural checks only; anatomy, rendering and physical motion not qualified",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "meshes": len(meshes),
        "primitives": sum(len(m["primitives"]) for m in meshes),
        "nodes": len(nodes),
        "skins": len(skins),
        "joints": total_joints,
        "animations": len(anims),
        "animation_channels": channels,
        "rigged": bool(skins),
        "animated": bool(anims),
        "extensions_used": doc.get("extensionsUsed", []),
    }


def inspect_file(path: Path) -> dict:
    if path.stat().st_size > MAX_FILE:
        fail("oversized GLB")
    return inspect_bytes(path.read_bytes())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glb", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = inspect_file(args.glb)
    result = json.dumps(report, sort_keys=True, indent=2) + "\n"
    if args.out:
        args.out.write_text(result, encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()
