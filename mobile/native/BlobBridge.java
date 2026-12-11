package com.aliacinestudio.app;

import android.app.Activity;
import android.util.Base64;
import android.webkit.JavascriptInterface;

import java.io.IOException;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Receives blob: downloads from the page in chunks and writes them to Downloads.
 * Exposed to the page as window.AliacineAndroid; only the connected server should ever call it.
 * Limits: media-type allow-list, sanitized names, 4 GiB cap, at most 4 files in flight.
 */
public final class BlobBridge {
  private static final int MAX_OPEN = 4;

  private final Activity activity;
  private final Map<Integer, FileSaver.Target> open = new ConcurrentHashMap<>();
  private final Map<Integer, Long> written = new ConcurrentHashMap<>();
  private final AtomicInteger ids = new AtomicInteger();

  BlobBridge(Activity activity) {
    this.activity = activity;
  }

  @JavascriptInterface
  public int begin(String name, String mime) {
    if (open.size() >= MAX_OPEN) {
      return -1;
    }
    try {
      FileSaver.Target target = FileSaver.open(activity, name, FileSaver.safeMime(mime));
      int id = ids.incrementAndGet();
      open.put(id, target);
      written.put(id, 0L);
      return id;
    } catch (IOException e) {
      return -1;
    }
  }

  @JavascriptInterface
  public boolean chunk(int id, String base64) {
    FileSaver.Target target = open.get(id);
    Long soFar = written.get(id);
    if (target == null || soFar == null || base64 == null) {
      return false;
    }
    try {
      byte[] data = Base64.decode(base64, Base64.DEFAULT);
      long total = soFar + data.length;
      if (total > FileSaver.MAX_BYTES) {
        throw new IOException("too large");
      }
      target.out.write(data);
      written.put(id, total);
      return true;
    } catch (IOException | IllegalArgumentException e) {
      fail(id);
      return false;
    }
  }

  @JavascriptInterface
  public boolean end(int id, String name) {
    FileSaver.Target target = open.remove(id);
    written.remove(id);
    if (target == null) {
      return false;
    }
    try {
      target.finish();
      DownloadHandler.toast(activity, "Saved " + FileSaver.sanitizeName(name) + " to Downloads/aliacinestudio");
      return true;
    } catch (IOException e) {
      target.abort();
      DownloadHandler.toast(activity, "Could not finish saving the file.");
      return false;
    }
  }

  @JavascriptInterface
  public void fail(int id) {
    FileSaver.Target target = open.remove(id);
    written.remove(id);
    if (target != null) {
      target.abort();
    }
  }

  @JavascriptInterface
  public void error(String message) {
    String text = message == null ? "unknown error" : message;
    DownloadHandler.toast(activity, "Download failed: " + (text.length() > 120 ? text.substring(0, 120) : text));
  }
}
