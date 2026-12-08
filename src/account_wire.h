#pragma once

#include "core.h"
#include <wincrypt.h>
#include <functional>
#include <string_view>

namespace of {
std::string ExchangeAccount(const std::wstring& host, unsigned port, std::string_view message,
                            const std::function<void(PCCERT_CONTEXT)>& verify, DWORD timeout);
}
