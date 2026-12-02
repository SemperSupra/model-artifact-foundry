#!/usr/bin/env python3
"""Candidate-only pinned SmolVLM intake. No publication or arbitrary code."""
import argparse, hashlib, json, os, re, shutil, struct, tempfile
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.parse import urlparse
REPO="HuggingFaceTB/SmolVLM-256M-Instruct"
REV="2eecbc5556835a7624b2a918cfee2ce19a4d871f"
WEIGHT_SHA="74dea5904032e5ae99a2e0eef5179e6ac0f1dedc3ab0c7c2a5d4d387c843203e"
FILES=("LICENSE","README.md","added_tokens.json","chat_template.json","config.json","generation_config.json","merges.txt","model.safetensors","preprocessor_config.json","processor_config.json","special_tokens_map.json","tokenizer.json","tokenizer_config.json","vocab.json")
CAP=560_000_000
def sha(p):
    h=hashlib.sha256()
    with open(p,"rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()
def canonical(x): return json.dumps(x,sort_keys=True,separators=(",",":")).encode()
def fetch(url,cap,target=None):
    req=Request(url,headers={"User-Agent":"MAF-candidate-intake/1"})
    with urlopen(req,timeout=120) as r:
        if urlparse(r.geturl()).scheme!="https": raise ValueError("non-HTTPS redirect")
        if target is None:
            b=r.read(cap+1)
            if len(b)>cap: raise ValueError("response cap")
            return b
        n=0
        with open(target,"xb") as f:
            while b:=r.read(1024*1024):
                n+=len(b)
                if n>cap: raise ValueError("file cap")
                f.write(b)
        return n
def records(root):
    if set(x.name for x in root.iterdir())!=set(FILES): raise ValueError("unexpected files")
    out={}
    for name in FILES:
        p=root/name
        if p.is_symlink() or not p.is_file(): raise ValueError("nonregular file")
        out[name]={"size":p.stat().st_size,"sha256":sha(p)}
    if sum(x["size"] for x in out.values())>CAP: raise ValueError("aggregate cap")
    if out["model.safetensors"]["sha256"]!=WEIGHT_SHA: raise ValueError("weight hash")
    if "Apache License" not in (root/"LICENSE").read_text() or "Version 2.0" not in (root/"LICENSE").read_text(): raise ValueError("license")
    config=json.loads((root/"config.json").read_text())
    if config.get("model_type")!="idefics3" or config.get("auto_map"): raise ValueError("architecture/remote code")
    for p in root.glob("*.json"):
        if json.loads(p.read_text()).get("auto_map") if isinstance(json.loads(p.read_text()),dict) else False: raise ValueError("auto_map")
    with open(root/"model.safetensors","rb") as f:
        n=struct.unpack("<Q",f.read(8))[0]
        if n>20_000_000: raise ValueError("header cap")
        head=json.loads(f.read(n))
        payload=out["model.safetensors"]["size"]-8-n
        for key,value in head.items():
            if key=="__metadata__": continue
            a,b=value["data_offsets"]
            if not (0<=a<=b<=payload): raise ValueError("tensor offsets")
    return out
def manifest(root):
    base={"schema":"maf-vlm-candidate/v1","repository":REPO,"revision":REV,"license":"Apache-2.0","files":records(root),"state":"candidate-unapproved"}
    return {**base,"content_manifest_sha256":hashlib.sha256(canonical(base)).hexdigest()}
def verify(out):
    m=json.loads((out/"manifest.json").read_text())
    if m!=manifest(out/"model"): raise ValueError("manifest mismatch")
    return m
def acquire(out):
    if out.exists(): return verify(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix=".candidate-",dir=out.parent))
    try:
        meta=json.loads(fetch(f"https://huggingface.co/api/models/{REPO}/revision/{REV}?blobs=true",4_000_000))
        if meta.get("sha")!=REV or meta.get("id",meta.get("modelId"))!=REPO or meta.get("private") or meta.get("gated") or meta.get("disabled"): raise ValueError("source revision or admission mismatch")
        if meta.get("cardData",{}).get("license")!="apache-2.0": raise ValueError("license metadata")
        siblings={x["rfilename"]:x for x in meta["siblings"]}
        root=stage/"model";root.mkdir(); total=0
        for name in FILES:
            item=siblings[name]
            size=item.get("size")
            limit=min(CAP-total, (size if size is not None else (CAP if name=="model.safetensors" else 10_000_000)))
            n=fetch(f"https://huggingface.co/{REPO}/resolve/{REV}/{name}",limit,root/name)
            if size is not None and n!=size: raise ValueError("upstream size mismatch")
            lfs=item.get("lfs") or {}
            if lfs.get("sha256") and sha(root/name)!=lfs["sha256"]: raise ValueError("upstream LFS hash mismatch")
            blob=item.get("blobId")
            if blob and not lfs and name!="model.safetensors":
                digest=hashlib.sha1(b"blob "+str(n).encode()+b"\0"+(root/name).read_bytes()).hexdigest()
                if digest!=blob: raise ValueError("upstream git blob mismatch")
            total+=n
        m=manifest(root)
        (stage/"manifest.json").write_text(json.dumps(m,indent=2)+"\n")
        os.rename(stage,out)
        return verify(out)
    finally:
        if stage.exists(): shutil.rmtree(stage)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("acquire","verify"))
    p.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    print(json.dumps((acquire if a.action=="acquire" else verify)(a.out),indent=2))
