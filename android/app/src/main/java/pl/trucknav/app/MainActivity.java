package pl.trucknav.app;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Color;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.Enumeration;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

public class MainActivity extends Activity {
    private static final int REQ_ROUTE = 1, REQ_MAP = 2, REQ_PERM = 3;

    private WebView web;
    private LocalServer server;
    private TextToSpeech tts;
    private boolean ttsReady = false, ttsRussian = false;
    private AudioManager audio;
    private LocationManager locMgr;
    private boolean gpsWanted = false;
    private boolean pageReady = false;
    private final List<String> pendingJs = new ArrayList<String>();
    private volatile boolean cancelMap = false;
    private volatile boolean mapBusy = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        audio = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        locMgr = (LocationManager) getSystemService(Context.LOCATION_SERVICE);

        server = new LocalServer(this);
        try {
            server.start();
        } catch (IOException e) {
            Toast.makeText(this, "Не удалось запустить внутренний сервер: " + e.getMessage(),
                    Toast.LENGTH_LONG).show();
        }

        tts = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
            @Override
            public void onInit(int status) {
                if (status != TextToSpeech.SUCCESS) return;
                ttsReady = true;
                int r = tts.setLanguage(new Locale("ru", "RU"));
                ttsRussian = r != TextToSpeech.LANG_MISSING_DATA && r != TextToSpeech.LANG_NOT_SUPPORTED;
                tts.setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build());
                tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                    @Override public void onStart(String id) { }
                    @Override public void onDone(String id) { abandonFocus(); }
                    @Override public void onError(String id) { abandonFocus(); }
                });
            }
        });

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#101418"));
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setAllowFileAccess(false);
        WebView.setWebContentsDebuggingEnabled(true);
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onConsoleMessage(ConsoleMessage m) {
                android.util.Log.d("TruckNavJS", m.message() + " (" + m.sourceId() + ":" + m.lineNumber() + ")");
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                pageReady = true;
                for (String c : pendingJs) view.evaluateJavascript(c, null);
                pendingJs.clear();
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                if (url.startsWith("http://127.0.0.1:" + LocalServer.PORT)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (RuntimeException ignored) {
                }
                return true;
            }
        });
        web.addJavascriptInterface(new Bridge(), "Android");
        setContentView(web);
        web.loadUrl("http://127.0.0.1:" + LocalServer.PORT + "/index.html");
        handleIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        handleIntent(intent);
    }

    @SuppressWarnings("deprecation")
    private void handleIntent(Intent i) {
        if (i == null) return;
        String a = i.getAction();
        Uri u = null;
        if (Intent.ACTION_VIEW.equals(a)) u = i.getData();
        else if (Intent.ACTION_SEND.equals(a)) u = (Uri) i.getParcelableExtra(Intent.EXTRA_STREAM);
        if (u != null) importFromUri(u);
    }

    @Override
    public void onBackPressed() {
        web.evaluateJavascript("(window.__back ? window.__back() : false)", new android.webkit.ValueCallback<String>() {
            @Override
            public void onReceiveValue(String v) {
                if (!"true".equals(v)) finish();
            }
        });
    }

    @Override
    protected void onDestroy() {
        stopGps();
        if (tts != null) {
            tts.stop();
            tts.shutdown();
        }
        if (server != null) server.stop();
        super.onDestroy();
    }

    // ---------- утилиты ----------

    private void js(final String code) {
        runOnUiThread(new Runnable() {
            @Override
            public void run() {
                if (!pageReady) {
                    pendingJs.add(code);
                } else {
                    web.evaluateJavascript(code, null);
                }
            }
        });
    }

    private void native_(String call) {
        js("window.__native && window.__native." + call);
    }

    private static String q(String s) {
        return JSONObject.quote(s == null ? "" : s);
    }

    private File routesDir() {
        File d = new File(getFilesDir(), "routes");
        if (!d.exists()) d.mkdirs();
        return d;
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
        return bos.toString("UTF-8");
    }

    private static void writeFile(File f, String text) throws IOException {
        FileOutputStream o = new FileOutputStream(f);
        try {
            o.write(text.getBytes("UTF-8"));
        } finally {
            o.close();
        }
    }

    private JSONArray readIndex() {
        File f = new File(routesDir(), "index.json");
        if (!f.isFile()) return new JSONArray();
        try {
            FileInputStream in = new FileInputStream(f);
            try {
                return new JSONArray(readAll(in));
            } finally {
                in.close();
            }
        } catch (Exception e) {
            return new JSONArray();
        }
    }

    /** Сохраняет файл маршрута и добавляет его в список. Возвращает описание (JSON). */
    private synchronized String importRouteText(String text) throws Exception {
        JSONObject doc = new JSONObject(text);
        if (!"truck-nav-route".equals(doc.optString("format"))) {
            throw new Exception("Это не файл маршрута Truck Nav");
        }
        String id = String.valueOf(System.currentTimeMillis());
        JSONObject meta = new JSONObject();
        meta.put("id", id);
        meta.put("name", doc.optString("name", "Маршрут"));
        meta.put("km", doc.optDouble("distance_km", 0));
        meta.put("min", doc.optDouble("duration_min", 0));
        JSONObject toll = doc.optJSONObject("toll");
        meta.put("toll", toll != null ? toll.optDouble("total", 0) : 0);
        meta.put("created", doc.optString("created", ""));
        writeFile(new File(routesDir(), id + ".json"), text);
        JSONArray old = readIndex();
        JSONArray fresh = new JSONArray();
        fresh.put(meta);
        for (int i = 0; i < old.length(); i++) fresh.put(old.get(i));
        writeFile(new File(routesDir(), "index.json"), fresh.toString());
        return meta.toString();
    }

    private void importFromUri(final Uri uri) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    InputStream in = getContentResolver().openInputStream(uri);
                    if (in == null) throw new IOException("не удалось открыть файл");
                    String text;
                    try {
                        text = readAll(in);
                    } finally {
                        in.close();
                    }
                    String meta = importRouteText(text);
                    native_("onRouteImported(" + q(meta) + ")");
                } catch (Exception e) {
                    native_("onError(" + q("Файл маршрута: " + e.getMessage()) + ")");
                }
            }
        }, "import-route").start();
    }

    private void requestFocus() {
        try {
            audio.requestAudioFocus(null, AudioManager.STREAM_MUSIC,
                    AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK);
        } catch (RuntimeException ignored) {
        }
    }

    private void abandonFocus() {
        try {
            audio.abandonAudioFocus(null);
        } catch (RuntimeException ignored) {
        }
    }

    // ---------- GPS ----------

    private final LocationListener locListener = new LocationListener() {
        @Override
        public void onLocationChanged(Location l) {
            native_(String.format(Locale.US, "onGps(%.6f,%.6f,%.2f,%.1f,%.1f)",
                    l.getLatitude(), l.getLongitude(),
                    l.hasSpeed() ? l.getSpeed() : -1.0,
                    l.hasBearing() ? l.getBearing() : -1.0,
                    l.hasAccuracy() ? l.getAccuracy() : -1.0));
        }

        @Override public void onStatusChanged(String provider, int status, Bundle extras) { }
        @Override public void onProviderEnabled(String provider) { native_("onGpsState(true)"); }
        @Override public void onProviderDisabled(String provider) { native_("onGpsState(false)"); }
    };

    private boolean hasLocationPermission() {
        return Build.VERSION.SDK_INT < 23
                || checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private void startGpsNow() {
        try {
            if (locMgr.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                locMgr.requestLocationUpdates(LocationManager.GPS_PROVIDER, 1000, 0, locListener, Looper.getMainLooper());
                native_("onGpsState(true)");
            } else {
                native_("onGpsState(false)");
            }
        } catch (SecurityException e) {
            native_("onError(" + q("Нет разрешения на местоположение") + ")");
        }
    }

    private void stopGps() {
        gpsWanted = false;
        try {
            locMgr.removeUpdates(locListener);
        } catch (RuntimeException ignored) {
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        if (requestCode != REQ_PERM) return;
        boolean ok = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
        native_("onPermission(" + ok + ")");
        if (ok && gpsWanted) startGpsNow();
    }

    // ---------- выбор файлов ----------

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (resultCode != RESULT_OK || data == null || data.getData() == null) return;
        Uri uri = data.getData();
        if (requestCode == REQ_ROUTE) importFromUri(uri);
        else if (requestCode == REQ_MAP) copyMapFromUri(uri);
    }

    private void copyMapFromUri(final Uri uri) {
        if (mapBusy) return;
        mapBusy = true;
        cancelMap = false;
        new Thread(new Runnable() {
            @Override
            public void run() {
                long total = -1;
                Cursor c = null;
                try {
                    c = getContentResolver().query(uri, null, null, null, null);
                    if (c != null && c.moveToFirst()) {
                        int i = c.getColumnIndex(OpenableColumns.SIZE);
                        if (i >= 0 && !c.isNull(i)) total = c.getLong(i);
                    }
                } catch (RuntimeException ignored) {
                } finally {
                    if (c != null) c.close();
                }
                try {
                    InputStream in = getContentResolver().openInputStream(uri);
                    if (in == null) throw new IOException("не удалось открыть файл");
                    saveMapStream(in, total);
                } catch (Exception e) {
                    native_("onMapDone(false," + q(e.getMessage()) + ")");
                } finally {
                    mapBusy = false;
                }
            }
        }, "copy-map").start();
    }

    /** Пишет поток в poland.mbtiles (через временный файл) с отчётом о ходе. */
    private void saveMapStream(InputStream in, long total) throws Exception {
        File part = new File(getFilesDir(), "poland.mbtiles.part");
        FileOutputStream out = new FileOutputStream(part);
        try {
            byte[] buf = new byte[1 << 16];
            long done = 0, last = 0;
            int n;
            while ((n = in.read(buf)) > 0) {
                if (cancelMap) throw new IOException("отменено");
                out.write(buf, 0, n);
                done += n;
                long now = System.currentTimeMillis();
                if (now - last > 500) {
                    last = now;
                    native_("onMapProgress(" + done + "," + total + ")");
                }
            }
        } finally {
            try {
                out.close();
            } catch (IOException ignored) {
            }
            try {
                in.close();
            } catch (IOException ignored) {
            }
        }
        // проверка: это файл SQLite?
        FileInputStream chk = new FileInputStream(part);
        byte[] head = new byte[15];
        int got = chk.read(head);
        chk.close();
        if (got < 15 || !new String(head, "US-ASCII").equals("SQLite format 3")) {
            part.delete();
            throw new IOException("это не файл карты (mbtiles)");
        }
        File dest = LocalServer.mapFile(this);
        server.reopenDb();
        if (dest.exists()) dest.delete();
        if (!part.renameTo(dest)) throw new IOException("не удалось сохранить карту");
        native_("onMapDone(true,\"\")");
    }

    // ---------- мост для страницы ----------

    private class Bridge {
        @JavascriptInterface
        public String version() {
            return "0.1";
        }

        @JavascriptInterface
        public void speak(final String text) {
            if (!ttsReady) return;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    requestFocus();
                    tts.speak(text, TextToSpeech.QUEUE_ADD, null, "u" + System.nanoTime());
                }
            });
        }

        @JavascriptInterface
        public void stopSpeak() {
            if (tts != null) tts.stop();
        }

        /** "ok" | "no-ru" (нет русского голоса) | "loading" */
        @JavascriptInterface
        public String voiceState() {
            if (!ttsReady) return "loading";
            return ttsRussian ? "ok" : "no-ru";
        }

        @JavascriptInterface
        public void startGps() {
            gpsWanted = true;
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    if (hasLocationPermission()) startGpsNow();
                    else requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION}, REQ_PERM);
                }
            });
        }

        @JavascriptInterface
        public void stopGps() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    MainActivity.this.stopGps();
                }
            });
        }

        // --- маршруты ---

        @JavascriptInterface
        public String listRoutes() {
            return readIndex().toString();
        }

        @JavascriptInterface
        public String readRoute(String id) {
            if (id == null || !id.matches("[0-9]+")) return "";
            try {
                FileInputStream in = new FileInputStream(new File(routesDir(), id + ".json"));
                try {
                    return readAll(in);
                } finally {
                    in.close();
                }
            } catch (Exception e) {
                return "";
            }
        }

        @JavascriptInterface
        public void deleteRoute(String id) {
            if (id == null || !id.matches("[0-9]+")) return;
            synchronized (MainActivity.this) {
                new File(routesDir(), id + ".json").delete();
                JSONArray old = readIndex(), fresh = new JSONArray();
                for (int i = 0; i < old.length(); i++) {
                    JSONObject o = old.optJSONObject(i);
                    if (o != null && !id.equals(o.optString("id"))) fresh.put(o);
                }
                try {
                    writeFile(new File(routesDir(), "index.json"), fresh.toString());
                } catch (IOException ignored) {
                }
            }
        }

        @JavascriptInterface
        public void pickRouteFile() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    startActivityForResult(i, REQ_ROUTE);
                }
            });
        }

        // --- сеть: ноутбук на стоянке ---

        /** GET небольшого текста (список маршрутов). Ответ: __native.onFetch(id, ok, text). */
        @JavascriptInterface
        public void fetchText(final String url, final int cb) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        String text = httpGet(url);
                        native_("onFetch(" + cb + ",true," + q(text) + ")");
                    } catch (Exception e) {
                        native_("onFetch(" + cb + ",false," + q(String.valueOf(e.getMessage())) + ")");
                    }
                }
            }, "fetch").start();
        }

        /** POST небольшого JSON (синхронизация отметок). Ответ: __native.onFetch(id, ok, text). */
        @JavascriptInterface
        public void postText(final String url, final String body, final int cb) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        String text = httpPost(url, body);
                        native_("onFetch(" + cb + ",true," + q(text) + ")");
                    } catch (Exception e) {
                        native_("onFetch(" + cb + ",false," + q(String.valueOf(e.getMessage())) + ")");
                    }
                }
            }, "post").start();
        }

        /** Скачать файл маршрута с ноутбука и сохранить. Ответ: __native.onFetch(id, ok, meta). */
        @JavascriptInterface
        public void importFromUrl(final String url, final int cb) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        String meta = importRouteText(httpGet(url));
                        native_("onFetch(" + cb + ",true," + q(meta) + ")");
                    } catch (Exception e) {
                        native_("onFetch(" + cb + ",false," + q(String.valueOf(e.getMessage())) + ")");
                    }
                }
            }, "import-url").start();
        }

        /** Ищет ноутбук со своим сервером (порт 8080) в локальных сетях телефона.
         *  Ответ: __native.onFetch(id, true, JSON-массив адресов вида "192.168.43.20:8080"). */
        @JavascriptInterface
        public void findLaptop(final int cb) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        native_("onFetch(" + cb + ",true," + q(scanLan().toString()) + ")");
                    } catch (Exception e) {
                        native_("onFetch(" + cb + ",false," + q(String.valueOf(e.getMessage())) + ")");
                    }
                }
            }, "find-laptop").start();
        }

        // --- карта ---

        @JavascriptInterface
        public String mapInfo() {
            File f = LocalServer.mapFile(MainActivity.this);
            long size = f.isFile() ? f.length() : 0;
            return "{\"exists\":" + (size > 0) + ",\"mb\":" + (size / 1000000) + ",\"busy\":" + mapBusy + "}";
        }

        @JavascriptInterface
        public void pickMapFile() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("*/*");
                    startActivityForResult(i, REQ_MAP);
                }
            });
        }

        @JavascriptInterface
        public void downloadMap(final String url) {
            if (mapBusy) return;
            mapBusy = true;
            cancelMap = false;
            new Thread(new Runnable() {
                @Override
                public void run() {
                    HttpURLConnection c = null;
                    try {
                        c = (HttpURLConnection) new URL(url).openConnection();
                        c.setConnectTimeout(10000);
                        c.setReadTimeout(30000);
                        if (c.getResponseCode() != 200) {
                            throw new IOException("ноутбук ответил " + c.getResponseCode()
                                    + (c.getResponseCode() == 404 ? " (карта ещё не создана командой tiles)" : ""));
                        }
                        saveMapStream(c.getInputStream(), c.getContentLengthLong());
                    } catch (Exception e) {
                        native_("onMapDone(false," + q(String.valueOf(e.getMessage())) + ")");
                    } finally {
                        if (c != null) c.disconnect();
                        mapBusy = false;
                    }
                }
            }, "download-map").start();
        }

        /** Скачать небольшой файл данных (запретные дороги) в память приложения. Итог: onFetch(cb, ok, текст). */
        @JavascriptInterface
        public void downloadFile(final String url, final String name, final int cb) {
            new Thread(new Runnable() {
                @Override
                public void run() {
                    HttpURLConnection c = null;
                    try {
                        if (!"restrictions.json".equals(name)) throw new IOException("bad name");
                        c = (HttpURLConnection) new URL(url).openConnection();
                        c.setConnectTimeout(10000);
                        c.setReadTimeout(120000);
                        int code = c.getResponseCode();
                        if (code != 200) {
                            throw new IOException("ноутбук ответил " + code
                                    + (code == 404 ? " (на ноутбуке нет геометрии: docker compose run --rm extract)" : ""));
                        }
                        File tmp = new File(getFilesDir(), name + ".tmp");
                        InputStream in = c.getInputStream();
                        long total = 0;
                        try {
                            FileOutputStream fo = new FileOutputStream(tmp);
                            try {
                                byte[] buf = new byte[65536];
                                int n;
                                while ((n = in.read(buf)) > 0) {
                                    fo.write(buf, 0, n);
                                    total += n;
                                }
                            } finally {
                                fo.close();
                            }
                        } finally {
                            in.close();
                        }
                        File dst = new File(getFilesDir(), name);
                        if (dst.exists()) dst.delete();
                        if (!tmp.renameTo(dst)) throw new IOException("не удалось сохранить файл");
                        native_("onFetch(" + cb + ",true," + q(String.valueOf(total)) + ")");
                    } catch (Exception e) {
                        native_("onFetch(" + cb + ",false," + q(String.valueOf(e.getMessage())) + ")");
                    } finally {
                        if (c != null) c.disconnect();
                    }
                }
            }, "download-file").start();
        }

        /** Размер сохранённого файла данных в байтах или пустая строка. */
        @JavascriptInterface
        public String fileSize(String name) {
            if (!"restrictions.json".equals(name)) return "";
            File f = new File(getFilesDir(), name);
            return f.exists() ? String.valueOf(f.length()) : "";
        }

        @JavascriptInterface
        public void deleteFile(String name) {
            if ("restrictions.json".equals(name)) new File(getFilesDir(), name).delete();
        }

        @JavascriptInterface
        public void cancelMap() {
            cancelMap = true;
        }

        @JavascriptInterface
        public void deleteMap() {
            server.reopenDb();
            LocalServer.mapFile(MainActivity.this).delete();
            native_("onMapDone(true,\"\")");
        }
    }

    /** Перебирает адреса /24 в сетях телефона (Wi-Fi, раздача, USB-модем) и ищет наш сервер. */
    private static JSONObject scanLan() throws Exception {
        final List<String> targets = new ArrayList<String>();
        final List<String> own = new ArrayList<String>();
        final List<String> seen = new ArrayList<String>();
        Enumeration<NetworkInterface> ifs = NetworkInterface.getNetworkInterfaces();
        while (ifs != null && ifs.hasMoreElements()) {
            NetworkInterface ni = ifs.nextElement();
            String name = ni.getName().toLowerCase(Locale.ROOT);
            if (!ni.isUp() || ni.isLoopback()) continue;
            Enumeration<InetAddress> all = ni.getInetAddresses();
            while (all.hasMoreElements()) {
                InetAddress x = all.nextElement();
                if (x instanceof Inet4Address) seen.add(name + "=" + x.getHostAddress());
            }
            if (!(name.startsWith("wlan") || name.startsWith("ap") || name.startsWith("swlan")
                    || name.startsWith("softap") || name.startsWith("eth") || name.startsWith("rndis")
                    || name.startsWith("usb") || name.startsWith("p2p"))) continue;
            Enumeration<InetAddress> addrs = ni.getInetAddresses();
            while (addrs.hasMoreElements()) {
                InetAddress a = addrs.nextElement();
                if (!(a instanceof Inet4Address) || !a.isSiteLocalAddress()) continue;
                String ip = a.getHostAddress();
                own.add(ip);
                String base = ip.substring(0, ip.lastIndexOf('.') + 1);
                for (int i = 1; i <= 254; i++) {
                    String t = base + i;
                    if (!t.equals(ip) && !targets.contains(t)) targets.add(t);
                }
            }
        }
        final JSONArray found = new JSONArray();
        JSONObject result = new JSONObject();
        JSONArray own_ = new JSONArray();
        for (String o : own) own_.put(o);
        JSONArray seen_ = new JSONArray();
        for (String x : seen) seen_.put(x);
        result.put("seen", seen_);
        result.put("found", found);
        result.put("own", own_);
        if (targets.isEmpty()) return result;
        ExecutorService ex = Executors.newFixedThreadPool(48);
        for (final String ip : targets) {
            ex.execute(new Runnable() {
                @Override
                public void run() {
                    HttpURLConnection c = null;
                    try {
                        c = (HttpURLConnection) new URL("http://" + ip + ":8080/health").openConnection();
                        c.setConnectTimeout(700);
                        c.setReadTimeout(1500);
                        if (c.getResponseCode() == 200) {
                            InputStream in = c.getInputStream();
                            String body = readAll(in);
                            in.close();
                            if (body.contains("toll_ways_loaded")) {
                                synchronized (found) {
                                    found.put(ip + ":8080");
                                }
                            }
                        }
                    } catch (Exception ignored) {
                    } finally {
                        if (c != null) c.disconnect();
                    }
                }
            });
        }
        ex.shutdown();
        ex.awaitTermination(15, TimeUnit.SECONDS);
        return result;
    }

    private static String httpPost(String url, String body) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            byte[] data = body.getBytes("UTF-8");
            c.setConnectTimeout(8000);
            c.setReadTimeout(30000);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setFixedLengthStreamingMode(data.length);
            OutputStream out = c.getOutputStream();
            try {
                out.write(data);
            } finally {
                out.close();
            }
            int code = c.getResponseCode();
            if (code != 200) throw new IOException("сервер ответил " + code);
            InputStream in = c.getInputStream();
            try {
                return readAll(in);
            } finally {
                in.close();
            }
        } finally {
            c.disconnect();
        }
    }

    private static String httpGet(String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(8000);
            c.setReadTimeout(120000);
            int code = c.getResponseCode();
            if (code != 200) throw new IOException("сервер ответил " + code);
            InputStream in = c.getInputStream();
            try {
                return readAll(in);
            } finally {
                in.close();
            }
        } finally {
            c.disconnect();
        }
    }
}
