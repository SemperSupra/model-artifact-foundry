#!/usr/bin/env python3
"""Narrow CC0 object media discovery/intake, not generic trust or approved adoption."""
import argparse, hashlib, html, json, os, re, time
from pathlib import Path
import urllib.parse as up
import urllib.request as ur
from intake_glb import deterministic_archive

ROOT=Path(__file__).resolve().parents[1]
API="https://commons.wikimedia.org/w/api.php"
LICENSE="https://creativecommons.org/publicdomain/zero/1.0/"
USER_AGENT="OneirifactResearch/1.0 (small CC0 object fixture intake; https://github.com/SemperSupra/model-artifact-foundry)"
HOSTS={"commons.wikimedia.org","upload.wikimedia.org"}
def digest(b):return hashlib.sha256(b).hexdigest()
def write(p,x):p.write_text(json.dumps(x,indent=2,sort_keys=True,allow_nan=False)+"\n",encoding="utf-8")
def check_url(url,hosts=HOSTS):
    p=up.urlsplit(url)
    if p.scheme!="https" or p.hostname not in hosts or p.username or p.password or p.port not in (None,443) or p.fragment:
        raise ValueError("unapproved media URL")
    return p
class Redirect(ur.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        check_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def fetch(url,cap):
    check_url(url);opener=ur.build_opener(Redirect())
    with opener.open(ur.Request(url,headers={"User-Agent":USER_AGENT,"Accept":"*/*"}),timeout=30) as f:
        check_url(f.url)
        if f.headers.get("Content-Length") and int(f.headers["Content-Length"])>cap:raise ValueError("content length exceeds cap")
        data=f.read(cap+1)
        if len(data)>cap:raise ValueError("download cap")
        return data
def text(s):return html.unescape(re.sub(r"<[^>]*>","",s)).strip()
def sha1hex(s):
    if re.fullmatch(r"[a-f0-9]{40}",s):return s
    if not re.fullmatch(r"[0-9a-z]{1,31}",s):raise ValueError("publisher SHA1 encoding")
    n=int(s,36)
    if n>=2**160:raise ValueError("publisher SHA1 range")
    return f"{n:040x}"
def validate(d,page):
    if page.get("missing") or page.get("title")!=d["title"] or len(page.get("imageinfo",[]))!=1:raise ValueError("source title/record")
    row=page["imageinfo"][0];ext=row.get("extmetadata",{})
    val=lambda k:str(ext.get(k,{}).get("value",""))
    if val("LicenseShortName").upper()!="CC0" or val("License").lower() not in ("cc-zero","cc0","cc0-1.0"):raise ValueError("not explicit CC0")
    license_url=val("LicenseUrl")
    normalized=up.urlsplit(html.unescape(license_url.strip()))
    if (normalized.scheme not in ("http","https") or normalized.hostname!="creativecommons.org" or normalized.port not in (None,80,443) or normalized.username or normalized.password or normalized.query or normalized.fragment or normalized.path.rstrip("/") not in ("/publicdomain/zero/1.0","/publicdomain/zero/1.0/deed","/publicdomain/zero/1.0/deed.en")):
        raise ValueError("unexpected CC0 license URL: "+repr(license_url[:180]))
    author=text(val("Artist"))
    if d["author"].casefold() not in author.casefold():raise ValueError("author identity changed")
    if row["mime"]!=d["mime"] or type(row["size"]) is not int or not 1<=row["size"]<=d["cap"]:raise ValueError("media type/size")
    if not all(type(row.get(k)) is int and 0<row[k]<=10000 for k in ("width","height")) or row["width"]*row["height"]>40000000:raise ValueError("image budget")
    checksum=sha1hex(row["sha1"])
    if d["expected_sha1"] and checksum!=d["expected_sha1"]:raise ValueError("pinned publisher SHA1 changed")
    if d["expected_size"] and row["size"]!=d["expected_size"]:raise ValueError("pinned size changed")
    uri=check_url(row["url"],{"upload.wikimedia.org"})
    # Wikimedia original-file paths are title-addressed by the MD5 directory
    # convention. Build a credential-free canonical original URL from the exact
    # independently reviewed title, never fetch metadata-supplied query strings.
    name=d["title"].removeprefix("File:").replace(" ","_")
    if not name or "/" in name or "\\" in name or name in (".",".."):raise ValueError("source filename")
    md5=hashlib.md5(name.encode("utf-8"),usedforsecurity=False).hexdigest()
    canonical_uri="https://upload.wikimedia.org/wikipedia/commons/"+md5[0]+"/"+md5[:2]+"/"+up.quote(name,safe="")
    # Original publisher SHA1 and exact size remain mandatory before admission.
    check_url(row["descriptionurl"],{"commons.wikimedia.org"})
    return {"title":d["title"],"pageid":page["pageid"],"description_url":row["descriptionurl"],"source_uri":canonical_uri,"publisher_uri_path":uri.path,
        "timestamp":row["timestamp"],"publisher_sha1":checksum,"size_bytes":row["size"],"mime":row["mime"],
        "width":row["width"],"height":row["height"],"artist":author,"license":"CC0-1.0","license_url":LICENSE}
def prepare(key,out):
    d=json.loads((ROOT/"sources/oneirifact-cc0-media.json").read_text())["sources"][key]
    if d["license"]!="CC0-1.0" or out.exists():raise ValueError("scope or destination")
    q=up.urlencode({"action":"query","format":"json","formatversion":2,"prop":"imageinfo","iiprop":"url|size|sha1|mime|timestamp|extmetadata","titles":d["title"],"iiextmetadatafilter":"License|LicenseShortName|LicenseUrl|Artist","iiextmetadatalanguage":"en"})
    raw=fetch(API+"?"+q,1000000);pages=json.loads(raw)["query"]["pages"]
    if len(pages)!=1:raise ValueError("ambiguous metadata")
    m=validate(d,pages[0])
    payload=fetch(m["source_uri"],d["cap"])
    if len(payload)!=m["size_bytes"] or hashlib.sha1(payload).hexdigest()!=m["publisher_sha1"]:raise ValueError("publisher byte mismatch")
    if d["mime"]=="image/jpeg":
        if not payload.startswith(b"\xff\xd8\xff"):raise ValueError("not JPEG")
    elif not payload.startswith(b"\x1a\x45\xdf\xa3"):raise ValueError("not EBML video")
    else:pass
    filename=d["filename"];sha=digest(payload)
    if d.get("expected_sha256") and sha!=d["expected_sha256"]:raise ValueError("pinned content SHA256 changed")
    archive=deterministic_archive({filename:payload})
    manifest={"schema_version":1,"logical_id":"oneirifact/cc0-media/"+key,
        "upstream":{"provider":"https","repository":m["description_url"],"exact_revision":"sha256:"+sha},
        "source_uri":m["source_uri"],"license":{"observed_spdx_id":"CC0-1.0","redistribution_verified":True,"evidence":[m["description_url"],LICENSE]},
        "format":{"family":"captured-media","format":m["mime"]},
        "files":[{"path":filename,"size_bytes":len(payload),"sha256":sha}],
        "archive":{"path":"model.tar.gz","size_bytes":len(archive),"sha256":digest(archive)},
        "validation":{"profile":"cc0-object-media-candidate-v1","status":"passed","claims":["publisher metadata, explicit CC0 and exact bytes checked","no 3D ground truth or semantic fidelity assertion"]}}
    receipt={"schema_version":1,"state":"candidate-unapproved","logical_id":manifest["logical_id"],
        "source_metadata":m,"metadata_sha256":digest(raw),"file_sha256":sha,"archive_sha256":digest(archive),
        "pin_status":"predeclared publisher SHA1" if d["expected_sha1"] else "first observed publisher SHA1; freeze before future reuse",
        "oci_publication":"NOT_RUN","catalog_promotion":"NOT_RUN"}
    out.mkdir(parents=True,exist_ok=False)
    (out/"model.tar.gz").write_bytes(archive);write(out/"bundle-manifest.json",manifest);write(out/"candidate.json",receipt)
    (out/"NOTICE.txt").write_text(f"{m['title']}\nCreator: {m['artist']}\n{m['description_url']}\nCC0: {LICENSE}\nCandidate only; original media not approved catalog or product.\n",encoding="utf-8")
    print(json.dumps(receipt,sort_keys=True),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("--asset",choices=("vase","instrument_photo","instrument_video"),required=True);p.add_argument("--out",type=Path,required=True);a=p.parse_args();prepare(a.asset,a.out)
if __name__=="__main__":main()
