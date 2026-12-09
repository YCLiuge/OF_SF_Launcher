#pragma once
#include <functional>

namespace of {
enum class LaunchStage {
    Connect, Authenticate, PrepareClient, InstallInterop, ReadClientMetadata, BuildInterop,
    PrepareBridge, RequestTicket, StartGame, WaitForConfig, GameStarted,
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
    const unsigned preparation = path == LaunchPath::Stock ? 1u : 0u;
    const unsigned total = path == LaunchPath::Stock ? 7u : path == LaunchPath::Gateway ? 5u : 4u;
    switch (stage) {
    case LaunchStage::Connect:       return {1 + preparation, total, L"连接区服"};
    case LaunchStage::Authenticate:  return {2 + preparation, total, L"验证账号"};
    case LaunchStage::PrepareClient: return {1, total, L"准备原版客户端"};
    case LaunchStage::InstallInterop: return {1, total, L"安装预构建联机组件"};
    case LaunchStage::ReadClientMetadata: return {1, total, L"读取游戏程序集元数据"};
    case LaunchStage::BuildInterop:   return {1, total, L"生成联机组件"};
    case LaunchStage::PrepareBridge: return {total - preparation - 2, total, L"准备游戏入口和网关"};
    case LaunchStage::RequestTicket: return {total - preparation - 1, total, L"申请游戏票据"};
    case LaunchStage::StartGame:     return {total - preparation, total, L"启动游戏进程"};
    case LaunchStage::WaitForConfig: return {total, total, L"等待游戏请求联机配置"};
    case LaunchStage::GameStarted:   return {total, total, preparation ? L"游戏已请求联机配置" : L"游戏进程已启动", true};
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
