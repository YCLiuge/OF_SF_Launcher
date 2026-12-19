package org.ofsf.launcher;

import android.app.PendingIntent;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.Build;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.UUID;
import java.util.zip.ZipFile;

final class GameInstaller {
    static final class Installed {
        File apk;
        String id="";
        long version;
        long installedBytes;
        int revision;
        boolean full(GameRelease r) {return !r.id.equals(id);}
        boolean needsUi(GameRelease r) {return revision<r.revision;}
        boolean current(GameRelease r) {return !full(r) && !needsUi(r);}
    }

    static Installed inspect(Context c,GameRelease r) throws Exception {
        Installed result=new Installed();
        PackageManager pm=c.getPackageManager();
        PackageInfo info;
        try {info=pm.getPackageInfo(GameRelease.GAME,0);}
        catch(PackageManager.NameNotFoundException absent){return result;}
        if(pm.checkSignatures(c.getPackageName(),GameRelease.GAME)!=PackageManager.SIGNATURE_MATCH)
            throw new IOException("已安装的开放空间签名不同。请先核对来源，保留现有应用和存档。");
        result.version=info.getLongVersionCode();
        result.apk=new File(info.applicationInfo.sourceDir);
        result.installedBytes=result.apk.length();
        if(info.applicationInfo.splitSourceDirs!=null)
            for(String path:info.applicationInfo.splitSourceDirs)
                result.installedBytes+=new File(path).length();
        if(result.version>r.version) throw new IOException("本机游戏版本较新，请更新启动器或检查下载源。");
        try(ZipFile base=new ZipFile(result.apk)) {
            result.id=read(base,"assets/ofsf/release.id");
        }
        if(info.splitNames!=null) {
            for(int i=0;i<info.splitNames.length;i++) if("ofsflauncher".equals(info.splitNames[i])) {
                try(ZipFile ui=new ZipFile(info.applicationInfo.splitSourceDirs[i])) {
                    result.revision=Integer.parseInt(read(ui,"assets/ofsf-launcher/revision.txt"));
                }
            }
        }
        if(result.revision>r.revision && result.full(r)) throw new IOException("请先获取更新的游戏清单，避免回退。");
        return result;
    }

    private static String read(ZipFile zip,String name)throws IOException {
        java.util.zip.ZipEntry e=zip.getEntry(name);
        if(e==null || e.getSize()>160) return "";
        return new String(Distribution.small(zip.getInputStream(e)),StandardCharsets.US_ASCII).trim();
    }

    static File file(Context c,GameRelease.Item item) {return new File(c.getNoBackupFilesDir(),item.hash);}

    static InputStream local(Context c,Uri uri,long[] ranges)throws IOException {
        InputStream in=c.getContentResolver().openInputStream(uri);
        if(in==null) throw new IOException("文件无法打开，请重新选择。");
        try{return new GameArchive(in,ranges);}
        catch(IOException e){in.close();throw e;}
    }

    private static void write(PackageInstaller.Session s,String name,InputStream input,GameRelease.Item item) throws Exception {
        MessageDigest digest=MessageDigest.getInstance("SHA-256");
        try(InputStream in=input;OutputStream out=s.openWrite(name,0,item.length)) {
            Transfer.consume(in,item.length,out,digest);
            s.fsync(out);
        }
        if(!item.hash.equals(Transfer.hex(digest.digest()))) throw new IOException("安装文件校验失败，请使用与本版对应的完整游戏包。");
    }

    enum Mode { LAUNCHER, GAME, LOCAL_BASE }

    static void commit(Context c,GameRelease r,Installed old,Uri local,Mode mode,File login) throws Exception {
        boolean self=mode==Mode.LAUNCHER;
        boolean reuse=mode==Mode.LOCAL_BASE;
        if(reuse) {
            old=inspect(c,r);
            if(local!=null || old.version!=r.version || old.full(r) || !old.needsUi(r) || old.apk==null
                    || old.apk.length()!=r.base.length)
                throw new IOException("游戏版本已变化，请点「检查更新」后重试。");
        }
        String pkg=self?c.getPackageName():GameRelease.GAME;
        boolean full=self||old.full(r);
        PackageInstaller pi=c.getPackageManager().getPackageInstaller();
        for(PackageInstaller.SessionInfo stale:pi.getMySessions()) {
            if(pkg.equals(stale.getAppPackageName()) && !stale.isSealed() && !stale.isActive()) {
                try{pi.abandonSession(stale.getSessionId());}catch(RuntimeException ignored){}
            }
        }
        PackageInstaller.SessionParams p=new PackageInstaller.SessionParams(full?
                PackageInstaller.SessionParams.MODE_FULL_INSTALL:PackageInstaller.SessionParams.MODE_INHERIT_EXISTING);
        p.setAppPackageName(pkg);
        // A compatibility retry re-stages the verified base, keeping the other splits.
        p.setSize(self?r.bootstrap.length:r.ui.length+((full||reuse)?r.base.length:0));
        if(Build.VERSION.SDK_INT>=31) p.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
        int id=pi.createSession(p);
        boolean sent=false;
        try(PackageInstaller.Session s=pi.openSession(id)) {
            if(self) write(s,"base.apk",new FileInputStream(file(c,r.bootstrap)),r.bootstrap);
            else {
                if(reuse) write(s,"base.apk",new FileInputStream(old.apk),r.base);
                else if(full) write(s,"base.apk",local!=null?local(c,local,r.base.regions):
                        new FileInputStream(file(c,r.base)),r.base);
                write(s,"ofsflauncher.apk",login!=null?new FileInputStream(login):c.getAssets().open("login.apk"),r.ui);
            }
            String nonce=UUID.randomUUID().toString();
            Intent callback=new Intent(c,InstallResult.class).setData(Uri.parse("ofsf-install://result/"+nonce));
            PendingIntent receipt=PendingIntent.getBroadcast(c,id,callback,PendingIntent.FLAG_CANCEL_CURRENT|
                    (Build.VERSION.SDK_INT>=31?PendingIntent.FLAG_MUTABLE:0));
            Transfer.interrupted();
            InstallResult.begin(c,nonce,id,mode,full);
            s.commit(receipt.getIntentSender());
            sent=true;
        } finally {
            if(!sent) {
                InstallResult.clear(c,id);
                try{pi.abandonSession(id);}catch(RuntimeException ignored){}
            }
        }
    }
    private GameInstaller(){}
}
