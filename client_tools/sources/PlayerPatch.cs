using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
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
        bool inHelp, settingsFromLocal, statusError;
        double accountOffset,settingsOffset,localServerOffset,helpReturnOffset;
        IInputElement helpReturnFocus;
        string caOverride="", verifiedInput="", proof="", challenge="", purpose="", pending="";
        Data connection, session, latestUpdate, localServerState;
        readonly RealmAccounts accounts;
        bool filling, savedSecretFilled, changingPassword, updateDismissed;
        string shownRealm="",filledUser="";
        string probedEndpoint="",probedCa="";
        bool probedNicknameCheck,nicknameBlocked;
        bool updatingRealmLines;
        string realmLineCa="";
        Data realmLineProof, expectedRealmLine;
        DateTime playUntil, importUntil;
        CancellationTokenSource pendingProbe, pendingNicknameCheck, pendingUpdateCheck;

        internal PlayerWindow(bool selectRealm, bool reconnecting, bool demonstration)
            : this(selectRealm,reconnecting,demonstration,BuildChannel.Experimental?
                @"Software\OF_SF\RealmAccountsExperimental":@"Software\OF_SF\RealmAccounts") {}
        internal PlayerWindow(bool selectRealm, bool reconnecting, bool demonstration, string memoryBranch) {
            accounts=new RealmAccounts(memoryBranch);
            picker=selectRealm; reconnect=reconnecting; demo=demonstration;
            Title="登陆器";
            var screen=SystemParameters.WorkArea;
            MinWidth=Math.Min(360,screen.Width); MinHeight=Math.Min(390,screen.Height);
            Width=Math.Min(1060,screen.Width); Height=Math.Min(716,screen.Height);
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
            Click("ConnectServerBtn",()=>ShowLocalServer(false)); Click("LocalServerBtn",()=>ShowLocalServer(true));
            Click("StartLocalServer",()=>Run("server-play")); Click("StopLocalServer",()=>Run("server-stop"));
            Click("BackupLocalServer",()=>Run("server-backup")); Click("AllowLocalFirewall",()=>Run("server-firewall"));
            Click("CopyServerInvite",CopyLocalServerInvite);
            Click("OpenLocalAdmin",OpenLocalServerAdmin);
            Click("OpenServerFolder",()=>OpenLocalFolder("stateDir"));
            Click("CheckUpdateBtn",()=>Run("update-check")); Click("ApplyUpdateBtn",()=>Run("update-apply"));
            Click("ApplyUpdateBanner",()=>Run("update-apply"));
            Click("DismissUpdate",()=>{updateDismissed=true;C<Border>("UpdateBanner").Visibility=Visibility.Collapsed;});
            Click("OpenReleasesBtn",()=>OpenPage("https://github.com/YCLiuge/OF_SF_Launcher/releases"));
            Click("InspectSource",()=>Run("inspect")); Click("SourceBrowse",()=>Browse("Source")); Click("BaseBrowse",()=>Browse("Work"));
            Click("Test",()=>Run("test"));
            Click("ModProject",()=>OpenPage("https://github.com/jianx14/overfiled-mod"));
            Click("InstallMod",()=>Run("mod")); Click("LocalMod",()=>Run("mod-local"));
            Click("ImportExtraMod",()=>Run("mod-import")); Click("UninstallMod",()=>Run("mod-uninstall"));
            Click("OpenModsDir",OpenModsFolder);
            Click("InstallDotnetBtn",()=>Run("install-dotnet"));
            Click("ClearWork",()=>Run("uninstall")); Click("CheckAccount",()=>Run("check"));
            Click("RefreshCaptcha",()=>Run("refresh")); Click("ImportSave",()=>Run("import"));
            Click("Primary",()=>Run(changingPassword?"change-password":pending!=""?pending:registering?"register":"play"));
            Click("Forgot",()=>Status("请联系管理员修改密码"));
            Click("ChangePassword",()=>{SetMode(false,true);SetPasswordMode(!changingPassword);});
            C<TextBox>("Source").TextChanged+=delegate{UpdateChannelHint();};
            C<PasswordBox>("Secret").PasswordChanged+=delegate{savedSecretFilled=false;};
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
            C<ComboBox>("RealmLinePicker").SelectionChanged+=delegate{SelectRealmLine();};
            Click("RefreshRealmLines",()=>QueueProbe(Address));
            Click("FastestRealmLine",()=>{var picker=C<ComboBox>("RealmLinePicker");if(picker.Items.Count>0&&((ComboBoxItem)picker.Items[0]).IsEnabled)picker.SelectedIndex=0;});
            C<ComboBox>("Endpoint").AddHandler(TextBox.TextChangedEvent,new TextChangedEventHandler(delegate(object sender,TextChangedEventArgs args){
                if(!normalizingEndpoint){
                    ClearRealmLines();
                    caOverride="";InvalidateConnection();
                    var edit=args.OriginalSource as TextBox;
                    FillAccount(RealmAccounts.Endpoint(edit==null?Address:edit.Text));
                    UpdateAccountHeading();
                    QueueProbe(edit==null?Address:edit.Text);
                }
            }));
            Closing+=delegate(object s,System.ComponentModel.CancelEventArgs e){if(busy)e.Cancel=true;};
            Closed+=delegate{if(pendingProbe!=null)pendingProbe.Cancel();if(pendingNicknameCheck!=null)pendingNicknameCheck.Cancel();if(pendingUpdateCheck!=null)pendingUpdateCheck.Cancel();if(launchProgressTimer!=null)launchProgressTimer.Stop();};
            Loaded+=delegate{QueueProbe(Address);QueueStartupUpdateCheck();RepairLegacyDrivesAsync();};
            InitVersionLabels();
            SetMode(false,true); if(!demo){Restore();FillAccount(RealmAccounts.Endpoint(Address));}
            UpdateAccountHeading();
            if(reconnect) Status("登录已过期或连接已中断。请重新登录当前区服以返回游戏。");
        }
        T C<T>(string key) where T:FrameworkElement{return (T)view.FindName(key);}
        void Click(string name, Action handler){C<Button>(name).Click+=delegate{handler();};}
        async void RepairLegacyDrivesAsync(){
            if(demo)return;
            try{
                var raw=await Execute("player_patch.py","repair-drives",new Data(),true);
                var result=new JavaScriptSerializer().Deserialize<Data>(raw);
                object removed;
                if(IsLoaded&&!busy&&C<TextBlock>("Status").Text==""&&result.TryGetValue("removed",out removed)&&removed is IList&&((IList)removed).Count>0)
                    Status("已清理旧版启动器遗留的临时盘符。");
            }catch(Exception){}
        }
        static string Get(Data doc,string field){object v;return doc!=null&&doc.TryGetValue(field,out v)&&v!=null?Convert.ToString(v):"";}
        static bool Flag(Data doc,string field){object v;return doc!=null&&doc.TryGetValue(field,out v)&&v is bool&&(bool)v;}
        static BitmapSource Bitmap(Stream input){
            var image=new BitmapImage();image.BeginInit();image.CacheOption=BitmapCacheOption.OnLoad;
            image.StreamSource=input;image.EndInit();image.Freeze();return image;
        }
        void Status(string value,bool isError=false){
            var box=C<Border>("Feedback");var text=C<TextBlock>("Status");
            if(!busy&&launchSteps!=null)ClearLaunchProgress();
            statusError=isError;
            text.Text=value;
            box.Background=Brush(isError?"#FDEEEC":"#EAF3EE");
            box.BorderBrush=Brush(isError?"#ECC6C2":"#CBE0D5");
            text.Foreground=Brush(isError?"#9A2F26":"#284B3E");
            UpdateFeedbackVisibility();
        }
        void UpdateFeedbackVisibility(){
            bool hasDetail=!String.IsNullOrEmpty(C<TextBlock>("Status").Text);
            C<Border>("Feedback").Visibility=!inHelp&&(hasDetail||launchSteps!=null)?Visibility.Visible:Visibility.Collapsed;
            C<TextBlock>("Status").Visibility=hasDetail?Visibility.Visible:Visibility.Collapsed;
            C<ProgressBar>("FeedbackProgress").Visibility=busy&&!statusError&&launchSteps==null?Visibility.Visible:Visibility.Collapsed;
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
        void UpdateChannelHint(){
            string ch=DetectChannel(TextOf("Source"));
            var badge=C<TextBlock>("ChannelBadgeText");
            var hint=C<TextBlock>("ChannelLoginHint");
            bool unsupported=ch=="steam";
            C<Border>("ChannelBadge").Background=Brush(unsupported?"#FDEEEC":"#E6F3EC");
            badge.Foreground=Brush(unsupported?"#9A2F26":"#176953");
            switch(ch){
                case "taptap":
                    badge.Text="TapTap · 区服直连";
                    hint.Text="已识别 TapTap 国服 1.1.12。使用 OF_SF 区服账号进入游戏。";
                    break;
                case "bilibili":
                    badge.Text="B 站 · 区服直连";
                    hint.Text="已识别 B 站国服 1.1.12。使用 OF_SF 区服账号进入游戏。";
                    break;
                case "steam":
                    badge.Text="Steam · 不支持";
                    hint.Text="暂不支持 Steam 国际版（1.0.9，与国服 1.1.12 活动、卡池及配置表差异较大），请改用 TapTap 或 B 站国服 1.1.12 客户端。";
                    break;
                default:
                    badge.Text="待检查";
                    hint.Text="请选择 TapTap 或 B 站国服 1.1.12 游戏目录，可点击「检查客户端版本」核对。";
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
            string label=dash>=0?ver.Substring(dash+1):"v"+ver;
            C<TextBlock>("HeaderVersion").Text=BuildChannel.Experimental?label.Replace("-experimental"," 实验版"):label;
            C<TextBlock>("CurrentVersionText").Text="v"+ver;
            if(BuildChannel.Experimental){
                C<CheckBox>("AutoUpdate").Visibility=Visibility.Collapsed;
                C<WrapPanel>("UpdateActions").Visibility=Visibility.Collapsed;
                C<TextBlock>("UpdateSettingsText").Text="实验版使用独立安装目录，自动更新已关闭。";
            }
        }
        void FitLayout(){
            bool compact=ActualWidth<740;
            var columns=((Grid)view).ColumnDefinitions;
            columns[0].Width=compact?new GridLength(0):new GridLength(1,GridUnitType.Star);
            columns[1].Width=compact?new GridLength(1,GridUnitType.Star):new GridLength(ActualWidth<900?476:534);
            C<Grid>("Form").Margin=ActualWidth<460?new Thickness(14,11,10,10):new Thickness(26,17,22,16);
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
            C<StackPanel>("LocalServerPanel").Visibility=inLocalServer&&!inHelp?Visibility.Visible:Visibility.Collapsed;
            C<StackPanel>("HelpPanel").Visibility=C<Button>("ReturnHelp").Visibility=inHelp?Visibility.Visible:Visibility.Collapsed;
            C<Button>("Options").Visibility=inHelp?Visibility.Collapsed:Visibility.Visible;
            C<UniformGrid>("LaunchModes").Visibility=inHelp?Visibility.Collapsed:Visibility.Visible;
            C<Button>("ConnectServerBtn").Tag=onAccount?"Selected":null;
            C<Button>("LocalServerBtn").Tag=inLocalServer&&!inHelp?"Selected":null;
            C<Button>("Help").Content=inHelp?"关闭帮助":"使用帮助";
            C<Button>("Help").ToolTip=inHelp?"返回表单（Esc）":"打开使用帮助（F1）";
            C<Button>("Options").Content=inSettings?"返回":"设置";
            C<Button>("ReturnHelp").Content=inSettings?"返回设置":inLocalServer?"返回本地开服":changingPassword?"返回修改密码":registering?"返回注册":"返回登录";
            C<Button>("Primary").IsDefault=onAccount;
            C<Button>("AcceptSettings").IsDefault=inSettings&&!inHelp;
            C<Button>("StartLocalServer").IsDefault=inLocalServer&&!inHelp;
            UpdateFeedbackVisibility();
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
                foreach(var topic in new[]{"HelpLaunch","HelpImport","HelpIssues","HelpModUpdate"})C<Expander>(topic).IsExpanded=false;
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
        sealed class RealmLine {
            internal readonly string Address;
            internal readonly int Port;
            internal readonly int? Latency;
            internal RealmLine(string address,int port,int? latency){Address=address;Port=port;Latency=latency;}
        }
        void ClearRealmLines(bool keepExpected=false){
            C<DockPanel>("RealmLines").Visibility=Visibility.Collapsed;
            updatingRealmLines=true;
            try{C<ComboBox>("RealmLinePicker").Items.Clear();}finally{updatingRealmLines=false;}
            realmLineProof=null;
            if(!keepExpected)expectedRealmLine=null;
            realmLineCa="";
        }
        void ApplyRealmLines(Data result){
            object rawProof,rawLines;
            Uri realm;
            if(!result.TryGetValue("lineProof",out rawProof)||!(rawProof is Data)||
                !result.TryGetValue("lines",out rawLines)||!(rawLines is IList)||
                !Uri.TryCreate(probedEndpoint,UriKind.Absolute,out realm)){
                if(expectedRealmLine==null)ClearRealmLines();
                return;
            }
            var proof=(Data)rawProof;
            object wirePorts,wireEndpoints;
            if(!proof.TryGetValue("ports",out wirePorts)||!(wirePorts is IList)||!proof.TryGetValue("endpoints",out wireEndpoints)||!(wireEndpoints is IList))return;
            if(expectedRealmLine!=null&&!MatchesRealmLine(expectedRealmLine,proof)){
                ProbeStatus("线路信息已变化，请重新输入入口", "#AF7026");return;
            }
            if(((IList)rawLines).Count>9)return;
            var routes=new List<RealmLine>();
            var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(var value in (IList)rawLines){
                var row=value as Data;
                Uri endpoint;int port,latency=0;
                if(!Uri.TryCreate(Get(row,"publicTls"),UriKind.Absolute,out endpoint)||endpoint.Scheme!="https"||
                    endpoint.AbsolutePath!="/"||endpoint.Query!=""||endpoint.UserInfo!=""||endpoint.Fragment!=""||
                    !Int32.TryParse(Get(row,"port"),out port)||port!=endpoint.Port)continue;
                string origin=endpoint.GetLeftPart(UriPartial.Authority);
                bool inherited=endpoint.IdnHost==realm.IdnHost&&((IList)wirePorts).Contains(port);
                if(origin!=realm.GetLeftPart(UriPartial.Authority)&&!inherited&&!((IList)wireEndpoints).Contains(origin))continue;
                if(!seen.Add(origin))continue;
                bool online=Get(row,"status")=="online"&&Int32.TryParse(Get(row,"latencyMs"),out latency)&&latency>0;
                routes.Add(new RealmLine(DisplayAddress(endpoint.GetLeftPart(UriPartial.Authority)),port,online?(int?)latency:null));
            }
            if(!seen.Contains(realm.GetLeftPart(UriPartial.Authority)))return;
            if(expectedRealmLine!=null)expectedRealmLine=proof;
            if(routes.Count<2){ClearRealmLines(true);return;}
            realmLineProof=proof;
            realmLineCa=probedCa;
            RenderRealmLines(routes,realm);
        }
        void RenderRealmLines(List<RealmLine> routes,Uri realm){
            routes.Sort((left,right)=>{
                int byDelay=(left.Latency??Int32.MaxValue).CompareTo(right.Latency??Int32.MaxValue);
                return byDelay!=0?byDelay:left.Port.CompareTo(right.Port);
            });
            var picker=C<ComboBox>("RealmLinePicker");
            updatingRealmLines=true;
            try{
                picker.Items.Clear();
                var current=RealmAccounts.Endpoint(Address);
                for(int i=0;i<routes.Count;i++){
                    var line=routes[i];
                    var description=line.Latency.HasValue?line.Latency.Value+" ms":"不可用";
                    if(i==0&&line.Latency.HasValue)description+=" · 最低延迟";
                    var uri=new Uri(line.Address);
                    string label=String.Equals(uri.IdnHost,realm.IdnHost,StringComparison.OrdinalIgnoreCase)?"端口 "+line.Port:uri.IdnHost+":"+line.Port;
                    var item=new ComboBoxItem{Content=label+"  ·  "+description,Tag=line,IsEnabled=line.Latency.HasValue,ToolTip=line.Address};
                    picker.Items.Add(item);
                    if(RealmAccounts.Endpoint(line.Address)==current)picker.SelectedItem=item;
                }
                C<DockPanel>("RealmLines").Visibility=Visibility.Visible;
            }finally{updatingRealmLines=false;}
        }
        void MarkRealmLineUnavailable(string address){
            if(realmLineProof==null)return;
            var current=RealmAccounts.Endpoint(address);
            Uri realm;
            if(!Uri.TryCreate(current,UriKind.Absolute,out realm))return;
            var routes=new List<RealmLine>();
            foreach(ComboBoxItem item in C<ComboBox>("RealmLinePicker").Items){
                var line=(RealmLine)item.Tag;
                routes.Add(RealmAccounts.Endpoint(line.Address)==current?new RealmLine(line.Address,line.Port,null):line);
            }
            RenderRealmLines(routes,realm);
        }
        static bool MatchesRealmLine(Data left,Data right){
            if(Get(left,"leaf")!=Get(right,"leaf")||Get(left,"realmId")!=Get(right,"realmId"))return false;
            if(Get(left,"realmId")!="")return true;
            foreach(string key in new[]{"ports","endpoints"}){
                object a,b;
                if(!left.TryGetValue(key,out a)||!right.TryGetValue(key,out b)||!(a is IList)||!(b is IList))return false;
                var x=(IList)a;var y=(IList)b;
                if(x.Count!=y.Count)return false;
                for(int i=0;i<x.Count;i++)if(!Object.Equals(x[i],y[i]))return false;
            }
            return true;
        }
        void SelectRealmLine(){
            if(updatingRealmLines||busy||realmLineProof==null)return;
            var item=C<ComboBox>("RealmLinePicker").SelectedItem as ComboBoxItem;
            var line=item==null?null:item.Tag as RealmLine;
            if(line==null||!line.Latency.HasValue||RealmAccounts.Endpoint(line.Address)==RealmAccounts.Endpoint(Address))return;
            var probe=pendingProbe;pendingProbe=null;
            if(probe!=null)probe.Cancel();
            var box=C<ComboBox>("Endpoint");
            normalizingEndpoint=true;
            try{
                if(!box.Items.Contains(line.Address))box.Items.Add(line.Address);
                box.Text=line.Address;
            }finally{normalizingEndpoint=false;}
            expectedRealmLine=realmLineProof;
            InvalidateConnection();
            caOverride=realmLineCa;
            var key=RealmAccounts.Endpoint(line.Address);
            if(Get(expectedRealmLine,"realmId")==""||TextOf("Username")=="")FillAccount(key);
            else{shownRealm=key;filledUser=TextOf("Username");}
            UpdateAccountHeading();
            ProbeStatus("在线  ·  "+line.Latency.Value+" ms","#178766");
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
                probe.CancelAfter(38000);
                var payload=new Data{{"address",address},{"caFile",caOverride},{"probe",true}};
                var raw=await Execute("player_connection.py","",payload,true,probe.Token);
                probe.Token.ThrowIfCancellationRequested();
                var result=new JavaScriptSerializer().Deserialize<Data>(raw);
                if(Flag(result,"ok")){
                    probedEndpoint=Get(result,"publicTls");probedCa=Get(result,"caFile");probedNicknameCheck=Flag(result,"nicknameCheck");
                    ProbeStatus("在线  ·  "+Get(result,"latencyMs")+" ms","#178766");
                    ApplyRealmLines(result);
                    if(registering&&TextOf("Nickname")!="")QueueNicknameCheck();
                }
                else{
                    MarkRealmLineUnavailable(address);
                    switch(Get(result,"code")){
                        case "invite_required":case "trust_changed":
                            ProbeStatus("请粘贴服主发来的完整联机地址","#AF7026");break;
                        case "invite_mismatch":
                            ProbeStatus("联机地址已失效，请向服主索取新地址","#AF7026");break;
                        case "lan_unseen":
                            ProbeStatus("局域网地址 · 登录时自动连接","#178766");break;
                        case "dns_failed":ProbeStatus("域名解析失败","#B05E49");break;
                        case "connection_timeout":ProbeStatus("区服连接超时","#B05E49");break;
                        case "connection_refused":ProbeStatus("端口拒绝连接","#B05E49");break;
                        case "connection_reset":ProbeStatus("连接被对方断开","#B05E49");break;
                        case "wrong_realm":case "incompatible_endpoint":ProbeStatus("此地址未提供 OF_SF 玩家服务","#B05E49");break;
                        default:ProbeStatus("暂时无法连接","#B05E49");break;
                    }
                }
            }catch(OperationCanceledException){
                if(pendingProbe==probe&&IsLoaded){
                    MarkRealmLineUnavailable(address);
                    ProbeStatus("区服连接超时","#B05E49");
                }
            }catch(Exception){
                if(pendingProbe==probe&&IsLoaded){
                    MarkRealmLineUnavailable(address);
                    ProbeStatus("暂时无法连接","#B05E49");
                }
            }finally{
                if(pendingProbe==probe)pendingProbe=null;
                probe.Dispose();
            }
        }
        string TextOf(string id){return C<TextBox>(id).Text.Trim();}
        string Address { get { return C<ComboBox>("Endpoint").Text.Trim(); } }
        void ShowSettings(bool show){
            var scroll=C<ScrollViewer>("ContentScroll");
            if(!show&&inSettings&&settingsFromLocal){ShowLocalServer(true);return;}
            if(inSettings!=show){
                if(inSettings)settingsOffset=scroll.VerticalOffset;
                else if(inLocalServer)localServerOffset=scroll.VerticalOffset;
                else accountOffset=scroll.VerticalOffset;
                if(show)settingsFromLocal=inLocalServer;
                inLocalServer=false;
                inSettings=show;UpdatePage();view.UpdateLayout();
                scroll.ScrollToVerticalOffset(show?settingsOffset:accountOffset);
            }
            UpdateChannelHint();
            if(show)RefreshModStatusAsync(true);
        }
        void ShowLocalServer(bool show){
            var scroll=C<ScrollViewer>("ContentScroll");
            bool entering=show&&!inLocalServer;
            if(inLocalServer!=show||inSettings){
                if(inSettings)settingsOffset=scroll.VerticalOffset;
                else if(inLocalServer)localServerOffset=scroll.VerticalOffset;
                else accountOffset=scroll.VerticalOffset;
                inSettings=false;settingsFromLocal=false;
                inLocalServer=show;UpdatePage();view.UpdateLayout();
                scroll.ScrollToVerticalOffset(show?localServerOffset:accountOffset);
            }
            if(entering)RefreshLocalServerStatusAsync();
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
            UpdateAccountHeading();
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
        void UpdateAccountHeading(){
            string target=RealmAccounts.Endpoint(Address);
            bool local=target!=""&&target==RealmAccounts.Endpoint(Get(localServerState,"localUrl"));
            C<TextBlock>("Heading").Text=changingPassword?"修改密码":registering?(local?"注册本机区服账号":"注册区服账号"):
                local?"登录本机区服":reconnect?"重新登录区服":"登录区服";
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
                if(!registering&&saved[1]!=""){
                    C<PasswordBox>("Secret").Password=saved[1];
                    savedSecretFilled=true;
                    C<CheckBox>("Remember").IsChecked=true;
                }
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
            string realm=RealmAccounts.Endpoint(DisplayAddress(Get(connection,"publicTls")));
            accounts.Save(realm,
                          TextOf("Username"),C<CheckBox>("Remember").IsChecked==true?secret:"");
            shownRealm=realm;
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
        void ResetIdentity(){
            session=null;proof="";ClearChallenge();
            if(!busy&&launchSteps!=null)Status("");
        }
        void InvalidateConnection(){connection=null;verifiedInput="";probedEndpoint="";probedCa="";probedNicknameCheck=false;ResetIdentity();}
        static string DisplayAddress(string uri){
            Uri value;
            if(!Uri.TryCreate(uri,UriKind.Absolute,out value)||value.Scheme!="https"||value.Port<1||
               value.AbsolutePath!="/"||value.Query!=""||value.UserInfo!=""||value.Fragment!="")return "";
            string origin=uri.Trim().TrimEnd('/');
            string authority=origin.Substring(origin.IndexOf("://",StringComparison.Ordinal)+3);
            bool explicitPort=authority.LastIndexOf(':')>authority.LastIndexOf(']');
            return explicitPort?origin:origin+":443";
        }
        static string DisplaySavedEndpoint(Data record,bool recoverLegacy=false){
            string address=DisplayAddress(Get(record,"publicTls"));
            string fingerprint=RealmAccounts.InviteFingerprint(Get(record,"inviteFingerprint"));
            if(fingerprint==""&&recoverLegacy&&address!=""&&!record.ContainsKey("inviteFingerprint")&&!record.ContainsKey("lineProof"))
                fingerprint=LegacyInviteFingerprint(address,Get(record,"caFile"));
            return address==""||fingerprint==""?address:address+RealmAccounts.InviteMarker+fingerprint;
        }
        static bool CanRestoreLegacyInvite(string address){
            var uri=new Uri(address);
            if(uri.HostNameType==UriHostNameType.Dns)return Uri.CheckHostName(uri.IdnHost)==UriHostNameType.Dns;
            IPAddress ip;
            if(!IPAddress.TryParse(uri.IdnHost.Trim('[',']'),out ip)||IPAddress.IsLoopback(ip))return false;
            byte[] bytes=ip.GetAddressBytes();
            // Older profiles use the same certificate filenames for invitations and LAN first-use trust.
            if(bytes.Length==16)return (bytes[0]&0xfe)!=0xfc;
            int a=bytes[0],b=bytes[1];
            return a!=10&&!(a==172&&b>=16&&b<32)&&!(a==192&&b==168);
        }
        static string LegacyInviteFingerprint(string address,string caFile){
            if(caFile==""||!CanRestoreLegacyInvite(address))return "";
            const string prefix="of-leaf-",suffix=".pem";
            const string begin="-----BEGIN CERTIFICATE-----",end="-----END CERTIFICATE-----";
            try{
                string profile=Environment.GetEnvironmentVariable("LOCALAPPDATA");
                if(String.IsNullOrEmpty(profile)||!Path.IsPathRooted(caFile))return "";
                string path=Path.GetFullPath(caFile);
                string name=Path.GetFileName(path);
                if(name.Length!=prefix.Length+64+suffix.Length||!name.StartsWith(prefix,StringComparison.Ordinal)||
                   !name.EndsWith(suffix,StringComparison.Ordinal))return "";
                string fingerprint=RealmAccounts.InviteFingerprint(name.Substring(prefix.Length,64));
                string expected=Path.GetFullPath(Path.Combine(profile,"OF_SF","Certificates",name));
                if(fingerprint==""||!String.Equals(path,expected,StringComparison.OrdinalIgnoreCase))return "";
                var cache=new FileInfo(path);
                if(!cache.Exists||cache.Length>65536)return "";
                string pem=File.ReadAllText(path,Encoding.ASCII).Trim();
                if(!pem.StartsWith(begin,StringComparison.Ordinal)||!pem.EndsWith(end,StringComparison.Ordinal))return "";
                byte[] der=Convert.FromBase64String(pem.Substring(begin.Length,pem.Length-begin.Length-end.Length));
                if(der.Length==0||X509Certificate2.GetCertContentType(der)!=X509ContentType.Cert)return "";
                using(var hash=SHA256.Create()){
                    string found=BitConverter.ToString(hash.ComputeHash(der)).Replace("-","").ToLowerInvariant();
                    return fingerprint==found?fingerprint:"";
                }
            }catch(IOException){}catch(UnauthorizedAccessException){}catch(ArgumentException){}catch(FormatException){}catch(NotSupportedException){}catch(CryptographicException){}
            return "";
        }
        void AddEndpointHistory(string address,bool select=false){
            string origin=RealmAccounts.Endpoint(address);
            if(origin=="")return;
            var box=C<ComboBox>("Endpoint");
            normalizingEndpoint=true;
            try{
                for(int i=box.Items.Count-1;i>=0;i--){
                    string previous=box.Items[i] as string;
                    if(previous!=address&&RealmAccounts.Endpoint(previous)==origin)box.Items.RemoveAt(i);
                }
                if(!box.Items.Contains(address))box.Items.Add(address);
                if(select&&box.Text!=address)box.Text=address;
            }finally{normalizingEndpoint=false;}
        }
        void Restore(){
            try{
                var file=Path.Combine(root,"player-settings.json");
                Data saved=File.Exists(file)?new JavaScriptSerializer().Deserialize<Data>(File.ReadAllText(file,Encoding.UTF8)):new Data();
                if(!File.Exists(file))saved=LegacyPreset()??saved;
                C<TextBox>("Source").Text=Get(saved,"source");C<TextBox>("Work").Text=Get(saved,"base");
                foreach(ComboBoxItem mode in C<ComboBox>("DisplayMode").Items)
                    if((string)mode.Tag==Get(saved,"display"))C<ComboBox>("DisplayMode").SelectedItem=mode;
                C<CheckBox>("AutoUpdate").IsChecked=!BuildChannel.Experimental&&(!saved.ContainsKey("autoUpdate")||Flag(saved,"autoUpdate"));
                UpdateChannelHint();
                object history;
                if(saved.TryGetValue("servers",out history)&&history is IEnumerable)
                    foreach(object obj in (IEnumerable)history)AddEndpointHistory(DisplaySavedEndpoint(obj as Data,true));
                string current=DisplaySavedEndpoint(saved,true);
                if(current!=""){
                    AddEndpointHistory(current,true);caOverride=Get(saved,"caFile");
                    object proof;if(saved.TryGetValue("lineProof",out proof))expectedRealmLine=proof as Data;
                }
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
        internal sealed class DialogOwner : Forms.IWin32Window {
            public IntPtr Handle {get;private set;}
            internal DialogOwner(Window w){Handle=new WindowInteropHelper(w).Handle;}
        }
        async Task<Data> Json(string module,Data data,Action<string> progress=null){
            string text=await Execute(module,"",data,true,progress:progress);
            return new JavaScriptSerializer().Deserialize<Data>(text);
        }
        async Task<string> ReadProgress(StreamReader stream,Action<string> progress){
            const string prefix="OF_PROGRESS ";
            var errors=new StringBuilder();
            var serializer=new JavaScriptSerializer();
            string line;
            while((line=await stream.ReadLineAsync().ConfigureAwait(false))!=null){
                if(line.StartsWith(prefix,StringComparison.Ordinal)&&line.Length<=4096){
                    try{
                        var message=serializer.Deserialize<string>(line.Substring(prefix.Length));
                        if(!String.IsNullOrEmpty(message))_ = Dispatcher.BeginInvoke(progress,message);
                        continue;
                    }catch(ArgumentException){}catch(InvalidOperationException){}
                }
                errors.AppendLine(line);
            }
            return errors.ToString();
        }
        async Task<string> Execute(string module,string action,Data data,bool json,CancellationToken cancellation=default(CancellationToken),Action<string> progress=null){
            bool receiving=true;
            if(progress!=null){
                data=new Data(data);
                data["progress"]=true;
            }
            try{
                return await Task.Run(delegate{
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
                        var output=process.StandardOutput.ReadToEndAsync();
                        var error=progress==null?process.StandardError.ReadToEndAsync():ReadProgress(process.StandardError,message=>{
                            if(receiving&&IsLoaded)progress(message);
                        });
                        var bytes=Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(data));
                        try{process.StandardInput.BaseStream.Write(bytes,0,bytes.Length);}finally{Array.Clear(bytes,0,bytes.Length);process.StandardInput.Close();}
                        process.WaitForExit();
                        cancellation.ThrowIfCancellationRequested();
                        if(progress!=null)error.GetAwaiter().GetResult();
                        if(process.ExitCode!=0){
                            if(json)throw new IOException("账号服务未完成请求。");
                            var failure=error.Result.Trim();
                            throw new IOException(failure.Length>0?failure:"本机操作未完成。请查看启动器日志后重试。");
                        }
                        return output.Result;
                    }
                });
            }finally{receiving=false;}
        }
        internal void Render(string file){
            UpdateLayout();
            var bitmap=new RenderTargetBitmap((int)view.ActualWidth,(int)view.ActualHeight,96,96,PixelFormats.Pbgra32);
            bitmap.Render(view);var png=new PngBitmapEncoder();png.Frames.Add(BitmapFrame.Create(bitmap));
            using(var output=File.Create(file))png.Save(output);
        }
        internal void Preview(string mode){
            if(mode=="register")SetMode(true,false);
            else if(mode=="settings")ShowSettings(true);
            else if(mode=="help")ShowHelp(true);
            else if(mode=="launch-progress"){
                busy=true;
                StartLaunchProgress(GameLaunchStages,"正在检查区服连接…");
                AdvanceLaunchProgress("environment","正在校验随包提供的 .NET 6.0.36 便携运行时…");
                busy=false;
            }
            else if(mode=="local"){
                ShowLocalServer(true);
                ApplyLocalServerState(new Data{{"port",18443},{"running",false}},true);
            }
        }
        internal bool Check(){
            return Title=="登陆器"&&C<Image>("Artwork").Source!=null&&C<Button>("Primary").IsVisible&&C<PasswordBox>("Secret")!=null&&C<ComboBox>("Endpoint").IsEditable&&C<TextBlock>("ChannelLoginHint")!=null&&C<Button>("LocalServerBtn")!=null&&C<Button>("CheckUpdateBtn")!=null&&C<Button>("ImportExtraMod")!=null&&OfSfImport.ImportWindow.CheckLayout();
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
