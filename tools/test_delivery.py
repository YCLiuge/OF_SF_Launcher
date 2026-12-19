"""Test the production archive reader against the previous complete APKS and optional ZIP."""
import json,os,subprocess,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sdk=Path(os.environ.get('ANDROID_SDK_ROOT') or os.environ.get('ANDROID_HOME') or root/'.sdk')
payload=json.loads((Path(sys.argv[1])/'payload.json').read_text()) if len(sys.argv)>1 else None
(root/'build').mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=root/'build') as folder:
    shared=root/'app/java/org/ofsf/launcher'
    subprocess.run(['javac','--release','8','-Xlint:-options','-encoding','UTF-8','-d',folder,
        '-cp',sdk/'platforms/android-35/android.jar',*sorted((root/'bootstrap/java').rglob('*.java')),
        shared/'GameArchive.java',shared/'RealmAddress.java',shared/'RealmTls.java',
        root/'tests/InstallIssueTest.java',root/'tests/DeliveryTest.java'],check=True)
    subprocess.run(['java','-Dfile.encoding=UTF-8','-cp',folder,'org.ofsf.launcher.InstallIssueTest'],check=True)
    command=['java','-Xmx160m','-cp',folder,'org.ofsf.launcher.DeliveryTest',folder]
    for path in sys.argv[2:]:
        for name in ['base','resources']:
            item=payload[name]
            command+=[path,','.join(str(n) for pair in item['ranges'] for n in pair),str(item['size']),item['sha256']]
    subprocess.run(command,check=True)
