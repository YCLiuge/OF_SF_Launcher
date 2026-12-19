package org.ofsf.launcher;

import android.content.*;
import android.net.Uri;
import android.util.AtomicFile;
import java.io.*;

final class DeliveryPlan {
    final GameRelease release;
    final GameInstaller.Installed installed;
    final String launcherVersion;
    final boolean selfUpdate;
    final boolean offline;
    final boolean ahead;
    final boolean ready;
    private final Context c;
    private final Distribution service;
    private final SharedPreferences prefs;
    private final GameRelease seed;

    DeliveryPlan(Context context,boolean online) throws Exception {
        c=context;
        prefs=InstallResult.prefs(c);
        service=new Distribution(c);
        seed=GameRelease.parse(c,Distribution.small(c.getAssets().open("seed.json")));
        GameRelease chosen=seed;
        AtomicFile index=new AtomicFile(new File(c.getNoBackupFilesDir(),"release.json"));
        try {
            GameRelease saved=GameRelease.parse(c,Distribution.small(index.openRead()));
            if(saved.sequence>=chosen.sequence) chosen=saved;
        } catch(IOException ignored) { }
        long floor=Math.max(chosen.sequence,prefs.getLong("sequence",0));
        boolean failed=false, newerLocal=false;
        if(online) {
            byte[] data=null;
            try {data=service.current();} catch(IOException e){Transfer.interrupted();failed=true;}
            if(data!=null) {
                GameRelease remote=GameRelease.parse(c,data);
                if(remote.sequence<floor) {
                    // A sideloaded launcher can arrive before its channel index.
                    // Never roll back. Shared, content-addressed objects are still usable.
                    newerLocal=true;
                    failed=!chosen.base.hash.equals(remote.base.hash)
                            || !chosen.resources.hash.equals(remote.resources.hash);
                } else if(remote.sequence>chosen.sequence || chosen.bootstrap==null) {
                    FileOutputStream out=index.startWrite();
                    try {out.write(data);index.finishWrite(out);}
                    catch(IOException error){index.failWrite(out);throw error;}
                    chosen=remote;
                    prefs.edit().putLong("sequence",chosen.sequence).commit();
                }
            }
        }
        GameRelease.check(chosen.sequence>=floor);
        release=chosen;
        offline=failed;
        ahead=newerLocal;
        installed=GameInstaller.inspect(c,chosen);
        android.content.pm.PackageInfo launcher=c.getPackageManager().getPackageInfo(c.getPackageName(),0);
        launcherVersion=launcher.versionName;
        selfUpdate=chosen.bootstrap!=null && chosen.bootstrapVersion>launcher.getLongVersionCode();
        ready=installed.current(chosen)&&chosen.resources.hash.equals(prefs.getString("ready",""));
    }

    boolean needsSetup(){return !installed.current(release);}
    String versionLabel() {
        String from=installed.revision>0?"r"+installed.revision:"待安装";
        return "启动器 "+launcherVersion+"  ·  游戏组件 "+from+
                (installed.needsUi(release)?" → r"+release.revision:"");
    }
    boolean loginOnly(){return !selfUpdate && !installed.full(release) && installed.needsUi(release);}
    boolean bundledUpdate(){return loginOnly() && seed.ui.hash.equals(release.ui.hash);}

    String status(boolean online) {
        if (preferBase() && bundledUpdate()) return "此设备优先使用本机基础包更新。无需重新下载或导入游戏。";
        if (bundledUpdate()) return "登录组件已随启动器提供。请确认安装，无需重新导入游戏。";
        if (offline) return ready ? "暂时无法检查更新，已安装的游戏仍可打开。" :
                "更新源暂时不可用。可继续导入本地包。";
        if (ahead) return "本机版本较新，已保留当前版本。";
        if (!online) return "已加载本机清单。";
        if (selfUpdate) return "有新版启动器。";
        return ready ? "当前已是最新版本。" : "已核对区服签名清单。";
    }
    boolean canReuseBase() {
        return loginOnly() && installed.version==release.version && installed.apk!=null
                && installed.apk.length()==release.base.length;
    }
    boolean preferBase() {
        return LoginUpdate.preferBase(canReuseBase(),android.os.Build.VERSION.SDK_INT,android.os.Build.MANUFACTURER);
    }
    String localBaseNotice() {
        return LoginUpdate.notice(c.getFilesDir().getUsableSpace(),installed.installedBytes,
                release.base.length+release.ui.length,preferBase());
    }

    void install(Uri source, boolean reuseBase, Transfer.Progress progress)throws Exception {
        if(reuseBase && !canReuseBase()) throw new IOException("请先检查游戏版本和登录组件。");
        if(selfUpdate && source==null){
            service.fetch(release.bootstrap,GameInstaller.file(c,release.bootstrap),
                    new File(c.getApplicationInfo().sourceDir),progress);
            GameInstaller.commit(c,release,installed,null,GameInstaller.Mode.LAUNCHER,null);
            return;
        }
        if(!needsSetup())return;
        File login=null;
        if(!seed.ui.hash.equals(release.ui.hash)) {
            login=GameInstaller.file(c,release.ui);
            service.fetch(release.ui,login,null,progress);
        }
        if(installed.full(release)&&source==null)
            service.fetch(release.base,GameInstaller.file(c,release.base),installed.apk,progress);
        GameInstaller.commit(c,release,installed,source,
                reuseBase?GameInstaller.Mode.LOCAL_BASE:GameInstaller.Mode.GAME,login);
    }

    void fetchResources(Transfer.Progress progress) throws Exception {
        String name=prefs.getString("archive","");
        File old=name.matches("[0-9a-f]{64}")&&!name.equals(release.resources.hash)
                ?new File(c.getNoBackupFilesDir(),name):null;
        service.fetch(release.resources,GameInstaller.file(c,release.resources),old,progress);
    }

    Intent game() {
        return new Intent().setClassName(GameRelease.GAME,"org.ofsf.launcher.MainActivity");
    }
    Intent prepare(Uri source,boolean probe) {
        Intent req=game().setAction("org.ofsf.action.PREPARE_CONTENT_V1");
        if(!probe) {
            if(source!=null) req.putExtra("regions",release.resources.regions);
            else {
                prefs.edit().putString("grant",release.resources.hash).apply();
                source=Uri.parse("content://org.ofsf.launcher.delivery/"+release.resources.hash);
            }
            req.setData(source).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        }
        return req;
    }
    void completed() {
        String recent=release.resources.hash;
        String old=prefs.getString("archive","");
        boolean retain=prefs.getBoolean("keep",false) && GameInstaller.file(c,release.resources).length()==release.resources.length;
        if(!retain) GameInstaller.file(c,release.resources).delete();
        if(!old.equals(recent) && old.matches("[0-9a-f]{64}")) new File(c.getNoBackupFilesDir(),old).delete();
        GameInstaller.file(c,release.base).delete();
        GameInstaller.file(c,release.ui).delete();
        if(release.bootstrap!=null) GameInstaller.file(c,release.bootstrap).delete();
        prefs.edit().putString("ready",recent).putString("archive",retain?recent:"").remove("grant").apply();
    }
}
