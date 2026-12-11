package com.aliacinestudio.app;

import android.os.Bundle;
import android.webkit.URLUtil;
import android.webkit.WebView;

import com.getcapacitor.BridgeActivity;

import org.json.JSONObject;

/** Capacitor activity that saves generated videos to Downloads (http(s) and blob: URLs). */
public class MainActivity extends BridgeActivity {

  // Reads the blob inside the page and hands it to Java in 1 MiB base64 chunks.
  private static final String BLOB_JS =
      "(async function(u,name,mime){"
          + "var B=window.AliacineAndroid,id=-1;"
          + "try{"
          + "var r=await fetch(u);var blob=await r.blob();"
          + "id=B.begin(name,blob.type||mime);"
          + "if(id<0){throw new Error('could not open the file');}"
          + "var CH=1048576;"
          + "for(var o=0;o<blob.size;o+=CH){"
          + "var buf=new Uint8Array(await blob.slice(o,o+CH).arrayBuffer());"
          + "var s='';"
          + "for(var i=0;i<buf.length;i+=32768){s+=String.fromCharCode.apply(null,buf.subarray(i,i+32768));}"
          + "if(!B.chunk(id,btoa(s))){throw new Error('write failed');}"
          + "}"
          + "B.end(id,name);"
          + "}catch(e){B.fail(id);B.error(String(e));}"
          + "})(%URL%,%NAME%,%MIME%);";

  @Override
  public void onCreate(Bundle savedInstanceState) {
    super.onCreate(savedInstanceState);

    final WebView web = getBridge().getWebView();
    web.addJavascriptInterface(new BlobBridge(this), "AliacineAndroid");
    web.setDownloadListener(
        (url, userAgent, contentDisposition, mimeType, contentLength) -> {
          if (url != null && url.startsWith("blob:")) {
            saveBlob(web, url, contentDisposition, mimeType);
          } else {
            DownloadHandler.start(this, url, userAgent, contentDisposition, mimeType);
          }
        });
  }

  private void saveBlob(WebView web, String url, String contentDisposition, String mimeType) {
    String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
    String script =
        BLOB_JS
            .replace("%URL%", JSONObject.quote(url))
            .replace("%NAME%", JSONObject.quote(name))
            .replace("%MIME%", JSONObject.quote(mimeType == null ? "" : mimeType));
    web.post(() -> web.evaluateJavascript(script, null));
  }
}
