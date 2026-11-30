"""Offline selection-contract tests for Smithsonian first-party candidate discovery."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from intake_smithsonian_oneirifact import select_file

PACKAGE = "3d_package:341c96cd-f967-4540-8ed1-d3fc56d31f12"
GOOD = "https://3d-api.si.edu/content/document/" + PACKAGE + "/mammoth.glb"


def row(url=PACKAGE, uri=GOOD, draco="false", quality="Low"):
    return {"title": "Mammuthus", "url": url,
            "content": {"uri": uri, "file_type": "glb",
                        "draco_compressed": draco, "quality": quality}}


class SmithsonianSelectionTests(unittest.TestCase):
    def test_select_official(self):
        self.assertEqual(select_file([row()], PACKAGE)["uri"], GOOD)

    def test_admit_downloadable_without_row_url(self):
        specimen = row()
        specimen.pop("url")
        specimen["content"]["draco_compressed"] = None
        specimen["content"]["quality"] = "Low_resolution"
        self.assertEqual(select_file([specimen], PACKAGE)["uri"], GOOD)

    def test_reject_other_specimen(self):
        with self.assertRaises(ValueError):
            select_file([row(uri="https://3d-api.si.edu/content/document/3d_package:other/model.glb")], PACKAGE)

    def test_reject_other_host(self):
        with self.assertRaises(ValueError):
            select_file([row(uri="https://attacker.example/file.glb")], PACKAGE)

    def test_reject_draco(self):
        with self.assertRaises(ValueError):
            select_file([row(draco="true")], PACKAGE)

    def test_prefer_low_resolution(self):
        high = row(uri=GOOD.replace(".glb", "-high.glb"), quality="High")
        self.assertEqual(select_file([high, row()], PACKAGE)["uri"], GOOD)

    def test_reject_querystring_source(self):
        with self.assertRaises(ValueError):
            select_file([row(uri=GOOD + "?token=secret")], PACKAGE)


if __name__ == "__main__":
    unittest.main()
