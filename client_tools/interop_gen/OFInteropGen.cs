using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.Loader;
using AsmResolver.DotNet;
using AsmResolver.DotNet.Serialized;
using Il2CppInterop.Common;
using Il2CppInterop.Generator;
using Il2CppInterop.Generator.Runners;
using Microsoft.Extensions.Logging;

namespace OFInteropGen
{
    internal sealed class ConsoleInteropLogger : ILogger
    {
        public IDisposable BeginScope<TState>(TState state) => null;
        public bool IsEnabled(LogLevel logLevel) => logLevel >= LogLevel.Information;
        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception exception, Func<TState, Exception, string> formatter)
        {
            if (!IsEnabled(logLevel) || formatter == null)
                return;
            string message = formatter(state, exception);
            if (!string.IsNullOrEmpty(message))
                Console.WriteLine(message);
            if (exception != null)
                Console.Error.WriteLine(exception.ToString());
        }
    }

    internal sealed class DumpedModuleResolver : INetModuleResolver, IDisposable
    {
        private readonly Dictionary<string, ModuleDefinition> _cache = new Dictionary<string, ModuleDefinition>(StringComparer.OrdinalIgnoreCase);
        public void Add(ModuleDefinition module)
        {
            if (module != null && !string.IsNullOrEmpty(module.Name))
                _cache[module.Name] = module;
        }
        public ModuleDefinition Resolve(string name)
        {
            ModuleDefinition mod;
            return name != null && _cache.TryGetValue(name, out mod) ? mod : null;
        }
        public void Dispose() => _cache.Clear();
    }

    internal static class Program
    {
        public static int Main(string[] args)
        {
            if (args.Length != 5)
            {
                Console.Error.WriteLine("Usage: OFInteropGen <melonNet6Dir> <gameAssemblyPath> <dumpedDir> <unityDepsDir> <outputDir>");
                return 2;
            }
            string melonNet6Dir = Path.GetFullPath(args[0]);
            string gameAssemblyPath = Path.GetFullPath(args[1]);
            string dumpedDir = Path.GetFullPath(args[2]);
            string unityDepsDir = Path.GetFullPath(args[3]);
            string outputDir = Path.GetFullPath(args[4]);

            AssemblyLoadContext.Default.Resolving += (context, name) =>
            {
                string candidate = Path.Combine(melonNet6Dir, name.Name + ".dll");
                return File.Exists(candidate) ? context.LoadFromAssemblyPath(candidate) : null;
            };

            try
            {
                return RunGenerator(gameAssemblyPath, dumpedDir, unityDepsDir, outputDir);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine(ex.ToString());
                return 1;
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static int RunGenerator(string gameAssemblyPath, string dumpedDir, string unityDepsDir, string outputDir)
        {
            Directory.CreateDirectory(outputDir);
            using (var resolver = new DumpedModuleResolver())
            {
                var dllFiles = Directory.GetFiles(dumpedDir, "*.dll", SearchOption.TopDirectoryOnly);
                if (dllFiles.Length == 0)
                {
                    Console.Error.WriteLine("No dumped dummy DLLs found in " + dumpedDir);
                    return 3;
                }
                var assemblies = new List<AssemblyDefinition>(dllFiles.Length);
                var readerParams = new ModuleReaderParameters { ModuleResolver = resolver };
                foreach (string file in dllFiles)
                {
                    var module = ModuleDefinition.FromFile(file, readerParams);
                    resolver.Add(module);
                    if (module.Assembly != null)
                        assemblies.Add(module.Assembly);
                }

                var options = new GeneratorOptions
                {
                    GameAssemblyPath = gameAssemblyPath,
                    Source = assemblies,
                    OutputDir = outputDir,
                    UnityBaseLibsDir = unityDepsDir,
                    ObfuscatedNamesRegex = null,
                    Parallel = true,
                    Il2CppPrefixMode = GeneratorOptions.PrefixMode.OptOut,
                };

                string originalTpa = AppDomain.CurrentDomain.GetData("TRUSTED_PLATFORM_ASSEMBLIES") as string ?? "";
                string unityDlls = string.Join(
                    Path.PathSeparator.ToString(),
                    Directory.GetFiles(unityDepsDir, "*.dll", SearchOption.TopDirectoryOnly)
                );
                AppDomain.CurrentDomain.SetData(
                    "TRUSTED_PLATFORM_ASSEMBLIES",
                    string.IsNullOrEmpty(originalTpa) ? unityDlls : (originalTpa + Path.PathSeparator + unityDlls)
                );
                try
                {
                    Il2CppInteropGenerator.Create(options)
                        .AddLogger(new ConsoleInteropLogger())
                        .AddInteropAssemblyGenerator()
                        .Run();
                }
                finally
                {
                    AppDomain.CurrentDomain.SetData("TRUSTED_PLATFORM_ASSEMBLIES", originalTpa);
                }
            }
            return 0;
        }
    }
}
