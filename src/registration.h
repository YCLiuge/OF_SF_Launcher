#pragma once
#include "online.h"

namespace of {
// Successful registration returns the credentials to the connection page.
bool ShowRegistration(HWND owner, const Realm& realm, Credentials& fields);
}
