#pragma once

#include "core.h"

namespace of {
enum class ModStatus { NeedsLoader, Available, Enabled, Disabled, Conflict };

struct ModChange {
    bool enabled{};
    fs::path archive;
};

ModStatus InspectOverFieldMod(const Instance& client);
void ApplyOverFieldMod(const Instance& client, const ModChange& change);
}
