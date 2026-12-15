#pragma once
#include "online.h"
#include <functional>
#include <stop_token>

namespace of::delivery {
// Empty key reads the signed channel manifest. Every other read is bounded.
using Read = std::function<std::string(const std::wstring& key, uint64_t offset, size_t bytes, uint64_t total)>;
Read Open(const Realm& realm);
using Progress = std::function<void(uint64_t done, uint64_t total)>;
struct File {
    fs::path path;
    std::string digest;
    uint64_t offset, length;
};
struct Index {
    std::wstring build, patch, key;
    uint64_t sequence, size;
    std::vector<File> files;
};
Index Load(const Read& read);
struct Change {
    File file;
    std::vector<fs::path> targets;
    fs::path local;
};
struct Plan {
    Read read;
    std::wstring patch, key;
    uint64_t sequence, size, bytes = 0, download = 0;
    std::vector<Change> changes;
};
std::vector<fs::path> Roots(const Instance& source, const fs::path& state);
Plan Scan(const Read& read, const std::vector<fs::path>& roots, bool full, std::stop_token stop, const Progress& progress);
void Repair(const Plan& plan, std::stop_token stop, const Progress& progress);
}
