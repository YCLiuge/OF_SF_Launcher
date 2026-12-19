package org.ofsf.launcher;

import android.content.*;
import android.content.pm.PackageInstaller;
import android.os.Build;
import java.lang.ref.WeakReference;

public final class InstallResult extends BroadcastReceiver {
    static WeakReference<DeliveryActivity> visible = new WeakReference<>(null);
    static Intent confirmation;
    static SharedPreferences prefs(Context c) {return c.getSharedPreferences("delivery",Context.MODE_PRIVATE);}
    static synchronized void begin(Context c, String nonce, int id, GameInstaller.Mode mode, boolean full) throws java.io.IOException {
        SharedPreferences p=prefs(c);
        if(p.contains("session") || p.contains("result"))
            throw new java.io.IOException("请先完成上一次系统安装。");
        if(!p.edit().remove("note").remove("repair").remove("verification")
                .putBoolean("component_update",!full)
                .putBoolean("game_install",full && mode==GameInstaller.Mode.GAME)
                .putString("nonce",nonce).putInt("session",id)
                .putBoolean("split_only",!full && mode==GameInstaller.Mode.GAME).commit())
            throw new java.io.IOException("无法保存安装进度。");
    }

    static synchronized void clear(Context c, int id) {
        SharedPreferences p=prefs(c);
        if(p.getInt("session",-1)==id) {
            confirmation=null;
            p.edit().remove("nonce").remove("session").remove("verification").remove("split_only")
                    .remove("component_update").remove("game_install").apply();
        }
    }

    static boolean pending(Context c, int id) {
        if(id<0 || prefs(c).getInt("session",-1)!=id)return false;
        PackageInstaller installer=c.getPackageManager().getPackageInstaller();
        for(PackageInstaller.SessionInfo info:installer.getMySessions())
            if(id==info.getSessionId())return true;
        return false;
    }

    static boolean abandon(Context c, int id) {
        try {
            if(pending(c,id)) c.getPackageManager().getPackageInstaller().abandonSession(id);
            clear(c,id);
            return true;
        } catch(RuntimeException e) {
            return false;
        }
    }

    @Override public void onReceive(Context c,Intent i) {
        SharedPreferences p=prefs(c);
        if (i.getData()==null || !p.getString("nonce","").equals(i.getData().getLastPathSegment())
                || i.getIntExtra(PackageInstaller.EXTRA_SESSION_ID,-1)!=p.getInt("session",-2)) return;
        int status=i.getIntExtra(PackageInstaller.EXTRA_STATUS,PackageInstaller.STATUS_FAILURE);
        int reason=i.getIntExtra(InstallIssue.VERIFICATION_REASON,
                p.getInt("verification",InstallIssue.NO_VERIFICATION_REASON));
        if(status==PackageInstaller.STATUS_PENDING_USER_ACTION) {
            confirmation=Build.VERSION.SDK_INT>=33?i.getParcelableExtra(Intent.EXTRA_INTENT,Intent.class)
                    :i.getParcelableExtra(Intent.EXTRA_INTENT);
            if(confirmation==null) status=PackageInstaller.STATUS_FAILURE;
            else p.edit().putInt("verification",reason).apply();
        }
        if(status!=PackageInstaller.STATUS_PENDING_USER_ACTION) {
            confirmation=null;
            SharedPreferences.Editor end=p.edit().remove("nonce").remove("session")
                    .remove("verification").remove("split_only").putInt("result",status);
            if(status!=PackageInstaller.STATUS_SUCCESS) {
                InstallIssue issue=InstallIssue.explain(status,reason,
                        i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
                boolean reused=p.getBoolean("component_update",false)&&!p.getBoolean("split_only",false);
                String note=reused && status==PackageInstaller.STATUS_FAILURE_STORAGE
                        ? "本机基础包更新空间不足。请腾出空间或改为仅更新小分包。原数据已保留。〔安装 6〕"
                        : issue.text;
                end.remove("component_update").remove("game_install").putString("note",note).putBoolean("repair",
                        issue.suggestBase && p.getBoolean("component_update",false));
            }
            end.apply();
        }
        DeliveryActivity activity=visible.get();
        if(activity!=null) activity.installResult();
    }
}
