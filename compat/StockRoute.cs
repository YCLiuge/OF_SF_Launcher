using System;
using System.Reflection;
using HarmonyLib;
using MelonLoader;

[assembly: MelonInfo(typeof(OverField.StockRoute), "OF Community Realm", "1.1.0", "OF Launcher")]

namespace OverField
{
    public sealed class StockRoute : MelonMod
    {
        private static string origin;
        private static string resources;
        private static PropertyInfo loginServer;
        private static PropertyInfo fallbackLoginServer;
        private static PropertyInfo cdn;
        private static PropertyInfo fallbackCdn;

        public override void OnInitializeMelon()
        {
            string address = Environment.GetEnvironmentVariable("OF_SF_DISPATCH_URL");
            if (!Uri.TryCreate(address, UriKind.Absolute, out Uri endpoint) ||
                endpoint.Scheme != "http" || endpoint.Host != "127.0.0.1" ||
                endpoint.PathAndQuery != "/" || endpoint.Fragment != "" || endpoint.UserInfo != "")
                return;

            Type asset = AccessTools.TypeByName("Il2Cpp.InitConfigAsset");
            MethodInfo getConfig = asset == null ? null : AccessTools.Method(asset, "GetConfig", Type.EmptyTypes);
            if (getConfig == null)
                throw new InvalidOperationException("This game build has no supported realm configuration.");

            Type config = getConfig.ReturnType;
            loginServer = RouteProperty(config, "LoginServer");
            fallbackLoginServer = RouteProperty(config, "FallBackLoginServer", false);
            cdn = RouteProperty(config, "CDNAddress");
            fallbackCdn = RouteProperty(config, "FallBackCDNAddress", false);
            origin = endpoint.GetLeftPart(UriPartial.Authority);
            resources = origin + "/Resources";
            HarmonyInstance.Patch(getConfig, postfix: new HarmonyMethod(typeof(StockRoute), nameof(ApplyRoute)));
            MelonLogger.Msg("Community realm route ready.");
            StockGacha.Install();
            StockPlaza.Install(HarmonyInstance);
            if (Environment.GetEnvironmentVariable("OF_SF_HIDE_GUIDES") == "1") StockGuides.Install();
        }

        public override void OnSceneWasLoaded(int buildIndex, string sceneName) => StockPlaza.Loaded(sceneName);
        public override void OnUpdate() => StockPlaza.Tick();
        public override void OnDeinitializeMelon() => StockPlaza.Reset();

        private static PropertyInfo RouteProperty(Type config, string name, bool required = true)
        {
            PropertyInfo property = AccessTools.Property(config, name);
            if (property == null || property.PropertyType != typeof(string) || !property.CanWrite)
            {
                if (!required) return null;
                throw new InvalidOperationException("Missing writable realm setting " + name);
            }
            return property;
        }

        private static void ApplyRoute(object __result)
        {
            if (__result == null) return;
            loginServer.SetValue(__result, origin);
            fallbackLoginServer?.SetValue(__result, origin);
            cdn.SetValue(__result, resources);
            fallbackCdn?.SetValue(__result, resources);
        }
    }
}
