package vn.gami.taptester;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;

import java.util.Locale;

/** Tiện ích giao diện nhỏ, dựng view bằng code nên không cần layout XML. */
final class Ui {
    static final int ACCENT = 0xFF2563EB;

    private Ui() {}

    static int dp(Context c, float v) {
        return Math.round(v * c.getResources().getDisplayMetrics().density);
    }

    static GradientDrawable round(int color, float radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(radius);
        return g;
    }

    static GradientDrawable oval(int color) {
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.OVAL);
        g.setColor(color);
        return g;
    }

    /** Nền có hiệu ứng gợn khi bấm. */
    static Drawable pressable(Drawable base) {
        return new RippleDrawable(ColorStateList.valueOf(0x55FFFFFF), base, null);
    }

    static String mmss(long ms) {
        long s = Math.max(0, ms) / 1000;
        return String.format(Locale.US, "%d:%02d", s / 60, s % 60);
    }
}
