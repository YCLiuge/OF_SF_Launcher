#nullable enable
using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Ofsf.ManagedMod;

namespace MemorialPlacementModule;

// Author placement logic remains in its own optional module. Fetch only from
// the already verified release, with no file server, local override or cache.
internal sealed class MemorialResources
{
    internal const string ConfigPath = "Resources/memorial/placement.json";

    internal Task<PreparedMemorial> PrepareAsync(CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        var config = MemorialConfig.Parse(new UTF8Encoding(false, true).GetString(ManagedHost.ReadMemorialConfig()));
        var bundle = config.Enabled ? ManagedHost.MemorialBundle("Resources/" + config.Bundle, config.Sha256) : "";
        token.ThrowIfCancellationRequested();
        return Task.FromResult(new PreparedMemorial(config, bundle));
    }
}
