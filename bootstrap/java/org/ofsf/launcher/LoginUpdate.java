package org.ofsf.launcher;

import java.util.Locale;

/** Advice for an in-place login component update. The OS still confirms installation. */
final class LoginUpdate {
    private LoginUpdate() {}

    // Xiaomi's Android 17 installer tries to read PackageInfo from a lone split
    // and reports error 33. Supply the installed base alongside the new split.
    static boolean preferBase(boolean available, int api, String manufacturer) {
        return available && api >= 37 && "Xiaomi".equalsIgnoreCase(manufacturer);
    }

    static String notice(long free, long installed, long staged, boolean preferred) {
        // Installers can reserve space for inherited APKs too. Allow 1 GiB of
        // system headroom. This is an estimate, never an installation gate.
        long suggested=installed+staged+(1L<<30);
        String advice=preferred
                ? "为兼容本机安装器，将校验并使用已安装的游戏本体。"
                : "将校验并使用已安装的游戏本体。";
        if(free<suggested) advice+="剩余空间偏少，请先腾出空间或试用「仅更新小分包」。";
        return String.format(Locale.ROOT,
                "当前可用 %.1f GB，建议预留约 %.1f GB。\n\n%s\n\n无需重新下载本体。请在系统窗口确认更新，原资源和存档会保留。",
                free/1e9,Math.ceil(suggested/1e8)/10,advice);
    }
}
