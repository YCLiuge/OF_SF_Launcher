package org.ofsf.launcher;

import java.io.BufferedInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Read signed byte ranges in the original APKS without unpacking six asset APKs.
 *  The optional outer ZIP contains exactly one APKS as its first entry. */
final class GameArchive extends InputStream {
    private final InputStream in;
    private final long[] regions;
    private final byte[] skipBuffer = new byte[128 * 1024];
    private int next;
    private long position, remaining;

    GameArchive(InputStream source, long[] ranges) throws IOException {
        if (ranges == null || ranges.length == 0 || ranges.length > 128 || (ranges.length & 1) != 0)
            throw new IOException("资源目录无效。");
        this.regions = ranges.clone();
        BufferedInputStream raw = new BufferedInputStream(source, 256 * 1024);
        raw.mark(2048);
        ZipEntry first = new ZipInputStream(raw).getNextEntry();
        if (first == null) throw new IOException("请选择完整的游戏包。");
        if (first.getName().equals("base.apk")) {
            raw.reset();
            in = raw;
        } else if (first.getName().endsWith(".apks")) {
            raw.reset();
            ZipInputStream outer = new ZipInputStream(raw);
            outer.getNextEntry();
            in = outer;
        } else throw new IOException("请选择完整 .apks 或含它的 ZIP，单个 APK 不能导入。");
    }

    @Override public int read(byte[] data, int start, int count) throws IOException {
        if (count == 0) return 0;
        if (Thread.currentThread().isInterrupted()) throw new IOException("导入已暂停。");
        if (remaining == 0) {
            if (next == regions.length) return -1;
            long offset = regions[next++];
            remaining = regions[next++];
            if (offset < position || offset > (64L << 30) || remaining <= 0 || remaining > (32L << 30))
                throw new IOException("分片位置无效。");
            while (position < offset) {
                if (Thread.currentThread().isInterrupted()) throw new IOException("导入已暂停。");
                long skipped = in.skip(Math.min(offset - position, 16L << 20));
                if (skipped <= 0) skipped = in.read(skipBuffer, 0, (int)Math.min(offset - position, skipBuffer.length));
                if (skipped <= 0) throw new EOFException("游戏包不完整。");
                position += skipped;
            }
        }
        int n = in.read(data, start, (int)Math.min(remaining, count));
        if (n <= 0) throw new EOFException("资源文件不完整，请重新传输。");
        remaining -= n;
        position += n;
        return n;
    }

    @Override public int read() throws IOException {
        return read(skipBuffer, 0, 1) < 0 ? -1 : skipBuffer[0] & 255;
    }

    @Override public void close() throws IOException { in.close(); }
}
