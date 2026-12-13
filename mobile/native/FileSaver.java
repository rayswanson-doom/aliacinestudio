package com.aliacinestudio.app;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.IOException;
import java.io.OutputStream;
import java.util.Locale;

/** Writes files into Downloads/AliaCineStudio through MediaStore (no storage permission needed on API 29+). */
final class FileSaver {
  static final long MAX_BYTES = 4L * 1024 * 1024 * 1024;

  private FileSaver() {}

  /** An open, not yet finished download. */
  static final class Target {
    final OutputStream out;
    private final Uri uri;
    private final ContentResolver resolver;

    Target(Uri uri, OutputStream out, ContentResolver resolver) {
      this.uri = uri;
      this.out = out;
      this.resolver = resolver;
    }

    void finish() throws IOException {
      out.close();
      ContentValues done = new ContentValues();
      done.put(MediaStore.MediaColumns.IS_PENDING, 0);
      resolver.update(uri, done, null, null);
    }

    void abort() {
      try {
        out.close();
      } catch (IOException ignored) {
        // already failing
      }
      resolver.delete(uri, null, null);
    }
  }

  static Target open(Context context, String name, String mime) throws IOException {
    ContentResolver resolver = context.getContentResolver();
    ContentValues values = new ContentValues();
    values.put(MediaStore.MediaColumns.DISPLAY_NAME, sanitizeName(name));
    values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
    values.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/AliaCineStudio");
    values.put(MediaStore.MediaColumns.IS_PENDING, 1);
    Uri uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
    if (uri == null) {
      throw new IOException("Could not create the file in Downloads");
    }
    OutputStream out = resolver.openOutputStream(uri);
    if (out == null) {
      resolver.delete(uri, null, null);
      throw new IOException("Could not open the file for writing");
    }
    return new Target(uri, out, resolver);
  }

  /** No path separators, no control characters, no hidden files, bounded length. */
  static String sanitizeName(String name) {
    String n = name == null ? "" : name.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").trim();
    while (n.startsWith(".")) {
      n = n.substring(1);
    }
    if (n.isEmpty()) {
      n = "download";
    }
    return n.length() > 120 ? n.substring(n.length() - 120) : n; // keep the extension
  }

  /** Only media-ish types are saved under their own type; everything else is a plain binary. */
  static String safeMime(String mime) {
    if (mime == null) {
      return "application/octet-stream";
    }
    String m = mime.toLowerCase(Locale.ROOT);
    int semi = m.indexOf(';');
    if (semi >= 0) {
      m = m.substring(0, semi);
    }
    m = m.trim();
    if (m.startsWith("video/") || m.startsWith("audio/") || m.startsWith("image/")
        || m.equals("text/plain") || m.equals("application/json") || m.equals("application/zip")) {
      return m;
    }
    return "application/octet-stream";
  }
}
