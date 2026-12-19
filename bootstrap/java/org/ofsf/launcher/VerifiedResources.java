package org.ofsf.launcher;

import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.*;

/** Only expose one already verified archive to the installed game for this import. */
public final class VerifiedResources extends ContentProvider {
    @Override public boolean onCreate(){return true;}
    @Override public ParcelFileDescriptor openFile(Uri uri,String mode)throws FileNotFoundException {
        Context c=getContext();
        String name=InstallResult.prefs(c).getString("grant","");
        if(!"r".equals(mode)||!GameRelease.GAME.equals(getCallingPackage())||!name.matches("[0-9a-f]{64}")
                || !uri.getPath().equals("/"+name))throw new FileNotFoundException();
        return ParcelFileDescriptor.open(new File(c.getNoBackupFilesDir(),name),ParcelFileDescriptor.MODE_READ_ONLY);
    }
    @Override public String getType(Uri uri){return "application/zip";}
    @Override public Cursor query(Uri u,String[] p,String s,String[] a,String o){return null;}
    @Override public Uri insert(Uri u,ContentValues v){throw new UnsupportedOperationException();}
    @Override public int delete(Uri u,String s,String[] a){throw new UnsupportedOperationException();}
    @Override public int update(Uri u,ContentValues v,String s,String[] a){throw new UnsupportedOperationException();}
}
