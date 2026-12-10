#pragma once
#include "core.h"
#include "launch_progress.h"

namespace of {
struct ManagedModRelease;
fs::path FindStockClientKit(const fs::path& directory);
fs::path StockClientRuntime(const fs::path& kit);
fs::path PreparedStockDirectory(const Instance& stock, const fs::path& state);
bool IsPreparedStockClient(const Instance& client);
bool HasStockRoute(const Instance& client);
void CheckStockRuntime(const Instance& client);
void RepairStockRuntime(const Instance& client);
bool EnsureBilibiliProxy(const Instance& client);
Instance PrepareStockClient(const Instance& stock, const fs::path& state, const ProgressSink& progress,
                            const ManagedModRelease* release = nullptr);
}
