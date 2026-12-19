"""Build an independent APK and sign the Android/PC download descriptors with the operator's PKCS12 identity."""
import base64, json, hashlib, tempfile, subprocess, zipfile, os, argparse, shutil
from pathlib import Path
from cryptography.hazmat.primitives.serialization import pkcs12, Encoding, PublicFormat
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from xml.etree import ElementTree

BASE=Path(__file__).resolve().parents[1]
def run(*args):
    subprocess.run(list(map(str,args)),check=True,cwd=BASE)

def b64(b):return base64.b64encode(b).decode('ascii')
def emit(doc,key,path):
    body=json.dumps(doc,separators=(',',':')).encode()
    signature=key.sign(body,padding.PKCS1v15(),hashes.SHA256())
    path.write_text(json.dumps({'payload':b64(body),'signature':b64(signature)},separators=(',',':')),'ascii')

def item(path,objects):
    b=path.read_bytes()
    if len(b)>8<<20:raise ValueError('expected one-block component')
    digest=hashlib.sha256(b).hexdigest()
    (objects/digest).write_bytes(b)
    return dict(sha256=digest,size=len(b),chunks=[digest])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('--sequence',type=int,required=True)
    p.add_argument('--revision',type=int,required=True)
    p.add_argument('--sdk',type=Path,default=BASE/'.sdk')
    p.add_argument('--keystore',type=Path,required=True)
    p.add_argument('--pc',type=Path)
    a=p.parse_args()
    work=a.work.resolve()
    password=os.environ.get('OFSF_SIGNING_PASSWORD')
    if not password:
        raise SystemExit("Set OFSF_SIGNING_PASSWORD for this process before packaging.")
    key,cert,_=pkcs12.load_key_and_certificates(a.keystore.read_bytes(),password.encode())
    pem=cert.public_key()
    pub=pem.public_bytes(Encoding.DER,PublicFormat.PKCS1)
    (work/'public.txt').write_text(b64(pub),'ascii')
    (work/'public-spki.txt').write_text(b64(pem.public_bytes(Encoding.DER,PublicFormat.SubjectPublicKeyInfo)),'ascii')
    android=BASE/'bootstrap'
    base=BASE/'app/java/org/ofsf/launcher'
    sdk=a.sdk.resolve()
    jars=sdk/'build-tools/35.0.0/lib'
    platform=sdk/'platforms/android-35/android.jar'
    manifest=android/'AndroidManifest.xml'
    attr='{http://schemas.android.com/apk/res/android}'
    version=ElementTree.parse(manifest).getroot().attrib
    game=json.loads((work/'payload.json').read_text('ascii'))
    login=work/'launcher-update'/f'ofsflauncher-r{a.revision}.apk'
    game.update(schema=1,sequence=a.sequence,revision=a.revision,channel='ofsf.android.v1',
                package='com.Nekootan.kfkj.android',versionCode=1792562919,ui=item(login,work/'objects'))
    if a.pc:
        pc=dict(schema=1,sequence=a.sequence,channel='ofsf.windows.taptap.v1',block=8<<20,
                build='2026-10-21-14-05-50',patch='2026-11-25-19-54-41')
        for field in ['index','pack']:
            pc[field]=json.loads((a.pc/f'pc.{field}.json').read_text())
        emit(pc,key,work/'windows-taptap.json')
    with tempfile.TemporaryDirectory(dir=work) as temp:
        stage=Path(temp)
        resources=stage/'res.zip'
        unsigned=stage/'unsigned.apk'
        aligned=stage/'aligned.apk'
        classes=stage/'classes'
        classes.mkdir()
        assets=stage/'assets'
        assets.mkdir()
        emit(game,key,assets/'seed.json')
        shutil.copyfile(work/'routes.txt',assets/'routes.txt')
        shutil.copyfile(login,assets/'login.apk')
        run(jars.parent/'aapt2.exe','compile','--dir',BASE/'app/res','-o',resources)
        run(jars.parent/'aapt2.exe','link','-I',platform,'--manifest',manifest,'--min-sdk-version','30',
            '--target-sdk-version','35','-A',assets,'-o',unsigned,resources)
        sources=sorted((android/'java').rglob('*.java'))+[base/(x+'.java') for x in ['RealmTls','RealmAddress','GameArchive']]
        run('javac','--release','8','-Xlint:-options','-encoding','UTF-8','-cp',platform,'-d',classes,*sources)
        run('jar','cf',stage/'app.jar','-C',classes,'.')
        run('java','-cp',jars/'d8.jar','com.android.tools.r8.D8','--release','--min-api','30','--lib',platform,'--output',stage,stage/'app.jar')
        with zipfile.ZipFile(unsigned,'a') as z:z.write(stage/'classes.dex','classes.dex')
        run(jars.parent/'zipalign.exe','-f','4',unsigned,aligned)
        output=work/('OF-SF-Launcher-'+version[attr+'versionName']+'.apk')
        os.environ['OFSF_SIGNING_PASSWORD']=password
        run('java','-jar',jars/'apksigner.jar','sign','--ks',a.keystore.resolve(),'--ks-pass','env:OFSF_SIGNING_PASSWORD',
            '--v4-signing-enabled','false','--out',output,aligned)
        run('java','-jar',jars/'apksigner.jar','verify',output)
        game.update(bootstrapVersion=int(version[attr+'versionCode']),bootstrap=item(output,work/'objects'))
        emit(game,key,work/'android.json')
        print(output,game['bootstrap'])
if __name__=='__main__':main()
