package org.ofsf.launcher;

import android.content.Context;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.net.ssl.SSLSocket;

/** Anonymous, pinned HTTPS only. Object requests never carry a login, cookies or redirects. */
final class Distribution {
    private final List<RealmAddress> origins=new ArrayList<>();
    private int next;
    private void failover() { next=(next+1)%origins.size(); }
    Distribution(Context c) throws IOException {
        try(BufferedReader reader=new BufferedReader(new InputStreamReader(c.getAssets().open("routes.txt"),StandardCharsets.UTF_8))) {
            for(String s;(s=reader.readLine())!=null;) if(!s.isEmpty()) origins.add(RealmAddress.parse(s));
        }
        if (origins.isEmpty()) throw new IOException("未配置下载源。");
    }
    private static String line(InputStream input) throws IOException {
        StringBuilder line=new StringBuilder();
        while (line.length()<4096) {
            int ch=input.read();
            if(ch==-1) break;
            if(ch=='\n') return line.toString().trim();
            if(ch!='\r') line.append((char)ch);
        }
        throw new IOException("响应头不完整。");
    }

    private InputStream get(String path,long start,int count,long total) throws Exception {
        RealmAddress origin=origins.get(next);
        SSLSocket socket=new RealmTls(origin).open();
        try {
            socket.setSoTimeout(24000);
            String range=count>0?"bytes="+start+"-"+(start+count-1):"";
            String request="GET "+path+" HTTP/1.1\r\nHost: "+origin.authority+"\r\nConnection: close\r\n"
                    +(count>0?"Range: "+range+"\r\n":"")+"\r\n";
            socket.getOutputStream().write(request.getBytes(StandardCharsets.US_ASCII));
            InputStream in=new BufferedInputStream(socket.getInputStream(),128*1024);
            String status=line(in);
            if(!status.matches("HTTP/1\\.[01] "+(count>0?"206":"200")+"( .*)?")) throw new IOException("资源暂时不可用。");
            Map<String,String> headers=new HashMap<>();
            for(int i=0;;i++) {
                if (i>32) throw new IOException("无效响应。");
                String h=line(in);
                if(h.isEmpty()) break;
                int p=h.indexOf(':');
                if(p<1) throw new IOException("无效响应头。");
                headers.put(h.substring(0,p).toLowerCase(Locale.ROOT),h.substring(p+1).trim());
            }
            long n=Long.parseLong(headers.getOrDefault("content-length","-1"));
            String expected="bytes "+start+"-"+(start+count-1)+"/"+total;
            if(n<1 || (count>0 ? n!=count || !expected.equals(headers.get("content-range")) : n>GameRelease.LIMIT))
                throw new IOException("下载范围不匹配。");
            return new FilterInputStream(in) {
                @Override public void close() throws IOException { socket.close(); }
            };
        } catch(Exception e) {
            try {socket.close();}catch(IOException ignored){}
            throw new IOException("未取得完整的区服响应。",e);
        }
    }

    static byte[] small(InputStream input) throws IOException {
        try(InputStream in=input;ByteArrayOutputStream out=new ByteArrayOutputStream()){
            byte[] b=new byte[8192];
            for(int n;(n=in.read(b))!=-1;) {
                if(n+out.size()>GameRelease.LIMIT) throw new IOException("发布清单过大。");
                out.write(b,0,n);
            }
            return out.toByteArray();
        }
    }

    byte[] current() throws IOException {
        for(int i=0;i<origins.size();i++) {
            Transfer.interrupted();
            try{return small(get(GameRelease.CHANNEL,0,0,0));}catch(Exception ignored){failover();}
        }
        throw new IOException("暂时无法连接下载源，可继续用本地包或稍后重试。");
    }

    void fetch(GameRelease.Item item, File dest, File reuse, Transfer.Progress progress) throws Exception {
        // Only a retry requests the same offset twice. A slow or broken route should not
        // stall every fourth block of a multi-gigabyte download.
        Transfer.fetch(dest,reuse,item.length,item.hash,item.chunks,new Transfer.Source() {
            long previous=-1;
            public InputStream read(long start,int count) throws Exception {
                if(previous==start) failover();
                previous=start;
                return get("/mod/v1/objects/"+item.hash,start,count,item.length);
            }
        },progress);
    }
}
