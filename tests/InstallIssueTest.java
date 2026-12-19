package org.ofsf.launcher;

import static android.content.pm.PackageInstaller.*;

/** Public constants are inlined by javac. No emulator or stub runtime needed. */
public final class InstallIssueTest {
    private static void check(int status, int reason, String detail, boolean retry, String hint) {
        InstallIssue result=InstallIssue.explain(status,reason,detail);
        if(result.suggestBase!=retry || !result.text.contains(hint)
                || !result.text.contains("安装 "+status) || result.text.contains("privatePath")
                || result.text.contains("已取消安装")) throw new AssertionError(result.text);
    }

    public static void main(String[] args) {
        check(STATUS_FAILURE_ABORTED, -1, null, true, "安装已中止");
        check(STATUS_FAILURE_ABORTED, 0, null, false, "未完成开发者验证");
        check(STATUS_FAILURE_ABORTED, 1, "/privatePath", false, "联网");
        check(STATUS_FAILURE_ABORTED, 2, null, false, "应用开发者");
        check(STATUS_FAILURE_ABORTED, 3, null, false, "验证 3");
        check(STATUS_FAILURE_BLOCKED, -1, null, false, "限制");
        check(STATUS_FAILURE_STORAGE, -1, null, false, "空间");
        check(STATUS_FAILURE_INVALID, -1, "INSTALL_FAILED_MISSING_SPLIT: privatePath", true, "组件");
        check(STATUS_FAILURE, -1, "INSTALL_FAILED_UPDATE_INCOMPATIBLE", false, "签名");
        check(STATUS_FAILURE_ABORTED, -1, "INSTALL_FAILED_USER_RESTRICTED", false, "限制");
        check(STATUS_FAILURE_ABORTED, -1, "INSTALL_FAILED_VERIFICATION_FAILURE", false, "安装验证");
        check(STATUS_FAILURE_CONFLICT, -1, null, false, "冲突");
        check(STATUS_FAILURE_INCOMPATIBLE, -1, null, false, "不兼容");
        check(STATUS_FAILURE_TIMEOUT, -1, null, false, "超时");
        System.out.println("PASS 14 installer outcomes, public status codes and private detail redaction");
        if(!LoginUpdate.preferBase(true,37,"Xiaomi") || !LoginUpdate.preferBase(true,37,"xiaomi")
                || LoginUpdate.preferBase(false,37,"Xiaomi") || LoginUpdate.preferBase(true,36,"Xiaomi")
                || LoginUpdate.preferBase(true,37,"Google")) throw new AssertionError("base preference");
        String low=LoginUpdate.notice(6_000_000_000L,3_750_000_000L,2_139_000_000L,false);
        String full=LoginUpdate.notice(350_800_000_000L,11_700_000_000L,2_139_000_000L,true);
        if(!low.contains("剩余空间偏少") || !low.contains("7.0 GB") || !full.contains("兼容本机安装器")
                || full.contains("偏少")) throw new AssertionError("space notice");
        System.out.println("PASS Xiaomi API 37, other devices, missing base and storage advice");
    }
}
