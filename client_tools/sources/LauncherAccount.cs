using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Media;
using System.Windows.Threading;

namespace OfSfPlayer {
    using Data = Dictionary<string,object>;

    internal sealed partial class PlayerWindow {
        static readonly string[][] GameLaunchStages = {
            new[]{"connection","核对区服"}, new[]{"environment","准备环境"}, new[]{"account","验证账号"},
            new[]{"resources","同步区服"}, new[]{"client","启动游戏"}
        };
        enum LaunchState { Running, Waiting, Failed, Complete }
        sealed class LaunchStep {
            internal readonly string Id, Label;
            internal readonly Border Segment;
            internal readonly TextBlock Caption;
            internal LaunchStep(string id,string label){
                Id=id;Label=label;
                Segment=new Border{Height=4,CornerRadius=new CornerRadius(2),VerticalAlignment=VerticalAlignment.Center};
                Caption=new TextBlock{Text=label,FontSize=10.5,Margin=new Thickness(0,3,0,0),TextWrapping=TextWrapping.Wrap};
            }
        }
        readonly Stopwatch launchStageClock=new Stopwatch();
        DispatcherTimer launchProgressTimer;
        LaunchStep[] launchSteps;
        int launchStageIndex;
        LaunchState launchStageState;

        void StartLaunchProgress(string[][] stages,string detail){
            ClearLaunchProgress();
            var steps=C<UniformGrid>("LaunchProgressSteps");
            launchSteps=stages.Select(stage=>new LaunchStep(stage[0],stage[1])).ToArray();
            foreach(var step in launchSteps){
                var cell=new StackPanel{Margin=new Thickness(2,0,2,0)};
                cell.Children.Add(new Grid{Height=6,Children={step.Segment}});
                cell.Children.Add(step.Caption);
                steps.Children.Add(cell);
            }
            if(launchProgressTimer==null){
                launchProgressTimer=new DispatcherTimer{Interval=TimeSpan.FromSeconds(1)};
                launchProgressTimer.Tick+=delegate{UpdateLaunchTime();};
            }
            launchStageIndex=0;
            C<StackPanel>("LaunchProgress").Visibility=Visibility.Visible;
            SetLaunchState(LaunchState.Running);
            Status(detail);
        }
        void ClearLaunchProgress(){
            if(launchSteps==null)return;
            launchProgressTimer.Stop();
            launchStageClock.Reset();
            launchSteps=null;
            C<StackPanel>("LaunchProgress").Visibility=Visibility.Collapsed;
            C<UniformGrid>("LaunchProgressSteps").Children.Clear();
            UpdateFeedbackVisibility();
        }
        void AdvanceLaunchProgress(string stage,string detail){
            if(launchSteps==null||launchStageState==LaunchState.Failed||launchStageState==LaunchState.Complete)return;
            int index=Array.FindIndex(launchSteps,step=>step.Id==stage);
            if(index<launchStageIndex)return;
            if(index>launchStageIndex){
                launchStageIndex=index;
                launchStageClock.Reset();
                SetLaunchState(LaunchState.Running);
            }
            Status(detail);
        }
        void SetLaunchState(LaunchState state){
            if(launchSteps==null)return;
            launchStageState=state;
            if(state==LaunchState.Running){launchStageClock.Start();launchProgressTimer.Start();}
            else{launchStageClock.Stop();launchProgressTimer.Stop();}
            string label=launchSteps[launchStageIndex].Label;
            var title=C<TextBlock>("LaunchProgressTitle");
            switch(state){
                case LaunchState.Waiting:title.Text="等待操作 · "+label;break;
                case LaunchState.Failed:title.Text=label+"未完成";break;
                case LaunchState.Complete:title.Text=launchSteps[launchStageIndex].Id=="client"?"已交给游戏继续连接":"已完成 · "+label;break;
                default:title.Text=launchSteps.Length>1?"第 "+(launchStageIndex+1)+" / "+launchSteps.Length+" 阶段 · "+label:label+"进行中";break;
            }
            string activeColor=state==LaunchState.Failed?"#A1362E":state==LaunchState.Waiting?"#8B571A":"#126B57";
            title.Foreground=Brush(activeColor);
            for(int i=0;i<launchSteps.Length;i++){
                var step=launchSteps[i];
                bool done=state==LaunchState.Complete||i<launchStageIndex;
                bool current=!done&&i==launchStageIndex;
                string caption=done?"已完成":current?(state==LaunchState.Failed?"未完成":state==LaunchState.Waiting?"等待操作":"进行中"):"待开始";
                step.Segment.Height=current?6:4;
                step.Segment.Background=Brush(done?"#508B76":current?activeColor:"#C7D9D0");
                step.Caption.Foreground=Brush(done?"#2D6656":current?activeColor:"#536A60");
                step.Caption.FontWeight=current?FontWeights.SemiBold:FontWeights.Normal;
                AutomationProperties.SetName(step.Caption,step.Label+"，"+caption);
            }
            UpdateLaunchTime();
        }
        void UpdateLaunchTime(){
            var elapsed=launchStageClock.Elapsed;
            string value=elapsed.TotalMinutes>=1?(int)elapsed.TotalMinutes+" 分 "+elapsed.Seconds+" 秒":elapsed.Seconds+" 秒";
            C<TextBlock>("LaunchProgressTime").Text="本阶段 "+value;
        }

        static string Error(Data response) {
            string message=Get(response,"message");
            if(message!="")return message;
            switch(Get(response,"code")){
                case "captcha_invalid":return "验证码错误或已过期，请换一张重试。";
                case "captcha_required":return "请输入图片验证码。";
                case "invalid_credentials":return "账号或密码错误。";
                case "username_taken":return "账号已注册，可切换到登录。";
                case "invalid_nickname":return "请输入 1–16 个可见字符作为角色名，也可以留空让区服取名。";
                case "nickname_taken":return "角色名已被使用，请另选一个。";
                case "registration_closed":return "服主已关闭注册。";
                case "invalid_username":case "invalid_account":return "账号须为 3–40 位汉字、英文字母、数字、下划线、点或短横线。";
                case "password_unchanged":return "新密码须与当前密码不同。";
                case "invalid_password":return "密码长度须为 8–128 个字符。";
                case "rate_limited":return "操作频繁，请稍后再试。";
                case "invite_required":case "trust_changed":return "请粘贴服主发来的完整联机地址。";
                case "invite_mismatch":return "联机地址已失效，请向服主索取新地址。";
                case "dns_failed":return "区服域名无法解析，请核对地址。";
                case "connection_timeout":return "区服连接超时，请确认区服在线后重试。";
                case "connection_refused":return "区服端口拒绝连接，请核对端口和服务器状态。";
                case "connection_reset":return "区服连接被对方断开，请核对端口和服务器状态。";
                case "wrong_realm":case "incompatible_endpoint":return "此地址未提供兼容的 OF_SF 玩家区服。";
                default:return Get(response,"status")=="429"?"请求过于频繁，请稍后再试。":"区服未完成请求（"+Get(response,"code")+"）。";
            }
        }
        async Task EnsureConnection(bool test) {
            if(RealmAccounts.Endpoint(Address)=="")throw new IOException("请填写有效的服务器地址或粘贴服主发来的联机地址。");
            if(!test&&connection!=null&&verifiedInput==Address)return;
            var input=new Data{{"address",Address},{"caFile",caOverride},{"inspectCatalog",test}};
            if(expectedRealmLine!=null)input["expectedLine"]=expectedRealmLine;
            Status("正在检查区服连接…");
            var result=await Json("player_connection.py",input);
            if(!Flag(result,"ok"))throw new IOException(Error(result));
            string display=DisplaySavedEndpoint(result);
            if(display=="")throw new IOException("区服返回了无效的服务器地址。");
            if(Flag(result,"trustReplaced")){
                if(savedSecretFilled)C<PasswordBox>("Secret").Clear();
                ResetIdentity();
                accounts.ForgetPassword(RealmAccounts.Endpoint(Address));
            }
            AddEndpointHistory(display,true);
            object updatedLine;
            if(expectedRealmLine!=null&&result.TryGetValue("lineProof",out updatedLine)&&updatedLine is Data)
                expectedRealmLine=(Data)updatedLine;
            verifiedInput=Address;caOverride=Get(result,"caFile");connection=result;
            var probe=pendingProbe;pendingProbe=null;
            if(probe!=null)probe.Cancel();
            probedEndpoint=Get(result,"publicTls");probedCa=caOverride;probedNicknameCheck=Flag(result,"nicknameCheck");
            if(!C<TextBlock>("ProbeText").Text.StartsWith("在线"))ProbeStatus("在线","#178766");
        }
        Data Config(){
            var mode=(ComboBoxItem)C<ComboBox>("DisplayMode").SelectedItem;
            var ca=Get(connection,"caFile");
            var activeCa=Get(connection,"connectionCaFile");
            var config=new Data{{"source",TextOf("Source")},{"base",TextOf("Work")},{"publicTls",Get(connection,"publicTls")},
                                {"caFile",activeCa==""?ca:activeCa},{"savedCaFile",ca},{"display",(string)mode.Tag},
                                {"autoUpdate",C<CheckBox>("AutoUpdate").IsChecked==true}};
            if(connection!=null&&expectedRealmLine!=null)config["lineProof"]=expectedRealmLine;
            return config;
        }
        async Task<Data> Api(string action,Data data){
            data["server"]=Config();data["action"]=action;
            try{return await Json("private_account_api.py",data);}finally{data.Clear();}
        }
        async Task NewChallenge(string type,string next){
            var doc=await Api("challenge",new Data{{"username",TextOf("Username")},{"purpose",type}});
            if(!Flag(doc,"ok"))throw new IOException(Error(doc));
            using(var image=new MemoryStream(Convert.FromBase64String(Get(doc,"image_png"))))C<Image>("CaptchaImage").Source=Bitmap(image);
            challenge=Get(doc,"challenge_id");purpose=type;pending=next;C<TextBox>("Answer").Clear();C<StackPanel>("CaptchaPanel").Visibility=Visibility.Visible;
            Caption();Status("请填写图片中的验证码后继续。");
        }
        internal static Window FirstProfileWindow(string suggested,Func<string,string,Task<string>> save) {
            return FirstProfileWindow(suggested,save,null);
        }
        internal static Window FirstProfileWindow(string suggested,Func<string,string,Task<string>> save,Func<string,CancellationToken,Task<Data>> checkNickname) {
            var dialog=new Window {
                Title="首次角色资料", Width=396, SizeToContent=SizeToContent.Height,
                ResizeMode=ResizeMode.NoResize, WindowStartupLocation=WindowStartupLocation.CenterOwner,
                FontFamily=new FontFamily("Microsoft YaHei UI"), Background=Brush("#F7FAF7")
            };
            var panel=new StackPanel { Margin=new Thickness(24) };
            dialog.Content=panel;
            panel.Children.Add(new TextBlock {Text="设置队长资料",FontSize=23,FontWeight=FontWeights.SemiBold,Foreground=Brush("#162A24")});
            panel.Children.Add(new TextBlock {Text="角色名（全服不可重名）",Margin=new Thickness(0,16,0,5),FontSize=12.5,FontWeight=FontWeights.SemiBold,Foreground=Brush("#3D544A")});
            var name=new TextBox {Name="ProfileName",Text=suggested,MaxLength=32,Padding=new Thickness(8,6,8,6),MinHeight=36,VerticalContentAlignment=VerticalAlignment.Center,FontSize=13.5};
            panel.Children.Add(name);
            var nameStatus=new TextBlock {Name="ProfileNameStatus",Text=checkNickname==null?"":"修改后会自动检查角色名是否重名",FontSize=11.5,Foreground=Brush("#6A7C73"),TextWrapping=TextWrapping.Wrap,Margin=new Thickness(2,4,0,0),Visibility=checkNickname==null?Visibility.Collapsed:Visibility.Visible};
            panel.Children.Add(nameStatus);
            panel.Children.Add(new TextBlock {Text="生日",Margin=new Thickness(0,12,0,5),FontSize=12.5,FontWeight=FontWeights.SemiBold,Foreground=Brush("#3D544A")});
            var row=new StackPanel {Orientation=Orientation.Horizontal};
            var month=new ComboBox {Name="ProfileMonth",ItemsSource=Enumerable.Range(1,12),Width=78,MinHeight=32};
            var day=new ComboBox {Name="ProfileDay",IsEnabled=false,Width=78,MinHeight=32};
            row.Children.Add(month);
            row.Children.Add(new TextBlock {Text="月",VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(6,0,16,0)});
            row.Children.Add(day);
            row.Children.Add(new TextBlock {Text="日",VerticalAlignment=VerticalAlignment.Center,Margin=new Thickness(6,0,0,0)});
            panel.Children.Add(row);
            var feedback=new TextBlock {Name="ProfileFeedback",TextWrapping=TextWrapping.Wrap,Foreground=Brush("#A1362E"),Margin=new Thickness(0,8,0,0)};
            panel.Children.Add(feedback);
            var actions=new StackPanel {Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Right,Margin=new Thickness(0,14,0,0)};
            var later=new Button {Content="稍后填写",IsCancel=true,Padding=new Thickness(14,7,14,7)};
            var confirm=new Button {Name="SaveProfile",Content="保存资料",IsDefault=true,IsEnabled=false,
                Background=Brush("#126B57"),Foreground=Brush("#FFFFFF"),Padding=new Thickness(14,7,14,7),Margin=new Thickness(8,0,0,0)};
            actions.Children.Add(later);actions.Children.Add(confirm);panel.Children.Add(actions);
            bool nameBlocked=false;
            CancellationTokenSource pendingCheck=null;
            Action validate=delegate {
                confirm.IsEnabled=!nameBlocked && !String.IsNullOrWhiteSpace(name.Text) && month.SelectedItem!=null && day.SelectedItem!=null;
            };
            month.SelectionChanged+=delegate {
                var savedDay=day.SelectedItem;
                int days=month.SelectedItem==null?0:DateTime.DaysInMonth(2000,(int)month.SelectedItem);
                day.ItemsSource=Enumerable.Range(1,days);
                day.IsEnabled=days>0;
                if(savedDay!=null && (int)savedDay<=days)day.SelectedItem=savedDay;
                validate();
            };
            day.SelectionChanged+=delegate {validate();};
            name.TextChanged+=async delegate {
                if(pendingCheck!=null){pendingCheck.Cancel();pendingCheck=null;}
                nameBlocked=false;
                string value=name.Text.Trim();
                if(checkNickname==null){validate();return;}
                if(value==""){nameStatus.Text="请输入角色名";nameStatus.Foreground=Brush("#A1362E");validate();return;}
                if(!ValidNicknameFormat(value)){nameBlocked=true;nameStatus.Text="✕ 角色名须为 1–16 个可见字符";nameStatus.Foreground=Brush("#B3362B");validate();return;}
                validate();
                var cts=new CancellationTokenSource();pendingCheck=cts;
                try{
                    nameStatus.Text="正在检查角色名是否可用…";nameStatus.Foreground=Brush("#9C6B21");
                    await Task.Delay(550,cts.Token);
                    cts.CancelAfter(9000);
                    var reply=await checkNickname(value,cts.Token);
                    if(pendingCheck!=cts||name.Text.Trim()!=value)return;
                    if(Flag(reply,"ok")){
                        if(Flag(reply,"available")){nameBlocked=false;nameStatus.Text="✓ 该角色名可用";nameStatus.Foreground=Brush("#177A5C");}
                        else if(Get(reply,"code")=="nickname_taken"){nameBlocked=true;nameStatus.Text="✕ 角色名已被使用，请换一个";nameStatus.Foreground=Brush("#B3362B");}
                        else{nameBlocked=true;nameStatus.Text="✕ 角色名须为 1–16 个可见字符";nameStatus.Foreground=Brush("#B3362B");}
                    }else{
                        string code=Get(reply,"code");
                        nameStatus.Text=code=="unsupported_nickname_check"?"保存时由区服校验是否重名":code=="rate_limited"?"检查较频繁，请稍后再试":"暂时无法检查，保存时由区服校验";
                        nameStatus.Foreground=Brush("#6A7C73");
                    }
                    validate();
                }catch(OperationCanceledException){
                }catch(Exception){
                    if(pendingCheck==cts){nameStatus.Text="暂时无法检查，保存时由区服校验";nameStatus.Foreground=Brush("#6A7C73");}
                }finally{
                    if(pendingCheck==cts)pendingCheck=null;
                    cts.Dispose();
                }
            };
            bool saving=false;
            dialog.Closing+=delegate(object sender,System.ComponentModel.CancelEventArgs args){if(saving)args.Cancel=true;};
            dialog.Closed+=delegate{if(pendingCheck!=null){pendingCheck.Cancel();pendingCheck=null;}};
            confirm.Click+=async delegate {
                if(saving || !confirm.IsEnabled)return;
                saving=true;panel.IsEnabled=false;
                try {
                    var birthday=new DateTime(2000,(int)month.SelectedItem,(int)day.SelectedItem);
                    feedback.Text=await save(name.Text.Trim(),birthday.ToString("yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture));
                    if(String.IsNullOrEmpty(feedback.Text)) {saving=false;dialog.DialogResult=true;}
                } catch(OperationCanceledException) {saving=false;dialog.DialogResult=false;}
                catch(Exception error) {feedback.Text=error.Message;}
                finally {saving=false;panel.IsEnabled=true;}
            };
            dialog.Loaded+=delegate {name.Focus();name.SelectAll();};
            return dialog;
        }

        async Task<bool> Auth(string action) {
            bool importing=action=="import";
            if(action!="register"&&session!=null&&C<PasswordBox>("Secret").Password.Length==0&&!registering&&DateTime.UtcNow<(importing?importUntil:playUntil))return true;
            bool create=action=="register"||(importing&&registering);
            string type=create?"register":"login";
            var form=new Data{{"username",TextOf("Username")},{"password",C<PasswordBox>("Secret").Password},{"nickname",create?TextOf("Nickname"):""}};
            if(create && nicknameBlocked && TextOf("Nickname")!="")throw new IOException("当前填写的角色名已被使用或格式无效，请修改后再注册。");
            if(Get(form,"password")=="")throw new IOException("请输入本区服的密码。");
            if(proof!="")form["account_proof"]=proof;
            if(challenge!=""&&purpose==type){
                if(TextOf("Answer")==""){Status("请先填写图片验证码。");return false;}
                form["challenge_id"]=challenge; form["answer"]=TextOf("Answer");
            }
            Status(create?"正在创建区服账号…":"正在验证区服账号…");
            var receipt=await Api(type,form);proof="";
            if(!Flag(receipt,"ok")){
                string code=Get(receipt,"code");
                if(code=="captcha_required"||code=="captcha_invalid"){
                    await NewChallenge(type,action);
                    if(code=="captcha_invalid")Status("验证码错误或已过期。请填写新图片中的字符。");
                    return false;
                }
                ClearChallenge();throw new IOException(Error(receipt));
            }
            string requestedName=TextOf("Nickname");
            if(create && requestedName.Length>0 && requestedName.Normalize()!=Get(receipt,"nickname").Normalize()){
                ResetIdentity();
                throw new IOException("区服返回的角色名与填写的不一致。请用这个账号登录，核对角色后再继续。");
            }
            if(Flag(receipt,"first_profile_required")){
                string slot=Get(receipt,"slot");
                string retry="角色资料尚未保存。下次登录可继续填写。";
                var profile=FirstProfileWindow(Get(receipt,"nickname"),async (name,birthday)=>{
                    var reply=await Api("login",new Data {
                        {"username",TextOf("Username")},{"password",C<PasswordBox>("Secret").Password},
                        {"first_profile",new Data {{"nickname",name},{"birthday",birthday}}}
                    });
                    if(!Flag(reply,"ok")){
                        string code=Get(reply,"code");
                        if(code=="nickname_taken")return "角色名已被使用，请另选一个。";
                        if(code=="invalid_nickname")return "角色名需为 1–16 个可见字符。";
                        if(code=="invalid_birthday")return "请选择有效的月和日。";
                        if(code=="first_profile_closed" || code=="captcha_required" || code=="captcha_invalid"){
                            retry="请重新登录，区服将核对当前角色资料。";
                            throw new OperationCanceledException();
                        }
                        return Error(reply);
                    }
                    if(Get(reply,"slot")!=slot || Get(reply,"nickname").Normalize()!=name.Normalize() || Flag(reply,"first_profile_required"))
                        return "区服未确认本次资料，请重试。";
                    receipt=reply;
                    return "";
                },(candidate,token)=>CheckNicknameOnServer(candidate,slot,token));
                profile.Owner=this;
                if(action=="play"){
                    Status("请在弹出的窗口填写首次角色资料。");
                    SetLaunchState(LaunchState.Waiting);
                }
                if(profile.ShowDialog()!=true){ResetIdentity();SetMode(false,true);Status(retry);return false;}
            }
            try{RememberSuccess(C<PasswordBox>("Secret").Password);}
            catch(Exception){Status("账号已验证。Windows 无法保存本次账号设置。");}
            C<PasswordBox>("Secret").Clear();session=receipt;
            int ttl;Int32.TryParse(Get(receipt,"expires_in"),out ttl);playUntil=DateTime.UtcNow.AddSeconds(Math.Min(Math.Max(0,ttl),86400));
            Int32.TryParse(Get(receipt,"import_expires_in"),out ttl);importUntil=DateTime.UtcNow.AddSeconds(Math.Min(Math.Max(0,ttl),900));
            ClearChallenge();SetMode(false,true);return true;
        }
        async Task UpdatePassword(){
            if(!Flag(connection,"passwordChange"))throw new IOException("此区服尚未支持玩家修改密码，请联系管理员。");
            string next=C<PasswordBox>("NewPassword").Password;
            string old=C<PasswordBox>("Secret").Password;
            if(old.Length==0)throw new IOException("请输入当前密码。");
            int length=next.Count(c=>!Char.IsLowSurrogate(c));
            if(length<8||length>128)throw new IOException("新密码长度须为 8–128 个字符。");
            if(next==old)throw new IOException("新密码须与当前密码不同。");
            if(next!=C<PasswordBox>("ConfirmPassword").Password)throw new IOException("两次输入的新密码不一致。");
            var data=new Data{{"username",TextOf("Username")},{"password",old},{"new_password",next}};
            if(challenge!=""&&purpose=="change-password"){
                if(TextOf("Answer")==""){Status("请填写验证码。");return;}
                data["challenge_id"]=challenge;data["answer"]=TextOf("Answer");
            }
            var reply=await Api("change-password",data);
            if(!Flag(reply,"ok")){
                if(Get(reply,"code")=="captcha_required"||Get(reply,"code")=="captcha_invalid"){
                    await NewChallenge("change-password","change-password");return;
                }
                throw new IOException(Error(reply));
            }
            C<PasswordBox>("Secret").Clear();SetPasswordMode(false);ResetIdentity();
            try{RememberSuccess(next);}catch(Exception){
                Status("密码已修改，请用新密码登录。Windows 本机账号记录更新失败。");return;
            }
            if(C<CheckBox>("Remember").IsChecked==true)C<PasswordBox>("Secret").Password=next;
            Status("密码已修改，请用新密码重新登录。");
        }
        async void QueueStartupUpdateCheck(){
            if(BuildChannel.Experimental||demo||C<CheckBox>("AutoUpdate").IsChecked!=true)return;
            if(Environment.GetEnvironmentVariable("OF_DISABLE_UPDATE_CHECK")=="1")return;
            var cts=new CancellationTokenSource();
            pendingUpdateCheck=cts;
            try{
                await Task.Delay(1500,cts.Token);
                cts.CancelAfter(12000);
                var raw=await Execute("player_update.py","",new Data{{"action","check"},{"currentVersion",CurrentVersion()}},true,cts.Token);
                if(cts.IsCancellationRequested||!IsLoaded)return;
                var info=new System.Web.Script.Serialization.JavaScriptSerializer().Deserialize<Data>(raw);
                if(Flag(info,"ok"))ApplyUpdateInfo(info,true);
            }catch(Exception){
            }finally{
                if(pendingUpdateCheck==cts)pendingUpdateCheck=null;
                cts.Dispose();
            }
        }
        void ApplyUpdateInfo(Data info,bool silent){
            bool avail=Flag(info,"updateAvailable");
            string latest=Get(info,"latestVersion");
            if(avail){
                latestUpdate=info;
                C<Button>("ApplyUpdateBtn").IsEnabled=true;
                C<TextBlock>("UpdateSettingsText").Text="发现新版本 "+latest+"（当前 v"+CurrentVersion()+"），点击「立即更新」即可校验 SHA-256 并原位升级。";
                C<TextBlock>("UpdateBannerText").Text="发现新版本 "+latest+"，支持一键自动更新";
                if(!updateDismissed)C<Border>("UpdateBanner").Visibility=Visibility.Visible;
                if(!silent)Status("发现新版本 "+latest+"，可点击「立即更新」升级。");
            }else{
                latestUpdate=null;
                C<Button>("ApplyUpdateBtn").IsEnabled=false;
                C<Border>("UpdateBanner").Visibility=Visibility.Collapsed;
                C<TextBlock>("UpdateSettingsText").Text="当前已是最新版本（v"+CurrentVersion()+"）。";
                if(!silent)Status("当前已是最新版本（v"+CurrentVersion()+"）。");
            }
        }
        async Task CheckUpdatesManual(){
            Status("正在连接 GitHub 检查最新版本…");
            var info=await Json("player_update.py",new Data{{"action","check"},{"currentVersion",CurrentVersion()}});
            if(!Flag(info,"ok"))throw new IOException(Error(info));
            updateDismissed=false;
            ApplyUpdateInfo(info,false);
        }
        async Task ApplyUpdateAction(){
            if(latestUpdate==null){
                Status("正在核对 GitHub 最新版本…");
                var info=await Json("player_update.py",new Data{{"action","check"},{"currentVersion",CurrentVersion()}});
                if(!Flag(info,"ok"))throw new IOException(Error(info));
                ApplyUpdateInfo(info,true);
                if(latestUpdate==null){Status("当前已是最新版本（v"+CurrentVersion()+"）。");return;}
            }
            string latest=Get(latestUpdate,"latestVersion");
            string notes=Get(latestUpdate,"notes");
            string summary=notes.Length>260?notes.Substring(0,260)+"…":notes;
            if(MessageBox.Show(this,"即将从 GitHub 下载并校验 "+latest+"，自动原位更新并重启登陆器（已有连接设置、游戏副本与本地服务器存档均会保留）。\n\n"+summary,
                "自动更新至 "+latest,MessageBoxButton.YesNo,MessageBoxImage.Information)!=MessageBoxResult.Yes)return;
            Status("正在从 GitHub 下载并校验 "+latest+"（请稍候，约 60 MB）…");
            var res=await Json("player_update.py",new Data{
                {"action","apply"},{"currentVersion",CurrentVersion()},
                {"pid",System.Diagnostics.Process.GetCurrentProcess().Id}
            });
            if(!Flag(res,"ok"))throw new IOException(Error(res));
            if(!Flag(res,"updated")){Status(Get(res,"message"));return;}
            Status("更新包校验通过，正在关闭并重启至 "+latest+"…");
            busy=false;
            Application.Current.Shutdown();
        }
        bool refreshingLocalServer;
        async void RefreshLocalServerStatusAsync(){
            if(demo||refreshingLocalServer)return;
            refreshingLocalServer=true;
            C<Button>("StartLocalServer").IsEnabled=false;
            C<Border>("ServerConfigCard").IsEnabled=false;
            C<Border>("ServerManagementCard").IsEnabled=false;
            C<Border>("ServerShareCard").IsEnabled=false;
            try{
                var info=await Json("player_local_server.py",new Data{{"action","status"}});
                if(!Flag(info,"ok"))throw new IOException(Error(info));
                if(IsLoaded)ApplyLocalServerState(info,localServerState==null||Flag(info,"running")!=Flag(localServerState,"running"));
            }catch(Exception){
                C<TextBlock>("ServerBadgeText").Text="状态读取失败";
                C<TextBlock>("LocalServerHint").Text="可再次点击下方按钮尝试启动。";
            }finally{
                refreshingLocalServer=false;
                C<Button>("StartLocalServer").IsEnabled=true;
                C<Border>("ServerConfigCard").IsEnabled=true;
                C<Border>("ServerManagementCard").IsEnabled=true;
                C<Border>("ServerShareCard").IsEnabled=true;
            }
        }
        void ApplyLocalServerState(Data info,bool loadSettings){
            localServerState=info;
            bool running=Flag(info,"running");
            string port=Get(info,"port");if(port=="")port="18443";
            C<Border>("ServerBadge").Background=Brush(running?"#E3F4EC":"#EAF2EE");
            C<TextBlock>("ServerBadgeText").Foreground=Brush(running?"#126B57":"#4A6357");
            C<TextBlock>("ServerBadgeText").Text=running?"运行中 · 端口 "+port:"未启动";
            C<Button>("StartLocalServer").Content=running?"登录本机区服":"一键启动本地服";
            C<Button>("StartLocalServer").IsEnabled=true;
            C<TextBlock>("LocalServerHint").Text=running?"关闭启动器后，区服仍会在后台运行。":"启动后会打开本机区服登录页，首次游玩需要注册。";
            C<TextBlock>("LocalEndpoint").Text=Get(info,"localUrl");
            C<TextBlock>("LocalEndpoint").Visibility=running?Visibility.Visible:Visibility.Collapsed;
            C<Button>("StopLocalServer").IsEnabled=running;
            C<Button>("OpenLocalAdmin").IsEnabled=running&&Flag(info,"managerAvailable");
            if(loadSettings||running){
                C<TextBox>("ServerPort").Text=port;
                C<TextBox>("ServerCustomHost").Text=Get(info,"customHost");
                C<CheckBox>("ServerOpenReg").IsChecked=Get(info,"registration")!="closed";
            }
            C<Border>("ServerConfigCard").Visibility=running?Visibility.Collapsed:Visibility.Visible;
            C<Border>("ServerShareCard").Visibility=running?Visibility.Visible:Visibility.Collapsed;
            C<Border>("ServerManagementCard").Visibility=running||Get(info,"caPath")!=""?Visibility.Visible:Visibility.Collapsed;
            C<Button>("BackupLocalServer").IsEnabled=running||Get(info,"caPath")!="";
            var urls=new List<string>();
            object rawUrls;
            if(info.TryGetValue("friendInviteLinks",out rawUrls)&&rawUrls is System.Collections.IEnumerable)
                foreach(var u in (System.Collections.IEnumerable)rawUrls){string s=Convert.ToString(u);if(!String.IsNullOrEmpty(s))urls.Add(s);}
            var invitations=C<ComboBox>("FriendServerUrls");
            string selected=invitations.SelectedItem as string;
            invitations.ItemsSource=urls;
            invitations.SelectedItem=urls.Contains(selected)?selected:urls.FirstOrDefault();
            C<Button>("CopyServerInvite").IsEnabled=invitations.SelectedItem!=null;
            UpdateAccountHeading();
        }
        async Task HandleLocalServerAction(string action){
            if(refreshingLocalServer)return;
            bool enter=action=="play";
            if(enter){
                action="start";
                StartLaunchProgress(new[]{new[]{"server","启动本地服"}},"正在检查本机区服是否就绪…");
            }
            string portText=TextOf("ServerPort");
            int port;
            if(portText=="")port=18443;
            else if(!Int32.TryParse(portText,out port)||port<1024||port>65535)
                throw new IOException("请在「开服设置」输入 1024–65535 之间的端口。默认端口为 18443。");
            var payload=new Data{{"action",action},{"port",port},{"customHost",TextOf("ServerCustomHost")},
                                 {"registration",C<CheckBox>("ServerOpenReg").IsChecked==true?"open":"closed"}};
            if(action=="start")Status("正在准备本机区服，请稍候…");
            else if(action=="stop")Status("正在安全停止本地服务器…");
            else if(action=="backup")Status("正在停服备份本地存档（备份完成后自动恢复运行）…");
            else if(action=="firewall")Status("正在请求 Windows 防火墙放行 TCP 端口 "+port+"…");
            var res=await Json("player_local_server.py",payload);
            if(!Flag(res,"ok"))throw new IOException(Error(res));
            if(action=="backup"){
                Status("存档已备份至："+Get(res,"backupPath"));
                RefreshLocalServerStatusAsync();
                return;
            }
            if(action=="firewall"){
                Status("已发起防火墙规则添加（TCP "+port+"），请在系统权限弹窗点击确认。");
                return;
            }
            ApplyLocalServerState(res,true);
            if(enter){SetLaunchState(UseLocalServerEndpoint()?LaunchState.Complete:LaunchState.Failed);return;}
            Status("本地服务器已安全停止。");
        }
        bool UseLocalServerEndpoint(){
            if(localServerState==null||!Flag(localServerState,"running")){Status("请先启动本地服务器。",true);return false;}
            string url=Get(localServerState,"localUrl");
            string ca=Get(localServerState,"caPath");
            if(url==""||ca==""){Status("本机区服连接尚未就绪。",true);return false;}
            bool resetMode=registering||changingPassword;
            SetPasswordMode(false);
            SetMode(false,true);
            ClearRealmLines();
            var box=C<ComboBox>("Endpoint");
            normalizingEndpoint=true;
            try{
                if(!box.Items.Contains(url))box.Items.Add(url);
                box.Text=url;
            }finally{normalizingEndpoint=false;}
            InvalidateConnection();
            caOverride=ca;
            FillAccount(RealmAccounts.Endpoint(url),resetMode);
            UpdateAccountHeading();
            ShowLocalServer(false);
            C<ScrollViewer>("ContentScroll").ScrollToTop();
            QueueProbe(url);
            Status(TextOf("Username")==""?"本地服已就绪。首次游玩请注册本机区服账号。":"本地服已就绪，可以登录继续游玩。");
            return true;
        }
        void CopyLocalServerInvite(){
            string address=C<ComboBox>("FriendServerUrls").SelectedItem as string;
            if(String.IsNullOrEmpty(address)){Status("请先启动本地服务器并选择联机地址。",true);return;}
            Clipboard.SetText(address);
            Status("已复制联机地址，朋友可直接粘贴连接。");
        }
        void OpenLocalServerAdmin(){
            string url=Get(localServerState,"adminUrl");
            if(url=="")url="http://127.0.0.1:18991/admin/";
            OpenPage(url);
            Status("已打开本机 Web 管理台（默认初始账号 root，密码 OverField1314Nya）。");
        }
        void OpenLocalFolder(string key){
            string dir=Get(localServerState,key);
            if(dir=="")dir=Path.Combine(root,"LocalServer");
            try{
                Directory.CreateDirectory(dir);
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("explorer.exe",dir){UseShellExecute=true});
            }catch(Exception){Status("目录位置："+dir);}
        }
        Data DotnetRequest(string action){return new Data{{"action",action},{"source",TextOf("Source")},{"base",TextOf("Work")}};}
        void ApplyDotnetStatus(Data info){
            bool ready=Flag(info,"dotnetReady");
            bool portable=Flag(info,"portable");
            string ver=Get(info,"dotnetVersion");if(ver=="")ver="6.0.36";
            var badge=C<Border>("DotnetBadge");
            var label=C<TextBlock>("DotnetBadgeText");
            var hint=C<TextBlock>("DotnetHint");
            var btn=C<Button>("InstallDotnetBtn");
            if(ready){
                badge.Background=Brush("#E3F4EC");label.Foreground=Brush("#126B57");
                label.Text=portable?"已就绪 · 便携版":"已就绪";
                hint.Text="已检测到 64 位 .NET 6.0 运行环境（"+Get(info,"dotnetRoot")+"），MelonLoader 可直接启动。";
                btn.Content="重新检测环境";
            }else{
                badge.Background=Brush("#FDF3E1");label.Foreground=Brush("#9C5E14");
                label.Text="缺失 .NET 6.0";
                hint.Text="未检测到 64 位 .NET 6.0。启动游戏时会优先校验并安装随包提供的便携版（"+ver+"）。缺少安装包时会自动下载，也可在这里提前补全。";
                btn.Content="一键补全 .NET 6.0 环境";
            }
        }
        async Task InstallDotnetAction(){
            StartLaunchProgress(new[]{new[]{"environment","准备运行环境"}},"正在检查 .NET 6.0 运行环境…");
            var res=await Json("channel_login.py",DotnetRequest("install-dotnet"),ReportProgress);
            if(!Flag(res,"ok"))throw new IOException(Error(res));
            ApplyDotnetStatus(res);
            RefreshModStatusAsync();
            Status(Flag(res,"downloaded")
                ?"已补全 64 位 .NET 6.0 便携运行环境，SHA-512 校验通过。"
                :"本机 64 位 .NET 6.0 运行环境已就绪，无需重复下载。");
            SetLaunchState(LaunchState.Complete);
        }
        async void RefreshModStatusAsync(bool includeEnvironment=false){
            if(demo)return;
            try{
                string source=TextOf("Source"),work=TextOf("Work");
                var info=await Json("player_mod.py",new Data{{"action","status"},{"source",source},{"base",work},{"includeEnvironment",includeEnvironment}});
                if(!Flag(info,"ok")||!IsLoaded||source!=TextOf("Source")||work!=TextOf("Work"))return;
                ApplyModStatus(info);
                object environment;
                if(info.TryGetValue("dotnetEnvironment",out environment)&&environment is Data)ApplyDotnetStatus((Data)environment);
            }catch(Exception){}
        }
        void ApplyModStatus(Data info){
            bool installed=Flag(info,"installed");
            bool melon=Flag(info,"melonReady");
            bool dotnet=Flag(info,"dotnetReady");
            var extras=new List<string>();
            object rawExtras;
            if(info.TryGetValue("extraMods",out rawExtras)&&rawExtras is System.Collections.IEnumerable)
                foreach(var x in (System.Collections.IEnumerable)rawExtras)extras.Add(Convert.ToString(x));
            var badge=C<Border>("ModBadge");
            var label=C<TextBlock>("ModBadgeText");
            var note=C<TextBlock>("ModStatusNote");
            if(installed&&!dotnet){
                badge.Background=Brush("#FDF3E1");label.Foreground=Brush("#9C5E14");label.Text="需 .NET 6.0";
                note.Text="扩展文件已安装。请先补全 64 位 .NET 6.0 运行时。";
            }else if(installed){
                badge.Background=Brush("#E3F4EC");label.Foreground=Brush("#126B57");label.Text=extras.Count>0?"已就绪 · +"+extras.Count+" 模块":"已就绪";
                note.Text="已部署 MelonLoader + overfiled-mod 宿主 + OF_Contracts 目录"+(extras.Count>0?"，及额外模块："+String.Join("、",extras):"")+"；进图按 Alt+9 输入 ofcatalog 使用。";
            }else if(melon||extras.Count>0){
                badge.Background=Brush("#EAF2EE");label.Foreground=Brush("#2E5C4E");label.Text="部分就绪";
                note.Text="检测到已安装加载器或自定义模块"+(extras.Count>0?"（"+String.Join("、",extras)+"）":"")+"，可点击「一键在线部署 Mod」补齐核心扩展。";
            }else{
                badge.Background=Brush("#EAF2EE");label.Foreground=Brush("#4A6357");label.Text="未安装";
                note.Text="一键部署 MelonLoader、离线生成组件、overfiled-mod 宿主与 OF_Contracts 区服目录；进图按 Alt+9 输入 ofcatalog 使用。";
            }
        }
        void OpenModsFolder(){
            try{
                string home=TextOf("Work")!=""?Path.Combine(TextOf("Work"),"OF_SF-Player-1.1.12"):root;
                string modsDir=Path.Combine(home,"Client","Mods");
                if(!Directory.Exists(modsDir)){Status("尚未创建游戏副本或未部署 Mod，请先点击「一键在线部署 Mod」。",true);return;}
                System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo("explorer.exe",modsDir){UseShellExecute=true});
            }catch(Exception error){Status(error.Message,true);}
        }
        async Task InstallMod(bool offline){
            var files=new Data{{"action","install"}};
            if(offline){
                foreach(var pair in new[]{new[]{"package","选择独立的 OF_SF-ModCatalog-0.1.0-Windows.zip"},new[]{"host","选择上游的 mod.zip（已有宿主可取消）"}}){
                    var box=new Microsoft.Win32.OpenFileDialog{Title=pair[1],Filter="ZIP 安装包|*.zip"};
                    if(box.ShowDialog(this)==true)files[pair[0]]=box.FileName;
                    else if(pair[0]=="package")return;
                }
                files["offline"]=true;
            }
            files["source"]=TextOf("Source");files["base"]=TextOf("Work");
            string curUrl=connection!=null?Get(connection,"publicTls"):probedEndpoint;
            string curCa=connection!=null?Get(connection,"caFile"):probedCa;
            if(curUrl!=""){files["publicTls"]=curUrl;files["caFile"]=curCa;}
            Status("正在检查游戏副本与 Mod 安装文件…");
            var result=await Json("player_mod.py",files,ReportProgress);
            if(Get(result,"code")=="loader_required"){
                var target=Get(result,"client");
                Status("安装 MelonLoader 后返回此处，再点安装。");
                if(MessageBox.Show(this,"请为以下隔离客户端副本目录安装 MelonLoader：\n\n"+target+
                    "\n\n是否复制路径并打开加载器官方发布页？","安装 MelonLoader",MessageBoxButton.YesNo,MessageBoxImage.Information)==MessageBoxResult.Yes){
                    Clipboard.SetText(target);
                    OpenPage("https://github.com/LavaGang/MelonLoader.Installer/releases/latest");
                }
                return;
            }
            if(!Flag(result,"ok"))throw new IOException(Error(result));
            object stObj;
            if(result.TryGetValue("status",out stObj)&&stObj is Data)ApplyModStatus((Data)stObj);
            if(Flag(result,"dotnetMissing")){
                Status("Mod 已部署，请补全 64 位 .NET 6.0 运行时。",true);
                if(MessageBox.Show(this,"Mod 已部署。是否打开微软官方下载页安装 .NET 6.0 Runtime (x64)？",
                    "缺少 .NET 6.0 运行时",MessageBoxButton.YesNo,MessageBoxImage.Warning)==MessageBoxResult.Yes)
                    OpenPage("https://dotnet.microsoft.com/download/dotnet/6.0");
                return;
            }
            Status("一键 Mod 部署完成！进入游戏后按 Alt+9，输入 ofcatalog 查看区服内容与小游戏。");
        }
        void ReportProgress(string message){
            const string prefix="launch:";
            if(!message.StartsWith(prefix,StringComparison.Ordinal)){Status(message);return;}
            int end=message.IndexOf(':',prefix.Length);
            if(end>prefix.Length&&end+1<message.Length)
                AdvanceLaunchProgress(message.Substring(prefix.Length,end-prefix.Length),message.Substring(end+1));
        }
        async Task ImportExtraModAction(){
            var box=new Microsoft.Win32.OpenFileDialog{Title="选择要导入的 Mod 文件（.dll 或 .zip）",Filter="Mod 模块或安装包|*.dll;*.zip"};
            if(box.ShowDialog(this)!=true)return;
            Status("正在导入自定义 Mod 模块…");
            var res=await Json("player_mod.py",new Data{{"action","import-extra"},{"source",TextOf("Source")},{"base",TextOf("Work")},{"file",box.FileName}},ReportProgress);
            if(!Flag(res,"ok"))throw new IOException(Error(res));
            object stObj;
            if(res.TryGetValue("status",out stObj)&&stObj is Data)ApplyModStatus((Data)stObj);
            var added=new List<string>();
            object rawAdded;
            if(res.TryGetValue("added",out rawAdded)&&rawAdded is System.Collections.IEnumerable)
                foreach(var x in (System.Collections.IEnumerable)rawAdded)added.Add(Convert.ToString(x));
            Status("已导入 Mod 文件："+String.Join("、",added));
        }
        async Task UninstallModAction(){
            if(MessageBox.Show(this,"卸载本机游戏副本中的可选社区 Mod（overfiled-mod 与目录扩展）？\n不会删除游戏副本或影响区服存档；若启用了直连模式会保留其加载器。",
                "卸载可选 Mod",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
            Status("正在卸载可选 Mod…");
            var res=await Json("player_mod.py",new Data{{"action","uninstall"},{"source",TextOf("Source")},{"base",TextOf("Work")}});
            if(!Flag(res,"ok"))throw new IOException(Error(res));
            object stObj;
            if(res.TryGetValue("status",out stObj)&&stObj is Data)ApplyModStatus((Data)stObj);
            Status("已卸载可选社区 Mod。");
        }
        async void Run(string action) {
            if(busy)return;
            bool refreshingLaunchCaptcha=action=="refresh"&&pending=="play"&&launchSteps!=null&&launchStageState==LaunchState.Waiting;
            busy=true;view.IsEnabled=false;
            try{
                if(!refreshingLaunchCaptcha)ClearLaunchProgress();
                if(action=="mod"||action=="mod-local"){await InstallMod(action=="mod-local");return;}
                if(action=="mod-import"){await ImportExtraModAction();return;}
                if(action=="mod-uninstall"){await UninstallModAction();return;}
                if(action=="install-dotnet"){await InstallDotnetAction();return;}
                if(BuildChannel.Experimental&&(action=="update-check"||action=="update-apply"))return;
                if(action=="update-check"){await CheckUpdatesManual();return;}
                if(action=="update-apply"){await ApplyUpdateAction();return;}
                if(action.StartsWith("server-")){await HandleLocalServerAction(action.Substring(7));return;}
                if(action=="inspect"){
                    Status("正在检查客户端版本和安装文件…");
                    string msg=(await Execute("player_patch.py","inspect",new Data{{"source",TextOf("Source")}},false)).Trim();
                    Status(msg);
                    return;
                }
                if(action=="uninstall"){
                    if(MessageBox.Show(this,"清除本登陆器在此机器创建的游戏副本和连接设置？远程角色保存在服主服务器。","清除本机副本",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes)return;
                    await Execute("player_patch.py","uninstall",new Data(),false);
                    C<ComboBox>("Endpoint").Items.Clear();C<ComboBox>("Endpoint").Text="";C<TextBox>("Work").Clear();C<PasswordBox>("Secret").Clear();InvalidateConnection();Status("已清除本机副本。");return;
                }
                if(action=="save"){
                    await Execute("player_patch.py","save-preferences",Config(),false);
                    ShowSettings(false);Status("设置已保存。");return;
                }
                if(action=="play"&&!Directory.Exists(TextOf("Source"))){
                    ShowSettings(true);
                    throw new IOException("请先在「设置 → 原游戏目录」选择已安装的客户端目录。");
                }
                if(action=="play"){
                    if(TextOf("Username")=="")throw new IOException("请输入区服账号。");
                    StartLaunchProgress(GameLaunchStages,"正在检查区服连接…");
                }
                await EnsureConnection(action=="test");
                if(action=="test"){
                    string message="连接成功，区服账号服务可用。";
                    message+=connection.ContainsKey("catalogItems")
                        ?" 已验证扩展目录（"+Get(connection,"catalogItems")+" 项）。"
                        :" 扩展目录未验证。";
                    Status(message);ShowSettings(true);return;
                }
                if(TextOf("Username")=="")throw new IOException("请输入区服账号。");
                if(action=="change-password"){await UpdatePassword();return;}
                if(action=="refresh"){
                    if(refreshingLaunchCaptcha){SetLaunchState(LaunchState.Running);Status("正在更换验证码…");}
                    if(pending!="")await NewChallenge(purpose,pending);
                    if(refreshingLaunchCaptcha)SetLaunchState(LaunchState.Waiting);
                    return;
                }
                if(action=="check"){
                    if(!Flag(connection,"lookup")){Status("此版本的区服不支持检查账号，可直接登录。");return;}
                    if(challenge==""||purpose!="lookup"){await NewChallenge("lookup","check");return;}
                    if(TextOf("Answer")==""){Status("请输入图片验证码。");return;}
                    var result=await Api("lookup",new Data{{"username",TextOf("Username")},{"challenge_id",challenge},{"answer",TextOf("Answer")}});
                    if(!Flag(result,"ok")){
                        if(Get(result,"code")=="captcha_invalid"||Get(result,"code")=="captcha_required"){await NewChallenge("lookup","check");Status("请填写新图片中的验证码。");return;}
                        throw new IOException(Error(result));
                    }
                    bool exists=Flag(result,"exists");ClearChallenge();
                    if(exists&&registering){
                        proof="";Status("账号已注册。请换一个账号，或点「登录」进入原角色。");return;
                    }
                    SetMode(!exists,true);proof=Get(result,"account_proof");
                    Status(exists?"账号已注册，输入密码即可登录。":"账号可用，设置密码后即可注册。");return;
                }
                if(action=="play"){
                    AdvanceLaunchProgress("environment","正在检查 .NET 6.0、游戏副本和 MelonLoader…");
                    try{await Execute("player_patch.py","prepare-launch",Config(),false,progress:ReportProgress);}
                    catch(Exception){ShowSettings(true);throw;}
                    AdvanceLaunchProgress("account","客户端和运行环境已就绪，正在验证区服账号…");
                }
                if(!await Auth(action)){SetLaunchState(LaunchState.Waiting);return;}
                if(action=="register"){
                    string name=Get(session,"nickname");
                    Status(name==""?"账号已创建。可继承存档或进入游戏。":"账号已创建，角色名为「"+name+"」。可继承存档或进入游戏。");
                    return;
                }
                if(action=="import"){
                    string token=Get(session,"import_ticket");
                    if(token=="")throw new IOException("所选区服尚不支持存档继承。");
                    var server=Config();using(var dialog=new OfSfImport.ImportWindow("当前区服",Get(session,"nickname"),token,async (operation,values)=>{
                        var request=new Data(values){{"server",server},{"action",operation}};return await Json("private_account_api.py",request);
                    })){
                        dialog.ShowDialog(new DialogOwner(this)); if(dialog.EffectiveNickname!=null)session["nickname"]=dialog.EffectiveNickname;
                    }
                    Status("已返回登陆器，可继续进入游戏。");return;
                }
                var config=Config();
                config["account"]=new Data{{"slot",Get(session,"slot")},{"ticket",Get(session,"ticket")},{"nickname",Get(session,"nickname")}};
                session=null;AdvanceLaunchProgress("resources","正在准备连接和游戏资源…");
                await Execute("player_patch.py",picker?"relaunch":"launch",config,false,progress:ReportProgress);
                AdvanceLaunchProgress("client","游戏进程已启动，请在游戏窗口等待区服连接。");
                SetLaunchState(LaunchState.Complete);
                busy=false;Close();
            }
            catch(Exception error){SetLaunchState(LaunchState.Failed);Status(error.Message,true);}
            finally{
                busy=false;view.IsEnabled=true;UpdateFeedbackVisibility();
                if(launchSteps!=null&&launchStageState==LaunchState.Waiting&&pending=="play"){
                    var captcha=C<StackPanel>("CaptchaPanel");
                    if(captcha.IsVisible){captcha.BringIntoView();C<TextBox>("Answer").Focus();}
                }
            }
        }
    }
}
