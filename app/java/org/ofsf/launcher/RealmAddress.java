package org.ofsf.launcher;

import java.net.IDN;
import java.net.URI;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class RealmAddress {
    private static final Pattern AUTHORITY = Pattern.compile("(\\[[0-9a-fA-F:.]+\\]|[^:\\[\\]]+)(?::([0-9]{1,5}))?");
    private static final Pattern PIN = Pattern.compile("[0-9a-fA-F]{64}");
    private static final String HTTPS = "https://";

    final String origin;
    final String fingerprint;
    final String authority;
    final String host;
    final int port;

    private RealmAddress(String host, int port, String fingerprint) {
        this.host = host.startsWith("[") ? host.substring(1, host.length() - 1) : host;
        this.port = port;
        authority = host + ":" + port;
        origin = HTTPS + authority;
        this.fingerprint = fingerprint;
    }

    static RealmAddress parse(String input) {
        String address = input.trim();
        boolean hasScheme = address.regionMatches(true, 0, HTTPS, 0, HTTPS.length());
        String fingerprint = "";
        int fragment = address.indexOf('#');
        if (fragment >= 0) {
            String suffix = address.substring(fragment + 1);
            if (!hasScheme || !suffix.startsWith("ofsf=") || !PIN.matcher(suffix.substring(5)).matches()) {
                throw new IllegalArgumentException("请粘贴服主提供的完整联机地址。");
            }
            fingerprint = suffix.substring(5).toLowerCase(Locale.ROOT);
            address = address.substring(0, fragment);
        }
        String authority = hasScheme ? address.substring(HTTPS.length()) : address;
        if (authority.endsWith("/")) {
            authority = authority.substring(0, authority.length() - 1);
        }
        if (authority.length() > 320 || authority.matches("(?s).*[\\s\\p{Cntrl}/\\\\@?%#].*")) {
            throw invalidAddress();
        }
        if (authority.indexOf(':') != authority.lastIndexOf(':') && !authority.startsWith("[")) {
            authority = "[" + authority + "]";
        }
        Matcher match = AUTHORITY.matcher(authority);
        if (!match.matches()) {
            throw invalidAddress();
        }
        int port = match.group(2) == null ? 18443 : Integer.parseInt(match.group(2));
        if (port < 1 || port > 65535) {
            throw new IllegalArgumentException("区服端口应在 1 到 65535 之间。");
        }
        String host = match.group(1);
        try {
            if (host.startsWith("[")) {
                URI.create(HTTPS + host);
            } else {
                host = IDN.toASCII(host, IDN.USE_STD3_ASCII_RULES);
                if (host.length() > 253 || host.isEmpty()) {
                    throw invalidAddress();
                }
            }
        } catch (IllegalArgumentException e) {
            throw invalidAddress();
        }
        return new RealmAddress(host.toLowerCase(Locale.ROOT), port, fingerprint);
    }

    static byte[] decodeFingerprint(String value) {
        String hex = value.trim().replace(":", "");
        if (!PIN.matcher(hex).matches()) {
            throw new IllegalArgumentException("请输入 64 位 SHA-256 签名指纹。");
        }
        byte[] bytes = new byte[32];
        for (int i = 0; i < bytes.length; i++) {
            bytes[i] = (byte) Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
        }
        return bytes;
    }

    String invite() {
        return fingerprint.isEmpty() ? origin : origin + "#ofsf=" + fingerprint;
    }

    private static IllegalArgumentException invalidAddress() {
        return new IllegalArgumentException("请输入区服 IP、HTTPS 域名或完整联机地址。");
    }
}
