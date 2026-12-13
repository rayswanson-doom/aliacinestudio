package com.aliacinestudio.app;

import android.app.Activity;
import android.net.Uri;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.widget.Toast;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Streams http(s) downloads straight into Downloads from inside the app process.
 * DownloadManager runs in a system process and can refuse cleartext LAN servers; this does not.
 */
final class DownloadHandler {
  private static final ExecutorService POOL = Executors.newFixedThreadPool(2);

  private DownloadHandler() {}

  static void toast(Activity activity, String message) {
    activity.runOnUiThread(() -> Toast.makeText(activity, message, Toast.LENGTH_LONG).show());
  }

  static void start(Activity activity, String url, String userAgent, String contentDisposition,
      String mimeType) {
    Uri uri = Uri.parse(url);
    String scheme = uri.getScheme();
    if (!"http".equals(scheme) && !"https".equals(scheme)) {
      toast(activity, "This download type is not supported.");
      return;
    }
    final String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
    final String cookies = CookieManager.getInstance().getCookie(url); // carries the access code
    toast(activity, "Downloading " + name + "...");

    POOL.execute(() -> {
      FileSaver.Target target = null;
      HttpURLConnection connection = null;
      try {
        connection = (HttpURLConnection) new URL(url).openConnection();
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(60000);
        connection.setInstanceFollowRedirects(true);
        if (userAgent != null) {
          connection.setRequestProperty("User-Agent", userAgent);
        }
        if (cookies != null) {
          connection.setRequestProperty("Cookie", cookies);
        }
        int status = connection.getResponseCode();
        if (status != HttpURLConnection.HTTP_OK) {
          throw new IOException("The server answered " + status);
        }
        String type = mimeType;
        if (type == null || type.isEmpty() || type.startsWith("application/octet-stream")) {
          type = connection.getContentType();
        }
        target = FileSaver.open(activity, name, FileSaver.safeMime(type));
        long total = 0;
        byte[] buffer = new byte[64 * 1024];
        try (InputStream in = connection.getInputStream()) {
          int read;
          while ((read = in.read(buffer)) != -1) {
            total += read;
            if (total > FileSaver.MAX_BYTES) {
              throw new IOException("The file is too large");
            }
            target.out.write(buffer, 0, read);
          }
        }
        target.finish();
        toast(activity, "Saved " + name + " to Downloads/AliaCineStudio");
      } catch (Exception e) {
        if (target != null) {
          target.abort();
        }
        String why = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
        toast(activity, "Download failed: " + why);
      } finally {
        if (connection != null) {
          connection.disconnect();
        }
      }
    });
  }
}
