#pragma once

#include "core.h"

#include <array>
#include <functional>
#include <memory>

namespace of {
struct ModRoleReply {
    BYTE status = 2;
    uint64_t generation = 0;
    std::array<BYTE, 32> ticket{};
};

class ModBroker {
public:
    using Request = std::function<ModRoleReply(std::wstring_view, bool)>;
    explicit ModBroker(Request request);
    ~ModBroker();
    void ConfigureGame(Environment& environment) const;
    void ConfigureBridge(Environment& environment) const;
    void SetGame(HANDLE process);
    void SetBridge(HANDLE process);
#ifdef OF_LAUNCHER_TEST_HOOKS
    void SetTestResume(std::wstring token);
#endif
private:
    struct State;
    std::unique_ptr<State> state_;
};
}
