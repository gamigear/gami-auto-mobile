package vn.gami.taptester;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.Manifest;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.Configuration;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Point;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Random;

/**
 * Dịch vụ trợ năng của Tap Tester.
 *
 * Vẽ bong bóng điều khiển và các điểm tap dạng cửa sổ TYPE_ACCESSIBILITY_OVERLAY (nổi trên mọi app,
 * không cần quyền "hiện trên app khác"), rồi bơm thao tác chạm bằng dispatchGesture() — không cần root.
 * Mỗi cử chỉ phải xong (onCompleted) thì mới gửi cử chỉ kế tiếp, vì gửi chồng sẽ huỷ cử chỉ đang chạy.
 */
public class TapService extends AccessibilityService {
    private static final String TAG = "TapTester";
    private static final int MARKER_DP = 56;
    /** Lệnh điều khiển từ adb, xem {@link #handleControl}. */
    static final String ACTION_CONTROL = "vn.gami.taptester.CONTROL";

    static TapService instance;

    private final Handler handler = new Handler(Looper.getMainLooper());
    private WindowManager wm;

    private LinearLayout panel;
    private WindowManager.LayoutParams panelLp;
    private LinearLayout controls;
    private TextView playBtn;
    private TextView statsText;
    private final List<MarkerView> markers = new ArrayList<>();
    private final List<WindowManager.LayoutParams> markerLps = new ArrayList<>();

    // Trạng thái một lần chạy.
    private boolean running;
    private int generation;
    private final List<float[]> targets = new ArrayList<>();
    private int mode, pressMs, jitterMs, stopTaps, stopSeconds, nextIndex;
    private final Random random = new Random();
    private double intervalMs;
    private long startMs, endMs, rounds, taps, cancelled;
    private String note;
    private Point runScreen;

    private boolean controlRegistered;
    private final BroadcastReceiver control = new BroadcastReceiver() {
        @Override
        public void onReceive(Context c, Intent in) {
            String res = handleControl(in);
            Log.i(TAG, "control " + in.getStringExtra("cmd") + ": " + res);
            if (isOrderedBroadcast()) setResultData(res);
        }
    };

    private final Runnable tick = this::dispatchNext;
    private final Runnable statsTick = new Runnable() {
        @Override
        public void run() {
            if (!running) return;
            if (limitReached()) {
                stopTapping();
                return;
            }
            updateStats();
            handler.postDelayed(this, 250);
        }
    };

    // ---- Vòng đời dịch vụ ----

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        instance = this;
        // Chỉ shell (adb) và hệ thống có quyền DUMP, app khác không gửi lệnh được.
        IntentFilter f = new IntentFilter(ACTION_CONTROL);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(control, f, Manifest.permission.DUMP, handler, RECEIVER_EXPORTED);
        } else {
            registerReceiver(control, f, Manifest.permission.DUMP, handler);
        }
        controlRegistered = true;
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {}

    @Override
    public void onInterrupt() {
        stopTapping();
    }

    @Override
    public boolean onUnbind(Intent intent) {
        shutdown();
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        shutdown();
        super.onDestroy();
    }

    private void shutdown() {
        hideOverlay();
        if (controlRegistered) {
            unregisterReceiver(control);
            controlRegistered = false;
        }
        if (instance == this) instance = null;
    }

    /** Gập/mở Fold hay xoay máy làm đổi kích thước màn: dừng chạy (toạ độ cũ sai) và kéo cửa sổ nổi về trong màn. */
    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        if (panel == null) return;
        Point s = screenSize();
        if (running && !s.equals(runScreen)) {
            note = "màn hình đổi kích thước, đã dừng";
            stopTapping();
        }
        keepInside(panel, panelLp, s);
        for (int i = 0; i < markers.size(); i++) keepInside(markers.get(i), markerLps.get(i), s);
    }

    // ---- Gọi từ màn cài đặt ----

    boolean isOverlayShown() {
        return panel != null;
    }

    void showOverlay() {
        if (panel == null) buildPanel();
        syncMarkers();
    }

    void hideOverlay() {
        stopTapping();
        for (View m : markers) removeWindow(m);
        markers.clear();
        markerLps.clear();
        if (panel != null) removeWindow(panel);
        panel = null;
        controls = null;
        playBtn = null;
        statsText = null;
    }

    void onSettingsChanged() {
        if (!running) syncMarkers();
        updateStats();
    }

    /** Đưa các điểm về lưới mặc định giữa màn hình. */
    void resetPoints() {
        Prefs.clearPoints(this);
        rebuildMarkers();
    }

    private void rebuildMarkers() {
        if (panel == null) return;
        stopTapping();
        for (View m : markers) removeWindow(m);
        markers.clear();
        markerLps.clear();
        syncMarkers();
    }

    // ---- Điều khiển qua adb ----

    /**
     * Lệnh gửi bằng {@code adb shell am broadcast -a vn.gami.taptester.CONTROL --es cmd <lệnh> ...}:
     * <ul>
     * <li>{@code show} / {@code hide}: hiện / tắt bong bóng.</li>
     * <li>{@code config} với {@code --ei points|rate|press|mode|stopTaps|stopSec|jitter <số>}: đổi cài đặt.</li>
     * <li>{@code place --es pts "x1,y1;x2,y2;..."}: đặt tâm các điểm tap (pixel màn hình), số điểm = số cặp.</li>
     * <li>{@code start} / {@code stop} / {@code status}.</li>
     * </ul>
     * Trả về một dòng trạng thái (in ra ở "Broadcast completed: ... data=").
     */
    private String handleControl(Intent in) {
        String cmd = in.getStringExtra("cmd");
        if (cmd == null) cmd = "status";
        switch (cmd) {
            case "show":
                showOverlay();
                break;
            case "hide":
                hideOverlay();
                break;
            case "config":
                if (running) return "error: đang chạy";
                for (String k : new String[] {Prefs.POINTS, Prefs.RATE, Prefs.PRESS, Prefs.MODE,
                        Prefs.STOP_TAPS, Prefs.STOP_SEC, Prefs.JITTER}) {
                    if (in.hasExtra(k)) Prefs.putInt(this, k, in.getIntExtra(k, 0));
                }
                onSettingsChanged();
                break;
            case "place":
                if (running) return "error: đang chạy";
                String[] pts = String.valueOf(in.getStringExtra("pts")).split(";");
                if (pts.length < 1 || pts.length > maxPoints()) return "error: cần 1-" + maxPoints() + " điểm";
                int half = dp(MARKER_DP) / 2;
                int[][] xy = new int[pts.length][];
                try {
                    for (int i = 0; i < pts.length; i++) {
                        String[] v = pts[i].split(",");
                        xy[i] = new int[] {Integer.parseInt(v[0].trim()), Integer.parseInt(v[1].trim())};
                    }
                } catch (RuntimeException e) {
                    return "error: pts phải dạng x1,y1;x2,y2";
                }
                Prefs.clearPoints(this);
                for (int i = 0; i < xy.length; i++) Prefs.savePoint(this, i, xy[i][0] - half, xy[i][1] - half);
                Prefs.putInt(this, Prefs.POINTS, xy.length);
                rebuildMarkers();
                break;
            case "start":
                if (panel == null) showOverlay();
                startTapping();
                break;
            case "stop":
                stopTapping();
                break;
            case "status":
                break;
            default:
                return "error: không có lệnh " + cmd;
        }
        return statusLine();
    }

    private String statusLine() {
        long elapsed = (running ? SystemClock.uptimeMillis() : endMs) - startMs;
        return String.format(Locale.US, "running=%d overlay=%d points=%d mode=%d rate=%d press=%d jitter=%d taps=%d cancelled=%d elapsed=%d%s",
                running ? 1 : 0, panel != null ? 1 : 0, markers.size(), Prefs.mode(this), Prefs.ratePerMin(this),
                Prefs.pressMs(this), Prefs.jitterMs(this), taps, cancelled, taps + cancelled > 0 ? elapsed : 0,
                note == null ? "" : " note=" + note);
    }

    // ---- Bong bóng điều khiển ----

    private void buildPanel() {
        panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.HORIZONTAL);
        panel.setGravity(Gravity.CENTER_VERTICAL);
        panel.setPadding(dp(6), dp(6), dp(6), dp(6));
        panel.setBackground(Ui.round(0xE6202124, dp(30)));

        TextView bubble = new TextView(this);
        bubble.setText("TAP");
        bubble.setTextColor(0xFFFFFFFF);
        bubble.setTextSize(13);
        bubble.setTypeface(Typeface.DEFAULT_BOLD);
        bubble.setGravity(Gravity.CENTER);
        bubble.setBackground(Ui.oval(Ui.ACCENT));
        panel.addView(bubble, new LinearLayout.LayoutParams(dp(48), dp(48)));

        controls = new LinearLayout(this);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.setPadding(dp(6), 0, dp(2), 0);
        LinearLayout row = new LinearLayout(this);
        playBtn = addButton(row, "▶", v -> toggleRun());
        addButton(row, "+", v -> changePoints(+1));
        addButton(row, "−", v -> changePoints(-1));
        addButton(row, "⚙", v -> openSettings());
        addButton(row, "✕", v -> hideOverlay());
        controls.addView(row);
        statsText = new TextView(this);
        statsText.setTextColor(0xFFE8EAED);
        statsText.setTextSize(12);
        statsText.setPadding(dp(4), dp(4), dp(4), 0);
        controls.addView(statsText);
        panel.addView(controls);

        panelLp = overlayParams();
        panelLp.x = Prefs.getInt(this, Prefs.PANEL_X, dp(12));
        panelLp.y = Prefs.getInt(this, Prefs.PANEL_Y, screenSize().y / 5);
        bubble.setOnTouchListener(new DragListener(panel, panelLp, this::toggleControls, () -> {
            Prefs.putInt(this, Prefs.PANEL_X, panelLp.x);
            Prefs.putInt(this, Prefs.PANEL_Y, panelLp.y);
        }));
        wm.addView(panel, panelLp);
        updateStats();
    }

    private TextView addButton(LinearLayout row, String label, View.OnClickListener l) {
        TextView b = new TextView(this);
        b.setText(label);
        b.setTextColor(0xFFFFFFFF);
        b.setTextSize(18);
        b.setGravity(Gravity.CENTER);
        b.setBackground(Ui.pressable(Ui.round(0xFF3C4043, dp(20))));
        b.setOnClickListener(l);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(40), dp(40));
        lp.setMargins(dp(3), 0, dp(3), 0);
        row.addView(b, lp);
        return b;
    }

    /** Bấm bong bóng TAP: thu gọn / mở rộng thanh điều khiển. */
    private void toggleControls() {
        if (controls == null) return;
        controls.setVisibility(controls.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE);
    }

    private void changePoints(int delta) {
        if (running) return;
        int n = Prefs.clamp(markers.size() + delta, 1, maxPoints());
        Prefs.putInt(this, Prefs.POINTS, n);
        syncMarkers();
    }

    private void openSettings() {
        stopTapping();
        startActivity(new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT));
    }

    // ---- Các điểm tap ----

    private static int maxPoints() {
        return Math.min(Prefs.MAX_POINTS, GestureDescription.getMaxStrokeCount());
    }

    private void syncMarkers() {
        if (panel == null) return;
        int want = Math.min(Prefs.pointCount(this), maxPoints());
        while (markers.size() > want) {
            int last = markers.size() - 1;
            removeWindow(markers.remove(last));
            markerLps.remove(last);
        }
        while (markers.size() < want) addMarker(markers.size());
        updateStats();
    }

    private void addMarker(int i) {
        MarkerView m = new MarkerView(this, i + 1);
        WindowManager.LayoutParams lp = overlayParams();
        lp.width = lp.height = dp(MARKER_DP);
        int[] saved = Prefs.point(this, i);
        if (saved != null) {
            lp.x = saved[0];
            lp.y = saved[1];
        } else {
            // Lưới 4 cột quanh giữa màn hình.
            Point s = screenSize();
            int step = dp(MARKER_DP + 20);
            lp.x = s.x / 2 + (int) ((i % 4 - 1.5f) * step) - dp(MARKER_DP) / 2;
            lp.y = s.y / 2 + (i / 4 - 1) * step - dp(MARKER_DP) / 2;
        }
        m.setOnTouchListener(new DragListener(m, lp, null, () -> Prefs.savePoint(this, i, lp.x, lp.y)));
        wm.addView(m, lp);
        markers.add(m);
        markerLps.add(lp);
    }

    /** Khi chạy, điểm tap không nhận chạm để thao tác đi xuyên xuống app bên dưới. */
    private void setMarkersPassThrough(boolean on) {
        for (int i = 0; i < markers.size(); i++) {
            WindowManager.LayoutParams lp = markerLps.get(i);
            if (on) lp.flags |= WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
            else lp.flags &= ~WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE;
            markers.get(i).setRunning(on);
            wm.updateViewLayout(markers.get(i), lp);
        }
    }

    // ---- Bộ tap ----

    private void toggleRun() {
        if (running) stopTapping();
        else startTapping();
    }

    private void startTapping() {
        if (running || markers.isEmpty()) return;
        targets.clear();
        int[] loc = new int[2];
        for (MarkerView m : markers) {
            m.getLocationOnScreen(loc);
            float x = loc[0] + m.getWidth() / 2f, y = loc[1] + m.getHeight() / 2f;
            if (x < 0 || y < 0) {
                note = "điểm nằm ngoài màn hình";
                updateStats();
                return;
            }
            targets.add(new float[] {x, y});
        }
        mode = Prefs.mode(this);
        pressMs = Prefs.pressMs(this);
        jitterMs = Prefs.jitterMs(this);
        stopTaps = Prefs.stopTaps(this);
        stopSeconds = Prefs.stopSeconds(this);
        intervalMs = 60000.0 / Prefs.ratePerMin(this);
        StringBuilder sb = new StringBuilder();
        for (float[] t : targets) sb.append(String.format(Locale.US, " (%.0f,%.0f)", t[0], t[1]));
        Log.i(TAG, "start mode=" + mode + " interval=" + intervalMs + "ms press=" + pressMs + "ms jitter=" + jitterMs
                + "ms targets:" + sb);

        taps = cancelled = rounds = 0;
        nextIndex = 0;
        note = null;
        runScreen = screenSize();
        running = true;
        generation++;
        setMarkersPassThrough(true);
        setKeepScreenOn(true);
        playBtn.setText("■");
        startMs = SystemClock.uptimeMillis();
        handler.post(tick);
        handler.post(statsTick);
    }

    void stopTapping() {
        if (!running) return;
        running = false;
        generation++;
        endMs = SystemClock.uptimeMillis();
        handler.removeCallbacks(tick);
        handler.removeCallbacks(statsTick);
        Log.i(TAG, "stop taps=" + taps + " cancelled=" + cancelled + " elapsed=" + (endMs - startMs) + "ms");
        if (panel != null) {
            setMarkersPassThrough(false);
            setKeepScreenOn(false);
            playBtn.setText("▶");
            updateStats();
        }
    }

    private boolean limitReached() {
        return (stopTaps > 0 && taps >= stopTaps)
                || (stopSeconds > 0 && SystemClock.uptimeMillis() - startMs >= stopSeconds * 1000L);
    }

    private void dispatchNext() {
        if (!running) return;
        if (limitReached()) {
            stopTapping();
            return;
        }
        GestureDescription.Builder b = new GestureDescription.Builder();
        final int count;
        if (mode == Prefs.MODE_SIMULTANEOUS) {
            for (float[] p : targets) b.addStroke(tapStroke(p, jitterMs > 0 ? random.nextInt(jitterMs + 1) : 0));
            count = targets.size();
        } else {
            b.addStroke(tapStroke(targets.get(nextIndex), 0));
            nextIndex = (nextIndex + 1) % targets.size();
            count = 1;
        }
        final int gen = generation;
        boolean accepted = dispatchGesture(b.build(), new GestureResultCallback() {
            @Override
            public void onCompleted(GestureDescription g) {
                if (gen != generation) return;
                taps += count;
                scheduleNext();
            }

            @Override
            public void onCancelled(GestureDescription g) {
                if (gen != generation) return;
                cancelled += count;
                scheduleNext();
            }
        }, handler);
        if (!accepted) {
            note = "hệ thống từ chối thao tác chạm";
            stopTapping();
        }
    }

    private GestureDescription.StrokeDescription tapStroke(float[] p, long delayMs) {
        Path path = new Path();
        path.moveTo(p[0], p[1]);
        return new GestureDescription.StrokeDescription(path, delayMs, pressMs);
    }

    /** Hẹn lượt kế tiếp theo mốc thời gian tuyệt đối để tốc độ không bị trôi; nếu đang trễ thì chạy ngay. */
    private void scheduleNext() {
        if (!running) return;
        rounds++;
        long due = startMs + (long) (rounds * intervalMs);
        long delay = due - SystemClock.uptimeMillis();
        if (delay > 0) handler.postDelayed(tick, delay);
        else handler.post(tick);
    }

    private void updateStats() {
        if (statsText == null) return;
        String head = markers.size() + " điểm · "
                + (Prefs.mode(this) == Prefs.MODE_SIMULTANEOUS ? "cùng lúc" : "lần lượt");
        if (!running && taps == 0 && cancelled == 0) {
            String s = head + " · " + Prefs.ratePerMin(this) + " lượt/ph";
            statsText.setText(note == null ? s : s + "\n" + note);
            return;
        }
        long elapsed = (running ? SystemClock.uptimeMillis() : endMs) - startMs;
        double perMin = elapsed > 0 ? taps * 60000.0 / elapsed : 0;
        String s = String.format(Locale.US, "%d tap · %.0f tap/ph · %s", taps, perMin, Ui.mmss(elapsed));
        if (cancelled > 0) s += " · huỷ " + cancelled;
        if (note != null) s += "\n" + note;
        statsText.setText(s);
    }

    // ---- Cửa sổ nổi ----

    private WindowManager.LayoutParams overlayParams() {
        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS
                        | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        if (Build.VERSION.SDK_INT >= 30) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        } else if (Build.VERSION.SDK_INT >= 28) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        return lp;
    }

    private void setKeepScreenOn(boolean on) {
        if (panel == null) return;
        if (on) panelLp.flags |= WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        else panelLp.flags &= ~WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        wm.updateViewLayout(panel, panelLp);
    }

    private void keepInside(View v, WindowManager.LayoutParams lp, Point s) {
        int w = v.getWidth() > 0 ? v.getWidth() : dp(MARKER_DP);
        int h = v.getHeight() > 0 ? v.getHeight() : dp(MARKER_DP);
        int x = Math.max(0, Math.min(lp.x, s.x - w));
        int y = Math.max(0, Math.min(lp.y, s.y - h));
        if (x != lp.x || y != lp.y) {
            lp.x = x;
            lp.y = y;
            wm.updateViewLayout(v, lp);
        }
    }

    private void removeWindow(View v) {
        try {
            wm.removeView(v);
        } catch (IllegalArgumentException ignored) {
            // Cửa sổ đã bị gỡ.
        }
    }

    private Point screenSize() {
        if (Build.VERSION.SDK_INT >= 30 && wm != null) {
            try {
                Rect r = wm.getMaximumWindowMetrics().getBounds();
                return new Point(r.width(), r.height());
            } catch (RuntimeException ignored) {
                // Rơi xuống DisplayMetrics.
            }
        }
        DisplayMetrics dm = getResources().getDisplayMetrics();
        return new Point(dm.widthPixels, dm.heightPixels);
    }

    private int dp(float v) {
        return Ui.dp(this, v);
    }

    /** Kéo để di chuyển cửa sổ nổi; chạm nhẹ (không kéo) thì gọi onClick. */
    private final class DragListener implements View.OnTouchListener {
        private final View window;
        private final WindowManager.LayoutParams lp;
        private final Runnable onClick;
        private final Runnable onMoved;
        private final int slop = ViewConfiguration.get(TapService.this).getScaledTouchSlop();
        private float downX, downY;
        private int startX, startY;
        private boolean dragging;

        DragListener(View window, WindowManager.LayoutParams lp, Runnable onClick, Runnable onMoved) {
            this.window = window;
            this.lp = lp;
            this.onClick = onClick;
            this.onMoved = onMoved;
        }

        @Override
        public boolean onTouch(View v, MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = e.getRawX();
                    downY = e.getRawY();
                    startX = lp.x;
                    startY = lp.y;
                    dragging = false;
                    return true;
                case MotionEvent.ACTION_MOVE:
                    float dx = e.getRawX() - downX, dy = e.getRawY() - downY;
                    if (!dragging && Math.hypot(dx, dy) > slop) dragging = true;
                    if (dragging) {
                        lp.x = startX + Math.round(dx);
                        lp.y = startY + Math.round(dy);
                        wm.updateViewLayout(window, lp);
                    }
                    return true;
                case MotionEvent.ACTION_UP:
                    if (dragging) {
                        if (onMoved != null) onMoved.run();
                    } else if (onClick != null) {
                        onClick.run();
                    }
                    return true;
                default:
                    return true;
            }
        }
    }
}
