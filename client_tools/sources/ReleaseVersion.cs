using System.Reflection;

#if OF_SF_EXPERIMENTAL
[assembly: AssemblyVersion("1.1.12.26")]
[assembly: AssemblyFileVersion("1.1.12.26")]
[assembly: AssemblyInformationalVersion("1.1.12-r26-experimental")]
#else
[assembly: AssemblyVersion("1.1.12.26")]
[assembly: AssemblyFileVersion("1.1.12.26")]
[assembly: AssemblyInformationalVersion("1.1.12-r26")]
#endif

internal static class BuildChannel {
    internal static bool Experimental {
        get {
#if OF_SF_EXPERIMENTAL
            return true;
#else
            return false;
#endif
        }
    }
}
