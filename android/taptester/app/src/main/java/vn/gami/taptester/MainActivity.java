package vn.gami.taptester;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.provider.Settings;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.Locale;

/** Màn cài đặt: bật dịch vụ, chọn số điểm / tốc độ / chế độ, mở bong bóng nổi hoặc màn test cảm ứng. */
public class MainActivity extends Activity {
    private static final int DARK = 0xFF202124;
    private static final int GREY = 0xFF5F6368;
    private static final int[] RATE_PRESETS = {111, 300, 600, 1200, 3000, 6000};

    private LinearLayout col;
    private TextView status;
    private TextView rateHint;
    private EditText points, rate, press, stopTaps, stopSec;
    private RadioButton sequential, simultaneous;
    private boolean loading;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(20);
        col.setPadding(pad, dp(8), pad, pad);

        col.addView(text("Tự tap nhiều điểm trên mọi app và đo tốc độ tap.", 14, GREY));

        section("1. Bật dịch vụ trợ năng");
        status = text("", 15, DARK);
        status.setTypeface(Typeface.DEFAULT_BOLD);
        col.addView(status);
        col.addView(text("Cài đặt → Hỗ trợ → Ứng dụng đã cài đặt → Tap Tester → Bật. "
                + "Dịch vụ chỉ dùng để chạm hộ, không đọc nội dung màn hình.", 13, GREY));
        button("Mở cài đặt Trợ năng", v -> openAccessibilitySettings());

        section("2. Cấu hình");
        points = number("Số điểm tap (1–" + Prefs.MAX_POINTS + ")", Prefs.POINTS);
        rate = number("Tốc độ (lượt mỗi phút, tối đa " + Prefs.MAX_RATE + ")", Prefs.RATE);
        col.addView(presetRow());
        rateHint = text("", 13, GREY);
        col.addView(rateHint);
        press = number("Thời gian giữ mỗi lần chạm (ms)", Prefs.PRESS);

        col.addView(label("Chế độ"));
        RadioGroup modes = new RadioGroup(this);
        sequential = radio(modes, "Lần lượt từng điểm (1 lượt = 1 tap)");
        simultaneous = radio(modes, "Tất cả điểm cùng lúc — đa chạm (1 lượt = chạm mọi điểm)");
        modes.setOnCheckedChangeListener((g, id) -> {
            if (loading) return;
            Prefs.putInt(this, Prefs.MODE, id == simultaneous.getId() ? Prefs.MODE_SIMULTANEOUS : Prefs.MODE_SEQUENTIAL);
            settingsChanged();
        });
        col.addView(modes);

        stopTaps = number("Dừng sau số tap (0 = không giới hạn)", Prefs.STOP_TAPS);
        stopSec = number("Dừng sau số giây (0 = không giới hạn)", Prefs.STOP_SEC);
        button("Đặt lại vị trí các điểm", v -> {
            TapService s = TapService.instance;
            if (s != null) s.resetPoints();
            else Prefs.clearPoints(this);
            toast("Các điểm sẽ về giữa màn hình");
        });

        section("3. Chạy");
        button("Hiện bong bóng nổi", v -> showBubble());
        button("Mở màn test cảm ứng", v -> startActivity(new Intent(this, TouchTestActivity.class)));
        col.addView(text("• Kéo các vòng tròn số tới chỗ cần tap; chấm trắng giữa vòng là đúng điểm chạm.\n"
                + "• ▶ chạy, ■ dừng, + / − thêm bớt điểm, ⚙ mở màn này, ✕ tắt bong bóng.\n"
                + "• Bấm bong bóng TAP để thu gọn / mở rộng; giữ và kéo để di chuyển.\n"
                + "• Khi đang chạy, các điểm mờ đi và chạm xuyên xuống app bên dưới.\n"
                + "• Màn test cảm ứng đếm mọi lần chạm (tay hoặc tự động) và tính tap/phút.", 13, GREY));

        ScrollView scroll = new ScrollView(this);
        scroll.addView(col);
        setContentView(scroll);
        loadValues();
    }

    @Override
    protected void onResume() {
        super.onResume();
        boolean on = TapService.instance != null;
        status.setText(on ? "✓ Dịch vụ đã bật" : "✗ Dịch vụ chưa bật");
        status.setTextColor(on ? 0xFF137333 : 0xFFC5221F);
        loadValues();
    }

    private void loadValues() {
        loading = true;
        points.setText(String.valueOf(Prefs.pointCount(this)));
        rate.setText(String.valueOf(Prefs.ratePerMin(this)));
        press.setText(String.valueOf(Prefs.pressMs(this)));
        stopTaps.setText(String.valueOf(Prefs.stopTaps(this)));
        stopSec.setText(String.valueOf(Prefs.stopSeconds(this)));
        (Prefs.mode(this) == Prefs.MODE_SIMULTANEOUS ? simultaneous : sequential).setChecked(true);
        loading = false;
        updateRateHint();
    }

    private void save(String key, String raw) {
        try {
            Prefs.putInt(this, key, Integer.parseInt(raw.trim()));
        } catch (NumberFormatException e) {
            return;
        }
        settingsChanged();
    }

    private void settingsChanged() {
        updateRateHint();
        TapService s = TapService.instance;
        if (s != null) s.onSettingsChanged();
    }

    private void updateRateHint() {
        int r = Prefs.ratePerMin(this);
        double gap = 60000.0 / r;
        String s = String.format(Locale.US, "≈ %.0f ms giữa hai lượt (%.1f lượt/giây).", gap, r / 60.0);
        if (Prefs.pressMs(this) >= gap) {
            s += " Thời gian giữ ≥ khoảng cách hai lượt nên tốc độ thực tế sẽ thấp hơn.";
        }
        if (r > 1200) s += " Tốc độ thực tế phụ thuộc máy, xem số đo trên bong bóng.";
        rateHint.setText(s);
    }

    private void showBubble() {
        TapService s = TapService.instance;
        if (s == null) {
            toast("Hãy bật dịch vụ trợ năng Tap Tester trước");
            openAccessibilitySettings();
            return;
        }
        s.showOverlay();
        moveTaskToBack(true);
    }

    private void openAccessibilitySettings() {
        startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
    }

    // ---- Dựng giao diện ----

    private void section(String title) {
        TextView t = text(title, 18, DARK);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lp = matchWrap();
        lp.topMargin = dp(24);
        lp.bottomMargin = dp(4);
        col.addView(t, lp);
    }

    private TextView label(String s) {
        TextView t = text(s, 14, DARK);
        t.setPadding(0, dp(12), 0, 0);
        return t;
    }

    private EditText number(String labelText, String key) {
        col.addView(label(labelText));
        EditText e = new EditText(this);
        e.setInputType(InputType.TYPE_CLASS_NUMBER);
        e.setSingleLine(true);
        e.addTextChangedListener(new TextWatcher() {
            @Override
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}

            @Override
            public void onTextChanged(CharSequence s, int start, int before, int count) {}

            @Override
            public void afterTextChanged(Editable s) {
                if (!loading) save(key, s.toString());
            }
        });
        col.addView(e, matchWrap());
        return e;
    }

    private View presetRow() {
        LinearLayout row = new LinearLayout(this);
        for (int r : RATE_PRESETS) {
            Button b = new Button(this);
            b.setText(r == 111 ? "111 (tay)" : String.valueOf(r));
            b.setAllCaps(false);
            b.setOnClickListener(v -> rate.setText(String.valueOf(r)));
            row.addView(b);
        }
        HorizontalScrollView h = new HorizontalScrollView(this);
        h.addView(row);
        return h;
    }

    private RadioButton radio(RadioGroup group, String s) {
        RadioButton r = new RadioButton(this);
        r.setId(View.generateViewId());
        r.setText(s);
        group.addView(r);
        return r;
    }

    private void button(String s, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(s);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        LinearLayout.LayoutParams lp = matchWrap();
        lp.topMargin = dp(8);
        col.addView(b, lp);
    }

    private TextView text(String s, float sp, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        t.setLineSpacing(0, 1.15f);
        return t;
    }

    private LinearLayout.LayoutParams matchWrap() {
        return new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    private int dp(float v) {
        return Ui.dp(this, v);
    }
}
