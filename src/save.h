#pragma once
#include "online.h"

namespace of {
void ShowSaveDialog(HWND owner, const Realm& realm, const AuthReply& auth, const fs::path& clientKit);
JsonObject VerifySaveImport(const Realm& realm, const Credentials& fixture,
                            const fs::path& clientKit, const fs::path& source);
}
