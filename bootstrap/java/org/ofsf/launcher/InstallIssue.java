package org.ofsf.launcher;

import static android.content.pm.PackageInstaller.*;

/** Translate public installer results without retaining the system message or file paths. */
final class InstallIssue {
    // Android 16 QPR2 (36.1) also sends this extra to installers built with SDK 35.
    static final String VERIFICATION_REASON =
            "android.content.pm.extra.DEVELOPER_VERIFICATION_FAILURE_REASON";
    static final int NO_VERIFICATION_REASON = -1;
    final String text;
    final boolean suggestBase;

    private InstallIssue(String text, boolean suggestBase) {
        this.text = text;
        this.suggestBase = suggestBase;
    }

    static InstallIssue explain(int status, int reason, String message) {
        String hint;
        boolean retry = false;
        String code = "安装 " + status;
        if (reason != NO_VERIFICATION_REASON) {
            code += " · 验证 " + reason;
            if (reason == 1) hint = "系统无法联网完成开发者验证。请联网后重新更新。";
            else if (reason == 2) hint = "系统未能验证应用开发者。请将此提示发给维护者，等待已验证版本。";
            else hint = "系统未完成开发者验证。请稍后重试，若仍失败请反馈此提示。";
        } else if (status == STATUS_FAILURE_BLOCKED || contains(message, "INSTALL_FAILED_USER_RESTRICTED")) {
            hint = "系统限制了安装。请查看安装器提示或联系设备管理员。";
        } else if (status == STATUS_FAILURE_STORAGE || contains(message, "INSTALL_FAILED_INSUFFICIENT_STORAGE")) {
            hint = "安装空间不足。请腾出手机内部存储空间后重试。";
        } else if (status == STATUS_FAILURE_CONFLICT || contains(message, "INSTALL_FAILED_VERSION_DOWNGRADE")
                || contains(message, "INSTALL_FAILED_UPDATE_INCOMPATIBLE")) {
            hint = "现有应用与更新包版本或签名冲突。请保留原应用，核对安装来源。";
        } else if (status == STATUS_FAILURE_INCOMPATIBLE) {
            hint = "系统判定此包与设备不兼容。请反馈机型、系统版本及此提示。";
        } else if (contains(message, "INSTALL_FAILED_VERIFICATION_")) {
            hint = "系统未通过安装验证。请查看系统提示，稍后重试。";
        } else if (status == STATUS_FAILURE_TIMEOUT) {
            hint = "系统安装超时。请重试并在系统安装页确认。";
        } else if (status == STATUS_FAILURE_ABORTED) {
            hint = "安装已中止。请重试并在系统窗口确认安装或更新。";
            retry = true;
        } else if (status == STATUS_FAILURE_INVALID || contains(message, "INSTALL_FAILED_MISSING_SPLIT")) {
            hint = "系统未接受当前组件。请检查更新后重试。";
            retry = true;
        } else {
            hint = "系统未完成安装。请重试，若仍失败请反馈此提示。";
            retry = status == STATUS_FAILURE;
        }
        return new InstallIssue(hint + "下载进度已保留。〔" + code + "〕", retry);
    }

    private static boolean contains(String message, String code) {
        return message != null && message.contains(code);
    }
}
