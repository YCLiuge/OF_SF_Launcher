#pragma once

#include "core.h"
#include <chrono>

namespace qa {
int Run(const std::vector<std::wstring>& options);
void Preview(HWND window, const of::fs::path& destination);
void Benchmark(const of::fs::path& path, std::chrono::steady_clock::time_point start);
}
