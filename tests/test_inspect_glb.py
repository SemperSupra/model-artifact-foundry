"""Synthetic negative and positive checks for bounded read-only GLB inspection."""
import copy
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from inspect_glb import inspect_bytes


def glb(doc, bin_data=b"\x00" * 64):
    metadata = json.dumps(doc, separators=(",", ":"), sort_keys=True).encode()
    metadata += b" " * (-len(metadata) % 4)
    bin_data += b"\x00" * (-len(bin_data) % 4)
    chunks = struct.pack("<I4s", len(metadata), b"JSON") + metadata
    chunks += struct.pack("<I4s", len(bin_data), b"BIN\x00") + bin_data
    return struct.pack("<4sII", b"glTF", 2, 12 + len(chunks)) + chunks


def scene():
    return {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": 64}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 64}],
        "accessors": [{"bufferView": 0, "count": 1, "type": "VEC3", "componentType": 5126},
                      {"bufferView": 0, "count": 1, "type": "MAT4", "componentType": 5126}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "nodes": [{"mesh": 0, "skin": 0, "children": [1]}, {"name": "bone"}],
        "skins": [{"joints": [1], "inverseBindMatrices": 1}],
        "animations": [{"samplers": [{"input": 0, "output": 0}],
                        "channels": [{"sampler": 0, "target": {"node": 1, "path": "rotation"}}]}],
    }


class GLBInspectorTests(unittest.TestCase):
    def assert_rejected(self, change):
        doc = scene()
        change(doc)
        with self.assertRaises(ValueError):
            inspect_bytes(glb(doc))

    def test_rigged_and_animated(self):
        result = inspect_bytes(glb(scene()))
        self.assertTrue(result["rigged"])
        self.assertTrue(result["animated"])
        self.assertEqual((result["joints"], result["animation_channels"]), (1, 1))
        self.assertEqual(len(result["sha256"]), 64)

    def test_static(self):
        doc = scene()
        doc.pop("skins")
        doc.pop("animations")
        doc["nodes"][0].pop("skin")
        report = inspect_bytes(glb(doc))
        self.assertFalse(report["rigged"])
        self.assertFalse(report["animated"])

    def test_external_buffer_fails(self):
        self.assert_rejected(lambda d: d["buffers"][0].update(uri="https://attacker.example/file.bin"))

    def test_external_image_fails(self):
        self.assert_rejected(lambda d: d.update(images=[{"uri": "https://attacker.example/a.png"}]))

    def test_bad_joint_fails(self):
        self.assert_rejected(lambda d: d["skins"][0].update(joints=[99]))

    def test_bad_animation_node_fails(self):
        self.assert_rejected(lambda d: d["animations"][0]["channels"][0]["target"].update(node=99))

    def test_cycle_fails(self):
        self.assert_rejected(lambda d: d["nodes"][1].update(children=[0]))

    def test_inverse_bind_count_mismatch(self):
        self.assert_rejected(lambda d: d["accessors"][1].update(count=2))

    def test_duplicate_json_key(self):
        raw = b'{"asset":{"version":"2.0","version":"2.0"},"buffers":[]}'
        raw += b" " * (-len(raw) % 4)
        blob = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(raw)) + struct.pack("<I4s", len(raw), b"JSON") + raw
        with self.assertRaises(ValueError):
            inspect_bytes(blob)

    def test_mismatched_header_length(self):
        data = bytearray(glb(scene()))
        struct.pack_into("<I", data, 8, 999)
        with self.assertRaises(ValueError):
            inspect_bytes(bytes(data))

    def test_duplicate_chunk(self):
        data = glb(scene())
        extra = struct.pack("<I4s", 4, b"JSON") + b"{}  "
        altered = bytearray(data + extra)
        struct.pack_into("<I", altered, 8, len(altered))
        with self.assertRaises(ValueError):
            inspect_bytes(bytes(altered))

    def test_out_of_bounds_buffer_view(self):
        self.assert_rejected(lambda d: d["bufferViews"][0].update(byteOffset=63, byteLength=64))


if __name__ == "__main__":
    unittest.main()
