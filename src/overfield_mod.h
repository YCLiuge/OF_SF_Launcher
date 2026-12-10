#pragma once

#include "core.h"
#include <optional>

namespace of {
enum class ModState { NeedsLoader, Available, Enabled, Disabled, Conflict };

struct ModStatus {
    ModState core = ModState::NeedsLoader;
    ModState privateServer = ModState::NeedsLoader;
    bool bundledCore = false;
    bool bundledPrivateServer = false;
};

struct ModFiles {
    fs::path core, privateServer, archive;
    bool UpdatesCore() const { return !core.empty() || !archive.empty(); }
};

struct ModChange {
    std::optional<bool> core, privateServer;
    ModFiles files;
    bool syncRealmContent = false;
};

ModFiles SelectModFiles(const std::vector<fs::path>& paths);
ModStatus InspectOverFieldMod(const Instance& client, const fs::path& state = {});
void ApplyOverFieldMod(const Instance& client, const ModChange& change);
}
