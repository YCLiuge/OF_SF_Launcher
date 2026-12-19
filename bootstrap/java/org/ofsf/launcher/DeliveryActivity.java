package org.ofsf.launcher;

import android.app.*;
import android.content.*;
import android.content.pm.PackageInstaller;
import android.net.ConnectivityManager;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.view.WindowManager;
import java.io.*;
import java.lang.ref.WeakReference;
import java.util.*;
import java.util.concurrent.*;

public final class DeliveryActivity extends Activity {
    private static final int PICK=1, PROBE=2, IMPORT=3, TRUST=4, CHECK_EXISTING=5,
            TRUST_REPAIR=6, CHECK_AFTER_UPDATE=7;
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private DeliveryPlan plan;
    private DeliveryPanel ui;
    private SharedPreferences prefs;
    private Uri file;
    private Future<?> job;
    private volatile long last;
    private int generation;
    private boolean checking, resumed, waiting, acceptedMeteredResources;
    private Runnable deferred;

    private interface Work { Runnable run() throws Exception; }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        prefs=InstallResult.prefs(this);
        ui=new DeliveryPanel(this);
        ui.keep.setChecked(prefs.getBoolean("keep",false));
        ui.keep.setOnCheckedChangeListener((v,yes)->{
            prefs.edit().putBoolean("keep",yes).apply();
            if(!yes) {
                String key=prefs.getString("archive","");
                if(key.matches("[0-9a-f]{64}")) new File(getNoBackupFilesDir(),key).delete();
                prefs.edit().remove("archive").apply();
            }
        });
        ui.online.setOnClickListener(v->online());
        ui.repair.setOnClickListener(v->confirmLocalBase());
        ui.endSession.setOnClickListener(v->confirmEndSession());
        ui.check.setOnClickListener(v->{
            if(prefs.contains("session"))checkPending.run();
            else refresh(true,false);
        });
        ui.pause.setOnClickListener(v->pauseJob());
        ui.play.setOnClickListener(v->openGame());
        ui.local.setOnClickListener(v->{
            try { startActivityForResult(new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*"),PICK); }
            catch(ActivityNotFoundException e){idle("本机没有可用的文件选择器。");}
        });
        if(!Arrays.asList(Build.SUPPORTED_ABIS).contains("arm64-v8a")) {
            ui.status.setText("当前游戏需要 ARM64 设备。");
            ui.check.setEnabled(false); return;
        }
        restoreSource();
        if(!installResult()) {
            if(prefs.contains("note"))restoreInstallPage(prefs.getString("note",""),prefs.getBoolean("repair",false));
            else refresh(false,false);
        }
    }

    private void restoreSource(){
        String path=prefs.getString("source","");
        file=path.isEmpty()?null:Uri.parse(path);
    }

    private void source(Uri uri) {
        if(file!=null && !file.equals(uri)) try{
            getContentResolver().releasePersistableUriPermission(file,Intent.FLAG_GRANT_READ_URI_PERMISSION);
        }catch(SecurityException ignored){}
        file=uri;
        prefs.edit().putString("source",uri==null?"":uri.toString()).apply();
    }

    @Override protected void onResume(){
        super.onResume();
        resumed=true;
        InstallResult.visible=new WeakReference<>(this);
        if(!installResult() && deferred!=null){Runnable run=deferred;deferred=null;run.run();}
    }
    @Override protected void onPause(){
        resumed=false;
        if(InstallResult.visible.get()==this) InstallResult.visible.clear();
        ui.status.removeCallbacks(checkPending);
        super.onPause();
    }
    @Override protected void onDestroy(){
        ++generation;
        io.shutdownNow();
        super.onDestroy();
    }

    private void run(String text,boolean cancel,Work work) {
        int current=++generation;
        waiting=true;
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        ui.visibility(true,cancel,false,false);
        ui.status.setText(text);
        job=io.submit(()->{
            Runnable next;
            try {next=work.run();}
            catch(Exception e){
                String message=e instanceof IOException && e.getMessage()!=null && e.getMessage().matches(".*[一-龥].*")
                        ? e.getMessage() : "操作未完成，请检查存储空间、文件权限和网络后重试。";
                next=()->idle(message);
            }
            Runnable action=next;
            runOnUiThread(()->{
                if(current!=generation||isDestroyed())return;
                waiting=false;
                if(resumed) action.run();else deferred=action;
            });
        });
    }

    private void pauseJob() {
        ++generation;
        if(job!=null)job.cancel(true);
        deferred=null;
        idle("已暂停。继续下载时会复用已校验的数据。");
    }

    private void idle(String message){
        waiting=false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        boolean ready=plan!=null&&plan.ready;
        boolean update=plan!=null&&plan.selfUpdate;
        ui.visibility(false,false,ready,update);
        ui.status.setText(message);
        ui.online.setEnabled(plan!=null);
        ui.local.setEnabled(plan!=null);
        if(plan==null) return;
        ui.version.setText(plan.versionLabel());
        ui.keep.setText("保留下载的资源包，供下次增量更新（约 9.56 GB）");
        ui.title.setText(ready?"游戏已就绪":plan.installed.apk==null?"获取游戏":"更新与准备");
        ui.detail.setText(ready?"普通模式与 Mod 模式均可在游戏登录页切换。":
                plan.installed.apk!=null?"优先复用本机的游戏与资源。更新时保留存档。":"本体约 2.14 GB，资源约 9.56 GB。可暂停下载，稍后继续。");
        ui.online.setText(update?"更新启动器":plan.loginOnly()?"更新登录组件":
                plan.installed.apk==null?"从服务器下载":"从服务器更新 / 继续准备");
    }

    private void refresh(boolean online,boolean proceed) {
        run(online?"正在检查区服版本…":"正在核对本机组件…",online,()->{
            DeliveryPlan result=new DeliveryPlan(getApplicationContext(),online);
            return ()->{
                plan=result;
                if(proceed) {
                    boolean full=prefs.getBoolean("game_install",false);
                    boolean component=prefs.getBoolean("component_update",false);
                    prefs.edit().remove("component_update").remove("game_install").apply();
                    // A launcher-only update never implies consent to download the game.
                    if(!component && !full) {
                        if(!plan.needsSetup() && !plan.ready) handoff(CHECK_EXISTING);
                        else idle(plan.bundledUpdate()?"启动器已更新。请继续更新登录组件。":"启动器已更新。");
                    } else if(plan.needsSetup())idle("安装尚未完成，请重新确认。");
                    else handoff(component ? CHECK_AFTER_UPDATE : PROBE);
                    return;
                }
                if(!online && !checking && !plan.needsSetup() && !plan.ready) {
                    handoff(CHECK_EXISTING);
                    return;
                }
                idle(plan.status(online));
                if(!online && !checking){checking=true;refresh(true,false);}
            };
        });
    }

    private void online() {
        source(null);
        acceptedMeteredResources=false;
        if(plan.bundledUpdate()) {allowInstall();return;}
        Runnable begin=()->{
            if(plan.offline && plan.needsSetup() && file==null){refresh(true,false);return;}
            if(plan.selfUpdate||plan.needsSetup()) allowInstall();else probe();
        };
        if(metered()) {
            new AlertDialog.Builder(this).setTitle("当前网络按流量计费")
                .setMessage(plan.selfUpdate?"将下载小型启动器更新。继续使用当前网络？":
                        plan.loginOnly()?"只下载登录组件。继续使用当前网络？":
                        "完整下载最多约 11.7 GB。继续使用当前网络？")
                .setPositiveButton("继续",(d,w)->{
                    acceptedMeteredResources=!plan.selfUpdate && !plan.loginOnly();
                    begin.run();
                }).setNegativeButton("取消",null).show();
        } else begin.run();
    }

    private boolean metered() {
        ConnectivityManager network=getSystemService(ConnectivityManager.class);
        return network!=null && network.isActiveNetworkMetered();
    }

    private void downloadMissingResources() {
        if (!acceptedMeteredResources && metered()) {
            idle("未找到完整游戏资源。可选择本地包，或连接无线网络后继续。");
            return;
        }
        acceptedMeteredResources=false;
        run("正在检查资源下载进度…",true,()->{
            plan.fetchResources(this::progress);
            return ()->handoff(IMPORT);
        });
    }

    private void confirmLocalBase() {
        if(plan==null || !plan.canReuseBase()) { refresh(false,false);return; }
        new AlertDialog.Builder(this).setTitle("使用已安装的游戏本体")
                .setMessage(plan.localBaseNotice())
                .setPositiveButton("继续更新",(d,w)->allowInstall(true))
                .setNeutralButton("仅更新小分包",(d,w)->allowInstall(false))
                .setNegativeButton("取消",null).show();
    }

    private void allowInstall() {
        if(plan.preferBase()) confirmLocalBase();
        else allowInstall(false);
    }
    private void allowInstall(boolean reuseBase) {
        if(installResult())return;
        if(!getPackageManager().canRequestPackageInstalls()){
            try {startActivityForResult(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.fromParts("package",getPackageName(),null)),reuseBase?TRUST_REPAIR:TRUST);}
            catch(RuntimeException e){idle("请在系统设置中允许「开放空间启动器」安装应用。");}
            return;
        }
        DeliveryPlan action=plan;
        Uri input=reuseBase?null:file;
        run(reuseBase?"正在校验本机基础包…":input==null?"正在准备游戏组件…":"正在校验并导入本体…",true,()->{
            action.install(input,reuseBase,this::progress);
            return ()->{
                if(!prefs.contains("session"))return;
                waitForInstaller();
            };
        });
    }

    // An OEM installer may interrupt the activity or terminate our process.
    // Never relaunch a confirmation or start a second install on a timer.
    private final Runnable checkPending=()->{
        if(!resumed || !prefs.contains("session"))return;
        int id=prefs.getInt("session",-1);
        try {
            if(!InstallResult.pending(this,id)) {
                InstallResult.clear(this,id);
                restoreInstallPage(null,false);
                return;
            }
        } catch(RuntimeException ignored) { /* Wait for the system if session state is unknown. */ }
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        ui.visibility(true,false,false,false);
        ui.status.setText("系统仍在处理安装。请先查看系统提示，若一直没有进展，可结束本次安装再试。");
        ui.check.setEnabled(true);
        ui.endSession.setVisibility(android.view.View.VISIBLE);
    };

    private void confirmEndSession() {
        int id=prefs.getInt("session",-1);
        if(id<0)return;
        new AlertDialog.Builder(this).setTitle("结束本次安装？")
                .setMessage("只结束当前安装请求，保留已安装的应用、存档和下载进度。")
                .setPositiveButton("结束安装",(d,w)->{
                    if(prefs.getInt("session",-1)!=id)return;
                    if(InstallResult.abandon(this,id))restoreInstallPage(null,false);
                    else waitForInstaller();
                }).setNegativeButton("继续等待",null).show();
    }

    private void waitForInstaller() {
        ui.visibility(true,false,false,false);
        ui.status.setText("请在系统窗口确认安装。安装完成后返回启动器。");
        ui.status.removeCallbacks(checkPending);
        if(resumed) ui.status.postDelayed(checkPending,8000);
    }

    private void restoreInstallPage(String message,boolean repair) {
        // Load the local plan even after process recreation. An automatic
        // network refresh must not replace the installer's diagnosis.
        run("正在核对本机安装结果…",false,()->{
            DeliveryPlan current=new DeliveryPlan(getApplicationContext(),false);
            return ()->{
                plan=current;
                prefs.edit().remove("note").remove("repair").apply();
                if(message==null) {
                    idle(current.needsSetup()||current.selfUpdate
                            ?"上次安装没有完成。请检查更新，确认版本后重试。"
                            :"本机组件已更新。可继续准备资源或打开游戏。");
                    return;
                }
                boolean alternate=repair && current.canReuseBase() && !current.preferBase();
                idle(alternate?message+" 若系统提示解析失败，可改用本机基础包更新。":message);
                if(alternate) ui.repair.setVisibility(android.view.View.VISIBLE);
            };
        });
    }

    boolean installResult() {
        if(InstallResult.confirmation!=null) {
            if(resumed) {
                Intent confirm=InstallResult.confirmation;
                InstallResult.confirmation=null;
                try{startActivity(confirm);}catch(RuntimeException e){
                    int id=prefs.getInt("session",-1);
                    if(InstallResult.abandon(this,id))
                        restoreInstallPage("系统未打开安装确认。请回到前台，点更新后在系统窗口确认。",false);
                    else waitForInstaller();
                }
            }
            return true;
        }
        if(!prefs.contains("result")){
            if(!prefs.contains("session"))return false;
            waitForInstaller();
            return true;
        }
        ui.status.removeCallbacks(checkPending);
        deferred=null;
        int status=prefs.getInt("result",PackageInstaller.STATUS_FAILURE);
        String note=prefs.getString("note","系统未完成安装，请重试。");
        boolean repair=prefs.getBoolean("repair",false);
        prefs.edit().remove("result").apply();
        if(status==PackageInstaller.STATUS_SUCCESS)refresh(false,true);
        else restoreInstallPage(note,repair);
        return true;
    }

    private void progress(long done,long length) {
        long now=SystemClock.elapsedRealtime();
        if(done<length && now-last<300)return;
        last=now;
        runOnUiThread(()->{
            if(!waiting||isDestroyed())return;
            ui.bar.setIndeterminate(false);ui.bar.setProgress((int)(done*1000/length));
            ui.status.setText(String.format(Locale.ROOT,"正在准备  %.1f%%    %.2f / %.2f GB",done*100.0/length,done/1e9,length/1e9));
        });
    }

    private void openGame(){
        try {
            startActivity(plan.game().setAction(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED));
        } catch(RuntimeException e){idle("无法打开游戏，请重新检查。");}
    }

    private void probe() {handoff(PROBE);}
    private void handoff(int request){
        boolean probe=request!=IMPORT;
        try {
            ui.visibility(true,false,false,false);
            ui.status.setText(probe?"检查已有资源…":"正在交给游戏导入…");
            startActivityForResult(plan.prepare(probe?null:file,probe),request);
        } catch(RuntimeException e){idle("无法交给游戏，请重新选择本地文件或检查版本。");}
    }

    @Override protected void onActivityResult(int code,int result,Intent data){
        super.onActivityResult(code,result,data);
        if(plan==null) {
            // Some package installers recreate the activity while settings or the picker is open.
            run("正在恢复安装进度…",false,()->{
                DeliveryPlan restored=new DeliveryPlan(getApplicationContext(),false);
                return ()->{
                    plan=restored;
                    idle("已恢复本机安装进度。");
                    handleResult(code,result,data);
                };
            });
            return;
        }
        handleResult(code,result,data);
    }

    private void handleResult(int code,int result,Intent data) {
        if(code==TRUST || code==TRUST_REPAIR){
            if(getPackageManager().canRequestPackageInstalls())allowInstall(code==TRUST_REPAIR);
            else idle("未授权安装。可以返回后重新操作。");
        } else if(code==PICK && result==RESULT_OK && data!=null && data.getData()!=null) {
            Uri uri=data.getData();
            if(!"content".equals(uri.getScheme())){idle("请通过系统文件选择器导入。");return;}
            try {getContentResolver().takePersistableUriPermission(uri,Intent.FLAG_GRANT_READ_URI_PERMISSION);}
            catch(SecurityException ignored){}
            source(uri);
            if(plan.needsSetup()) allowInstall();
            else handoff(IMPORT);
        } else if(code==CHECK_EXISTING) {
            if(result==RESULT_OK) plan.completed();
            else prefs.edit().remove("ready").apply();
            checking=true;
            refresh(true,false);
        } else if(code==PROBE || code==IMPORT || code==CHECK_AFTER_UPDATE) {
            prefs.edit().remove("grant").apply();
            if(result==RESULT_OK){
                plan.completed();source(null);
                run("正在完成准备…",false,()->{
                    DeliveryPlan ready=new DeliveryPlan(getApplicationContext(),false);
                    return ()->{plan=ready;idle("已完成。首次启动请在游戏内点「准备游戏」。");};
                });
            } else if((code==PROBE || code==CHECK_AFTER_UPDATE) && result==RESULT_FIRST_USER) {
                prefs.edit().remove("ready").apply();
                if(file!=null) handoff(IMPORT);
                else if(code==CHECK_AFTER_UPDATE)
                    idle("登录组件已更新。还需准备游戏资源，请选择从服务器继续或从本地导入。");
                else downloadMissingResources();
            } else {
                String detail=data==null?null:data.getStringExtra("detail");
                idle(detail==null?"游戏未完成准备。可重新尝试。":detail);
            }
        }
    }
}
