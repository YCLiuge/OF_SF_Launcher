"""Local test hook accepts writes only on a disposable repair-fixture directory."""
import argparse, hashlib, json, os, subprocess, tempfile
from pathlib import Path

def main():
    ap=argparse.ArgumentParser()
    for name in ['binary','release','pack']:ap.add_argument(name,type=lambda s:Path(s).resolve())
    ap.add_argument('--verify-existing',type=Path)
    args=ap.parse_args()
    with tempfile.TemporaryDirectory(dir=args.pack) as tmp:
        base=Path(tmp)
        fixture=base/'repair-fixture'
        fixture.mkdir()
        result=base/'result.json'
        manifest=args.release/'windows-taptap.json'
        def run(mode,folder=fixture,doc=manifest,ok=True):
            p=subprocess.run([args.binary,'--test-game-delivery',folder,doc,args.pack,mode,result],
                             creationflags=subprocess.CREATE_NO_WINDOW,timeout=240)
            outcome=json.loads(result.read_text('utf-8-sig'))
            assert (p.returncode==0)==ok and outcome['ok']==ok,(mode,outcome)
            return outcome
        version=fixture/'version'
        version.write_text('2026-10-21-14-06-13')
        run('quick',ok=False)
        version.write_text('2026-10-21-14-05-50')
        (fixture/'qa-fixture-only').touch()
        tamper=json.loads(manifest.read_text())
        tamper['signature']='ABCD'+tamper['signature'][4:]
        fake=base/'tamper.json'
        fake.write_text(json.dumps(tamper))
        run('quick',doc=fake,ok=False)
        run('cancel',ok=False)
        initial=run('quick')['changes']
        assert initial==9122,initial
        (fixture/'Mods').mkdir()
        mod=fixture/'Mods/me.dll'
        mod.write_bytes(b'untouched')
        source=base/'source'
        source.write_bytes(b'bad')
        exe=fixture/'launcher.exe'
        os.link(source,exe)
        run('corrupt',ok=False)
        assert exe.read_bytes()==source.read_bytes()
        dll=fixture/'baselib.dll'
        dll.write_bytes(b'old')
        import ctypes
        from ctypes import wintypes
        CreateFile=ctypes.windll.kernel32.CreateFileW
        CreateFile.restype=wintypes.HANDLE
        handle=CreateFile(str(dll),0x80000000,1,None,3,0,None)
        assert handle!=ctypes.c_void_p(-1).value
        try:
            run('repair',ok=False)
            assert exe.read_bytes()==b'bad' and dll.read_bytes()==b'old'
        finally:
            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))
        run('repair')
        assert source.read_bytes()==b'bad' and mod.read_bytes()==b'untouched'
        assert hashlib.sha256(exe.read_bytes()).hexdigest()==(args.pack/'pc.index').read_text().split('\t')[0]
        assert run('quick')['changes']==initial-4
        exe.write_bytes(b'x'*exe.stat().st_size)
        assert run('repair')['changes']==initial-3
        assert run('full')['changes']==initial-4
        (fixture/'.ofsf-repair/sequence').write_text('10000000')
        run('quick',ok=False)
        print('PASS',initial,'channel, signature, cancellation, private files, integrity, hardlinks, rollback, update, same-size repair, replay')
        if args.verify_existing:
            print('read-only existing',run('full',args.verify_existing))

if __name__=='__main__':main()
