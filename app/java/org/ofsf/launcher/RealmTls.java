package org.ofsf.launcher;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.UnknownHostException;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.cert.Certificate;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Arrays;
import java.util.Collection;
import java.util.List;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLPeerUnverifiedException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.SSLSocketFactory;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

final class RealmTls {
    private static final int TIMEOUT = 8000;
    private static final String HEX = "0123456789abcdef";
    private final RealmAddress address;
    private final SSLSocketFactory sockets;

    RealmTls(RealmAddress address) throws GeneralSecurityException {
        this.address = address;
        sockets = address.fingerprint.isEmpty() ? HttpsURLConnection.getDefaultSSLSocketFactory()
                : pinnedFactory(address.fingerprint);
    }

    SSLSocket open() throws IOException {
        Socket tcp = new Socket();
        SSLSocket tls = null;
        try {
            tcp.connect(new InetSocketAddress(address.host, address.port), TIMEOUT);
            tcp.setSoTimeout(TIMEOUT);
            tls = (SSLSocket) sockets.createSocket(tcp, address.host, address.port, true);
            tls.setEnabledProtocols(Arrays.stream(tls.getEnabledProtocols())
                    .filter(name -> name.equals("TLSv1.2") || name.equals("TLSv1.3")).toArray(String[]::new));
            tls.startHandshake();
            if (!hostnameMatches(tls)) {
                throw new SSLPeerUnverifiedException("Server certificate hostname mismatch");
            }
            return tls;
        } catch (IOException | RuntimeException error) {
            closeOnFailure(tls == null ? tcp : tls, error);
            throw error;
        }
    }

    static String peerCertificateSha256(SSLSocket socket) throws IOException {
        Certificate[] chain = socket.getSession().getPeerCertificates();
        if (chain.length == 0) throw new SSLPeerUnverifiedException("Missing server certificate");
        try {
            byte[] digest = certificateDigest(chain[0]);
            StringBuilder hex = new StringBuilder(digest.length * 2);
            for (byte value : digest) {
                hex.append(HEX.charAt((value & 0xff) >>> 4)).append(HEX.charAt(value & 0x0f));
            }
            return hex.toString();
        } catch (CertificateException error) {
            throw new IOException("Could not read the verified server certificate", error);
        }
    }

    private boolean hostnameMatches(SSLSocket tls) throws IOException {
        Certificate[] chain;
        try {
            chain = tls.getSession().getPeerCertificates();
        } catch (javax.net.ssl.SSLPeerUnverifiedException error) {
            return false;
        }
        if (chain == null || chain.length == 0 || !(chain[0] instanceof X509Certificate)) return false;
        X509Certificate leaf = (X509Certificate) chain[0];
        byte[] expected = ipLiteral(address.host);
        if (expected == null) {
            return HttpsURLConnection.getDefaultHostnameVerifier().verify(address.host, tls.getSession());
        }
        try {
            Collection<List<?>> names = leaf.getSubjectAlternativeNames();
            if (names != null) {
                for (List<?> name : names) {
                    if (name == null || name.size() < 2) continue;
                    Object type = name.get(0);
                    if (!(type instanceof Integer) || ((Integer) type) != 7) continue;
                    Object value = name.get(1);
                    byte[] actual = value instanceof byte[] ? (byte[]) value
                            : ipLiteral(value == null ? "" : String.valueOf(value));
                    if (actual != null && MessageDigest.isEqual(expected, actual)) return true;
                }
            }
        } catch (CertificateException ignored) {
            return false;
        }
        return false;
    }

    private static byte[] ipLiteral(String host) {
        if (host == null || host.isEmpty()) return null;
        boolean ipv4 = host.matches("[0-9]{1,3}(?:\\.[0-9]{1,3}){3}");
        boolean ipv6 = host.indexOf(':') >= 0;
        if (!ipv4 && !ipv6) return null;
        try {
            return InetAddress.getByName(host).getAddress();
        } catch (UnknownHostException error) {
            return null;
        }
    }

    static void closeOnFailure(Socket socket, Exception error) {
        try {
            socket.close();
        } catch (IOException closeError) {
            error.addSuppressed(closeError);
        }
    }

    private static SSLSocketFactory pinnedFactory(String fingerprint) throws GeneralSecurityException {
        byte[] expected = RealmAddress.decodeFingerprint(fingerprint);
        X509TrustManager trust = new X509TrustManager() {
            @Override
            public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                throw new CertificateException("Unexpected client certificate");
            }

            @Override
            public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
                if (chain == null || chain.length == 0) {
                    throw new CertificateException("Missing server certificate");
                }
                chain[0].checkValidity();
                if (!MessageDigest.isEqual(expected, certificateDigest(chain[0]))) {
                    throw new CertificateException("Server certificate fingerprint mismatch");
                }
            }

            @Override
            public X509Certificate[] getAcceptedIssuers() {
                return new X509Certificate[0];
            }
        };
        SSLContext context = SSLContext.getInstance("TLS");
        context.init(null, new TrustManager[]{trust}, null);
        return context.getSocketFactory();
    }

    private static byte[] certificateDigest(Certificate certificate) throws CertificateException {
        try {
            return MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
        } catch (NoSuchAlgorithmException error) {
            throw new CertificateException(error);
        }
    }
}
