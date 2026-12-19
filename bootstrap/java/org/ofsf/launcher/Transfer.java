package org.ofsf.launcher;

import java.io.*;
import java.security.MessageDigest;
import java.util.Locale;

/** One durable prefix per object. Reuse complete blocks from a previous APK, never a partial block. */
final class Transfer {
    static final int BLOCK = 8 << 20;
    interface Source { InputStream read(long start,int count) throws Exception; }
    interface Progress { void update(long current,long total) throws IOException; }

    static String hex(byte[] digest) {
        StringBuilder text=new StringBuilder(digest.length*2);
        for(byte b:digest) text.append(Character.forDigit((b>>4)&15,16)).append(Character.forDigit(b&15,16));
        return text.toString();
    }

    static void consume(InputStream input, long length, OutputStream output, MessageDigest digest) throws IOException {
        byte[] buf=new byte[128*1024];
        while(length>0) {
            interrupted();
            int n=input.read(buf,0,(int)Math.min(length,buf.length));
            if(n<=0) throw new EOFException("文件提前结束，请确认已完整传输。");
            if (output!=null) output.write(buf,0,n);
            digest.update(buf,0,n);
            length-=n;
        }
    }

    static void interrupted() throws IOException {
        if (Thread.currentThread().isInterrupted()) throw new InterruptedIOException("任务已暂停。");
    }

    private static boolean matches(RandomAccessFile file,long offset,int n,String hash) throws Exception {
        if(file==null || file.length()<offset+n) return false;
        file.seek(offset);
        MessageDigest digest=MessageDigest.getInstance("SHA-256");
        byte[] temp=new byte[128*1024];
        while(n>0) {
            interrupted();
            int take=Math.min(n,temp.length);
            file.readFully(temp,0,take);
            digest.update(temp,0,take);
            n-=take;
        }
        return hash.equals(hex(digest.digest()));
    }

    static void fetch(File file, File reuse, long length, String hash, String[] hashes,
                      Source source, Progress progress) throws Exception {
        try (RandomAccessFile out=new RandomAccessFile(file,"rw");
             RandomAccessFile old=reuse!=null && reuse.isFile()?new RandomAccessFile(reuse,"r"):null) {
            byte[] buf=new byte[128*1024];
            MessageDigest total=MessageDigest.getInstance("SHA-256");
            for(int i=0;i<hashes.length;i++) {
                interrupted();
                long off=(long)i*BLOCK;
                int count=(int)Math.min(BLOCK,length-off);
                boolean good=matches(out,off,count,hashes[i]);
                if(!good) {
                    if(file.getUsableSpace()<count+(48L<<20)) throw new IOException("设备空间不足，请清理后继续。");
                    if(matches(old,off,count,hashes[i])) {
                        old.seek(off);
                        out.seek(off);
                        for(int left=count;left>0;) {
                            int n=Math.min(left,buf.length);
                            old.readFully(buf,0,n);out.write(buf,0,n);left-=n;
                        }
                    } else {
                        for(int attempt=0;;attempt++) {
                            interrupted();
                            try (InputStream in=source.read(off,count)) {
                                MessageDigest block=MessageDigest.getInstance("SHA-256");
                                out.seek(off);
                                for(int left=count;left>0;) {
                                    interrupted();
                                    int n=in.read(buf,0,Math.min(left,buf.length));
                                    if(n<=0) throw new EOFException("下载中断。");
                                    block.update(buf,0,n);
                                    out.write(buf,0,n);
                                    left-=n;
                                    progress.update(off+count-left,length);
                                }
                                if(!hashes[i].equals(hex(block.digest()))) throw new IOException("下载块校验未通过。");
                                break;
                            } catch (IOException error) {
                                interrupted();
                                if(attempt>=5) throw new IOException("下载暂时中断。再次点击可从已校验的进度继续。",error);
                                Thread.sleep(Math.min(16,1<<attempt)*1000L);
                            }
                        }
                    }
                }
                out.seek(off);
                for(int left=count;left>0;) {
                    int n=Math.min(left,buf.length);
                    out.readFully(buf,0,n);total.update(buf,0,n);left-=n;
                }
                progress.update(off+count,length);
            }
            if(!hash.equals(hex(total.digest()))) throw new IOException("整包校验未通过。请重试。");
            out.setLength(length);
            out.getFD().sync();
        }
    }
    private Transfer() {}
}
