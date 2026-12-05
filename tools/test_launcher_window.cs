using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Threading;
using System.Windows.Input;
using Forms=System.Windows.Forms;

class LauncherProbe {
    const BindingFlags P=BindingFlags.Instance|BindingFlags.NonPublic;
    static Window page;
    static FrameworkElement view;
    static Type type;
    static T UI<T>(string name) where T:FrameworkElement{return (T)view.FindName(name);}
    static void Click(string name){SynchronizationContext.SetSynchronizationContext(new DispatcherSynchronizationContext(Dispatcher.CurrentDispatcher));UI<Button>(name).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));}
    static void Assert(bool value,string label){if(!value)throw new Exception(label);}
    static void Pump(){
        var frame=new DispatcherFrame();
        Dispatcher.CurrentDispatcher.BeginInvoke(DispatcherPriority.Background,new Action(()=>frame.Continue=false));
        Dispatcher.PushFrame(frame);
        Forms.Application.DoEvents();Thread.Sleep(15);
    }
    static void Ready(){
        DateTime deadline=DateTime.UtcNow.AddSeconds(90);
        while((bool)type.GetField("busy",P).GetValue(page)){Pump();if(DateTime.UtcNow>deadline)throw new TimeoutException("window pending");}
        Pump();
    }
    static void NavigationKey(Key key){
        var args=new KeyEventArgs(Keyboard.PrimaryDevice,PresentationSource.FromVisual(page),Environment.TickCount,key){RoutedEvent=Keyboard.PreviewKeyDownEvent};
        page.RaiseEvent(args);Pump();Assert(args.Handled,"navigation key "+key);
    }
    static void VisibleAction(string name){
        var action=UI<Button>(name);var p=action.TranslatePoint(new Point(0,0),view);
        Assert(action.IsVisible&&action.ActualWidth>60&&p.X>=0&&p.Y>=0&&p.X+action.ActualWidth<=view.ActualWidth+1&&p.Y+action.ActualHeight<=view.ActualHeight+1,"action fits: "+name);
    }
    static T ProfileControl<T>(DependencyObject root,string name) where T:FrameworkElement{
        var match=root as T;
        if(match!=null && match.Name==name)return match;
        foreach(var child in LogicalTreeHelper.GetChildren(root).OfType<DependencyObject>()){
            var found=ProfileControl<T>(child,name);
            if(found!=null)return found;
        }
        return null;
    }
    static int profilesSeen;
    static DispatcherTimer FillFirstProfile(){
        var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(25)};
        timer.Tick+=delegate{
            var form=Application.Current.Windows.Cast<Window>().FirstOrDefault(w=>w.Title=="首次角色资料");
            if(form==null)return;
            timer.Stop();
            profilesSeen++;
            var name=ProfileControl<TextBox>(form,"ProfileName");
            var month=ProfileControl<ComboBox>(form,"ProfileMonth");
            var day=ProfileControl<ComboBox>(form,"ProfileDay");
            var save=ProfileControl<Button>(form,"SaveProfile");
            Assert(!String.IsNullOrWhiteSpace(name.Text)&&month.SelectedIndex==-1&&!save.IsEnabled,"first profile starts with suggested name, birthday unset");
            month.SelectedItem=1;day.SelectedItem=31;month.SelectedItem=2;
            Assert(day.Items.Count==29&&day.SelectedIndex==-1&&!save.IsEnabled,"shorter month clears invalid day");
            day.SelectedItem=29;Assert(save.IsEnabled,"February 29 available");
            save.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        };
        timer.Start();
        return timer;
    }
    static void HelpAndLayout(){
        double width=page.Width,height=page.Height;
        string endpoint=UI<ComboBox>("Endpoint").Text,source=UI<TextBox>("Source").Text;
        page.Width=360;page.Height=420;Pump();page.UpdateLayout();
        Assert(((Grid)view).ColumnDefinitions[0].ActualWidth==0,"compact layout");
        VisibleAction("Help");VisibleAction("Primary");
        var firstLoginTip=UI<TextBlock>("FirstLoginTip");
        var tipPosition=firstLoginTip.TranslatePoint(new Point(0,0),view);
        Assert(firstLoginTip.IsVisible&&firstLoginTip.Text.Contains("角色数据包")&&firstLoginTip.Text.Contains("短暂卡顿")&&
               tipPosition.Y>=0&&tipPosition.Y+firstLoginTip.ActualHeight<=view.ActualHeight+1,"first-login content notice fits");
        NavigationKey(Key.F1);VisibleAction("ReturnHelp");Assert(!UI<Button>("Primary").IsVisible&&!UI<Button>("Primary").IsDefault,"help cannot submit login");
        Assert(UI<Expander>("HelpAccount").IsExpanded,"account guide");
        NavigationKey(Key.Escape);Assert(UI<ComboBox>("Endpoint").Text==endpoint,"address retained");
        Click("RegisterTab");UI<TextBox>("Username").Text="temporary.help";UI<PasswordBox>("Secret").Password="temporary-only";UI<TextBox>("Nickname").Text="帮助测试";
        Click("Help");Click("ReturnHelp");Assert(UI<TextBox>("Nickname").IsVisible&&UI<TextBox>("Nickname").Text=="帮助测试"&&UI<PasswordBox>("Secret").Password=="temporary-only"&&UI<TextBox>("Username").Text=="temporary.help","registration survives help");
        Click("Options");UI<TextBox>("Source").Text="unfinished local folder";VisibleAction("AcceptSettings");
        NavigationKey(Key.F1);Assert(UI<Expander>("HelpGame").IsExpanded,"settings guide");Click("Help");
        Assert(UI<TextBox>("Source").Text=="unfinished local folder"&&UI<Button>("AcceptSettings").IsDefault,"settings draft retained");
        UI<TextBox>("Source").Text=source;Click("Options");Click("LoginTab");
        page.Width=width;page.Height=height;Pump();page.UpdateLayout();
        Assert(((Grid)view).ColumnDefinitions[0].ActualWidth>0&&UI<Button>("Primary").IsDefault,"wide layout and keyboard default restored");
        Console.WriteLine("PASS help on three forms, F1/Escape, preserved input, compact/wide layout and visible actions");
    }
    static string Status(){return UI<TextBlock>("Status").Text;}
    static void LaunchProgressStages(){
        var busyFlag=type.GetField("busy",P);
        var progress=type.GetMethod("ReportProgress",P);
        var setStage=type.GetMethod("SetLaunchState",P);
        var stageType=type.GetNestedType("LaunchState",BindingFlags.NonPublic);
        var title=UI<TextBlock>("LaunchProgressTitle");
        var time=UI<TextBlock>("LaunchProgressTime");
        var steps=UI<UniformGrid>("LaunchProgressSteps");
        type.GetMethod("Preview",P).Invoke(page,new object[]{"launch-progress"});
        busyFlag.SetValue(page,true);
        try{
            var labels=steps.Children.Cast<StackPanel>().Select(cell=>(TextBlock)cell.Children[1]).ToArray();
            Assert(steps.IsVisible&&labels.Length==5&&title.Text.Contains("准备环境"),"real startup stage and five progress segments visible");
            Assert(!UI<ProgressBar>("FeedbackProgress").IsVisible&&AutomationProperties.GetName(labels[0]).Contains("已完成")&&
                   AutomationProperties.GetName(labels[4]).Contains("待开始"),"stage segments replace the generic spinner and describe their state");
            progress.Invoke(page,new object[]{"launch:environment:正在复用 .NET 6.0 和 MelonLoader…"});
            Assert(Status().Contains("复用"),"worker progress carries actual preparation detail");
            string initial=time.Text;
            DateTime deadline=DateTime.UtcNow.AddSeconds(3);
            while(time.Text==initial&&DateTime.UtcNow<deadline)Pump();
            Assert(time.Text!=initial,"elapsed time updates while the stage runs");
            progress.Invoke(page,new object[]{"launch:account:请填写图片验证码。"});
            progress.Invoke(page,new object[]{"launch:environment:过时的环境消息"});
            setStage.Invoke(page,new[]{Enum.Parse(stageType,"Waiting")});
            Assert(title.Text.Contains("等待操作")&&title.Text.Contains("验证账号")&&Status().Contains("验证码")&&
                   !((DispatcherTimer)type.GetField("launchProgressTimer",P).GetValue(page)).IsEnabled,
                   "waiting for input pauses time and a stale event cannot regress progress");
            progress.Invoke(page,new object[]{"launch:resources:正在核对区服资源…"});
            setStage.Invoke(page,new[]{Enum.Parse(stageType,"Failed")});
            type.GetMethod("Status",P).Invoke(page,new object[]{"区服连接超时，请重试。",true});
            Assert(title.Text.Contains("同步区服未完成")&&Status().Contains("超时")&&AutomationProperties.GetName(labels[4]).Contains("待开始"),
                   "failure retains the failing stage and actionable diagnostic");
        }finally{
            busyFlag.SetValue(page,false);
            type.GetMethod("Status",P).Invoke(page,new object[]{"",false});
        }
        Assert(!steps.IsVisible,"later unrelated status clears prior progress");
        Console.WriteLine("PASS WPF launch-stage details, stage timing, manual pause, and failure retention");
    }
    static Dictionary<string,object> Line(string address,int port,int? latency){
        return new Dictionary<string,object>{{"publicTls",address},{"port",port},{"latencyMs",latency},
            {"status",latency.HasValue?"online":"unavailable"}};
    }
    static void RealmLineSelection(){
        Assert(!UI<DockPanel>("RealmLines").IsVisible,"old server has no line picker");
        var endpoint=UI<ComboBox>("Endpoint");
        string seed=endpoint.Text;
        var address=new Uri(seed);
        int fast=address.Port==28443?28444:28443;
        int offline=address.Port==38443?38444:38443;
        string selected="https://line.example.invalid:"+fast;
        var lines=new object[]{Line(seed,address.Port,120),Line(selected,fast,23),
            Line("https://"+address.Host+":"+offline,offline,null),Line("https://example.invalid:28443",28443,1)};
        var proof=new Dictionary<string,object>{{"ports",new int[0]},{"endpoints",new[]{selected,"https://"+address.Host+":"+offline}},
            {"realmId",new String('1',32)},{"leaf",new String('a',64)}};
        var result=new Dictionary<string,object>{{"lineProof",proof},{"lines",lines}};
        type.GetField("probedEndpoint",P).SetValue(page,seed);
        type.GetMethod("ApplyRealmLines",P).Invoke(page,new object[]{result});
        var picker=UI<ComboBox>("RealmLinePicker");
        Assert(UI<DockPanel>("RealmLines").IsVisible&&picker.Items.Count==3&&picker.SelectedIndex==1,"lines listed without switching the current entry");
        Assert(((ComboBoxItem)picker.Items[0]).Content.ToString().Contains("23 ms")&&
               ((ComboBoxItem)picker.Items[0]).Content.ToString().Contains("最低延迟")&&
               !((ComboBoxItem)picker.Items[2]).IsEnabled,"fastest line first, unavailable line disabled");
        UI<TextBox>("Username").Text="typed-line-account";
        UI<PasswordBox>("Secret").Password="typed-only-test-password";
        Click("FastestRealmLine");
        Assert(endpoint.Text==selected&&UI<TextBox>("Username").Text=="typed-line-account"&&
               UI<PasswordBox>("Secret").Password=="typed-only-test-password", "explicitly choosing a line keeps the typed account");
        Assert(Object.ReferenceEquals(type.GetField("expectedRealmLine",P).GetValue(page),proof),
               "selected line requires fresh verification of its advertised group");
        type.GetField("probedEndpoint",P).SetValue(page,selected);
        result["lineProof"]=new Dictionary<string,object>(proof){{"unexpected",true}};
        ((Dictionary<string,object>)result["lineProof"])["realmId"]=new String('2',32);
        type.GetMethod("ApplyRealmLines",P).Invoke(page,new object[]{result});
        Assert(Object.ReferenceEquals(type.GetField("expectedRealmLine",P).GetValue(page),proof),"refresh cannot change selected realm identity");
        var changedRoutes=new Dictionary<string,object>(proof);
        changedRoutes["endpoints"]=new[]{seed,selected};
        result["lineProof"]=changedRoutes;
        type.GetMethod("ApplyRealmLines",P).Invoke(page,new object[]{result});
        Assert(picker.Items.Count==2&&Object.ReferenceEquals(type.GetField("expectedRealmLine",P).GetValue(page),changedRoutes),
               "refresh accepts updated endpoints from the same realm certificate");
        type.GetMethod("MarkRealmLineUnavailable",P).Invoke(page,new object[]{selected});
        Assert(endpoint.Text==selected&&((ComboBoxItem)picker.Items[0]).Content.ToString().Contains("120 ms")&&
               !((ComboBoxItem)picker.SelectedItem).IsEnabled,"refresh disables a lost line without switching the current entry");
        Click("FastestRealmLine");
        Assert(endpoint.Text==seed,"fastest can return to the available seed after a line goes offline");
        UI<TextBox>("Username").Text="another-account";
        Assert(UI<PasswordBox>("Secret").Password=="","changing the account clears the previous account password after switching lines");
        endpoint.Text=selected;
        Pump();
        Assert(!UI<DockPanel>("RealmLines").IsVisible&&type.GetField("expectedRealmLine",P).GetValue(page)==null,
               "manual change clears previously discovered lines");
        endpoint.Text=seed;
        Pump();
        Console.WriteLine("PASS actual WPF line display, latency order, explicit selection and verification scope");
    }
    static void OfflinePreferences(string memoryKey){
        var address=UI<ComboBox>("Endpoint");
        var source=UI<TextBox>("Source");
        string previousAddress=address.Text,previousSource=source.Text;
        address.Text="";
        Click("Options");
        source.Text="";
        UI<ComboBox>("DisplayMode").SelectedIndex=1;
        Click("AcceptSettings");Ready();
        Assert(Status()=="设置已保存。"&&UI<Button>("Primary").IsVisible,"save game preferences without a server: "+Status());
        var reopened=(Window)Activator.CreateInstance(type,P,null,new object[]{false,false,false,memoryKey},null);
        try{
            var root=(FrameworkElement)reopened.Content;
            Assert(((ComboBox)root.FindName("DisplayMode")).SelectedIndex==1&&((ComboBox)root.FindName("Endpoint")).Text==previousAddress,
                   "offline settings save keeps the verified realm");
        }finally{reopened.Close();}
        address.Text=previousAddress;
        source.Text=previousSource;
        Console.WriteLine("PASS launcher preferences save without a reachable server");
    }
    static void LocalServerShortcut(string port){
        if(String.IsNullOrEmpty(port))return;
        var endpoint=UI<ComboBox>("Endpoint");
        string previous=endpoint.Text;
        UI<TextBox>("Username").Text="remote-only-user";
        UI<PasswordBox>("Secret").Password="remote-only-password";
        Click("LocalServerBtn");
        DateTime deadline=DateTime.UtcNow.AddSeconds(15);
        var start=UI<Button>("StartLocalServer");
        while(!start.IsEnabled&&DateTime.UtcNow<deadline)Pump();
        Assert(start.IsEnabled&&start.IsDefault,"local server shortcut ready");
        UI<TextBox>("ServerPort").Text="123";
        Click("StartLocalServer");Ready();
        Assert(Status().Contains("1024")&&endpoint.Text==previous&&start.IsVisible&&UI<TextBlock>("LaunchProgressTitle").Text.Contains("启动本地服未完成"),"invalid port keeps local settings open at the failed stage");
        UI<TextBox>("ServerPort").Text=port;
        Click("StartLocalServer");Ready();
        Assert(endpoint.Text=="https://127.0.0.1:"+port&&UI<Button>("Primary").IsVisible,"one click opens local login: "+Status());
        Assert(UI<TextBlock>("LaunchProgressTitle").Text.Contains("已完成")&&Status().Contains("本地服已就绪"),"local readiness is shown when opening local account login");
        Assert(UI<TextBox>("Username").Text==""&&UI<PasswordBox>("Secret").Password==""&&!UI<TextBox>("Nickname").IsVisible,
               "local launch cannot reuse remote sign-in details");
        deadline=DateTime.UtcNow.AddSeconds(15);
        while(!UI<TextBlock>("ProbeText").Text.StartsWith("在线")&&DateTime.UtcNow<deadline)Pump();
        Assert(UI<TextBlock>("ProbeText").Text.StartsWith("在线"),"local UI trusts the generated CA: "+UI<TextBlock>("ProbeText").Text);
        Click("LocalServerBtn");
        deadline=DateTime.UtcNow.AddSeconds(15);
        var stop=UI<Button>("StopLocalServer");
        while(!stop.IsEnabled&&DateTime.UtcNow<deadline)Pump();
        Assert(stop.IsEnabled&&UI<Button>("CopyServerInvite").IsEnabled,"running server management available");
        Click("StopLocalServer");Ready();
        Assert(Status().Contains("停止")&&!stop.IsEnabled&&UI<TextBox>("ServerPort").Text==port,"stop server and keep its port: "+Status());
        Console.WriteLine("PASS actual WPF one-click local bootstrap, account isolation, trusted gateway, and stop");
    }
    static void NativeChannelSettings(string dir){
        var source=UI<TextBox>("Source");
        Assert(UI<TextBlock>("ChannelBadgeText").Text=="TapTap · 区服直连","legacy off setting uses TapTap realm login");
        Assert(UI<CheckBox>("ChannelLogin")==null,"channel mode is determined by supported client");
        string selected=source.Text;
        string fixture=Path.Combine(dir,"launcher-channel-test");
        Directory.CreateDirectory(fixture);
        var samples=new[]{
            new[]{"2026-10-21-14-05-50","TapTap · 区服直连","TapTap"},
            new[]{"2026-10-21-14-06-13","B 站 · 区服直连","B 站"},
            new[]{"2026-10-24-12-00-58","Steam · 不支持","暂不支持 Steam"},
            new[]{"2026-10-24-12-00-59","待检查","检查客户端版本"}
        };
        for(int i=0;i<samples.Length;i++){
            string client=Path.Combine(fixture,i.ToString());
            Directory.CreateDirectory(client);
            File.WriteAllText(Path.Combine(client,"version"),samples[i][0]);
            source.Text=client;Pump();
            Assert(UI<TextBlock>("ChannelBadgeText").Text==samples[i][1],"channel badge "+samples[i][1]+": "+UI<TextBlock>("ChannelBadgeText").Text);
            Assert(UI<TextBlock>("ChannelLoginHint").Text.Contains(samples[i][2]),"channel hint "+samples[i][1]);
        }
        source.Text=selected;Pump();
    }
    [STAThread] static int Main(string[] args){
        var app=new Application();app.ShutdownMode=ShutdownMode.OnExplicitShutdown;
        string dir=AppDomain.CurrentDomain.BaseDirectory;
        var assembly=Assembly.LoadFrom(Path.Combine(dir,"OF_SF 登陆器.exe"));
        type=assembly.GetType("OfSfPlayer.PlayerWindow",true);
        bool play=args.Length>0&&args[0]=="play";
        string memoryKey=@"Software\OF_SF\LauncherTests\"+Guid.NewGuid().ToString("N");
        page=(Window)Activator.CreateInstance(type,P,null,play?new object[]{false,false,false}:new object[]{false,false,false,memoryKey},null);
        view=(FrameworkElement)page.Content;
        page.ShowInTaskbar=false;page.ShowActivated=false;page.WindowStartupLocation=WindowStartupLocation.Manual;page.Left=-16000;page.Top=-16000;
        page.Show();Pump();
        try{
            if(play){
                UI<TextBox>("Username").Text=Console.ReadLine();UI<PasswordBox>("Secret").Password=Console.ReadLine();
                Click("Primary");Ready();
                Assert(!page.IsVisible&&File.Exists(Path.Combine(dir,".launcher.pid")),"native launch: "+Status());
                Console.WriteLine("PASS WPF authenticated and launched prepared original Unity executable");return 0;
            }
            Assert(page.Title=="登陆器","title");
            HelpAndLayout();
            LaunchProgressStages();
            Assert(UI<ComboBox>("Endpoint").Text.Contains("localhost")&&UI<TextBox>("Source").Text.EndsWith("Original"),"legacy migration");
            var probeDeadline=DateTime.UtcNow.AddSeconds(12);
            while(!UI<TextBlock>("ProbeText").Text.StartsWith("在线") && DateTime.UtcNow<probeDeadline)Pump();
            Assert(UI<TextBlock>("ProbeText").Text.EndsWith(" ms"),"verified endpoint status and latency: "+UI<TextBlock>("ProbeText").Text);
            RealmLineSelection();
            var endpoint=UI<ComboBox>("Endpoint");string savedEndpoint=endpoint.Text;
            endpoint.Text="http://wrong";Pump();
            Assert(UI<TextBlock>("ProbeText").Text.Contains("有效"),"invalid address clears previous result");
            endpoint.Text=savedEndpoint;
            Click("Options");Assert(UI<StackPanel>("SettingsPanel").IsVisible,"settings");
            Assert(UI<Button>("InstallMod").IsVisible&&UI<Button>("LocalMod").IsVisible,"online and local mod installation");
            NativeChannelSettings(dir);
            var display=UI<ComboBox>("DisplayMode");
            Assert(display.Items.Count==3&&((ComboBoxItem)display.SelectedItem).Tag.ToString()=="game","legacy display default");
            display.SelectedIndex=2;
            var uiConfig=(System.Collections.IDictionary)page.GetType().GetMethod("Config",BindingFlags.Instance|BindingFlags.NonPublic).Invoke(page,null);
            Assert((string)uiConfig["display"]=="window","windowed recovery passed to game launcher");
            string checkFolder=Environment.GetEnvironmentVariable("OF_TEST_CLIENT_INSPECT_DIR");
            string expectedChannel=Environment.GetEnvironmentVariable("OF_TEST_CLIENT_INSPECT_LABEL");
            string originalSource=UI<TextBox>("Source").Text;
            string originalEndpoint=UI<ComboBox>("Endpoint").Text;
            UI<ComboBox>("Endpoint").Text="";
            UI<TextBox>("Source").Text=checkFolder??"";
            Click("InspectSource");Ready();
            Assert(Status().Contains(expectedChannel??"选择游戏"),"offline game version check: "+Status());
            string otherFolder=Environment.GetEnvironmentVariable("OF_TEST_OTHER_CLIENT_DIR");
            if(!String.IsNullOrEmpty(otherFolder)){
                UI<TextBox>("Source").Text=otherFolder;
                Click("InspectSource");Ready();
                Assert(Status().Contains(Environment.GetEnvironmentVariable("OF_TEST_OTHER_CLIENT_LABEL")),"second client channel check: "+Status());
            }
            UI<TextBox>("Source").Text=originalSource;
            UI<ComboBox>("Endpoint").Text=originalEndpoint;
            UI<TextBlock>("ProbeText").Text="暂时无法连接";
            Click("Test");Ready();Assert(Status().Contains("连接成功"),"existing connection test: "+Status());
            Assert(UI<TextBlock>("ProbeText").Text.StartsWith("在线"),"successful account probe replaces stale offline indicator");
            Assert(UI<Button>("SelectCa")==null&&UI<Button>("Reverify")==null,"manual certificate controls removed");
            string invitation=Environment.GetEnvironmentVariable("OF_TEST_REALM_INVITE");
            Assert(!String.IsNullOrEmpty(invitation),"invitation fixture supplied");
            endpoint.Text=originalEndpoint+"#ofsf=invalid";
            Pump();
            Assert(UI<TextBlock>("ProbeText").Text.Contains("有效"),"malformed invitation rejected");
            endpoint.Text=invitation;
            Pump();
            Assert(endpoint.Text==invitation,"complete invitation retained before joining");
            Click("Test");Ready();
            Assert(Status().Contains("连接成功")&&endpoint.Text==invitation,"complete invitation retained after verification: "+Status());
            var inviteConfig=(System.Collections.IDictionary)type.GetMethod("Config",P).Invoke(page,null);
            Assert((string)inviteConfig["publicTls"]==originalEndpoint,"game transport receives only the canonical origin");
            string prefsFile=Path.Combine(dir,"player-settings.json"), currentPrefs=File.ReadAllText(prefsFile);
            try{
                foreach(bool legacy in new[]{false,true}){
                    if(legacy){
                        string legacyPrefs=System.Text.RegularExpressions.Regex.Replace(currentPrefs,@",\s*""inviteFingerprint""\s*:\s*""[a-f0-9]{64}""","");
                        Assert(legacyPrefs!=currentPrefs,"legacy fixture has no explicit saved invitation field");
                        File.WriteAllText(prefsFile,legacyPrefs);
                    }
                    var inviteRestart=(Window)Activator.CreateInstance(type,P,null,new object[]{false,false,false,memoryKey},null);
                    try{
                        var restored=(ComboBox)((FrameworkElement)inviteRestart.Content).FindName("Endpoint");
                        Assert(restored.Text==invitation&&restored.Items.Contains(invitation)&&!restored.Items.Contains(originalEndpoint),
                            "restart restores one complete invitation in the current address and history, legacy="+legacy);
                        Assert(restored.Items.Contains(Environment.GetEnvironmentVariable("OF_TEST_OTHER_REALM")),
                            "unrelated history address remains independent");
                    }finally{inviteRestart.Close();}
                }
            }finally{File.WriteAllText(prefsFile,currentPrefs);}
            Console.WriteLine("PASS WPF invitation retained after verification and restart; legacy domain restored and transport stays canonical");
            Click("Options");Click("RegisterTab");Assert(UI<TextBox>("Nickname").IsVisible,"register tab");
            Assert(UI<CheckBox>("Remember").IsChecked!=true,"opt-in default");
            UI<CheckBox>("Remember").IsChecked=true;
            UI<TextBox>("Username").Text="本地测试OwO";UI<PasswordBox>("Secret").Password="window-test-password";UI<TextBox>("Nickname").Text="界面测试";
            Click("CheckAccount");Ready();Assert(UI<Image>("CaptchaImage").Source!=null,"actual challenge: "+Status());
            UI<TextBox>("Answer").Text="00000";Click("Primary");Ready();Assert(Status().Contains("新图片"),"reject incorrect answer: "+Status());
            Click("RefreshCaptcha");Ready();UI<TextBox>("Answer").Text="23456";Click("Primary");Ready();
            Assert(Status().Contains("账号可用"),"availability: "+Status());
            var profileTimer=FillFirstProfile();Click("Primary");Ready();profileTimer.Stop();
            Assert(Status().Contains("账号已创建")&&Status().Contains("界面测试"),"created name from server receipt: "+Status());
            bool importShown=false;var timer=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(30)};
            timer.Tick+=delegate{
                foreach(Forms.Form w in Forms.Application.OpenForms.Cast<Forms.Form>().ToArray())if(w.GetType().FullName=="OfSfImport.ImportWindow"){
                    importShown=true;timer.Stop();w.Close();break;
                }
            };timer.Start();Click("ImportSave");Ready();timer.Stop();Assert(importShown,"actual save window");
            Click("CheckAccount");Ready();UI<TextBox>("Answer").Text="23456";Click("Primary");Ready();
            Assert(Status().Contains("账号已注册")&&!UI<TextBox>("Nickname").IsVisible,"existing account lookup");
            UI<PasswordBox>("Secret").Password="window-test-password";Click("ImportSave");timer.Start();Ready();timer.Stop();
            Assert(UI<PasswordBox>("Secret").Password.Length==0,"password discarded after login");
            string address=UI<ComboBox>("Endpoint").Text;
            string alternate=Environment.GetEnvironmentVariable("OF_TEST_OTHER_REALM");
            UI<ComboBox>("Endpoint").Text=alternate;Pump();
            Assert(UI<TextBox>("Username").Text==""&&UI<PasswordBox>("Secret").Password==""&&UI<CheckBox>("Remember").IsChecked!=true,"realm isolation");
            Click("RegisterTab");UI<TextBox>("Username").Text="另一区服账号";UI<PasswordBox>("Secret").Password="different-test-password";
            Click("Primary");Ready();UI<TextBox>("Answer").Text="23456";profileTimer=FillFirstProfile();Click("Primary");Ready();profileTimer.Stop();
            Assert(Status().Contains("账号已创建"),"second realm registration: "+Status());
            if(Environment.GetEnvironmentVariable("OF_TEST_FIRST_PROFILE")=="1")Assert(profilesSeen==2,"only two newly registered roles see first profile");
            UI<ComboBox>("Endpoint").Text=address;Pump();
            Assert(UI<TextBox>("Username").Text=="本地测试OwO"&&UI<PasswordBox>("Secret").Password=="window-test-password","first realm recover");
            using(var k=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(memoryKey)){
                Assert(k!=null&&k.GetValueNames().Length==2,"one protected entry per realm");
                foreach(string id in k.GetValueNames()){
                    byte[] value=k.GetValue(id) as byte[];
                    Assert(value!=null&&value.Length>32&&!System.Text.Encoding.UTF8.GetString(value).Contains("window-test-password"),"no plaintext registry password");
                }
            }
            Click("Forgot");Assert(Status()=="请联系管理员修改密码","forgot password");
            string newSecret=String.Concat(Enumerable.Repeat(Char.ConvertFromUtf32(0x1f680),128));
            Click("ChangePassword");UI<PasswordBox>("NewPassword").Password=newSecret;UI<PasswordBox>("ConfirmPassword").Password="wrong";
            Click("Primary");Ready();Assert(Status().Contains("不一致"),"confirm mismatch");
            UI<PasswordBox>("ConfirmPassword").Password=newSecret;Click("Primary");Ready();
            Assert(Status().Contains("密码已修改")&&UI<PasswordBox>("Secret").Password==newSecret,"rotated saved secret: "+Status());
            UI<ComboBox>("Endpoint").Text=alternate;Pump();
            Assert(UI<TextBox>("Username").Text=="另一区服账号"&&UI<PasswordBox>("Secret").Password=="","second realm username only");
            UI<ComboBox>("Endpoint").Text=address;Pump();
            Assert(UI<PasswordBox>("Secret").Password==newSecret,"first realm remembered new password");
            UI<CheckBox>("Remember").IsChecked=false;
            Assert(UI<PasswordBox>("Secret").Password=="","cleared on opt-out");
            var reopened=(Window)Activator.CreateInstance(type,P,null,new object[]{false,false,false,memoryKey},null);
            try{
                var node=(FrameworkElement)reopened.Content;
                ((ComboBox)node.FindName("Endpoint")).Text=address;Pump();
                Assert(((TextBox)node.FindName("Username")).Text=="本地测试OwO"&&((PasswordBox)node.FindName("Secret")).Password=="","restart after opt-out");
            }finally{reopened.Close();}
            Click("RegisterTab");UI<TextBox>("Username").Text="本地测试OwO";UI<PasswordBox>("Secret").Password=newSecret;
            UI<TextBox>("Nickname").Text="界面测试";
            var nickDeadline=DateTime.UtcNow.AddSeconds(12);
            while(!UI<TextBlock>("NicknameStatus").Text.Contains("已被使用") && DateTime.UtcNow<nickDeadline)Pump();
            Assert(UI<TextBlock>("NicknameStatus").Text.Contains("已被使用"),"live taken nickname check: "+UI<TextBlock>("NicknameStatus").Text);
            UI<TextBox>("Nickname").Text="另一个名字";
            nickDeadline=DateTime.UtcNow.AddSeconds(12);
            while(!UI<TextBlock>("NicknameStatus").Text.Contains("可用") && DateTime.UtcNow<nickDeadline)Pump();
            Assert(UI<TextBlock>("NicknameStatus").Text.Contains("可用"),"live available nickname check: "+UI<TextBlock>("NicknameStatus").Text);
            Click("CheckAccount");Ready();UI<TextBox>("Answer").Text="23456";Click("Primary");Ready();
            Assert(Status().Contains("账号已注册")&&UI<TextBox>("Nickname").IsVisible,"existing username stays in registration form");
            Click("Primary");Ready();UI<TextBox>("Answer").Text="23456";Click("Primary");Ready();
            Assert(Status().Contains("账号已注册")&&!Status().Contains("已创建"),"duplicate registration with different nickname");
            Console.WriteLine("PASS two TLS realms, DPAPI opt-in, saved username only, password rotation and immediate removal");
            Console.WriteLine("PASS actual WPF login/register modes, retained connection, verified TLS, CAPTCHA with wrong answer/refresh, account lookup/proof registration and login, native backup picker");
            OfflinePreferences(memoryKey);
            LocalServerShortcut(Environment.GetEnvironmentVariable("OF_TEST_UI_LOCAL_PORT"));
            return 0;
        }catch(Exception e){Console.Error.WriteLine(e.Message);return 1;}
        finally{if(page.IsVisible)page.Close();app.Shutdown();if(!play)Microsoft.Win32.Registry.CurrentUser.DeleteSubKeyTree(memoryKey,false);}
    }
}
