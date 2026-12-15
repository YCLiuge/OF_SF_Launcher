#include "game_delivery.h"
#include "content_digest.h"
#include "mod_content.h"
#include <algorithm>
#include <fstream>
#include <set>

namespace of::delivery {
namespace {
constexpr auto workspace = L".ofsf-repair";
constexpr size_t block = 8u << 20;

void Active(std::stop_token stop) {
    if (stop.stop_requested()) throw Error(L"已取消。下次可复用已校验的文件。");
}

void PinRoot(CacheDirectories& dirs, const fs::path& root) {
    if (!root.is_absolute() || root != root.lexically_normal()) throw Error(L"游戏目录无效。");
    auto cursor = root.root_path();
    for (auto& component : root.relative_path()) dirs.Hold(cursor /= component);
}

bool Present(const fs::path& path) {
    const auto attrs = GetFileAttributesW(path.c_str());
    if (attrs == INVALID_FILE_ATTRIBUTES) {
        const auto e = GetLastError();
        if (e == ERROR_FILE_NOT_FOUND || e == ERROR_PATH_NOT_FOUND) return false;
        throw Error(L"无法读取游戏目录。" + ErrorText(e));
    }
    if (attrs & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))
        throw Error(L"检测到路径重定向，已停止修复。");
    return true;
}

bool Inspect(CacheDirectories& dirs, const fs::path& root, const fs::path& relative) {
    auto folder = root;
    for (auto& part : relative.parent_path()) {
        folder /= part;
        if (!fs::exists(folder)) return false;
        dirs.Hold(folder);
    }
    return Present(root / relative);
}

void Compatible(const fs::path& root, const std::wstring& patch, uint64_t sequence, CacheDirectories& dirs) {
    PinRoot(dirs, root);
    if (!Present(root / L"version") || ClientBuildStamp(root) != L"2026-10-21-14-05-50")
        throw Error(L"只支持 TapTap 版 2026-10-21-14-05-50。请核对游戏目录和渠道。");
    const fs::path version = L"launcher_Data/yoo/DefaultPackage/ManifestFiles/PackageManifest_DefaultPackage.version";
    if (Inspect(dirs, root, version)) {
        std::ifstream stream(root / version, std::ios::binary);
        char stamp[20]{};
        stream.read(stamp,19);
        std::string_view value(stamp);
        if (value.size()==19 && value.find_first_not_of("0123456789-")==value.npos && value>winrt::to_string(patch))
            throw Error(L"本机资源版本高于区服，已保留本机版本。");
    }
    const auto marker = fs::path(workspace) / L"sequence";
    if (Inspect(dirs,root,marker)) {
        uint64_t previous{};
        if (!(std::ifstream(root / marker) >> previous) || previous > sequence)
            throw Error(L"本机修复记录较新或无法读取，请检查更新源。");
    }
}

bool Matches(const fs::path& path, const File& file, std::stop_token stop) {
    winrt::file_handle handle(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
        OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
    if (!handle) throw Error(L"游戏文件正在使用或无法读取，请先退出游戏。");
    BY_HANDLE_FILE_INFORMATION info{};
    if (!GetFileInformationByHandle(handle.get(), &info) || (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT))
        throw Error(L"游戏文件路径异常。");
    content::Hash hash;
    thread_local std::array<char, 256*1024> buffer;
    uint64_t total = 0;
    for (;;) {
        Active(stop);
        DWORD got{};
        if (!ReadFile(handle.get(), buffer.data(), static_cast<DWORD>(buffer.size()), &got, nullptr))
            throw Error(L"读取游戏文件失败。");
        if (!got) break;
        total += got;
        if (total>file.length) return false;
        hash.Add({buffer.data(),got});
    }
    return total==file.length && winrt::to_string(content::Encode(hash.Finish()))==file.digest;
}

void Fetch(const Plan& plan, const File& file, const fs::path& stage, std::stop_token stop,
           uint64_t done, const Progress& progress) {
    // A failed or interrupted transfer never replaces a live game file.
    winrt::file_handle out(CreateFileW(stage.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    if (!out) throw Error(L"无法写入暂存文件，请检查可用空间和目录权限。");
    try {
        for (uint64_t pos=0; pos<file.length;) {
            Active(stop);
            auto count=static_cast<size_t>(std::min<uint64_t>(block,file.length-pos));
            const auto bytes=plan.read(plan.key,file.offset+pos,count,plan.size);
            DWORD written{};
            if (bytes.size()!=count || !WriteFile(out.get(),bytes.data(),static_cast<DWORD>(count),&written,nullptr) || written!=count)
                throw Error(L"文件不完整，请检查下载和可用空间。");
            pos+=count;
            progress(done+pos,plan.bytes);
        }
        if (!FlushFileBuffers(out.get())) throw Error(L"写入失败，已保留原文件。");
    } catch (...) {
        out.close();
        DeleteFileW(stage.c_str());
        throw;
    }
}

struct Swap {
    fs::path target, stage, backup;
    bool existed;
};

void Publish(std::vector<Swap>& files) {
    // The patch pointer is last in the signed index. Stop requests are deferred during the swap.
    size_t count=0;
    for (const auto& op : files) {
        const bool ok = op.existed ?
            ReplaceFileW(op.target.c_str(),op.stage.c_str(),op.backup.c_str(),0,nullptr,nullptr) :
            MoveFileExW(op.stage.c_str(),op.target.c_str(),MOVEFILE_WRITE_THROUGH);
        if (!ok) {
            bool restored=true;
            while (count>0) {
                const auto& undo=files[--count];
                if (!MoveFileExW(undo.target.c_str(),undo.stage.c_str(),MOVEFILE_WRITE_THROUGH) ||
                    (undo.existed && !MoveFileExW(undo.backup.c_str(),undo.target.c_str(),MOVEFILE_WRITE_THROUGH))) restored=false;
            }
            throw Error(restored ? L"文件被占用或没有写入权限。请退出游戏后重新修复。"
                                 : L"部分文件无法回退。请保留 .ofsf-repair 备份并重新完整修复。");
        }
        ++count;
    }
}
}

Plan Scan(const Read& read, const std::vector<fs::path>& roots, bool full, std::stop_token stop, const Progress& progress) {
    Active(stop);
    const auto index=Load(read);
    Plan result{read,index.patch,index.key,index.sequence,index.size};
    CacheDirectories dirs;
    if (roots.empty()) throw Error(L"请选择游戏目录。");
    for (const auto& root : roots) Compatible(root,index.patch,index.sequence,dirs);
    uint64_t done=0;
    for (const auto& file : index.files) {
        Active(stop);
        Change change{file};
        const bool check=full || (file.path.extension()!=L".bundle" && file.path.filename()!=L"__data");
        for (const auto& root : roots) {
            const auto path=root/file.path;
            if (!Inspect(dirs,root,file.path) || fs::file_size(path)!=file.length || (check && !Matches(path,file,stop)))
                change.targets.push_back(root);
            else if (check) change.local=path;
        }
        if (!change.targets.empty()) {
            result.bytes+=file.length;
            if (change.local.empty()) result.download+=file.length;
            result.changes.push_back(std::move(change));
        }
        progress(++done,index.files.size());
    }
    return result;
}

void Repair(const Plan& plan, std::stop_token stop, const Progress& progress) {
    const auto job=L"backup-"+NewId();
    std::set<fs::path> roots;
    for (const auto& change : plan.changes) for (const auto& root : change.targets) roots.insert(root);
    CacheDirectories dirs;
    std::vector<winrt::file_handle> locks;
    for (const auto& root : roots) {
        Compatible(root,plan.patch,plan.sequence,dirs);
        dirs.Hold(root/workspace,true);
        winrt::file_handle lock(CreateFileW((root/workspace/L"lock").c_str(), GENERIC_READ,0,nullptr,OPEN_ALWAYS,
                                           FILE_FLAG_OPEN_REPARSE_POINT,nullptr));
        if (!lock) throw Error(L"另一项修复正在进行，或目录不可写。");
        locks.push_back(std::move(lock));
    }
    std::vector<Swap> ops;
    uint64_t done=0;
    for (const auto& change : plan.changes) {
        const auto& file=change.file;
        auto local=change.local;
        for (const auto& root : change.targets) {
            Active(stop);
            const auto next=fs::path(workspace)/L"pending"/(std::to_wstring(file.offset)+L"-"+winrt::to_hstring(file.digest).c_str());
            const auto backup=fs::path(workspace)/job/file.path;
            dirs.CheckFile(root,next);
            dirs.CheckFile(root,file.path);
            const auto stage=root/next;
            if (Present(stage) && !Matches(stage,file,stop)) {
                if (!DeleteFileW(stage.c_str())) throw Error(L"无法重建游戏暂存文件。");
            }
            if (!Present(stage)) {
                if (local.empty()) Fetch(plan,file,stage,stop,done,progress);
                else fs::copy_file(local,stage);
                if (!Matches(stage,file,stop)) throw Error(L"文件校验失败，未替换原文件。");
            }
            local=stage;
            const bool existed=Present(root/file.path);
            if (existed) dirs.CheckFile(root,backup);
            ops.push_back({root/file.path,stage,root/backup,existed});
        }
        done+=file.length;
        progress(done,plan.bytes);
    }
    Active(stop);
    for (const auto& root : roots) Compatible(root,plan.patch,plan.sequence,dirs);
    Publish(ops);
    for (const auto& root : roots) WriteAtomically(root/workspace/L"sequence",std::to_string(plan.sequence));
}
}
