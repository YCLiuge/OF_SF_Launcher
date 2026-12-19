package org.ofsf.launcher;

import android.content.Context;
import android.content.pm.PackageManager;
import android.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.security.PublicKey;
import java.security.MessageDigest;
import java.security.cert.CertificateFactory;
import java.security.Signature;
import java.nio.charset.StandardCharsets;

final class GameRelease {
    static final String GAME = "com.Nekootan.kfkj.android";
    static final String CHANNEL = "/mod/v1/realms/ofsf/channels/android/current";
    static final int LIMIT = 512 * 1024;
    final long sequence, version;
    final int revision, bootstrapVersion;
    final String id;
    final Item base, ui, resources, bootstrap;

    static final class Item {
        final String hash;
        final long length;
        final String[] chunks;
        final long[] regions;
        Item(JSONObject o) throws Exception {
            hash = o.getString("sha256");
            length = o.getLong("size");
            check(hash.matches("[a-f0-9]{64}") && length > 0 && length <= (32L << 30));
            JSONArray array = o.getJSONArray("chunks");
            check(array.length() == (length - 1) / Transfer.BLOCK + 1);
            chunks = new String[array.length()];
            for (int i=0;i<chunks.length;i++) {
                chunks[i] = array.getString(i);
                check(chunks[i].matches("[a-f0-9]{64}"));
            }
            JSONArray extents = o.optJSONArray("ranges");
            regions = new long[extents == null ? 0 : extents.length() * 2];
            long bytes=0, end=0;
            for (int i=0;i<regions.length;i+=2) {
                JSONArray pair = extents.getJSONArray(i/2);
                long pos=pair.getLong(0), n=pair.getLong(1);
                check(pos>=end && pos <= (64L<<30) && n>0 && n<=length);
                regions[i]=pos;
                regions[i+1]=n;
                bytes+=n;
                end=pos+n;
            }
            check(regions.length==0 || (regions.length<=128 && bytes==length));
        }
    }

    static GameRelease parse(Context c, byte[] data) throws Exception {
        check(data.length<=LIMIT);
        JSONObject envelope = new JSONObject(new String(data, StandardCharsets.UTF_8));
        byte[] bytes = Base64.decode(envelope.getString("payload"),Base64.DEFAULT);
        Signature verifier = Signature.getInstance("SHA256withRSA");
        verifier.initVerify(key(c));
        verifier.update(bytes);
        check(verifier.verify(Base64.decode(envelope.getString("signature"),Base64.DEFAULT)));
        return new GameRelease(new JSONObject(new String(bytes,StandardCharsets.UTF_8)));
    }

    private GameRelease(JSONObject o) throws Exception {
        check(o.getInt("schema")==1 && o.getString("channel").equals("ofsf.android.v1")
                && o.getString("package").equals(GAME) && o.getInt("block")==Transfer.BLOCK);
        version=o.getLong("versionCode");
        sequence=o.getLong("sequence");
        revision=o.getInt("revision");
        id=o.getString("release");
        check(id.matches("[a-f0-9]{64}") && version>0 && sequence>0 && revision>=30);
        base=new Item(o.getJSONObject("base"));
        ui=new Item(o.getJSONObject("ui"));
        resources=new Item(o.getJSONObject("resources"));
        bootstrap=o.has("bootstrap") ? new Item(o.getJSONObject("bootstrap")) : null;
        bootstrapVersion=o.optInt("bootstrapVersion",0);
        check(base.regions.length>0 && resources.regions.length>0 && ui.length<8*1024*1024);
    }

    static PublicKey key(Context c) throws Exception {
        byte[] signer=c.getPackageManager().getPackageInfo(c.getPackageName(),PackageManager.GET_SIGNING_CERTIFICATES)
                .signingInfo.getApkContentsSigners()[0].toByteArray();
        return CertificateFactory.getInstance("X.509").generateCertificate(new ByteArrayInputStream(signer)).getPublicKey();
    }
    static void check(boolean ok) throws IOException {
        if (!ok) throw new IOException("发布清单未通过验证，请检查版本来源。");
    }
}
