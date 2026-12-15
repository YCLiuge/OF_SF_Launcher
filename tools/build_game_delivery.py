"""Build a reproducible, allowlisted repair archive. No recursive packaging."""
import argparse, hashlib, json, re, struct
from pathlib import Path
from io import BytesIO

BUILD = '2026-10-21-14-05-50'
PATCH = '2026-11-25-19-54-41'
BASE = 'cb7dd3bb6e9ed0702ceb3c1ca96f43998d4af904327ba4c349224947d976f8be'
LATEST = 'c5c6219f13c7cbac864e4cb04929979997fbe22e0d137ce5023edc89f52668c5'
# Authenticode-verified TapTap binaries only. No plugins, loaders, player data or settings.
CORE = {
    'launcher.exe':'a3702251bd92b7ba773b00eeffef7a63a311098e96e2e83f541e7ea78070001b',
    'GameAssembly.dll':'2db98364241c95864781f77877523b9d2f728b22a91935fa30cdfb33a8b7f4ea',
    'UnityPlayer.dll':'b20cd594fdf9a818d40dd8502b302f98f00df9b4481484f64003cbbc9f4beb29',
    'baselib.dll':'f55872c694fec141841f06f67be59f892cc16a61444972559caf4cd653ed73b9',
    'UnityCrashHandler64.exe':'6646e7d98daced711754769c4dfab7430607553dd8dd758be14db65715eb3aa5',
}
STOCK='launcher_Data/StreamingAssets/yoo/DefaultPackage/'
CACHE='launcher_Data/yoo/DefaultPackage/'
PREFIX='PackageManifest_DefaultPackage'
BLOCK=8<<20
def manifest(root, directory, edition, fingerprint):
    file=directory+PREFIX+'_'+edition
    blob=(root/(file+'.bytes')).read_bytes()
    if hashlib.sha256(blob).hexdigest()!=fingerprint:raise ValueError('unknown manifest '+edition)
    data={}
    for m in re.finditer(rb'\.bundle....\x20\x00([a-f0-9]{32})\x08\x00([a-f0-9]{8})(.{8})',blob,re.S):
        key=m[1].decode('ascii')
        if key in data:raise ValueError(key)
        data[key]=m[2],int.from_bytes(m[3],'little')
    return data,{file+'.bytes':blob,file+'.hash':hashlib.md5(blob).hexdigest().encode()}

def items(root):
    if (root/'version').read_text().strip()!=BUILD:raise ValueError('Not TapTap 1.1.12')
    raw,base=manifest(root,STOCK,BUILD,BASE)
    active,patch=manifest(root,CACHE+'ManifestFiles/',PATCH,LATEST)
    if len(active)!=8936 or not raw:raise ValueError('incomplete manifest')
    for path,digest in CORE.items():
        if hashlib.file_digest((root/path).open('rb'),'sha256').hexdigest()!=digest:raise ValueError(path)
        yield path,root/path
    for path,blob in base.items():yield path,blob
    yield STOCK+PREFIX+'.version',BUILD.encode()
    for key,(crc,size) in sorted(raw.items()):
        path=STOCK+key+'.bundle'
        yield path,validated(root/path,key,size)
    for key,(crc,size) in sorted(active.items()):
        if key in raw:continue
        folder=CACHE+'CacheFiles/'+key[:2]+'/'+key+'/'
        yield folder+'__data',validated(root/(folder+'__data'),key,size)
        yield folder+'__info',b'\x08\x00'+crc+struct.pack('<Q',size)
    for path,blob in patch.items():yield path,blob
    yield CACHE+'ManifestFiles/'+PREFIX+'.version',PATCH.encode()

def validated(path,key,size):
    if path.stat().st_size!=size or hashlib.file_digest(path.open('rb'),'md5').hexdigest()!=key:
        raise ValueError('unverified game bundle '+key)
    return path

def build(root,out):
    out.mkdir(exist_ok=True,parents=True)
    index=[]
    with (out/'pc.pack').open('wb') as pack:
        for name,source in items(root):
            start=pack.tell()
            sha=hashlib.sha256()
            with (BytesIO(source) if isinstance(source,bytes) else source.open('rb')) as f:
                while part:=f.read(BLOCK):
                    sha.update(part)
                    pack.write(part)
            if name in CORE and sha.hexdigest()!=CORE[name]:raise ValueError('file changed')
            index.append(f'{sha.hexdigest()}\t{start}\t{pack.tell()-start}\t{name}\n')
        print('verified',len(index),pack.tell())
    (out/'pc.index').write_bytes(''.join(index).encode('ascii'))
    for file in ('pc.index','pc.pack'):
        h=hashlib.sha256()
        chunks=[]
        with (out/file).open('rb') as f:
            while b:=f.read(BLOCK):
                h.update(b)
                chunks.append(hashlib.sha256(b).hexdigest())
        spec=dict(size=(out/file).stat().st_size,sha256=h.hexdigest(),chunks=chunks)
        (out/(file+'.json')).write_text(json.dumps(spec,separators=(',',':')),'ascii')
        print(file,spec['size'],spec['sha256'])
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    p.add_argument('output',type=Path)
    opts=p.parse_args()
    build(opts.root,opts.output)
