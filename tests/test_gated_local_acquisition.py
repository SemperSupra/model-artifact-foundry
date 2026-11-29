import importlib.util
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


adopter = load_module("adopt_local_artifact", "tools/adopt_local_artifact.py")
DECLARATION_PATH = ROOT / "examples/gated/pyannote-speaker-diarization-3.1.json"
DECLARATION = json.loads(DECLARATION_PATH.read_text())


class GatedLocalAcquisitionTests(unittest.TestCase):
    def make_tree(self, root: Path):
        (root / "config.yaml").write_text("pipeline: synthetic\n", encoding="utf-8")
        (root / "models").mkdir()
        (root / "models" / "weights.bin").write_bytes(b"synthetic-gated-model-bytes")

    def test_content_identity_is_deterministic_and_path_independent(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            root_a = Path(a)
            root_b = Path(b)
            self.make_tree(root_a)
            self.make_tree(root_b)
            rec_a = adopter.adopt(DECLARATION, root_a, "abcdef1234567890")
            rec_b = adopter.adopt(DECLARATION, root_b, "abcdef1234567890")
            self.assertEqual(rec_a, rec_b)
            text = json.dumps(rec_a)
            self.assertNotIn(a, text)
            self.assertNotIn(b, text)
            self.assertNotIn("token", text.lower())
            self.assertEqual(rec_a["redistribution"]["public_publish_allowed"], False)

    def test_revision_changes_identity(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.make_tree(root)
            first = adopter.adopt(DECLARATION, root, "abcdef1234567890")
            second = adopter.adopt(DECLARATION, root, "abcdef1234567891")
            self.assertNotEqual(first["artifact_identity"]["digest"], second["artifact_identity"]["digest"])

    def test_content_change_changes_identity(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.make_tree(root)
            first = adopter.adopt(DECLARATION, root, "abcdef1234567890")
            (root / "models" / "weights.bin").write_bytes(b"different")
            second = adopter.adopt(DECLARATION, root, "abcdef1234567890")
            self.assertNotEqual(first["artifact_identity"]["digest"], second["artifact_identity"]["digest"])

    def test_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.make_tree(root)
            try:
                (root / "alias.bin").symlink_to(root / "models" / "weights.bin")
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation unavailable")
            with self.assertRaises(RuntimeError):
                adopter.adopt(DECLARATION, root, "abcdef1234567890")

    def test_gated_declaration_fails_closed(self):
        bad = json.loads(json.dumps(DECLARATION))
        bad["acquisition_policy"]["public_harvest"] = True
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "decl.json"
            p.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                adopter.load_declaration(p)


class RestrictedLocalAcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "content"
        self.root.mkdir()
        self.payload = b"synthetic immutable release"
        self.file = self.root / "release.bin"
        self.file.write_bytes(self.payload)
        self.declaration = {
            "schema_version": 1, "logical_id": "test/restricted-release",
            "source": {"provider": "https", "repository": "https://example.invalid/releases"},
            "access": {"mode": "restricted", "provider_account_required": False,
                       "terms_acceptance_required": False, "token_required": False,
                       "dependent_acceptance": []},
            "license_observation": {"observed_spdx_id": None,
                                    "evidence_refs": ["https://example.invalid/terms"]},
            "acquisition_policy": {"mode": "consumer-local-restricted", "public_harvest": False,
                                   "public_redistribution": False, "public_package_publication": False},
            "local_identity": {"require_exact_upstream_revision": True,
                               "digest_kind": "content-manifest", "hash_algorithm": "sha256",
                               "expected_revision": "release-1.2.3",
                               "expected_files": [{"path": "release.bin", "size_bytes": len(self.payload),
                                                  "sha256": hashlib.sha256(self.payload).hexdigest()}]},
        }

    def test_exact_release_and_canonical_receipt_reuse(self):
        path = self.root.parent / "declaration.json"
        path.write_text(json.dumps(self.declaration), encoding="utf-8")
        declaration = adopter.load_declaration(path)
        first = adopter.adopt(declaration, self.root, "release-1.2.3")
        second = adopter.adopt_file_records(declaration, adopter.enumerate_files(self.root), "release-1.2.3")
        self.assertEqual(first, second)
        expected_material = {
            "schema_version": 1, "logical_id": declaration["logical_id"],
            "upstream": {"provider": "https", "repository": "https://example.invalid/releases",
                         "exact_revision": "release-1.2.3"},
            "files": declaration["local_identity"]["expected_files"],
        }
        expected = "sha256:" + hashlib.sha256(json.dumps(expected_material, sort_keys=True,
                   separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        verified = adopter.verify_local_adoption_receipt(first, expected)
        self.assertEqual(verified["result"], "RECEIPT_INTEGRITY_PASS_NOT_CACHE_BYTE_REHASH")
        self.assertNotIn(self.temp.name, json.dumps(first))

    def test_wrong_revision_refused_before_identity(self):
        with self.assertRaises(RuntimeError):
            adopter.adopt(self.declaration, self.root, "release-1.2.4")

    def test_same_size_corruption_and_extra_missing_files(self):
        self.file.write_bytes(b"x" * len(self.payload))
        with self.assertRaises(RuntimeError):
            adopter.adopt(self.declaration, self.root, "release-1.2.3")
        self.file.write_bytes(self.payload)
        extra = self.root / "extra"
        extra.write_bytes(b"extra")
        with self.assertRaises(RuntimeError):
            adopter.adopt(self.declaration, self.root, "release-1.2.3")
        extra.unlink()
        self.file.unlink()
        with self.assertRaises(RuntimeError):
            adopter.adopt(self.declaration, self.root, "release-1.2.3")

    def test_bad_pins_and_publication_refused(self):
        for bad in ("missing_revision", "missing_files", "duplicate", "traversal", "publish", "wrong_mode"):
            with self.subTest(bad=bad):
                declaration = copy.deepcopy(self.declaration)
                local = declaration["local_identity"]
                if bad == "missing_revision":
                    local.pop("expected_revision")
                elif bad == "missing_files":
                    local.pop("expected_files")
                elif bad == "duplicate":
                    local["expected_files"].append(copy.deepcopy(local["expected_files"][0]))
                elif bad == "traversal":
                    local["expected_files"][0]["path"] = "../release.bin"
                elif bad == "publish":
                    declaration["acquisition_policy"]["public_redistribution"] = True
                else:
                    declaration["access"]["mode"] = "authenticated-gated"
                with self.assertRaises(RuntimeError):
                    adopter.adopt(declaration, self.root, "release-1.2.3")

    def test_direct_records_cannot_bypass_pins(self):
        bad = copy.deepcopy(self.declaration["local_identity"]["expected_files"])
        bad[0]["sha256"] = "0" * 64
        with self.assertRaises(RuntimeError):
            adopter.adopt_file_records(self.declaration, bad, "release-1.2.3")

    def test_schema_positive_and_missing_pin_negatives(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema = json.loads((ROOT / "schemas/gated-source-declaration.schema.json").read_text())
        local_schema = json.loads((ROOT / "schemas/local-acquisition-record.schema.json").read_text())
        jsonschema.validate(self.declaration, schema)
        jsonschema.validate(adopter.adopt(self.declaration, self.root, "release-1.2.3"), local_schema)
        bad = copy.deepcopy(self.declaration)
        del bad["local_identity"]["expected_files"]
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(bad, schema)


if __name__ == "__main__":
    unittest.main()
