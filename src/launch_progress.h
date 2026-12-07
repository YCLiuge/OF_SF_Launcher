#pragma once
#include <functional>

namespace of {
enum class LaunchStage {
    Connect, Authenticate, PrepareClient, PrepareBridge, RequestTicket, StartGame, GameStarted,
    PrepareHost, WaitForHost, HostReady
};

using ProgressSink = std::function<void(LaunchStage)>;
enum class LaunchPath { Native, Gateway, Stock };

struct StageDescription {
    unsigned step, total;
    const wchar_t* label;
    bool complete = false;
};

constexpr StageDescription DescribeStage(LaunchStage stage, LaunchPath path = LaunchPath::Native) {
    const unsigned total = path == LaunchPath::Stock ? 6u : path == LaunchPath::Gateway ? 5u : 4u;
    const unsigned preparation = path == LaunchPath::Stock ? 1u : 0u;
    switch (stage) {
    case LaunchStage::Connect:       return {1 + preparation, total, L"连接区服"};
    case LaunchStage::Authenticate:  return {2 + preparation, total, L"验证账号"};
    case LaunchStage::PrepareClient: return {1, total, L"准备原版客户端"};
    case LaunchStage::PrepareBridge: return {total - 2, total, L"准备本机兼容网关"};
    case LaunchStage::RequestTicket: return {total - 1, total, L"申请游戏票据"};
    case LaunchStage::StartGame:     return {total, total, L"启动游戏进程"};
    case LaunchStage::GameStarted:   return {total, total, L"游戏进程已启动", true};
    case LaunchStage::PrepareHost:   return {1, 2, L"准备本地服"};
    case LaunchStage::WaitForHost:   return {2, 2, L"等待本地服就绪"};
    case LaunchStage::HostReady:     return {2, 2, L"本地服已就绪", true};
    }
    return {};
}

inline void ReportStage(const ProgressSink& progress, LaunchStage stage) {
    if (progress) progress(stage);
}
}
