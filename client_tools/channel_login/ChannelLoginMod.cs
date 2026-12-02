#nullable enable
using System;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using MelonLoader;

[assembly: MelonInfo(typeof(OFChannelLogin.ChannelLoginMod), "OF Channel Login", "1.0.5", "OF_SF")]
[assembly: MelonPlatformDomain(MelonPlatformDomainAttribute.CompatibleDomains.IL2CPP)]

namespace OFChannelLogin
{
    /// <summary>
    /// Replaces publisher SDK login (TapTap / BiliBili / Steam) with a single-use
    /// OF_SF realm ticket while keeping all Harmony detours strictly on unique
    /// (non-ICF-folded) login flow methods.
    /// </summary>
    public sealed class ChannelLoginMod : MelonMod
    {
        private const BindingFlags Flags = BindingFlags.Public | BindingFlags.NonPublic |
                                            BindingFlags.Instance | BindingFlags.Static;

        private static string _slot = "";
        private static string _ticket = "";
        private static string _nickname = "";
        private static string _channel = "";

        private static PropertyInfo _handlerInstance = null!;
        private static PropertyInfo? _mainSdk;
        private static PropertyInfo? _isInit;
        private static PropertyInfo? _uid;
        private static PropertyInfo? _token;
        private static PropertyInfo? _userName;
        private static PropertyInfo? _lastUid;

        private static PropertyInfo _region = null!;
        private static PropertyInfo? _lastLoginAccount;
        private static PropertyInfo? _loginType;
        private static MethodInfo _onLoginDone = null!;
        private static MethodInfo _onStartGame = null!;
        private static MethodInfo? _refreshBtn;

        private static Type _loginParamType = null!;
        private static PropertyInfo _paramUid = null!;
        private static PropertyInfo _paramToken = null!;
        private static PropertyInfo? _paramCpsId;
        private static PropertyInfo? _paramOs;
        private static PropertyInfo? _paramDeviceUuid;
        private static PropertyInfo _paramSuccess = null!;
        private static PropertyInfo _paramFail = null!;

        private static MethodInfo _setConnectInfo = null!;
        private static MethodInfo _setLogConnectInfo = null!;
        private static MethodInfo _connectAndLogin = null!;
        private static MethodInfo? _getOs;
        private static PropertyInfo? _deviceUniqueId;
        private static PropertyInfo? _hotUpdateInstance;
        private static PropertyInfo? _hotUpdateCount;
        private static PropertyInfo? _hotUpdateResponse;
        private static MethodInfo? _hotUpdateAccept;
        private static bool _hotUpdateConfirmed;

        private static object? _ui;
        private static object? _sdk;
        private static bool _usedMainSdk;
        private static bool _applied;
        private static bool _callbackSent;
        private static bool _gatewayStarted;
        private static bool _entering;
        private static bool _installed;
        private static int _bgSyncFrames;
        private static int _readyFrames;
        private static string _lastGateIp = "";
        private static ushort _lastGatePort;
        private static string _lastLogIp = "";
        private static ushort _lastLogPort;

        private static bool IsTapTap => string.Equals(_channel, "taptap", StringComparison.OrdinalIgnoreCase);
        private static bool IsBiliBili => string.Equals(_channel, "bilibili", StringComparison.OrdinalIgnoreCase);
        private static bool IsSteam => string.Equals(_channel, "steam", StringComparison.OrdinalIgnoreCase);

        public override void OnInitializeMelon()
        {
            _slot = Environment.GetEnvironmentVariable("OF_SF_SLOT") ?? "";
            _ticket = Environment.GetEnvironmentVariable("OF_SF_TICKET") ?? "";
            _nickname = Environment.GetEnvironmentVariable("OF_SF_NICKNAME") ?? "";
            _channel = Environment.GetEnvironmentVariable("OF_SF_CHANNEL") ?? "";

            if (_slot.Length == 0 || _ticket.Length == 0)
            {
                MelonLogger.Msg("[OFChannelLogin] No realm ticket in environment; stock channel login stays active.");
                return;
            }

            try
            {
                Install();
                _installed = true;
                EnableRunInBackground();
                if (IsSteam)
                    ForceSteamYooAsset();
                MelonLogger.Msg("[OFChannelLogin] Realm ticket installed for channel: " + _channel + ".");
            }
            catch (Exception error)
            {
                MelonLogger.Error("[OFChannelLogin] Could not install: " + error.GetType().Name + ": " + error.Message);
            }
        }

        private static void EnableRunInBackground()
        {
            try
            {
                var app = Resolve("UnityEngine.Application");
                var rib = app?.GetProperty("runInBackground", Flags);
                if (rib?.CanWrite == true) rib.SetValue(null, true);
            }
            catch (Exception) { }
        }

        public override void OnSceneWasLoaded(int buildIndex, string sceneName)
        {
            if (!_installed || _gatewayStarted) return;
            EnableRunInBackground();
        }

        private static void LogConfig(string label, object? config, Type configType)
        {
            if (config == null)
            {
                MelonLogger.Msg("[OFChannelLogin][diag] " + label + "=<null>");
                return;
            }
            object? Field(string name)
            {
                try
                {
                    var property = configType.GetProperty(name, Flags);
                    if (property != null) return property.GetValue(config);
                    var field = configType.GetField(name, Flags);
                    return field?.GetValue(config);
                }
                catch (Exception) { return "<err>"; }
            }
            MelonLogger.Msg("[OFChannelLogin][diag] " + label + " mode=" + Field("YooAssetMode") +
                            " cdn=" + Field("CDNAddress") + " login=" + Field("LoginServer") +
                            " dev=" + Field("DevelopmentMode") + " version=" + Field("ProgramVersion"));
        }

        private static void ForceSteamYooAsset()
        {
            try
            {
                var type = Resolve("Il2Cpp.InitConfigAsset");
                if (type == null) return;
                var configType = Resolve("Il2Cpp.InitConfigAsset+ConfigProperty") ??
                                 type.GetNestedType("ConfigProperty", Flags);
                if (configType == null) return;
                object? asset = null;
                try { asset = type.GetMethod("GetAssetInstance", Flags)?.Invoke(null, null); }
                catch (Exception) { }
                if (asset == null)
                    asset = type.GetProperty("_Instance", Flags)?.GetValue(null) ??
                            type.GetField("_Instance", Flags)?.GetValue(null);
                if (asset == null) return;
                var login = Environment.GetEnvironmentVariable("OF_SF_LOGIN") ?? "";
                var cdn = Environment.GetEnvironmentVariable("OF_SF_CDN") ?? "";
                var mode = 2;
                var modeText = Environment.GetEnvironmentVariable("OF_SF_YOO_MODE");
                if (!string.IsNullOrEmpty(modeText)) int.TryParse(modeText, out mode);
                var version = "";
                try
                {
                    version = System.IO.File.ReadAllText(
                        System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "version")).Trim();
                }
                catch (Exception) { }
                foreach (var name in new[] { "field_Public_ConfigProperty_0", "Release" })
                {
                    var property = type.GetProperty(name, Flags);
                    if (property == null) continue;
                    object? config;
                    try { config = property.GetValue(asset); }
                    catch (Exception) { continue; }
                    if (config == null) continue;
                    var actual = property.PropertyType;
                    SetMember(config, actual, "YooAssetMode", mode);
                    if (cdn.Length != 0)
                    {
                        SetMember(config, actual, "CDNAddress", cdn);
                        SetMember(config, actual, "FallBackCDNAddress", cdn);
                    }
                    if (login.Length != 0) SetMember(config, actual, "LoginServer", login);
                    if (version.Length != 0) SetMember(config, actual, "ProgramVersion", version);
                    SetMember(config, actual, "IsVerifyProgramVersion", false);
                    LogConfig("forced " + name, config, actual);
                }
            }
            catch (Exception error)
            {
                MelonLogger.Msg("[OFChannelLogin][diag] ForceSteamYooAsset " + error.GetType().Name + ": " + error.Message);
            }
        }

        private static void SetMember(object target, Type targetType, string name, object? value)
        {
            try
            {
                var property = targetType.GetProperty(name, Flags);
                if (property != null && property.CanWrite)
                {
                    var converted = value != null && property.PropertyType.IsEnum
                        ? Enum.ToObject(property.PropertyType, value)
                        : value;
                    property.SetValue(target, converted);
                    return;
                }
                var field = targetType.GetField(name, Flags);
                if (field != null)
                {
                    var converted = value != null && field.FieldType.IsEnum
                        ? Enum.ToObject(field.FieldType, value)
                        : value;
                    field.SetValue(target, converted);
                }
            }
            catch (Exception error)
            {
                MelonLogger.Msg("[OFChannelLogin][diag] set " + name + " " + error.GetType().Name);
            }
        }

        private static object? GetMember(object? target, string name)
        {
            if (target == null) return null;
            var type = target.GetType();
            var prop = type.GetProperty(name, Flags);
            if (prop != null && prop.CanRead) return prop.GetValue(target);
            var field = type.GetField(name, Flags);
            return field?.GetValue(target);
        }

        private static void Install()
        {
            var sdkHandler = Resolve("Il2Cpp.SDKHandler")
                ?? throw new TypeLoadException("Il2Cpp.SDKHandler");
            var loginUi = Resolve("Il2CppInutan.UILoginSystem")
                ?? throw new TypeLoadException("Il2CppInutan.UILoginSystem");
            var networkSystem = Resolve("Il2CppInutan.NetworkSystem")
                ?? throw new TypeLoadException("Il2CppInutan.NetworkSystem");
            _loginParamType = Resolve("Il2Cpp.LoginParam")
                ?? throw new TypeLoadException("Il2Cpp.LoginParam");

            _handlerInstance = Property(sdkHandler, "Instance");
            _lastUid = sdkHandler.GetProperty("LastLoginSDKUID", Flags);
            _mainSdk = sdkHandler.GetProperty("_mainSDK", Flags);
            if (_mainSdk != null)
            {
                var mainSdkType = _mainSdk.PropertyType;
                _isInit = mainSdkType.GetProperty("IsInit", Flags);
                _uid = mainSdkType.GetProperty("SDKUid", Flags);
                _token = mainSdkType.GetProperty("SDKToken", Flags);
                _userName = mainSdkType.GetProperty("SDKUserName", Flags);
            }

            _region = Property(loginUi, "RegionInfo");
            _lastLoginAccount = loginUi.GetProperty("LastLoginAccount", Flags);
            _loginType = loginUi.GetProperty("_currELoginType", Flags);
            _onLoginDone = Method(loginUi, "OnSDKLoginDone");
            _onStartGame = Method(loginUi, "OnStartGame", typeof(string));
            _refreshBtn = loginUi.GetMethod("RefreshBtn", Flags, null, Type.EmptyTypes, null);

            _paramUid = Property(_loginParamType, "UID");
            _paramToken = Property(_loginParamType, "Token");
            _paramCpsId = _loginParamType.GetProperty("CpsID", Flags);
            _paramOs = _loginParamType.GetProperty("AccountOSType", Flags);
            _paramDeviceUuid = _loginParamType.GetProperty("DeviceUUID", Flags);
            _paramSuccess = Property(_loginParamType, "SuccessAction");
            _paramFail = Property(_loginParamType, "FailAction");

            _setConnectInfo = Method(networkSystem, "SetConnectInfo", typeof(string), typeof(ushort));
            _setLogConnectInfo = Method(networkSystem, "SetLogConnectInfo", typeof(string), typeof(ushort));
            _connectAndLogin = Method(networkSystem, "ConnectAndLogin", _loginParamType);
            _getOs = Resolve("Il2Cpp.SDKUtils")?.GetMethod("GetOs", Flags, null, Type.EmptyTypes, null);
            _deviceUniqueId = Resolve("UnityEngine.SystemInfo")?.GetProperty("deviceUniqueIdentifier", Flags);

            var loginSdk = Method(sdkHandler, "LoginSDK");
            var ready = Method(loginUi, "OnReady");
            var close = Method(loginUi, "Close");
            var netLogin = Method(networkSystem, "Login", _loginParamType);
            var loginYield = networkSystem.GetMethods(Flags)
                .FirstOrDefault(m => m.Name == "LoginYield" && m.GetParameters().Length == 2)
                ?? throw new MissingMethodException(networkSystem.FullName, "LoginYield");

            var harmony = new HarmonyLib.Harmony("OF_SF.ChannelLogin");
            // Every patched method below has shared=1 in MethodAddressToToken.db (non-ICF-folded).
            // Never patch IL2CPP property getters/setters or empty platform stubs.
            try
            {
                Patch(harmony, loginSdk, nameof(LoginPrefix));
                Patch(harmony, ready, nameof(ReadyPostfix), postfix: true);
                Patch(harmony, _onStartGame, nameof(StartPrefix));
                Patch(harmony, close, nameof(ClosePrefix));
                Patch(harmony, netLogin, nameof(NetworkLoginPrefix));
                PatchLoginYield(harmony, loginYield);
                PatchPublisherTelemetry(harmony, sdkHandler);
            }
            catch
            {
                harmony.UnpatchSelf();
                throw;
            }
            PatchRealmResourceConfirm(harmony);
        }

        /// <summary>
        /// Suppress publisher-SDK role upload, desktop heartbeat/window callbacks, and Steam
        /// restart-via-client checks while a realm ticket session is active. Without a live
        /// QuickSDK/BiliBili/Steam login session, SDKHandler.UploadRoleInfo_EnterGame throws
        /// inside QuickSDKImp.updateRole during AccountSystem.LoginCallbackNew, aborting
        /// ReddotSystem.Init and initial PackNotice sync.
        /// Every method below has its own IFix wrapper ID or unique body (shared=1).
        /// </summary>
        private static void PatchPublisherTelemetry(HarmonyLib.Harmony harmony, Type sdkHandler)
        {
            string[] zeroArgNames =
            {
                "UploadRoleInfo_CreateRole",
                "UploadRoleInfo_ChangeNickName",
                "UploadRoleInfo_LevelUp",
                "UploadRoleInfo_EnterGame",
                "OpenPCLauncher_bilibili",
                "SDKStartHeartbeat_bilibili",
            };
            foreach (var name in zeroArgNames)
            {
                var target = sdkHandler.GetMethod(name, Flags, null, Type.EmptyTypes, null);
                if (target != null)
                    Patch(harmony, target, nameof(SuppressPublisherSdkPrefix));
            }
            var setWinMode = sdkHandler.GetMethods(Flags)
                .FirstOrDefault(m => m.Name == "SetSDKWindowsMode_bilibili" && m.GetParameters().Length == 1);
            if (setWinMode != null)
                Patch(harmony, setWinMode, nameof(SuppressPublisherSdkPrefix));
            if (IsSteam)
            {
                var steamMgrAwake = Resolve("Il2Cpp.SteamManager")?.GetMethod("Awake", Flags, null, Type.EmptyTypes, null);
                if (steamMgrAwake != null)
                    Patch(harmony, steamMgrAwake, nameof(SuppressPublisherSdkPrefix));
            }
        }

        private static bool SuppressPublisherSdkPrefix()
        {
            return !_installed;
        }

        /// <summary>
        /// The realm serves its calendar / plaza resource patch from the loopback gateway.
        /// CoroutineStartHotUpdate.MoveNext inlines OnHotUpdateFoundUpdateFiles and calls
        /// UIHotUpdateBoxSystem.ShowMessageBox (shared=1 in both TapTap and Steam) right after
        /// setting _totalDownloadCount &gt; 0 and _response = HotUpdateResponse.None (0).
        /// Accept that one-time local download automatically; failure / retry dialogs keep stock behaviour.
        /// </summary>
        private static void PatchRealmResourceConfirm(HarmonyLib.Harmony harmony)
        {
            try
            {
                var hotUpdate = Resolve("Il2Cpp.HotUpdateSystem");
                var boxSystem = Resolve("Il2Cpp.UIHotUpdateBoxSystem");
                if (hotUpdate == null || boxSystem == null) return;
                _hotUpdateInstance = hotUpdate.GetProperty("Instance", Flags | BindingFlags.FlattenHierarchy)
                    ?? hotUpdate.BaseType?.GetProperty("Instance", Flags);
                _hotUpdateCount = hotUpdate.GetProperty("_totalDownloadCount", Flags);
                _hotUpdateResponse = hotUpdate.GetProperty("_response", Flags);
                _hotUpdateAccept = hotUpdate.GetMethod("_OnHotUpdateFoundUpdateFiles_b__18_0", Flags, null,
                    new[] { typeof(bool) }, null);
                var showBox = boxSystem.GetMethods(Flags)
                    .FirstOrDefault(m => m.Name == "ShowMessageBox" && m.GetParameters().Length == 2);
                if (_hotUpdateInstance == null || _hotUpdateCount == null ||
                    _hotUpdateResponse == null || _hotUpdateAccept == null || showBox == null)
                    return;
                Patch(harmony, showBox, nameof(HotUpdateBoxPrefix));
            }
            catch (Exception error)
            {
                _hotUpdateAccept = null;
                MelonLogger.Msg("[OFChannelLogin] Realm resource prompt stays manual: " + error.GetType().Name + ".");
            }
        }

        private static bool HotUpdateBoxPrefix()
        {
            if (!_installed || _hotUpdateConfirmed || _hotUpdateAccept == null ||
                _hotUpdateInstance == null || _hotUpdateCount == null || _hotUpdateResponse == null)
                return true;
            try
            {
                var hus = _hotUpdateInstance.GetValue(null);
                if (hus == null) return true;
                var count = Convert.ToInt32(_hotUpdateCount.GetValue(hus) ?? 0);
                var resp = Convert.ToInt32(_hotUpdateResponse.GetValue(hus) ?? -1);
                if (count <= 0 || resp != 0) return true;

                _hotUpdateConfirmed = true;
                _hotUpdateAccept.Invoke(hus, new object[] { true });
                MelonLogger.Msg("[OFChannelLogin] Realm resource update accepted (" + count + " files).");
                return false;
            }
            catch (Exception error)
            {
                var actual = error.InnerException ?? error;
                MelonLogger.Msg("[OFChannelLogin] Realm resource prompt fallback: " + actual.GetType().Name + ".");
                return true;
            }
        }

        private static void Patch(HarmonyLib.Harmony harmony, MethodInfo method, string handlerName, bool postfix = false)
        {
            var patch = new HarmonyMethod(typeof(ChannelLoginMod).GetMethod(handlerName,
                BindingFlags.Static | BindingFlags.NonPublic)!);
            if (postfix) harmony.Patch(method, postfix: patch);
            else harmony.Patch(method, prefix: patch);
        }

        private static void PatchLoginYield(HarmonyLib.Harmony harmony, MethodInfo loginYield)
        {
            var retType = loginYield.ReturnType;
            var core = typeof(ChannelLoginMod).GetMethod(nameof(LoginYieldCore),
                BindingFlags.Static | BindingFlags.Public)!;
            var asmBuilder = AssemblyBuilder.DefineDynamicAssembly(
                new AssemblyName("OFChannelLogin.DynamicShim"), AssemblyBuilderAccess.Run);
            var modBuilder = asmBuilder.DefineDynamicModule("Main");
            var typeBuilder = modBuilder.DefineType(
                "OFChannelLoginShim",
                TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed);
            var methodBuilder = typeBuilder.DefineMethod(
                "LoginYieldPrefix",
                MethodAttributes.Public | MethodAttributes.Static,
                typeof(bool),
                new[] { typeof(object), typeof(object), typeof(object), retType.MakeByRefType() });
            methodBuilder.DefineParameter(1, ParameterAttributes.None, "__instance");
            methodBuilder.DefineParameter(2, ParameterAttributes.None, "__0");
            methodBuilder.DefineParameter(3, ParameterAttributes.None, "__1");
            methodBuilder.DefineParameter(4, ParameterAttributes.None, "__result");

            var il = methodBuilder.GetILGenerator();
            var localObj = il.DeclareLocal(typeof(object));
            var done = il.DefineLabel();
            il.Emit(OpCodes.Ldarg_3);
            il.Emit(OpCodes.Ldind_Ref);
            il.Emit(OpCodes.Stloc, localObj);
            il.Emit(OpCodes.Ldarg_0);
            il.Emit(OpCodes.Ldarg_1);
            il.Emit(OpCodes.Ldarg_2);
            il.Emit(OpCodes.Ldloca, localObj);
            il.Emit(OpCodes.Call, core);
            il.Emit(OpCodes.Dup);
            il.Emit(OpCodes.Brtrue_S, done);
            il.Emit(OpCodes.Ldarg_3);
            il.Emit(OpCodes.Ldloc, localObj);
            il.Emit(OpCodes.Castclass, retType);
            il.Emit(OpCodes.Stind_Ref);
            il.MarkLabel(done);
            il.Emit(OpCodes.Ret);

            var shimMethod = typeBuilder.CreateType()!.GetMethod("LoginYieldPrefix")!;
            harmony.Patch(loginYield, prefix: new HarmonyMethod(shimMethod));
        }

        private static Type? Resolve(string name)
        {
            return AppDomain.CurrentDomain.GetAssemblies()
                .Select(assembly => assembly.GetType(name, false))
                .FirstOrDefault(type => type != null);
        }

        private static PropertyInfo Property(Type type, string name)
        {
            return type.GetProperty(name, Flags)
                   ?? throw new MissingMemberException(type.FullName, name);
        }

        private static MethodInfo Method(Type type, string name, params Type[] args)
        {
            return type.GetMethod(name, Flags, null, args, null)
                   ?? throw new MissingMethodException(type.FullName, name);
        }

        private static object? MainSdk(object? handler)
        {
            if (_sdk != null) return _sdk;
            if (handler == null || _mainSdk == null) return null;
            try { _sdk = _mainSdk.GetValue(handler); }
            catch (Exception) { }
            return _sdk;
        }

        private static bool Apply()
        {
            if (_applied) return true;
            object? handler = null;
            try { handler = _handlerInstance.GetValue(null); }
            catch (Exception) { }
            if (handler == null) return false;
            try
            {
                var sdk = MainSdk(handler);
                if (!IsBiliBili && sdk != null &&
                    _isInit?.CanWrite == true && _uid?.CanWrite == true && _token?.CanWrite == true)
                {
                    if (IsTapTap && _isInit.GetValue(sdk) is not true)
                    {
                        // Give QuickSDK a short window after UILoginSystem.OnReady to finish
                        // normal init; if the external QuickSDK endpoint is unreachable/slow,
                        // fall through to direct gateway mode instead of hanging on the title screen.
                        if (_ui == null || _readyFrames < 60) return false;
                    }
                    else
                    {
                        _uid.SetValue(sdk, _slot);
                        _token.SetValue(sdk, _ticket);
                        if (_userName?.CanWrite == true) _userName.SetValue(sdk, _nickname);
                        if (_lastUid?.CanWrite == true) _lastUid.SetValue(handler, _slot);
                        if (!IsTapTap) _isInit.SetValue(sdk, true);
                        _usedMainSdk = true;
                        _applied = true;
                        MelonLogger.Msg("[OFChannelLogin] SDK session prepared via MainSDK.");
                        return true;
                    }
                }

                if (IsSteam)
                    return false;

                // BiliBili's PCGameSDK (or TapTap when external QuickSDK init is offline)
                // does not rely on QuickSDK's MainSDK login state.
                // Drive UILoginSystem in direct account mode and supply LoginParam at LoginYield.
                if (sdk != null)
                {
                    if (_uid?.CanWrite == true) _uid.SetValue(sdk, _slot);
                    if (_token?.CanWrite == true) _token.SetValue(sdk, _ticket);
                    if (_userName?.CanWrite == true) _userName.SetValue(sdk, _nickname);
                    if (_isInit?.CanWrite == true) _isInit.SetValue(sdk, true);
                }
                if (_lastUid?.CanWrite == true) _lastUid.SetValue(handler, _slot);
                _usedMainSdk = false;
                _applied = true;
                MelonLogger.Msg("[OFChannelLogin] Direct gateway session prepared for " + _channel + ".");
                return true;
            }
            catch (Exception error)
            {
                MelonLogger.Error("[OFChannelLogin] Could not prepare SDK state: " + error.GetType().Name + ": " + error.Message);
                return false;
            }
        }

        private static void ForceAccountLoginMode(object ui)
        {
            if (_lastLoginAccount?.CanWrite == true)
                _lastLoginAccount.SetValue(ui, _slot);
            if (_loginType?.CanWrite == true)
            {
                var zero = _loginType.PropertyType.IsEnum
                    ? Enum.ToObject(_loginType.PropertyType, 0)
                    : (object)0;
                _loginType.SetValue(ui, zero);
            }
        }

        private static bool Begin()
        {
            if (!_installed) return false;
            if (!Apply()) return false;
            if (_ui == null) return false;
            if (_callbackSent) return true;
            try
            {
                _callbackSent = true;
                if (_usedMainSdk)
                {
                    _onLoginDone.Invoke(_ui, null);
                }
                else
                {
                    ForceAccountLoginMode(_ui);
                    try { _refreshBtn?.Invoke(_ui, null); }
                    catch (Exception) { }
                }
                MelonLogger.Msg("[OFChannelLogin] Login state ready; waiting for region dispatch.");
                return true;
            }
            catch (Exception error)
            {
                MelonLogger.Error("[OFChannelLogin] Login callback failed: " + error.GetType().Name + ": " + error.Message);
                _callbackSent = false;
                _applied = false;
                return false;
            }
        }

        private static bool LoginPrefix()
        {
            Begin();
            return false;
        }

        private static void ReadyPostfix(object __instance)
        {
            _ui = __instance;
            if (!_callbackSent) Begin();
        }

        private static bool StartPrefix(object __instance)
        {
            if (_entering) return true;
            _ui = __instance;
            if (!_applied || !_callbackSent) Begin();
            if (!_gatewayStarted) return false;
            try
            {
                if (!_usedMainSdk)
                    ForceAccountLoginMode(__instance);
                PreparePlayerSystem();
            }
            catch (Exception) { }
            return true;
        }

        private static bool ClosePrefix()
        {
            _ui = null;
            return true;
        }

        private static void NetworkLoginPrefix(object? __0)
        {
            if (!_installed || __0 == null || _slot.Length == 0 || _ticket.Length == 0)
                return;
            try
            {
                _paramUid.SetValue(__0, _slot);
                _paramToken.SetValue(__0, _ticket);
            }
            catch (Exception error)
            {
                MelonLogger.Error("[OFChannelLogin] Failed to bind LoginParam credentials: " + error.GetType().Name);
            }
        }

        public static bool LoginYieldCore(object __instance, object? onSuccess, object? onFail, ref object? result)
        {
            if (!_installed || !_applied || _usedMainSdk)
                return true;

            try
            {
                string gateIp = "";
                ushort gatePort = 0;
                string logIp = "";
                ushort logPort = 0;

                var region = _ui != null ? _region.GetValue(_ui) : null;
                if (region != null)
                {
                    gateIp = Convert.ToString(GetMember(region, "gate_tcp_ip")) ?? "";
                    ushort.TryParse(Convert.ToString(GetMember(region, "gate_tcp_port")), out gatePort);
                    logIp = Convert.ToString(GetMember(region, "client_log_tcp_ip")) ?? "";
                    ushort.TryParse(Convert.ToString(GetMember(region, "client_log_tcp_port")), out logPort);
                }

                if (gateIp.Length != 0 && gatePort != 0)
                {
                    _lastGateIp = gateIp;
                    _lastGatePort = gatePort;
                    _lastLogIp = logIp;
                    _lastLogPort = logPort;
                }
                else if (_lastGateIp.Length != 0 && _lastGatePort != 0)
                {
                    gateIp = _lastGateIp;
                    gatePort = _lastGatePort;
                    logIp = _lastLogIp;
                    logPort = _lastLogPort;
                }

                if (gateIp.Length == 0 || gatePort == 0)
                {
                    var initType = Resolve("Il2Cpp.InitConfigAsset");
                    var asset = initType?.GetMethod("GetAssetInstance", Flags)?.Invoke(null, null);
                    var cfg = asset != null ? initType?.GetMethod("GetConfig", Flags)?.Invoke(asset, null) : null;
                    if (cfg != null)
                    {
                        gateIp = Convert.ToString(GetMember(cfg, "RemoteServerIP")) ?? "";
                        gatePort = Convert.ToUInt16(GetMember(cfg, "Port") ?? 0);
                        logIp = Convert.ToString(GetMember(cfg, "LogServerIP")) ?? "";
                        logPort = Convert.ToUInt16(GetMember(cfg, "LogServerPort") ?? 0);
                    }
                }

                if (gateIp.Length == 0 || gatePort == 0)
                {
                    MelonLogger.Error("[OFChannelLogin] Region gateway endpoint missing during LoginYield.");
                    return true;
                }

                _setConnectInfo.Invoke(__instance, new object[] { gateIp, gatePort });
                _setLogConnectInfo.Invoke(__instance, new object[] { logIp, logPort });

                var loginParam = Activator.CreateInstance(_loginParamType)
                    ?? throw new InvalidOperationException("Could not instantiate LoginParam");
                _paramUid.SetValue(loginParam, _slot);
                _paramToken.SetValue(loginParam, _ticket);
                if (_paramCpsId?.CanWrite == true)
                    _paramCpsId.SetValue(loginParam, "");
                if (_paramOs?.CanWrite == true && _getOs != null)
                {
                    try { _paramOs.SetValue(loginParam, _getOs.Invoke(null, null)); }
                    catch (Exception) { }
                }
                if (_paramDeviceUuid?.CanWrite == true)
                {
                    string uuid = "";
                    try { uuid = Convert.ToString(_deviceUniqueId?.GetValue(null)) ?? ""; }
                    catch (Exception) { }
                    _paramDeviceUuid.SetValue(loginParam, uuid);
                }
                if (onSuccess != null && _paramSuccess.CanWrite)
                    _paramSuccess.SetValue(loginParam, onSuccess);
                if (onFail != null && _paramFail.CanWrite)
                    _paramFail.SetValue(loginParam, onFail);

                result = _connectAndLogin.Invoke(__instance, new[] { loginParam });
                MelonLogger.Msg("[OFChannelLogin] Direct ConnectAndLogin started for " + _channel + ".");
                return false;
            }
            catch (Exception error)
            {
                MelonLogger.Error("[OFChannelLogin] Direct LoginYield failed: " + error.GetType().Name + ": " + error.Message);
                return true;
            }
        }

        private static void PreparePlayerSystem()
        {
            var type = Resolve("Il2CppInutan.PlayerSystem") ?? throw new TypeLoadException("PlayerSystem");
            var instance = type.GetProperty("Instance", Flags | BindingFlags.FlattenHierarchy)?.GetValue(null)
                ?? type.BaseType?.GetProperty("Instance", Flags)?.GetValue(null)
                ?? throw new InvalidOperationException("Player system is unavailable");
            var players = Property(type, "PlayerEntities");
            if (players.GetValue(instance) != null) return;

            // Direct ticket login can authenticate before the stock title screen
            // finishes idle initialization. Ensure normal PlayerSystem registration first.
            Method(type, "OnInit").Invoke(instance, null);
            if (players.GetValue(instance) == null)
                throw new InvalidOperationException("Player system did not finish initializing");
            MelonLogger.Msg("[OFChannelLogin] Player system initialized before gateway login.");
        }

        public override void OnUpdate()
        {
            if (!_installed || _gatewayStarted) return;
            if (_bgSyncFrames < 8)
            {
                _bgSyncFrames++;
                EnableRunInBackground();
            }
            if (_ui == null) return;
            if (_readyFrames < 120) _readyFrames++;
            if (!_applied || !_callbackSent)
            {
                if (!Begin()) return;
            }
            try
            {
                if (_region.GetValue(_ui) != null)
                {
                    _gatewayStarted = true;
                    if (!_usedMainSdk)
                        ForceAccountLoginMode(_ui);
                    PreparePlayerSystem();
                    _entering = true;
                    try
                    {
                        _onStartGame.Invoke(_ui, new object[] { _slot });
                        MelonLogger.Msg("[OFChannelLogin] Game gateway login requested.");
                    }
                    finally { _entering = false; }
                }
            }
            catch (Exception error)
            {
                var actual = error.InnerException ?? error;
                MelonLogger.Error("[OFChannelLogin] Update failed: " + actual.GetType().Name + ": " + actual.Message);
            }
        }
    }
}
