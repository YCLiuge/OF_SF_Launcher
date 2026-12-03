using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace OfSfPlayer {
    using Data = Dictionary<string,object>;

    internal sealed partial class PlayerWindow {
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
                default:return Get(response,"status")=="429"?"请求过于频繁，请稍后再试。":"区服未完成请求（"+Get(response,"code")+"）。";
            }
        }
        bool ConfirmFingerprint(string endpoint,string digest){
            string upper=digest.ToUpperInvariant();
            var box=new Window{Title="核对区服证书",Owner=this,SizeToContent=SizeToContent.Height,Width=480,ResizeMode=ResizeMode.NoResize,
                WindowStartupLocation=WindowStartupLocation.CenterOwner,FontFamily=FontFamily,Background=Brush("#FBFCF9")};
            var body=new StackPanel{Margin=new Thickness(22)};box.Content=body;
            body.Children.Add(new TextBlock{Text=endpoint,FontWeight=FontWeights.SemiBold,FontSize=17,TextWrapping=TextWrapping.Wrap});
            body.Children.Add(new TextBlock{Text="此区服使用独立证书。请通过另一渠道向服主核对完整 SHA-256 指纹。",TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,10,0,8)});
            var value=new TextBox{Text=String.Join("  ",Enumerable.Range(0,8).Select(i=>upper.Substring(i*8,8))),FontFamily=new FontFamily("Consolas"),TextWrapping=TextWrapping.Wrap,IsReadOnly=true,Padding=new Thickness(8)};
            body.Children.Add(value);
            body.Children.Add(new TextBlock{Text="核对一致后，输入服主提供的指纹末 8 位。",Margin=new Thickness(0,12,0,5)});
            var confirm=new TextBox{MaxLength=8,Padding=new Thickness(7)};body.Children.Add(confirm);
            var buttons=new StackPanel{Orientation=Orientation.Horizontal,HorizontalAlignment=HorizontalAlignment.Right,Margin=new Thickness(0,14,0,0)};body.Children.Add(buttons);
            var cancel=new Button{Content="取消",IsCancel=true,Padding=new Thickness(14,6,14,6)};buttons.Children.Add(cancel);
            var accept=new Button{Content="核对一致并保存",IsEnabled=false,Margin=new Thickness(7,0,0,0),Padding=new Thickness(12,6,12,6)};buttons.Children.Add(accept);
            confirm.TextChanged+=delegate {accept.IsEnabled=String.Equals(confirm.Text.Trim(),upper.Substring(56),StringComparison.OrdinalIgnoreCase);};
            accept.Click+=delegate{if(accept.IsEnabled)box.DialogResult=true;};
            return box.ShowDialog()==true;
        }
        async Task EnsureConnection(bool force,bool renew,bool inspectCatalog) {
            if(Address=="")throw new IOException("请填写服主提供的服务器 IP 或域名。");
            if(!force&&connection!=null&&verifiedInput==Address)return;
            var input=new Data{{"address",Address},{"caFile",renew?"":caOverride},{"renew",renew},{"inspectCatalog",inspectCatalog}};
            Status("正在验证区服证书和账号服务…");
            var result=await Json("player_connection.py",input);
            if(Get(result,"code")=="fingerprint_required"){
                string digest=Get(result,"fingerprint");
                if(digest.Length!=64||!ConfirmFingerprint(Get(result,"address"),digest))throw new IOException("已取消连接。");
                input["fingerprint"]=digest; result=await Json("player_connection.py",input);
                if(Flag(result,"ok")&&C<CheckBox>("Remember").IsChecked==true){
                    C<CheckBox>("Remember").IsChecked=false;
                    C<PasswordBox>("Secret").Clear();
                    ResetIdentity();
                }
            }
            if(!Flag(result,"ok"))throw new IOException(Error(result));
            var box=C<ComboBox>("Endpoint");string display=DisplayAddress(Get(result,"publicTls"));
            if(!box.Items.Contains(display))box.Items.Add(display);
            normalizingEndpoint=true;
            try{if(box.Text!=display)box.Text=display;}finally{normalizingEndpoint=false;}
            verifiedInput=Address;caOverride=Get(result,"caFile");connection=result;
        }
        Data Config(){
            var mode=(ComboBoxItem)C<ComboBox>("DisplayMode").SelectedItem;
            return new Data{{"source",TextOf("Source")},{"base",TextOf("Work")},{"publicTls",Get(connection,"publicTls")},
                            {"caFile",Get(connection,"caFile")},{"display",(string)mode.Tag},
                            {"channelLogin",C<CheckBox>("ChannelLogin").IsChecked==true},{"channelLoginManual",channelLoginManual}};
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
        async Task InstallMod(bool offline){
            var files=new Data();
            if(offline){
                foreach(var pair in new[]{new[]{"package","选择独立的 OF_SF-ModCatalog-0.1.0-Windows.zip"},new[]{"host","选择上游的 mod.zip（已有宿主可取消）"}}){
                    var box=new Microsoft.Win32.OpenFileDialog{Title=pair[1],Filter="ZIP 安装包|*.zip"};
                    if(box.ShowDialog(this)==true)files[pair[0]]=box.FileName;
                    else if(pair[0]=="package")return;
                }
                files["offline"]=true;
            }
            files["source"]=TextOf("Source");files["base"]=TextOf("Work");
            Status("正在准备游戏副本并检查 Mod 文件…");
            var result=await Json("player_mod.py",files);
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
            Status("扩展已就绪。进入游戏后按 Alt+9，输入 ofcatalog 查看区服内容。");
        }
        async void Run(string action) {
            if(busy)return;
            busy=true;view.IsEnabled=false;
            try{
                if(action=="mod"||action=="mod-local"){await InstallMod(action=="mod-local");return;}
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
                if(action=="renew"&&MessageBox.Show(this,"重新检查此地址的证书？如服主已更换私有证书，请先准备新的 SHA-256 指纹。","重新核对",MessageBoxButton.OKCancel,MessageBoxImage.Question,MessageBoxResult.Cancel)!=MessageBoxResult.OK)return;
                if(action=="save"&&Address==""){ShowSettings(false);Status("请先填写服务器地址，再保存连接及目录。");return;}
                if(action=="play"){
                    var source=TextOf("Source");
                    if(!Directory.Exists(source)){ShowSettings(true);throw new IOException("请先在「设置 → 原游戏目录」选择已安装的客户端目录。");}
                    Status("正在核对客户端版本与启动方式…");
                    try{
                        await Execute("player_patch.py","check-launch",new Data{
                            {"source",source},{"channelLogin",C<CheckBox>("ChannelLogin").IsChecked==true},{"channelLoginManual",channelLoginManual}
                        },false);
                    }catch(Exception){
                        ShowSettings(true);
                        throw;
                    }
                }
                await EnsureConnection(action=="test"||action=="renew",action=="renew",action=="test");
                if(action=="test"||action=="renew"){
                    string message="连接成功，区服账号服务可用。";
                    if(action=="test")message+=connection.ContainsKey("catalogItems")
                        ?" 已验证扩展目录（"+Get(connection,"catalogItems")+" 项）。"
                        :" 扩展目录未验证。";
                    Status(message);ShowSettings(true);return;
                }
                if(action=="save"){await Execute("player_patch.py","save",Config(),false);ShowSettings(false);QueueProbe(Address);Status("设置已保存。");return;}
                if(TextOf("Username")=="")throw new IOException("请输入区服账号。");
                if(action=="change-password"){await UpdatePassword();return;}
                if(action=="refresh"){if(pending!="")await NewChallenge(purpose,pending);return;}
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
                    Status(C<CheckBox>("ChannelLogin").IsChecked==true
                        ?"正在准备隔离副本与区服直连环境（首次初始化约需 1–3 分钟）…"
                        :"正在准备隔离客户端副本…");
                    await Execute("player_patch.py","prepare-launch",Config(),false);
                    Status("客户端副本已就绪，正在验证区服账号…");
                }
                if(!await Auth(action))return;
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
                session=null;Status("正在启动游戏客户端…");
                await Execute("player_patch.py",picker?"relaunch":"launch",config,false);busy=false;Close();
            }
            catch(Exception error){Status(error.Message,true);}
            finally{busy=false;view.IsEnabled=true;}
        }
    }
}
