package pl.trucknav.app;

import android.content.Context;
import android.content.res.AssetManager;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Крошечный HTTP-сервер только для самого телефона (127.0.0.1): отдаёт страницу приложения
 * из assets и векторные тайлы карты из файла poland.mbtiles. Так карта работает без интернета.
 */
final class LocalServer implements Runnable {
    static final int PORT = 38787;

    private final Context ctx;
    private final ExecutorService pool = Executors.newFixedThreadPool(8);
    private ServerSocket server;
    private SQLiteDatabase db;
    private final Object dbLock = new Object();

    LocalServer(Context ctx) {
        this.ctx = ctx.getApplicationContext();
    }

    static File mapFile(Context ctx) {
        return new File(ctx.getFilesDir(), "poland.mbtiles");
    }

    void start() throws IOException {
        server = new ServerSocket(PORT, 50, InetAddress.getByName("127.0.0.1"));
        Thread t = new Thread(this, "local-server");
        t.setDaemon(true);
        t.start();
    }

    void stop() {
        try {
            if (server != null) server.close();
        } catch (IOException ignored) {
        }
        reopenDb();
        pool.shutdownNow();
    }

    /** Закрыть базу карты: при следующем запросе тайла она откроется заново. */
    void reopenDb() {
        synchronized (dbLock) {
            if (db != null) {
                try {
                    db.close();
                } catch (Exception ignored) {
                }
                db = null;
            }
        }
    }

    private SQLiteDatabase db() {
        synchronized (dbLock) {
            if (db == null) {
                File f = mapFile(ctx);
                if (f.isFile() && f.length() > 0) {
                    try {
                        db = SQLiteDatabase.openDatabase(f.getPath(), null,
                                SQLiteDatabase.OPEN_READONLY | SQLiteDatabase.NO_LOCALIZED_COLLATORS);
                    } catch (Exception e) {
                        db = null;
                    }
                }
            }
            return db;
        }
    }

    @Override
    public void run() {
        while (server != null && !server.isClosed()) {
            try {
                final Socket s = server.accept();
                pool.execute(new Runnable() {
                    @Override
                    public void run() {
                        handle(s);
                    }
                });
            } catch (IOException e) {
                break;
            } catch (RuntimeException e) {
                break;
            }
        }
    }

    private static String readLine(InputStream in) throws IOException {
        StringBuilder sb = new StringBuilder();
        int c;
        while ((c = in.read()) != -1) {
            if (c == '\n') break;
            if (c != '\r') sb.append((char) c);
            if (sb.length() > 8192) throw new IOException("line too long");
        }
        if (c == -1 && sb.length() == 0) return null;
        return sb.toString();
    }

    private void handle(Socket s) {
        try {
            s.setSoTimeout(15000);
            InputStream in = new BufferedInputStream(s.getInputStream());
            OutputStream out = s.getOutputStream();
            String first = readLine(in);
            if (first == null) return;
            String line;
            while ((line = readLine(in)) != null && line.length() > 0) {
                // заголовки нам не нужны
            }
            String[] parts = first.split(" ");
            if (parts.length < 2 || !"GET".equals(parts[0])) {
                respond(out, 405, "text/plain", null, "method not allowed".getBytes("UTF-8"));
                return;
            }
            String path = parts[1];
            int q = path.indexOf('?');
            if (q >= 0) path = path.substring(0, q);
            path = URLDecoder.decode(path.replace("+", "%2B"), "UTF-8");
            if (path.contains("..")) {
                respond(out, 400, "text/plain", null, "bad path".getBytes("UTF-8"));
                return;
            }
            if (path.startsWith("/files/")) {
                serveFile(out, path.substring("/files/".length()));
            } else if (path.startsWith("/tiles/")) {
                serveTile(out, path);
            } else {
                serveAsset(out, path);
            }
        } catch (IOException ignored) {
        } catch (RuntimeException ignored) {
        } finally {
            try {
                s.close();
            } catch (IOException ignored) {
            }
        }
    }

    private void serveFile(OutputStream out, String name) throws IOException {
        File f = new File(ctx.getFilesDir(), name);
        if (!"restrictions.json".equals(name) || !f.isFile()) {
            respond(out, 404, "text/plain", null, new byte[0]);
            return;
        }
        ByteArrayOutputStream bos = new ByteArrayOutputStream((int) f.length());
        InputStream in = new java.io.FileInputStream(f);
        try {
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
        } finally {
            in.close();
        }
        respond(out, 200, "application/json", null, bos.toByteArray());
    }

    private void serveTile(OutputStream out, String path) throws IOException {
        // /tiles/{z}/{x}/{y}.pbf
        String[] p = path.substring("/tiles/".length()).split("/");
        if (p.length != 3) {
            respond(out, 404, "text/plain", null, new byte[0]);
            return;
        }
        int z, x, y;
        try {
            z = Integer.parseInt(p[0]);
            x = Integer.parseInt(p[1]);
            y = Integer.parseInt(p[2].replace(".pbf", ""));
        } catch (NumberFormatException e) {
            respond(out, 400, "text/plain", null, new byte[0]);
            return;
        }
        SQLiteDatabase d = db();
        if (d == null) {
            respond(out, 404, "text/plain", null, new byte[0]);
            return;
        }
        int row = (1 << z) - 1 - y; // mbtiles хранит строки снизу вверх (TMS)
        byte[] data = null;
        Cursor c = null;
        try {
            c = d.rawQuery("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                    new String[]{String.valueOf(z), String.valueOf(x), String.valueOf(row)});
            if (c.moveToFirst()) data = c.getBlob(0);
        } catch (RuntimeException e) {
            data = null;
        } finally {
            if (c != null) c.close();
        }
        if (data == null || data.length == 0) {
            respond(out, 404, "text/plain", null, new byte[0]);
            return;
        }
        boolean gz = data.length > 2 && (data[0] & 0xff) == 0x1f && (data[1] & 0xff) == 0x8b;
        respond(out, 200, "application/x-protobuf", gz ? "Content-Encoding: gzip\r\nCache-Control: max-age=86400\r\n"
                : "Cache-Control: max-age=86400\r\n", data);
    }

    private void serveAsset(OutputStream out, String path) throws IOException {
        if (path.equals("/")) path = "/index.html";
        AssetManager am = ctx.getAssets();
        InputStream is;
        try {
            is = am.open("www" + path);
        } catch (IOException e) {
            respond(out, 404, "text/plain", null, "not found".getBytes("UTF-8"));
            return;
        }
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        try {
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
        } finally {
            is.close();
        }
        String lower = path.toLowerCase(Locale.ROOT);
        String type = "application/octet-stream";
        String extra = "Cache-Control: no-cache\r\n";
        if (lower.endsWith(".html")) type = "text/html; charset=utf-8";
        else if (lower.endsWith(".js")) type = "application/javascript; charset=utf-8";
        else if (lower.endsWith(".css")) type = "text/css; charset=utf-8";
        else if (lower.endsWith(".json")) type = "application/json; charset=utf-8";
        else if (lower.endsWith(".svg")) type = "image/svg+xml";
        else if (lower.endsWith(".png")) type = "image/png";
        else if (lower.endsWith(".pbf")) {
            type = "application/x-protobuf";
            extra = "Cache-Control: max-age=604800\r\n";
        }
        respond(out, 200, type, extra, bos.toByteArray());
    }

    private static void respond(OutputStream out, int code, String type, String extra, byte[] body)
            throws IOException {
        String status = code == 200 ? "OK" : code == 404 ? "Not Found" : code == 400 ? "Bad Request" : "Error";
        StringBuilder h = new StringBuilder();
        h.append("HTTP/1.1 ").append(code).append(' ').append(status).append("\r\n");
        h.append("Content-Type: ").append(type).append("\r\n");
        h.append("Content-Length: ").append(body.length).append("\r\n");
        h.append("Connection: close\r\n");
        if (extra != null) h.append(extra);
        h.append("\r\n");
        out.write(h.toString().getBytes("UTF-8"));
        out.write(body);
        out.flush();
    }
}
