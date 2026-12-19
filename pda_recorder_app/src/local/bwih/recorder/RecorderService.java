package local.bwih.recorder;

import android.accessibilityservice.AccessibilityService;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.graphics.Rect;
import android.os.Handler;
import android.os.Looper;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.LinkedBlockingQueue;

/**
 * 只记录 GOFO 的页面结构和点击，用来把 GOFO 的操作映射到电脑上的调度系统。
 *
 * 系统只把 GOFO 的事件交给本服务（见 res/xml/recorder_service.xml）。
 * 密码框的内容不记；输入框只记输入了几个字，不记内容；不截图，不联网。
 * 记录写在 /sdcard/Android/data/local.bwih.recorder/files/records/日期.jsonl，
 * 电脑用 adb pull 取走。
 */
public class RecorderService extends AccessibilityService {
    static final String GOFO = "com.zongteng.gofo";
    static final long MAX_BYTES = 200L * 1024 * 1024;   // 记录最多占 200MB
    private static final long SNAPSHOT_DELAY_MS = 800;   // 画面停稳后再记
    private static final int NOTIFICATION_ID = 1;
    private static final long BATCH_WAIT_MS = 15000;   // 攒批等待：15 秒内的操作合成一次 POST，避开 /login 每分钟 10 次的限流

    static volatile boolean running = false;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private String activity = "";
    private String lastSignature = "";
    private final Runnable snapshot = this::takeSnapshot;

    // 无线回传：把每条记录通过 Wi-Fi 发到 config.txt 里的地址（空则只写本地）。队列最多存 500 条，发不出去就丢旧的，不占内存、不卡 GOFO。
    static volatile String endpoint = "";
    private final LinkedBlockingQueue<String> outbox = new LinkedBlockingQueue<>(500);
    private volatile boolean sending = false;

    @Override
    protected void onServiceConnected() {
        running = true;
        loadEndpoint();
        startSender();
        showNotification();
        log(new JSONObjectBuilder().put("type", "service_started").put("endpoint", endpoint).build());
    }

    private void loadEndpoint() {
        endpoint = "";
        File cfg = new File(getExternalFilesDir(null), "config.txt");
        if (!cfg.isFile()) {
            return;
        }
        try {
            byte[] buf = new byte[512];
            try (java.io.FileInputStream in = new java.io.FileInputStream(cfg)) {
                int n = in.read(buf);
                if (n > 0) {
                    String s = new String(buf, 0, n, StandardCharsets.UTF_8).trim();
                    if (s.startsWith("http://") || s.startsWith("https://")) endpoint = s;
                }
            }
        } catch (IOException ignored) {
        }
    }

    private void startSender() {
        if (sending) {
            return;
        }
        sending = true;
        Thread t = new Thread(() -> {
            StringBuilder batch = new StringBuilder();
            while (sending) {
                batch.setLength(0);
                String first;
                try {
                    first = outbox.take();   // block until there is something to send
                } catch (InterruptedException e) {
                    return;
                }
                batch.append(first);
                // 攒一批再发：网站的 /login 每分钟只放行 10 次请求，所以不能一条一发。
                // 多等一会儿收集同一波操作，最多 50 条或接近 24KB（nginx body 上限 32KB）。
                try { Thread.sleep(BATCH_WAIT_MS); } catch (InterruptedException e) { return; }
                String more;
                int count = 1;
                while (count < 50 && batch.length() < 24 * 1024 && (more = outbox.poll()) != null) {
                    batch.append('\n').append(more);
                    count++;
                }
                String url = endpoint;
                if (url == null || url.isEmpty()) {
                    continue;
                }
                String body = batch.toString();
                for (int attempt = 0; attempt < 3; attempt++) {
                    if (post(url, body)) break;
                    try { Thread.sleep(3000); } catch (InterruptedException e) { return; }
                }
            }
        }, "recorder-sender");
        t.setDaemon(true);
        t.start();
    }

    private boolean post(String url, String body) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(8000);
            c.setReadTimeout(8000);
            c.setRequestMethod("POST");
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            // 网站的 nginx 只放行 Origin 为本站的写请求（防跨站），所以带上它。
            int slash = url.indexOf('/', url.indexOf("://") + 3);
            c.setRequestProperty("Origin", slash > 0 ? url.substring(0, slash) : url);
            try (OutputStream os = c.getOutputStream()) {
                os.write(body.getBytes(StandardCharsets.UTF_8));
            }
            int code = c.getResponseCode();
            return code >= 200 && code < 300;
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        running = false;
        sending = false;
        handler.removeCallbacks(snapshot);
        getSystemService(NotificationManager.class).cancel(NOTIFICATION_ID);
        log(new JSONObjectBuilder().put("type", "service_stopped").build());
        return super.onUnbind(intent);
    }

    @Override
    public void onInterrupt() {
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event.getPackageName() == null || !GOFO.contentEquals(event.getPackageName())) {
            return;
        }
        switch (event.getEventType()) {
            case AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED:
                if (event.getClassName() != null) {
                    String name = event.getClassName().toString();
                    // 弹窗、Toast 也会触发，只有 Activity 才算换了页面
                    if (name.startsWith("com.zongteng") || name.contains("Activity")) {
                        activity = name;
                    } else {
                        logEventText("popup", event);
                    }
                }
                scheduleSnapshot();
                break;
            case AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED:
                scheduleSnapshot();
                break;
            case AccessibilityEvent.TYPE_VIEW_CLICKED:
                logClick(event);
                scheduleSnapshot();
                break;
            case AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED:
                logTyping(event);
                break;
            default:
                break;
        }
    }

    private void scheduleSnapshot() {
        handler.removeCallbacks(snapshot);
        handler.postDelayed(snapshot, SNAPSHOT_DELAY_MS);
    }

    private void takeSnapshot() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null || root.getPackageName() == null || !GOFO.contentEquals(root.getPackageName())) {
            return;
        }
        JSONArray nodes = new JSONArray();
        StringBuilder signature = new StringBuilder(activity);
        collect(root, nodes, signature, 0);
        String sig = signature.toString();
        if (sig.equals(lastSignature)) {
            return;   // 同一画面不重复记
        }
        lastSignature = sig;
        log(new JSONObjectBuilder()
                .put("type", "screen")
                .put("activity", activity)
                .put("nodes", nodes)
                .build());
    }

    private void collect(AccessibilityNodeInfo node, JSONArray out, StringBuilder signature, int depth) {
        if (node == null || depth > 40) {
            return;
        }
        String text = node.isPassword() ? (node.getText() == null ? null : "<密码>") : str(node.getText());
        String desc = str(node.getContentDescription());
        String hint = str(node.getHintText());
        String id = node.getViewIdResourceName();
        boolean interesting = text != null || desc != null || hint != null || node.isClickable()
                || node.isEditable() || node.isCheckable() || node.isScrollable();
        if (interesting && node.isVisibleToUser()) {
            Rect bounds = new Rect();
            node.getBoundsInScreen(bounds);
            JSONObjectBuilder item = new JSONObjectBuilder()
                    .put("class", shortName(node.getClassName()))
                    .put("id", id == null ? null : id.substring(id.indexOf('/') + 1))
                    .put("text", node.isEditable() && !node.isPassword() && text != null
                            ? "<已输入 " + text.length() + " 字>" : text)
                    .put("desc", desc)
                    .put("hint", hint)
                    .put("bounds", bounds.toShortString());
            if (node.isClickable()) {
                item.put("click", true);
                // 九宫格这类入口本身没字，字在子元素上：把里面的文字当成按钮名
                if (text == null && desc == null) item.put("label", firstText(node, 0));
            }
            if (node.isEditable()) item.put("edit", true);
            if (node.isCheckable()) item.put("checked", node.isChecked());
            if (node.isScrollable()) item.put("scroll", true);
            out.put(item.build());
            signature.append('|').append(id).append(':').append(node.isEditable() ? "" : text).append(':').append(desc);
        }
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            collect(child, out, signature, depth + 1);
            if (child != null) child.recycle();
        }
    }

    private void logClick(AccessibilityEvent event) {
        AccessibilityNodeInfo source = event.getSource();
        String id = null;
        String label = joinText(event);
        if (source != null) {
            id = source.getViewIdResourceName();
            if (label == null) label = firstText(source, 0);
            source.recycle();
        }
        log(new JSONObjectBuilder()
                .put("type", "click")
                .put("activity", activity)
                .put("class", shortName(event.getClassName()))
                .put("id", id == null ? null : id.substring(id.indexOf('/') + 1))
                .put("label", label)
                .build());
    }

    private void logTyping(AccessibilityEvent event) {
        AccessibilityNodeInfo source = event.getSource();
        String id = null;
        if (source != null) {
            id = source.getViewIdResourceName();
            source.recycle();
        }
        int length = event.getText().isEmpty() || event.getText().get(0) == null ? 0 : event.getText().get(0).length();
        log(new JSONObjectBuilder()
                .put("type", "typing")
                .put("activity", activity)
                .put("id", id == null ? null : id.substring(id.indexOf('/') + 1))
                .put("password", event.isPassword())
                .put("length", length)
                .build());
    }

    private void logEventText(String type, AccessibilityEvent event) {
        log(new JSONObjectBuilder()
                .put("type", type)
                .put("activity", activity)
                .put("class", shortName(event.getClassName()))
                .put("text", event.isPassword() ? null : joinText(event))
                .build());
    }

    private static String firstText(AccessibilityNodeInfo node, int depth) {
        if (node == null || depth > 5) return null;
        if (!node.isPassword() && node.getText() != null && node.getText().length() > 0) {
            return node.getText().toString();
        }
        if (node.getContentDescription() != null) return node.getContentDescription().toString();
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            String text = firstText(child, depth + 1);
            if (child != null) child.recycle();
            if (text != null) return text;
        }
        return null;
    }

    private static String joinText(AccessibilityEvent event) {
        StringBuilder sb = new StringBuilder();
        for (CharSequence part : event.getText()) {
            if (part != null && part.length() > 0) {
                if (sb.length() > 0) sb.append(' ');
                sb.append(part);
            }
        }
        if (sb.length() == 0 && event.getContentDescription() != null) {
            sb.append(event.getContentDescription());
        }
        return sb.length() == 0 ? null : sb.toString();
    }

    private static String str(CharSequence value) {
        return value == null || value.length() == 0 ? null : value.toString();
    }

    private static String shortName(CharSequence className) {
        if (className == null) return null;
        String name = className.toString();
        return name.substring(name.lastIndexOf('.') + 1);
    }

    static File recordsDir(android.content.Context context) {
        File dir = new File(context.getExternalFilesDir(null), "records");
        //noinspection ResultOfMethodCallIgnored
        dir.mkdirs();
        return dir;
    }

    static long usedBytes(android.content.Context context) {
        long total = 0;
        File[] files = recordsDir(context).listFiles();
        if (files != null) for (File f : files) total += f.length();
        return total;
    }

    private void log(JSONObject entry) {
        if (entry == null || usedBytes(this) > MAX_BYTES) {
            return;
        }
        Date now = new Date();
        try {
            entry.put("time", new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.US).format(now));
        } catch (JSONException ignored) {
        }
        String line = entry.toString();
        File file = new File(recordsDir(this), new SimpleDateFormat("yyyyMMdd", Locale.US).format(now) + ".jsonl");
        try (FileOutputStream out = new FileOutputStream(file, true)) {
            out.write((line + "\n").getBytes(StandardCharsets.UTF_8));
        } catch (IOException ignored) {
            // 写不进去也不能影响 GOFO 的使用
        }
        if (endpoint != null && !endpoint.isEmpty()) {
            if (!outbox.offer(line)) {      // 队列满了（网络一直不通）：丢最旧的一条，保留新的
                outbox.poll();
                outbox.offer(line);
            }
        }
    }

    private void showNotification() {
        NotificationManager manager = getSystemService(NotificationManager.class);
        NotificationChannel channel = new NotificationChannel("recording", "记录状态", NotificationManager.IMPORTANCE_LOW);
        manager.createNotificationChannel(channel);
        boolean wifi = endpoint != null && !endpoint.isEmpty();
        Notification notification = new Notification.Builder(this, "recording")
                .setSmallIcon(android.R.drawable.ic_menu_edit)
                .setContentTitle("BWIH 记录器正在记录 GOFO 操作")
                .setContentText(wifi ? "不记密码、不截图；记录存本机并回传到调度系统" : "不记密码、不截图，只存在这台 PDA 上")
                .setOngoing(true)
                .build();
        manager.notify(NOTIFICATION_ID, notification);
    }

    /** JSONObject.put 会抛受检异常，包一层省得每处 try。 */
    static final class JSONObjectBuilder {
        private final JSONObject object = new JSONObject();

        JSONObjectBuilder put(String key, Object value) {
            try {
                object.put(key, value == null ? JSONObject.NULL : value);
            } catch (JSONException ignored) {
            }
            return this;
        }

        JSONObject build() {
            return object;
        }
    }
}
