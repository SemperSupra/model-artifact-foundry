#!/usr/bin/env python3
import copy,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from intake_oneirifact_cc0_media import validate,check_url,sha1hex
class Test(unittest.TestCase):
    def setUp(self):
        self.d={"title":"File:Example.jpg","author":"Fixture","mime":"image/jpeg","cap":100,"expected_sha1":"0"*40,"expected_size":4}
        self.p={"title":self.d["title"],"pageid":1,"imageinfo":[{"mime":"image/jpeg","size":4,"width":2,"height":2,"sha1":"0"*40,
        "url":"https://upload.wikimedia.org/wikipedia/commons/a/a0/Example.jpg","descriptionurl":"https://commons.wikimedia.org/wiki/File:Example.jpg",
        "timestamp":"2020-01-01T00:00:00Z","extmetadata":{"LicenseShortName":{"value":"CC0"},"License":{"value":"cc-zero"},"LicenseUrl":{"value":"https://creativecommons.org/publicdomain/zero/1.0/"},"Artist":{"value":"<b>Fixture</b>"}}}]}
    def test_valid(self):self.assertEqual(validate(self.d,self.p)["publisher_sha1"],"0"*40)
    def test_license(self):
        p=copy.deepcopy(self.p);p["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"]="CC BY-SA 4.0"
        with self.assertRaises(ValueError):validate(self.d,p)
    def test_cc0_deed_urls(self):
        for url in ("http://creativecommons.org/publicdomain/zero/1.0/deed.en","https://creativecommons.org/publicdomain/zero/1.0/deed"):
            p=copy.deepcopy(self.p);p["imageinfo"][0]["extmetadata"]["LicenseUrl"]["value"]=url
            self.assertEqual(validate(self.d,p)["license"],"CC0-1.0")
        for url in ("https://creativecommons.org/licenses/by-sa/4.0/","https://creativecommons.org.evil.example/publicdomain/zero/1.0/"):
            p=copy.deepcopy(self.p);p["imageinfo"][0]["extmetadata"]["LicenseUrl"]["value"]=url
            with self.assertRaises(ValueError):validate(self.d,p)
    def test_pin(self):
        p=copy.deepcopy(self.p);p["imageinfo"][0]["sha1"]="f"*40
        with self.assertRaises(ValueError):validate(self.d,p)
    def test_size(self):
        p=copy.deepcopy(self.p);p["imageinfo"][0]["size"]=101
        with self.assertRaises(ValueError):validate(self.d,p)
    def test_author(self):
        p=copy.deepcopy(self.p);p["imageinfo"][0]["extmetadata"]["Artist"]["value"]="Other"
        with self.assertRaises(ValueError):validate(self.d,p)
    def test_url(self):
        for u in ("http://upload.wikimedia.org/a","https://upload.wikimedia.org.evil.example/a","https://upload.wikimedia.org:8443/a","https://a@upload.wikimedia.org/a"):
            with self.assertRaises(ValueError):check_url(u)
    def test_canonical_original_path(self):
        p=copy.deepcopy(self.p);p["imageinfo"][0]["url"]+="?download=1"
        u=validate(self.d,p)["source_uri"]
        import hashlib
        h=hashlib.md5(b"Example.jpg",usedforsecurity=False).hexdigest()
        self.assertEqual(u,"https://upload.wikimedia.org/wikipedia/commons/"+h[0]+"/"+h[:2]+"/Example.jpg")
    def test_base36(self):self.assertEqual(sha1hex("1"),"0"*39+"1")
if __name__=="__main__":unittest.main(verbosity=2)
