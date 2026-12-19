package org.ofsf.launcher;

import android.app.Activity;
import android.content.res.ColorStateList;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.*;
import android.widget.*;

final class DeliveryPanel {
    static final int BG=0xff101a22, PANEL=0xff1b2b36, FG=0xfff5fcff, MUTED=0xffbbccd4, MINT=0xff9deacb;
    private final Activity a;
    final TextView title,detail,status,version;
    final Button online,local,play,check,pause,repair,endSession;
    final ProgressBar bar;
    final CheckBox keep;

    DeliveryPanel(Activity activity) {
        a=activity;
        a.getWindow().setDecorFitsSystemWindows(false);
        ScrollView scroll=new ScrollView(a);
        scroll.setBackgroundColor(BG);
        scroll.setFillViewport(true);
        scroll.setOnApplyWindowInsetsListener((v,w)->{
            Insets p=w.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            v.setPadding(p.left,p.top,p.right,p.bottom);
            return w;
        });
        FrameLayout frame=new FrameLayout(a);
        scroll.addView(frame);
        LinearLayout page=column();
        page.setPadding(dp(22),dp(28),dp(22),dp(24));
        frame.addView(page,new FrameLayout.LayoutParams(Math.min(dp(516),a.getResources().getDisplayMetrics().widthPixels),-2,Gravity.CENTER));
        LinearLayout heading=new LinearLayout(a);
        heading.setGravity(Gravity.CENTER_VERTICAL);
        ImageView logo=new ImageView(a);
        logo.setImageDrawable(a.getApplicationInfo().loadIcon(a.getPackageManager()));
        heading.addView(logo,dp(45),dp(45));
        TextView name=text("  开放空间",23,FG,true);
        heading.addView(name,new LinearLayout.LayoutParams(0,-2,1));
        check=button("检查更新",false);
        heading.addView(check,new LinearLayout.LayoutParams(-2,dp(44)));
        add(page,heading,0);
        LinearLayout card=column();
        card.setPadding(dp(20),dp(19),dp(20),dp(19));
        card.setBackground(round(PANEL,20));
        version=text("游戏管理",13,MINT,true); add(card,version,0);
        title=text("准备开放空间",23,FG,true);add(card,title,8);
        detail=text("已有游戏整包可从本地导入。",14,MUTED,false);add(card,detail,6);
        bar=new ProgressBar(a,null,android.R.attr.progressBarStyleHorizontal);
        bar.setMax(1000);
        bar.setProgressTintList(ColorStateList.valueOf(MINT));
        add(card,bar,14);
        status=text("正在检查本机版本…",14,FG,false);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        add(card,status,8);
        add(page,card,22);
        play=button("打开游戏",true);add(page,play,18);
        online=button("从服务器下载",true);add(page,online,14);
        repair=button("改用本机基础包更新",false);add(page,repair,10);
        local=button("从本地导入游戏包",false);add(page,local,10);
        pause=button("暂停",false);add(page,pause,12);
        endSession=button("结束本次安装",false);add(page,endSession,12);
        keep=new CheckBox(a);
        keep.setText("保留资源包，用于下次增量更新");
        keep.setTextSize(14);
        keep.setTextColor(MUTED);
        keep.setButtonTintList(ColorStateList.valueOf(MINT));
        add(page,keep,14);
        add(page,text("支持完整 .apks 和内含它的 ZIP。安装时由系统确认，游戏资源单独导入。建议使用 Wi-Fi，首次准备请预留 25 GB。",13,MUTED,false),5);
        a.setContentView(scroll);
        visibility(true,false,false,false);
    }
    void visibility(boolean busy,boolean cancel,boolean ready,boolean update) {
        bar.setVisibility(busy?View.VISIBLE:View.GONE);
        bar.setIndeterminate(busy);
        pause.setVisibility(cancel?View.VISIBLE:View.GONE);
        repair.setVisibility(View.GONE);
        endSession.setVisibility(View.GONE);
        check.setEnabled(!busy);
        keep.setEnabled(!busy);
        play.setVisibility(ready&&!busy?View.VISIBLE:View.GONE);
        online.setVisibility(!busy&&(!ready||update)?View.VISIBLE:View.GONE);
        local.setVisibility(!busy?View.VISIBLE:View.GONE);
        local.setText(ready?"从本地重新导入":"从本地导入游戏包");
    }
    private TextView text(String value,int size,int color,boolean bold){
        TextView t=new TextView(a);t.setText(value);t.setTextSize(size);t.setTextColor(color);
        t.setLineSpacing(dp(2),1);if(bold)t.setTypeface(Typeface.DEFAULT_BOLD);return t;
    }
    private LinearLayout column(){LinearLayout l=new LinearLayout(a);l.setOrientation(LinearLayout.VERTICAL);return l;}
    private void add(LinearLayout l,View v,int space){
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,v instanceof Button?dp(50):-2);
        p.topMargin=dp(space);l.addView(v,p);
    }
    private Button button(String label,boolean primary){
        Button b=new Button(a); b.setAllCaps(false);b.setText(label); b.setTextSize(primary?17:15);
        b.setTypeface(Typeface.DEFAULT_BOLD);b.setTextColor(primary?BG:FG);
        b.setBackground(new android.graphics.drawable.RippleDrawable(ColorStateList.valueOf(0x354fb998),
                round(primary?MINT:0xff253b48,14),null));
        b.setPadding(dp(14),0,dp(14),0);
        return b;
    }
    private GradientDrawable round(int color,int radius){GradientDrawable g=new GradientDrawable();g.setCornerRadius(dp(radius));g.setColor(color);return g;}
    private int dp(int n){return Math.round(n*a.getResources().getDisplayMetrics().density);}
}
