package org.ofsf.launcher;
import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;

public final class DeliveryTest {
    static String sha(byte[] data) throws Exception {
        return Transfer.hex(MessageDigest.getInstance("SHA-256").digest(data));
    }
    static void resume(Path root) throws Exception {
        int b=Transfer.BLOCK;
        byte[] expected=new byte[b*2+123];
        new Random(42).nextBytes(expected);
        File old=root.resolve("older").toFile(), dest=root.resolve("newer").toFile();
        byte[] damaged=expected.clone();
        damaged[b]^=1;
        Files.write(old.toPath(),damaged);
        Files.write(dest.toPath(),Arrays.copyOf(expected,b+1));
        String[] blocks=new String[3];
        for(int i=0;i<3;i++)blocks[i]=sha(Arrays.copyOfRange(expected,i*b,Math.min((i+1)*b,expected.length)));
        List<Long> reads=new ArrayList<>();
        Transfer.fetch(dest,old,expected.length,sha(expected),blocks,(off,count)->{
            reads.add(off);
            return new ByteArrayInputStream(expected,(int)off,count-(reads.size()==1?1:0));
        },(n,total)->{});
        if(!reads.equals(Arrays.asList((long)b,(long)b))||!Arrays.equals(Files.readAllBytes(dest.toPath()),expected))
            throw new AssertionError("resume "+reads);
        try(RandomAccessFile out=new RandomAccessFile(dest,"rw")){out.setLength(2L*b+7);}
        Transfer.fetch(dest,null,expected.length,sha(expected),blocks,(off,count)->{
            if(count!=123||off!=2L*b)throw new AssertionError("tail");
            return new ByteArrayInputStream(expected,(int)off,count);
        },(n,total)->{});
        System.out.println("PASS resume, short read retry, block reuse, partial last chunk");
    }
    public static void main(String[] args) throws Exception {
        resume(Paths.get(args[0]));
        for(int i=1;i<args.length;i+=4) {
            long[] ranges=Arrays.stream(args[i+1].split(",")).mapToLong(Long::parseLong).toArray();
            long expected=Long.parseLong(args[i+2]);
            try(InputStream in=new GameArchive(new FileInputStream(args[i]),ranges)) {
                MessageDigest digest=MessageDigest.getInstance("SHA-256");
                Transfer.consume(in,expected,null,digest);
                if(in.read()!=-1 || !Transfer.hex(digest.digest()).equals(args[i+3])) throw new AssertionError("archive");
                System.out.println("PASS "+new File(args[i]).getName()+" "+expected);
            }
        }
    }
}
