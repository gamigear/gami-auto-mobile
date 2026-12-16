package vn.gami.taptester;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.SystemClock;
import android.view.MotionEvent;
import android.view.View;

import java.util.ArrayDeque;
import java.util.Iterator;
import java.util.Locale;

/**
 * Vùng test cảm ứng: mỗi ngón chạm xuống (DOWN / POINTER_DOWN) tính là 1 tap, dù là tay người
 * hay thao tác tự động. Hiện tổng số tap, số tap trong 60 giây qua và tốc độ tap/phút.
 */
final class TouchTestView extends View {
    private static final long WINDOW_MS = 60_000;
    private static final long NOW_MS = 3_000;
    private static final long FADE_MS = 600;
    private static final int MAX_DOTS = 500;

    private static final class Dot {
        final float x, y;
        final long t;

        Dot(float x, float y, long t) {
            this.x = x;
            this.y = y;
            this.t = t;
        }
    }

    private final ArrayDeque<Long> recent = new ArrayDeque<>();
    private final ArrayDeque<Dot> dots = new ArrayDeque<>();
    private long total, firstMs, lastMs;
    private int maxFingers;

    private final float d;
    private final Paint dotPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bigText = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint smallText = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint hintText = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint boxPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF box = new RectF();

    /** Vẽ lại định kỳ để các số "60 giây qua" / "hiện tại" tự giảm khi ngừng chạm. */
    private final Runnable refresh = new Runnable() {
        @Override
        public void run() {
            invalidate();
            postDelayed(this, 250);
        }
    };

    TouchTestView(Context c) {
        super(c);
        d = c.getResources().getDisplayMetrics().density;
        dotPaint.setColor(0xFF60A5FA);
        bigText.setColor(0xFFFFFFFF);
        bigText.setTextSize(30 * d);
        bigText.setFakeBoldText(true);
        smallText.setColor(0xFFCBD5E1);
        smallText.setTextSize(17 * d);
        hintText.setColor(0xFF94A3B8);
        hintText.setTextSize(18 * d);
        hintText.setTextAlign(Paint.Align.CENTER);
        boxPaint.setColor(0xB30F172A);
    }

    void reset() {
        recent.clear();
        dots.clear();
        total = 0;
        firstMs = lastMs = 0;
        maxFingers = 0;
        invalidate();
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        post(refresh);
    }

    @Override
    protected void onDetachedFromWindow() {
        removeCallbacks(refresh);
        super.onDetachedFromWindow();
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        int a = e.getActionMasked();
        if (a == MotionEvent.ACTION_DOWN || a == MotionEvent.ACTION_POINTER_DOWN) {
            int i = e.getActionIndex();
            long t = e.getEventTime();
            if (total == 0) firstMs = t;
            total++;
            lastMs = t;
            recent.addLast(t);
            dots.addLast(new Dot(e.getX(i), e.getY(i), t));
            if (dots.size() > MAX_DOTS) dots.removeFirst();
            maxFingers = Math.max(maxFingers, e.getPointerCount());
            invalidate();
        }
        return true;
    }

    @Override
    protected void onDraw(Canvas c) {
        long now = SystemClock.uptimeMillis();
        c.drawColor(0xFF0B1220);

        while (!dots.isEmpty() && now - dots.peekFirst().t > FADE_MS) dots.removeFirst();
        for (Dot p : dots) {
            float k = Math.max(0f, 1f - (now - p.t) / (float) FADE_MS);
            dotPaint.setAlpha((int) (255 * k));
            c.drawCircle(p.x, p.y, (12 + 20 * (1 - k)) * d, dotPaint);
        }

        while (!recent.isEmpty() && now - recent.peekFirst() > WINDOW_MS) recent.removeFirst();
        int lastFew = 0;
        for (Iterator<Long> it = recent.descendingIterator(); it.hasNext(); ) {
            if (now - it.next() > NOW_MS) break;
            lastFew++;
        }
        double avg = total > 1 && lastMs > firstMs ? (total - 1) * 60000.0 / (lastMs - firstMs) : 0;

        String[] lines = {
                "Trong 60 giây qua: " + recent.size() + " tap",
                String.format(Locale.US, "Trung bình: %.0f tap/phút", avg),
                "Hiện tại (3 giây): " + lastFew * (60_000 / NOW_MS) + " tap/phút",
                "Thời gian đo: " + Ui.mmss(lastMs - firstMs) + " · nhiều ngón nhất: " + maxFingers,
        };
        float x = 20 * d, y = 28 * d;
        float lineH = 26 * d;
        box.set(x - 12 * d, y - 8 * d, x + 360 * d, y + 40 * d + lines.length * lineH + 8 * d);
        c.drawRoundRect(box, 16 * d, 16 * d, boxPaint);
        c.drawText(total + " tap", x, y + 30 * d, bigText);
        float ly = y + 40 * d;
        for (String s : lines) {
            ly += lineH;
            c.drawText(s, x, ly, smallText);
        }

        if (total == 0) {
            c.drawText("Chạm vào bất kỳ đâu để bắt đầu đo", getWidth() / 2f, getHeight() / 2f, hintText);
        }
        if (!dots.isEmpty()) postInvalidateOnAnimation();
    }
}
