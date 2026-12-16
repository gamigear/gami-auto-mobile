package vn.gami.taptester;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.view.View;

/** Vòng tròn đánh số đánh dấu một điểm tap; chấm trắng ở giữa là đúng chỗ sẽ chạm. */
final class MarkerView extends View {
    private final String label;
    private final float density;
    private final Paint fill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint ring = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dotOutline = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint dot = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint text = new Paint(Paint.ANTI_ALIAS_FLAG);
    private boolean running;

    MarkerView(Context c, int number) {
        super(c);
        label = String.valueOf(number);
        density = c.getResources().getDisplayMetrics().density;
        fill.setColor((Ui.ACCENT & 0x00FFFFFF) | 0x55000000);
        ring.setStyle(Paint.Style.STROKE);
        ring.setStrokeWidth(2.5f * density);
        ring.setColor(Ui.ACCENT);
        dotOutline.setColor(0xFF000000);
        dot.setColor(0xFFFFFFFF);
        text.setColor(0xFFFFFFFF);
        text.setTextSize(13 * density);
        text.setTextAlign(Paint.Align.CENTER);
        text.setFakeBoldText(true);
        text.setShadowLayer(2 * density, 0, 0, 0xFF000000);
    }

    /** Khi đang chạy: mờ đi và bỏ nền để nhìn thấy app bên dưới. */
    void setRunning(boolean r) {
        running = r;
        setAlpha(r ? 0.6f : 1f);
        invalidate();
    }

    @Override
    protected void onDraw(Canvas c) {
        float cx = getWidth() / 2f, cy = getHeight() / 2f;
        float r = Math.min(cx, cy) - ring.getStrokeWidth();
        if (!running) c.drawCircle(cx, cy, r, fill);
        c.drawCircle(cx, cy, r, ring);
        c.drawCircle(cx, cy, 4.5f * density, dotOutline);
        c.drawCircle(cx, cy, 3f * density, dot);
        c.drawText(label, cx, cy - 9 * density, text);
    }
}
