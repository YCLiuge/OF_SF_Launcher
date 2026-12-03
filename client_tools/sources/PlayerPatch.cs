using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Forms = System.Windows.Forms;

namespace OfSfPlayer {
    using Data = Dictionary<string,object>;

    internal sealed partial class PlayerWindow : Window {
        readonly string root = AppDomain.CurrentDomain.BaseDirectory;
        readonly bool picker, reconnect, demo;
        readonly FrameworkElement view;
        bool busy, registering, inSettings, inLocalServer, normalizingEndpoint;
        bool inHelp;
        double accountOffset,settingsOffset,localServerOffset,helpReturnOffset;
        IInputElement helpReturnFocus;
        string caOverride="", verifiedInput="", proof="", challenge="", purpose="", pending="";
        Data connection, session, latestUpdate, localServerState;
        readonly RealmAccounts accounts;
        bool filling, changingPassword, syncingChannel, channelLoginManual, updateDismissed;
        string shownRealm="",filledUser="",lastDetectedChannel="";
        string probedEndpoint="",probedCa="";
        bool probedNicknameCheck,nicknameBlocked;
        DateTime playUntil, importUntil;
        CancellationTokenSource pendingProbe, pendingNicknameCheck, pendingUpdateCheck;

        internal PlayerWindow(bool selectRealm, bool reconnecting, bool demonstration)
            : this(selectRealm,reconnecting,demonstration,@"Software\OF_SF\RealmAccounts") {}
        internal PlayerWindow(bool selectRealm, bool reconnecting, bool demonstration, string memoryBranch) {
            accounts=new RealmAccounts(memoryBranch);
            picker=selectRealm; reconnect=reconnecting; demo=demonstration;
            Title="登陆器";
            var screen=SystemParameters.WorkArea;
            MinWidth=Math.Min(360,screen.Width); MinHeight=Math.Min(390,screen.Height);
            Width=Math.Min(1040,screen.Width); Height=Math.Min(700,screen.Height);
            WindowStartupLocation=WindowStartupLocation.CenterScreen;
            var assembly=Assembly.GetExecutingAssembly();
            using(var input=assembly.GetManifestResourceStream("LauncherWindow.xaml"))view=(FrameworkElement)XamlReader.Load(input);
            Content=view;
            using(var input=assembly.GetManifestResourceStream("Illustration.png")){
                var bitmap=Bitmap(input);
                var crop=new CroppedBitmap(bitmap,new Int32Rect(0,300,2048,1452));crop.Freeze();
                C<Image>("Artwork").Source=crop;
            }
            Click("LoginTab",()=>{SetPasswordMode(false);SetMode(false,false);}); Click("RegisterTab",()=>{SetPasswordMode(false);SetMode(true,false);});
            SizeChanged+=delegate{FitLayout();};
            PreviewKeyDown+=HandleNavigation;
            Click("Help",()=>ShowHelp(!inHelp)); Click("ReturnHelp",()=>ShowHelp(false));
            Click("Options",()=>ShowSettings(!inSettings)); Click("AcceptSettings",()=>Run("save"));
            Click("LocalServerBtn",()=>ShowLocalServer(!inLocalServer)); Click("ReturnLocalServer",()=>ShowLocalServer(false));
            Click("StartLocalServer",()=>Run("server-start")); Click("StopLocalServer",()=>Run("server-stop"));
            Click("BackupLocalServer",()=>Run("server-backup")); Click("AllowLocalFirewall",()=>Run("server-firewall"));
            Click("UseLocalServer",UseLocalServerEndpoint); Click("CopyServerInvite",CopyLocalServerInvite);
            Click("OpenLocalAdmin",OpenLocalServerAdmin);
            Click("OpenCertFolder",()=>OpenLocalFolder("certsDir")); Click("OpenServerFolder",()=>OpenLocalFolder("stateDir"));
            Click("CheckUpdateBtn",()=>Run("update-check")); Click("ApplyUpdateBtn",()=>Run("update-apply"));
            Click("ApplyUpdateBanner",()=>Run("update-apply"));
            Click("DismissUpdate",()=>{updateDismissed=true;C<Border>("UpdateBanner").Visibility=Visibility.Collapsed;});
            Click("OpenReleasesBtn",()=>OpenPage("https://github.com/YCLiuge/OF_SF_Launcher/releases"));
            Click("InspectSource",()=>Run("inspect")); Click("SourceBrowse",()=>Browse("Source")); Click("BaseBrowse",()=>Browse("Work"));
            Click("SelectCa",SelectCa); Click("Test",()=>Run("test")); Click("Reverify",()=>Run("renew"));
            Click("ModProject",()=>OpenPage("https://github.com/jianx14/overfiled-mod"));
            Click("InstallMod",()=>Run("mod")); Click("LocalMod",()=>Run("mod-local"));
            Click("ImportExtraMod",()=>Run("mod-import")); Click("UninstallMod",()=>Run("mod-uninstall"));
            Click("OpenModsDir",OpenModsFolder);
            Click("ClearWork",()=>Run("uninstall")); Click("CheckAccount",()=>Run("check"));
            Click("RefreshCaptcha",()=>Run("refresh")); Click("ImportSave",()=>Run("import"));
            Click("Primary",()=>Run(changingPassword?"change-password":pending!=""?pending:registering?"register":"play"));
            Click("Forgot",()=>Status("请联系管理员修改密码"));
            Click("ChangePassword",()=>{SetMode(false,true);SetPasswordMode(!changingPassword);});
            C<CheckBox>("ChannelLogin").Checked+=delegate{if(!syncingChannel){channelLoginManual=true;UpdateChannelHint();}};
            C<CheckBox>("ChannelLogin").Unchecked+=delegate{if(!syncingChannel){channelLoginManual=true;UpdateChannelHint();}};
            C<TextBox>("Source").TextChanged+=delegate{OnSourceChanged();};
            C<CheckBox>("Remember").Unchecked+=delegate{
                if(!filling){
                    try{
                        var saved=accounts.Read(shownRealm);
                        accounts.ForgetPassword(shownRealm);
                        if(saved[0]==TextOf("Username")&&saved[1]!=""&&saved[1]==C<PasswordBox>("Secret").Password)
                            C<PasswordBox>("Secret").Clear();
                    }catch(Exception){Status("无法清除 Windows 中的已保存密码。");}
                }
            };
            C<TextBox>("Username").TextChanged+=delegate {
                ResetIdentity();
                if(!filling&&filledUser!=""&&filledUser!=TextOf("Username")){
                    filling=true;
                    try{C<PasswordBox>("Secret").Clear();C<CheckBox>("Remember").IsChecked=false;filledUser="";}
                    finally{filling=false;}
                }
            };
            C<TextBox>("Nickname").TextChanged+=delegate{QueueNicknameCheck();};
            C<ComboBox>("Endpoint").AddHandler(TextBox.TextChangedEvent,new TextChangedEventHandler(delegate(object sender,TextChangedEventArgs args){
                if(!normalizingEndpoint){
                    caOverride="";InvalidateConnection();
                    var edit=args.OriginalSource as TextBox;
                    FillAccount(RealmAccounts.Endpoint(edit==null?Address:edit.Text));
                    QueueProbe(edit==null?Address:edit.Text);
                }
            }));
            Closing+=delegate(object s,System.ComponentModel.CancelEventArgs e){if(busy)e.Cancel=true;};
            Closed+=delegate{if(pendingProbe!=null)pendingProbe.Cancel();if(pendingNicknameCheck!=null)pendingNicknameCheck.Cancel();if(pendingUpdateCheck!=null)pendingUpdateCheck.Cancel();};
            Loaded+=delegate{QueueProbe(Address);QueueStartupUpdateCheck();};
            InitVersionLabels();
            SetMode(false,true); if(!demo){Restore();FillAccount(RealmAccounts.Endpoint(Address));}
            if(reconnect) Status("登录已过期或连接已中断。请重新登录当前区服以返回游戏。");
        }
        T C<T>(string key) where T:FrameworkElement{return (T)view.FindName(key);}
        void Click(string name, Action handler){C<Button>(name).Click+=delegate{handler();};}
        static string Get(Data doc,string field){object v;return doc!=null&&doc.TryGetValue(field,out v)&&v!=null?Convert.ToString(v):"";}
        static bool Flag(Data doc,string field){object v;return doc!=null&&doc.TryGetValue(field,out v)&&v is bool&&(bool)v;}
        static BitmapSource Bitmap(Stream input){
            var image=new BitmapImage();image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;
            image.StreamSource=input;image.EndInit();image.Freeze();return image;
        }
        void Status(string value,bool isError=false){
            var box=C<Border>("Feedback");var text=C<TextBlock>("Status");
            text.Text=value;
            box.Background=Brush(isError?"#FDEEEC":"#EAF3EE");
            box.BorderBrush=Brush(isError?"#ECC6C2":"#CBE0D5");
            text.Foreground=Brush(isError?"#9A2F26":"#284B3E");
            box.Visibility=!inHelp&&!String.IsNullOrEmpty(value)?Visibility.Visible:Visibility.Collapsed;
        }
        static string ChannelFromDir(string dir){
            try{
                string verFile=Path.Combine(dir,"version");
                if(File.Exists(verFile)){
                    string v=File.ReadAllText(verFile,Encoding.UTF8).Trim();
                    if(v=="2026-10-21-14-06-13")return "bilibili";
                    if(v=="2026-10-24-12-00-58")return "steam";
                    if(v=="2026-10-21-14-05-50")return "taptap";
                }
            }catch(Exception){}
            return "";
        }
        static string DetectChannel(string src){
            if(String.IsNullOrEmpty(src)||!Directory.Exists(src))return "";
            string direct=ChannelFromDir(src);
            if(direct!="")return direct;
            var candidates=new List<string>{
                Path.Combine(src,"PC Games","176228"),
                Path.Combine(src,"176228"),
                Path.Combine(src,"steamapps","common","OverField"),
                Path.Combine(src,"common","OverField"),
                Path.Combine(src,"OverField"),
                Path.Combine(src,"install")
            };
            foreach(var rel in new[]{Path.Combine("Data","download","games"),Path.Combine("download","games"),"games",""}){
                string gamesDir=rel==""?src:Path.Combine(src,rel);
                if(!Directory.Exists(gamesDir))continue;
                try{
                    foreach(var sub in Directory.EnumerateDirectories(gamesDir)){
                        string leaf=Path.GetFileName(sub);
                        bool numeric=leaf.Length>0;
                        foreach(char c in leaf)if(c<'0'||c>'9'){numeric=false;break;}
                        if(numeric)candidates.Add(Path.Combine(sub,"install"));
                    }
                }catch(Exception){}
            }
            string found="";
            foreach(var candidate in candidates){
                string ch=ChannelFromDir(candidate);
                if(ch=="")continue;
                if(found!=""&&found!=ch)return "";
                found=ch;
            }
            return found;
        }
        void OnSourceChanged(){
            if(syncingChannel)return;
            string ch=DetectChannel(TextOf("Source"));
            if(lastDetectedChannel!=""&&ch!=""&&ch!=lastDetectedChannel)
                channelLoginManual=false;
            if(ch!="")lastDetectedChannel=ch;
            if(!channelLoginManual){
                syncingChannel=true;
                try{C<CheckBox>("ChannelLogin").IsChecked=(ch=="bilibili");}
                finally{syncingChannel=false;}
            }
            UpdateChannelHint();
        }
        void UpdateChannelHint(){
            string ch=DetectChannel(TextOf("Source"));
            bool direct=C<CheckBox>("ChannelLogin").IsChecked==true;
            var badge=C<TextBlock>("ChannelBadgeText");
            var hint=C<TextBlock>("ChannelLoginHint");
            bool unsupported=ch=="steam";
            bool warn=!direct&&ch=="bilibili";
            C<Border>("ChannelBadge").Background=Brush(unsupported?"#FDEEEC":warn?"#FDF3E1":"#E6F3EC");
            badge.Foreground=Brush(unsupported?"#9A2F26":warn?"#9C5E14":"#176953");
            switch(ch){
                case "taptap":
                    badge.Text=direct?"TapTap · 区服直连":"TapTap · 原版登录";
                    hint.Text=direct
                        ?"已启用区服直连：跳过 TapTap 平台登录弹窗直接进入区服（首次准备约需 1–3 分钟初始化本地运行环境）。"
                        :"默认使用原版登录（无加载器注入）：启动后完成一次 TapTap 登录，点击标题画面即可进入区服；若登录弹窗受阻可勾选上方直连模式。";
                    break;
                case "bilibili":
                    badge.Text=direct?"B 站 · 区服直连":"B 站 · 需开启直连";
                    hint.Text=direct
                        ?"已识别 B 站客户端并启用区服直连：无需打开 B 站原启动器即可直接进入区服（首次准备约需 1–3 分钟初始化本地运行环境）。"
                        :"提示：B 站客户端无法脱离原平台启动器完成登录校验，请勾选上方「启用区服直连模式」后再进入游戏。";
                    break;
                case "steam":
                    badge.Text="Steam · 不支持";
                    hint.Text="暂不支持 Steam 国际版（1.0.9，与国服 1.1.12 活动、卡池及配置表差异较大），请改用 TapTap 或 B 站国服 1.1.12 客户端。";
                    break;
                default:
                    badge.Text=direct?"区服直连":"待检查";
                    hint.Text=direct
                        ?"已勾选区服直连模式。请先选择 TapTap 或 B 站国服 1.1.12 原版游戏目录，并可点击「检查客户端版本」核对文件。"
                        :"选择 TapTap 或 B 站国服 1.1.12 游戏目录后会自动匹配推荐方式；可点击「检查客户端版本」核对安装完整性。";
                    break;
            }
        }
        void SetNicknameStatus(string text,string color){
            var label=C<TextBlock>("NicknameStatus");
            label.Text=text;
            label.Foreground=Brush(color);
        }
        static bool ValidNicknameFormat(string value){
            string norm=value.Trim().Normalize(NormalizationForm.FormC);
            if(norm.Length<1||norm.Length>16)return false;
            bool hasVisible=false;
            foreach(char ch in norm){
                var cat=Char.GetUnicodeCategory(ch);
                if((cat==System.Globalization.UnicodeCategory.Control||cat==System.Globalization.UnicodeCategory.Format||cat==System.Globalization.UnicodeCategory.LineSeparator||cat==System.Globalization.UnicodeCategory.ParagraphSeparator||cat==System.Globalization.UnicodeCategory.SpaceSeparator)&&ch!=' ')
                    return false;
                if((cat<=System.Globalization.UnicodeCategory.OtherNumber||cat>=System.Globalization.UnicodeCategory.ConnectorPunctuation&&cat<=System.Globalization.UnicodeCategory.OtherSymbol)
                    &&ch!='\u115f'&&ch!='\u1160'&&ch!='\u2800'&&ch!='\u3164'&&ch!='\uffa0')
                    hasVisible=true;
            }
            return hasVisible;
        }
        internal async Task<Data> CheckNicknameOnServer(string nickname,string slot,CancellationToken token){
            string targetUrl="",targetCa="";
            if(connection!=null&&verifiedInput==Address){
                targetUrl=Get(connection,"publicTls");targetCa=Get(connection,"caFile");
            }else if(probedEndpoint!=""){
                targetUrl=probedEndpoint;targetCa=probedCa;
            }else{
                return new Data{{"ok",false},{"code","not_connected"}};
            }
            var payload=new Data{{"action","check-nickname"},{"direct",true},{"nickname",nickname},
                                 {"server",new Data{{"publicTls",targetUrl},{"caFile",targetCa}}}};
            if(!String.IsNullOrEmpty(slot))payload["slot"]=slot;
            string raw=await Execute("private_account_api.py","",payload,true,token);
            token.ThrowIfCancellationRequested();
            return new JavaScriptSerializer().Deserialize<Data>(raw);
        }
        async void QueueNicknameCheck(){
            var previous=pendingNicknameCheck;pendingNicknameCheck=null;
            if(previous!=null)previous.Cancel();
            nicknameBlocked=false;
            if(demo||!IsLoaded||!registering)return;
            string name=TextOf("Nickname");
            if(name==""){
                SetNicknameStatus("留空由区服自动分配；填写时会自动连服检查是否重名","#6A7C73");
                return;
            }
            if(!ValidNicknameFormat(name)){
                nicknameBlocked=true;
                SetNicknameStatus("✕ 角色名须为 1–16 个可见字符","#B3362B");
                return;
            }
            var cts=new CancellationTokenSource();
            pendingNicknameCheck=cts;
            try{
                SetNicknameStatus("正在检查角色名是否可用…","#9C6B21");
                await Task.Delay(550,cts.Token);
                cts.CancelAfter(9000);
                if(connection!=null&&verifiedInput==Address&&!Flag(connection,"nicknameCheck")){
                    SetNicknameStatus("该版本区服将在提交注册时校验重名","#6A7C73");return;
                }
                if(connection==null&&probedEndpoint!=""&&!probedNicknameCheck){
                    SetNicknameStatus("该版本区服将在提交注册时校验重名","#6A7C73");return;
                }
                var result=await CheckNicknameOnServer(name,"",cts.Token);
                if(pendingNicknameCheck!=cts||!registering||TextOf("Nickname")!=name)return;
                if(Flag(result,"ok")){
                    if(Flag(result,"available")){
                        nicknameBlocked=false;
                        SetNicknameStatus("✓ 该角色名可用","#177A5C");
                    }else if(Get(result,"code")=="nickname_taken"){
                        nicknameBlocked=true;
                        SetNicknameStatus("✕ 角色名已被使用，请换一个","#B3362B");
                    }else{
                        nicknameBlocked=true;
                        SetNicknameStatus("✕ 角色名须为 1–16 个可见字符","#B3362B");
                    }
                }else{
                    string code=Get(result,"code");
                    if(code=="not_connected")SetNicknameStatus("连上区服后将自动检查角色名是否重名","#6A7C73");
                    else if(code=="unsupported_nickname_check")SetNicknameStatus("该版本区服将在提交注册时校验重名","#6A7C73");
                    else if(code=="rate_limited")SetNicknameStatus("检查过于频繁，请稍后再试","#9C6B21");
                    else SetNicknameStatus("暂时无法检查角色名，提交时将由区服校验","#6A7C73");
                }
            }catch(OperationCanceledException){
            }catch(Exception){
                if(pendingNicknameCheck==cts&&IsLoaded)SetNicknameStatus("暂时无法检查角色名，提交时将由区服校验","#6A7C73");
            }finally{
                if(pendingNicknameCheck==cts)pendingNicknameCheck=null;
                cts.Dispose();
            }
        }
        static string CurrentVersion(){
            var asm=Assembly.GetExecutingAssembly();
            var attr=Attribute.GetCustomAttribute(asm,typeof(AssemblyInformationalVersionAttribute)) as AssemblyInformationalVersionAttribute;
            if(attr!=null&&!String.IsNullOrWhiteSpace(attr.InformationalVersion))return attr.InformationalVersion.Trim();
            var v=asm.GetName().Version;
            return v==null?"1.1.12":v.Major+"."+v.Minor+"."+v.Build+"-r"+v.Revision;
        }
        void InitVersionLabels(){
            string ver=CurrentVersion();
            int dash=ver.IndexOf("-r",StringComparison.OrdinalIgnoreCase);
            C<TextBlock>("HeaderVersion").Text=dash>=0?ver.Substring(dash+1):"v"+ver;
            C<TextBlock>("CurrentVersionText").Text="v"+ver;
        }
        void FitLayout(){
            bool compact=ActualWidth<740;
            var columns=((Grid)view).ColumnDefinitions;
            columns[0].Width=compact?new GridLength(0):new GridLength(1,GridUnitType.Star);
            columns[1].Width=compact?new GridLength(1,GridUnitType.Star):new GridLength(452);
            C<Grid>("Form").Margin=ActualWidth<440?new Thickness(14,12,12,12):new Thickness(24,16,20,16);
            C<TextBlock>("HeaderVersion").Visibility=ActualWidth<410?Visibility.Collapsed:Visibility.Visible;
        }
        void HandleNavigation(object sender,KeyEventArgs e){
            if(busy)return;
            if(e.Key==Key.F1){ShowHelp(true);e.Handled=true;}
            else if(e.Key==Key.Escape&&inHelp){ShowHelp(false);e.Handled=true;}
        }
        void UpdatePage(){
            bool onAccount=!inSettings&&!inLocalServer&&!inHelp;
            C<StackPanel>("AccountPanel").Visibility=C<StackPanel>("AccountActions").Visibility=onAccount?Visibility.Visible:Visibility.Collapsed;
            C<StackPanel>("SettingsPanel").Visibility=C<Button>("AcceptSettings").Visibility=inSettings&&!inHelp?Visibility.Visible:Visibility.Collapsed;
            C<StackPanel>("LocalServerPanel").Visibility=C<Button>("ReturnLocalServer").Visibility=inLocalServer&&!inHelp?Visibility.Visible:Visibility.Collapsed;
            C<StackPanel>("HelpPanel").Visibility=C<Button>("ReturnHelp").Visibility=inHelp?Visibility.Visible:Visibility.Collapsed;
            C<Button>("Options").Visibility=inHelp?Visibility.Collapsed:Visibility.Visible;
            C<Button>("LocalServerBtn").Visibility=inHelp?Visibility.Collapsed:Visibility.Visible;
            C<Button>("Help").Content=inHelp?"关闭帮助":"使用帮助";
            C<Button>("Help").ToolTip=inHelp?"返回表单（Esc）":"打开使用帮助（F1）";
            C<Button>("Options").Content=inSettings?"返回":"设置";
            C<Button>("LocalServerBtn").Content=inLocalServer?"返回":"本地开服";
            C<Button>("ReturnHelp").Content=inSettings?"返回设置":inLocalServer?"返回本地开服":changingPassword?"返回修改密码":registering?"返回注册":"返回登录";
            C<Button>("Primary").IsDefault=onAccount;
            C<Button>("AcceptSettings").IsDefault=inSettings&&!inHelp;
            Status(C<TextBlock>("Status").Text);
        }
        void ShowHelp(bool show){
            if(inHelp==show)return;
            var scroll=C<ScrollViewer>("ContentScroll");
            if(show){
                helpReturnFocus=Keyboard.FocusedElement;
                helpReturnOffset=scroll.VerticalOffset;
                C<Expander>("HelpAccount").IsExpanded=!inSettings&&!inLocalServer;
                C<Expander>("HelpGame").IsExpanded=inSettings;
                C<Expander>("HelpLocalServer").IsExpanded=inLocalServer;
                foreach(var topic in new[]{"HelpLaunch","HelpImport","HelpTrust","HelpIssues","HelpModUpdate"})C<Expander>(topic).IsExpanded=false;
            }
            inHelp=show;UpdatePage();view.UpdateLayout();
            if(show){
                C<Button>("Help").Focus();
                scroll.ScrollToTop();
            }else{
                var previous=helpReturnFocus as UIElement;
                if(previous==null||!previous.IsVisible||!previous.Focus())C<Button>("Help").Focus();
                scroll.ScrollToVerticalOffset(helpReturnOffset);
                helpReturnFocus=null;
            }
        }
        void OpenPage(string url){
            try{Process.Start(new ProcessStartInfo(url){UseShellExecute=true});}
            catch(System.ComponentModel.Win32Exception){Status("请在浏览器打开："+url);}
        }
        void ProbeStatus(string text,string color){
            C<TextBlock>("ProbeText").Text=text;
            C<System.Windows.Shapes.Ellipse>("ProbeDot").Fill=Brush(color);
        }
        async void QueueProbe(string address){
            var previous=pendingProbe;pendingProbe=null;
            if(previous!=null)previous.Cancel();
            probedEndpoint="";probedCa="";probedNicknameCheck=false;
            if(demo||!IsLoaded||RealmAccounts.Endpoint(address)==""){
                ProbeStatus(address==""?"等待输入地址":"请输入有效的区服地址","#A5B3AB");return;
            }
            var probe=new CancellationTokenSource();
            pendingProbe=probe;
            try{
                ProbeStatus("等待检测","#ACB6A9");
                await Task.Delay(800,probe.Token);
                ProbeStatus("正在连接…","#C38C43");
                probe.CancelAfter(9000);
                var payload=new Data{{"address",address},{"caFile",caOverride},{"probe",true}};
                var raw=await Execute("player_connection.py","",payload,true,probe.Token);
                probe.Token.ThrowIfCancellationRequested();
                var result=new JavaScriptSerializer().Deserialize<Data>(raw);
                if(Flag(result,"ok")){
                    probedEndpoint=Get(result,"publicTls");probedCa=Get(result,"caFile");probedNicknameCheck=Flag(result,"nicknameCheck");
                    ProbeStatus("在线  ·  "+Get(result,"latencyMs")+" ms","#178766");
                    if(registering&&TextOf("Nickname")!="")QueueNicknameCheck();
                }
                else if(Get(result,"code")=="untrusted")ProbeStatus("区服证书待核对","#AF7026");
                else if(Get(result,"code")=="wrong_realm")ProbeStatus("此地址未提供 OF_SF 玩家服务","#B05E49");
                else ProbeStatus("暂时无法连接","#B05E49");
            }catch(Exception){
                if(pendingProbe==probe&&IsLoaded)ProbeStatus("暂时无法连接","#B05E49");
            }finally{
                if(pendingProbe==probe)pendingProbe=null;
                probe.Dispose();
            }
        }
        string TextOf(string id){return C<TextBox>(id).Text.Trim();}
        string Address { get { return C<ComboBox>("Endpoint").Text.Trim(); } }
        void ShowSettings(bool show){
            var scroll=C<ScrollViewer>("ContentScroll");
            if(inSettings!=show||inLocalServer){
                if(inSettings)settingsOffset=scroll.VerticalOffset;
                else if(inLocalServer)localServerOffset=scroll.VerticalOffset;
                else accountOffset=scroll.VerticalOffset;
                inLocalServer=false;
                inSettings=show;UpdatePage();view.UpdateLayout();
                scroll.ScrollToVerticalOffset(show?settingsOffset:accountOffset);
            }
            UpdateChannelHint();
            C<TextBlock>("TrustLabel").Text=Flag(connection,"bundledPublicCa")?"已通过登陆器内置的公有根证书验证。":caOverride!=""?"已选择本地 CA 文件":connection!=null&&Get(connection,"caFile")!=""?"此区服使用已核对的专用证书。":"优先使用系统及已保存的可信证书。";
            if(show)RefreshModStatusAsync();
        }
        void ShowLocalServer(bool show){
            var scroll=C<ScrollViewer>("ContentScroll");
            if(inLocalServer!=show||inSettings){
                if(inSettings)settingsOffset=scroll.VerticalOffset;
                else if(inLocalServer)localServerOffset=scroll.VerticalOffset;
                else accountOffset=scroll.VerticalOffset;
                inSettings=false;
                inLocalServer=show;UpdatePage();view.UpdateLayout();
                scroll.ScrollToVerticalOffset(show?localServerOffset:accountOffset);
            }
            if(show)RefreshLocalServerStatusAsync();
        }
        void SetMode(bool reg,bool keep){
            if(!keep&&registering!=reg)ResetIdentity();
            if(!keep&&registering!=reg){
                C<PasswordBox>("Secret").Clear();
                if(reg){
                    filling=true;try{C<CheckBox>("Remember").IsChecked=false;}finally{filling=false;}
                    C<TextBox>("Username").Clear();C<TextBox>("Nickname").Clear();
                }else {registering=false;FillAccount(shownRealm,true);}
            }
            registering=reg;
            C<StackPanel>("PasswordTools").Visibility=reg?Visibility.Collapsed:Visibility.Visible;
            C<StackPanel>("NamePanel").Visibility=reg?Visibility.Visible:Visibility.Collapsed;
            C<TextBlock>("Heading").Text=reg?"创建账号":reconnect?"重新登录":"账号登录";
            foreach(var tab in new[]{"LoginTab","RegisterTab"}){
                bool selected=(tab=="RegisterTab")==reg;
                var button=C<Button>(tab);
                button.Background=Brush(selected?"#FFFFFF":"Transparent");
                button.Foreground=Brush(selected?"#126B57":"#54685E");
            }
            if(reg)QueueNicknameCheck();
            else{if(pendingNicknameCheck!=null){pendingNicknameCheck.Cancel();pendingNicknameCheck=null;}nicknameBlocked=false;}
            Caption();
        }
        void FillAccount(string realm,bool reload=false){
            if(!reload&&realm==shownRealm)return;
            filling=true;
            try{
                shownRealm=realm;filledUser="";
                C<TextBox>("Username").Clear();C<PasswordBox>("Secret").Clear();
                C<PasswordBox>("NewPassword").Clear();C<PasswordBox>("ConfirmPassword").Clear();
                C<CheckBox>("Remember").IsChecked=false;
                string[] saved=accounts.Read(realm);
                C<TextBox>("Username").Text=saved[0];filledUser=saved[0];
                if(!registering&&saved[1]!=""){C<PasswordBox>("Secret").Password=saved[1];C<CheckBox>("Remember").IsChecked=true;}
            }catch(Exception){Status("无法读取 Windows 中的区服账号，请手动输入。");}
            finally{filling=false;}
        }
        void SetPasswordMode(bool enabled){
            if(changingPassword==enabled)return;
            changingPassword=enabled;ResetIdentity();SetMode(false,true);
            C<PasswordBox>("NewPassword").Clear();C<PasswordBox>("ConfirmPassword").Clear();
            C<StackPanel>("NewPasswordPanel").Visibility=enabled?Visibility.Visible:Visibility.Collapsed;
            C<TextBlock>("PasswordLabel").Text=enabled?"当前密码":"密码";
            C<Button>("ChangePassword").Content=enabled?"返回登录":"修改密码";
            C<Button>("ImportSave").Visibility=enabled?Visibility.Collapsed:Visibility.Visible;
            C<Button>("CheckAccount").Visibility=enabled?Visibility.Collapsed:Visibility.Visible;
            if(enabled)C<TextBlock>("Heading").Text="修改密码";
            Caption();
        }
        void RememberSuccess(string secret){
            accounts.Save(RealmAccounts.Endpoint(DisplayAddress(Get(connection,"publicTls"))),
                          TextOf("Username"),C<CheckBox>("Remember").IsChecked==true?secret:"");
            filledUser=TextOf("Username");
        }
        static Brush Brush(string color){return (Brush)new BrushConverter().ConvertFromString(color);}
        void Caption(){
            C<Button>("Primary").Content=changingPassword?"确认修改密码":pending=="check"?"验证并检查账号":pending=="import"?"验证并打开存档":registering?"注册账号":reconnect?"重新登录并进入游戏":picker?"登录并切换区服":"登录并进入游戏";
        }
        void ClearChallenge(){
            challenge="";purpose="";pending="";C<TextBox>("Answer").Clear();
            C<Image>("CaptchaImage").Source=null;C<StackPanel>("CaptchaPanel").Visibility=Visibility.Collapsed;Caption();
        }
        void ResetIdentity(){session=null;proof="";ClearChallenge();}
        void InvalidateConnection(){connection=null;verifiedInput="";probedEndpoint="";probedCa="";probedNicknameCheck=false;ResetIdentity();}
        static string DisplayAddress(string uri){
            Uri value;
            if(!Uri.TryCreate(uri,UriKind.Absolute,out value)||value.Scheme!="https")return "";
            return value.IsDefaultPort?"https://"+value.Host+":443":uri;
        }
        void Restore(){
            try{
                var file=Path.Combine(root,"player-settings.json");
                Data saved=File.Exists(file)?new JavaScriptSerializer().Deserialize<Data>(File.ReadAllText(file,Encoding.UTF8)):new Data();
                if(!File.Exists(file))saved=LegacyPreset()??saved;
                syncingChannel=true;
                try{
                    C<TextBox>("Source").Text=Get(saved,"source");C<TextBox>("Work").Text=Get(saved,"base");
                    foreach(ComboBoxItem mode in C<ComboBox>("DisplayMode").Items)
                        if((string)mode.Tag==Get(saved,"display"))C<ComboBox>("DisplayMode").SelectedItem=mode;
                    channelLoginManual=Flag(saved,"channelLoginManual");
                    bool channelLogin=Flag(saved,"channelLogin");
                    string detected=DetectChannel(TextOf("Source"));
                    lastDetectedChannel=detected;
                    if(!channelLoginManual&&detected=="bilibili"){
                        channelLogin=true;
                    }else if(!saved.ContainsKey("channelLogin")){
                        string home=Get(saved,"home");if(home=="")home=root;
                        channelLogin=File.Exists(Path.Combine(home,"Client","version.dll"))&&
                                     File.Exists(Path.Combine(home,"Client","MelonLoader","net6","MelonLoader.dll"))&&
                                     File.Exists(Path.Combine(home,"Client","Mods","OFChannelLogin.dll"));
                    }
                    C<CheckBox>("ChannelLogin").IsChecked=channelLogin;
                    C<CheckBox>("AutoUpdate").IsChecked=!saved.ContainsKey("autoUpdate")||Flag(saved,"autoUpdate");
                }finally{syncingChannel=false;}
                UpdateChannelHint();
                object history;var box=C<ComboBox>("Endpoint");
                if(saved.TryGetValue("servers",out history)&&history is IEnumerable)
                    foreach(object obj in (IEnumerable)history){var address=DisplayAddress(Get(obj as Data,"publicTls"));if(address!=""&&!box.Items.Contains(address))box.Items.Add(address);}
                string current=DisplayAddress(Get(saved,"publicTls"));
                if(current!=""){if(!box.Items.Contains(current))box.Items.Add(current);box.Text=current;caOverride=Get(saved,"caFile");}
            }catch(Exception){Status("无法读取原连接设置，请重新选择区服。");}
            if(TextOf("Source")==""){
                string selfDir=root.TrimEnd(Path.DirectorySeparatorChar,Path.AltDirectorySeparatorChar);
                var parentDir=Directory.GetParent(selfDir);
                foreach(var candidate in new[]{selfDir,parentDir==null?"":parentDir.FullName}){
                    if(candidate!=""&&File.Exists(Path.Combine(candidate,"launcher.exe"))&&File.Exists(Path.Combine(candidate,"GameAssembly.dll"))&&!File.Exists(Path.Combine(candidate,".of-private-client.json"))){
                        C<TextBox>("Source").Text=candidate;break;
                    }
                }
            }
            if(TextOf("Source")=="")foreach(var drive in DriveInfo.GetDrives()){
                if(drive.DriveType!=DriveType.Fixed)continue;
                var src=Path.Combine(drive.Name,@"TapTap\PC Games\176228");
                if(File.Exists(Path.Combine(src,"launcher.exe"))&&ChannelFromDir(src)=="taptap"){C<TextBox>("Source").Text=src;break;}
            }
        }
        Data LegacyPreset(){
            string index=Path.Combine(root,"player-files.json"),preset=Path.Combine(root,"realm-preset.json"),ca=Path.Combine(root,"realm-ca.pem");
            if(!File.Exists(index)||!File.Exists(preset)||!File.Exists(ca))return null;
            var serial=new JavaScriptSerializer();var files=(Data)serial.Deserialize<Data>(File.ReadAllText(index))["files"];
            using(var algorithm=System.Security.Cryptography.SHA256.Create())foreach(var path in new[]{preset,ca}){
                if(new FileInfo(path).Length>65536)return null;
                using(var input=File.OpenRead(path))if(!String.Equals(BitConverter.ToString(algorithm.ComputeHash(input)).Replace("-",""),Get(files,Path.GetFileName(path)),StringComparison.OrdinalIgnoreCase))return null;
            }
            var entry=serial.Deserialize<Data>(File.ReadAllText(preset));
            return Get(entry,"version")=="1"&&Get(entry,"caFile")=="realm-ca.pem"?new Data{{"publicTls",Get(entry,"publicTls")},{"caFile",ca}}:null;
        }
        void Browse(string id){
            using(var box=new Forms.FolderBrowserDialog()){
                box.Description=id=="Source"?"选择游戏安装目录或渠道游戏库":"选择副本存放目录（需与原游戏同一分区）";
                if(Directory.Exists(TextOf(id)))box.SelectedPath=TextOf(id);
                if(box.ShowDialog(new DialogOwner(this))==Forms.DialogResult.OK)C<TextBox>(id).Text=box.SelectedPath;
            }
        }
        void SelectCa(){
            var box=new Microsoft.Win32.OpenFileDialog{Title="选择服主提供的 CA 证书",Filter="PEM 证书|*.pem;*.crt",CheckFileExists=true};
            if(box.ShowDialog(this)==true){InvalidateConnection();caOverride=box.FileName;ShowSettings(true);QueueProbe(Address);}
        }
        internal sealed class DialogOwner : Forms.IWin32Window {
            public IntPtr Handle {get;private set;}
            internal DialogOwner(Window w){Handle=new WindowInteropHelper(w).Handle;}
        }
        async Task<Data> Json(string module,Data data){
            string text=await Execute(module,"",data,true);
            return new JavaScriptSerializer().Deserialize<Data>(text);
        }
        Task<string> Execute(string module,string action,Data data,bool json,CancellationToken cancellation=default(CancellationToken)){
            return Task.Run(delegate{
                string py=Path.Combine(root,@"OverField-Server\runtime-win64\python.exe"), script=Path.Combine(root,"client_tools",module);
                if(!File.Exists(py)||!File.Exists(script))throw new IOException("请先完整解压登陆器。");
                var psi=new ProcessStartInfo(py,"-B \""+script+"\" "+action){
                    WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,
                    StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
                psi.EnvironmentVariables["PYTHONUTF8"]="1";
                cancellation.ThrowIfCancellationRequested();
                using(var process=Process.Start(psi))
                using(cancellation.Register(delegate{
                    try{if(!process.HasExited)process.Kill();}catch(InvalidOperationException){}catch(System.ComponentModel.Win32Exception){}
                })){
                    var output=process.StandardOutput.ReadToEndAsync();var error=process.StandardError.ReadToEndAsync();
                    var bytes=Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(data));
                    try{process.StandardInput.BaseStream.Write(bytes,0,bytes.Length);}finally{Array.Clear(bytes,0,bytes.Length);process.StandardInput.Close();}
                    process.WaitForExit();
                    cancellation.ThrowIfCancellationRequested();
                    if(process.ExitCode!=0)throw new IOException(json?"账号服务未完成请求。":error.Result.Trim());
                    return output.Result;
                }
            });
        }
        internal void Render(string file){
            UpdateLayout();
            var bitmap=new RenderTargetBitmap((int)view.ActualWidth,(int)view.ActualHeight,96,96,PixelFormats.Pbgra32);
            bitmap.Render(view);var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(bitmap));
            using(var output=File.Create(file))png.Save(output);
        }
        internal void Preview(string mode){if(mode=="register")SetMode(true,false);else if(mode=="settings")ShowSettings(true);else if(mode=="help")ShowHelp(true);}
        internal bool Check(){
            return Title=="登陆器"&&C<Image>("Artwork").Source!=null&&C<Button>("Primary").IsVisible&&C<PasswordBox>("Secret")!=null&&C<ComboBox>("Endpoint").IsEditable&&C<CheckBox>("ChannelLogin")!=null&&C<TextBlock>("ChannelLoginHint")!=null&&C<Button>("LocalServerBtn")!=null&&C<Button>("CheckUpdateBtn")!=null&&C<Button>("ImportExtraMod")!=null&&OfSfImport.ImportWindow.CheckLayout();
        }
    }

    internal static class PlayerProgram {
        [STAThread] static int Main(string[] args){
            bool reconnect=Array.IndexOf(args,"--reconnect")>=0,check=Array.IndexOf(args,"--check-ui")>=0;
            int preview=Array.IndexOf(args,"--render-preview");bool visual=preview>=0&&preview+1<args.Length;
            var app=new Application();
            var window=new PlayerWindow(reconnect||Array.IndexOf(args,"--realm-picker")>=0,reconnect,check||visual);
            if(check||visual){
                window.ShowInTaskbar=false;window.ShowActivated=false;window.WindowStartupLocation=WindowStartupLocation.Manual;window.Left=-16000;window.Top=-16000;
                window.Show();window.UpdateLayout();bool ok=window.Check();
                if(visual){window.Preview(preview+2<args.Length?args[preview+2]:"");window.Render(args[preview+1]);}
                window.Close();return ok?0:2;
            }
            return app.Run(window);
        }
    }
}
