package vn.gami.taptester;

import android.content.Context;
import android.content.SharedPreferences;

/** Cài đặt dùng chung giữa màn cài đặt và dịch vụ tap. Getter luôn trả về giá trị đã kẹp trong giới hạn. */
final class Prefs {
    static final int MAX_POINTS = 20;
    static final int MAX_RATE = 60000;
    static final int MODE_SEQUENTIAL = 0;
    static final int MODE_SIMULTANEOUS = 1;

    static final String POINTS = "points";
    static final String RATE = "rate";
    static final String PRESS = "press";
    static final String MODE = "mode";
    static final String STOP_TAPS = "stopTaps";
    static final String STOP_SEC = "stopSec";
    /** Chế độ cùng lúc: mỗi ngón chạm lệch ngẫu nhiên 0..jitter ms, giống tay người (chỉ đặt qua adb). */
    static final String JITTER = "jitter";
    static final String PANEL_X = "panelX";
    static final String PANEL_Y = "panelY";

    private Prefs() {}

    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences("tap", Context.MODE_PRIVATE);
    }

    static int pointCount(Context c) { return clamp(getInt(c, POINTS, 1), 1, MAX_POINTS); }
    /** Số lượt mỗi phút. Chế độ lần lượt: 1 lượt = 1 tap; chế độ cùng lúc: 1 lượt = chạm mọi điểm. */
    static int ratePerMin(Context c) { return clamp(getInt(c, RATE, 600), 1, MAX_RATE); }
    static int pressMs(Context c) { return clamp(getInt(c, PRESS, 20), 1, 1000); }
    static int mode(Context c) { return getInt(c, MODE, MODE_SEQUENTIAL); }
    static int stopTaps(Context c) { return Math.max(0, getInt(c, STOP_TAPS, 0)); }
    static int stopSeconds(Context c) { return Math.max(0, getInt(c, STOP_SEC, 0)); }
    static int jitterMs(Context c) { return clamp(getInt(c, JITTER, 0), 0, 500); }

    static int getInt(Context c, String key, int def) { return sp(c).getInt(key, def); }

    static void putInt(Context c, String key, int v) { sp(c).edit().putInt(key, v).apply(); }

    /** Vị trí (góc trên-trái cửa sổ) của điểm thứ i, null nếu chưa đặt. */
    static int[] point(Context c, int i) {
        SharedPreferences p = sp(c);
        if (!p.contains("px" + i)) return null;
        return new int[] {p.getInt("px" + i, 0), p.getInt("py" + i, 0)};
    }

    static void savePoint(Context c, int i, int x, int y) {
        sp(c).edit().putInt("px" + i, x).putInt("py" + i, y).apply();
    }

    static void clearPoints(Context c) {
        SharedPreferences.Editor e = sp(c).edit();
        for (int i = 0; i < MAX_POINTS; i++) e.remove("px" + i).remove("py" + i);
        e.apply();
    }

    static int clamp(int v, int lo, int hi) { return Math.max(lo, Math.min(hi, v)); }
}
