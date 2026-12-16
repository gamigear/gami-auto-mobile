// ============================================================ CLAUDE KIỂM TRA BÀI TRÊN WEB
// Bài "Cần kiểm tra": trong báo cáo cuối ngày (23:30, gami/app/day_report.py) hoặc khi bấm "Nhờ Claude kiểm tra", Claude
// mở trang hồ sơ TikTok công khai bằng trình duyệt, tìm video theo caption + giờ đăng. Thấy thì bài tự chuyển "Đã đăng"
// kèm link video; không thấy thì giữ "Cần kiểm tra" kèm lý do. Nạp sau app.js, dùng chung S, ACTIONS, api()…
// (gami/app/web_check.py)

const WC_APPS = new Set(["tiktok", "lite", "studio", "tiktok_island", "lite_island", "studio_island", "tiktok_xspace", "lite_xspace", "studio_xspace", "tiktok_mod", "ios_tiktok"]);
const wcCheckable = (p) => p.status === "unverified" && WC_APPS.has(acc(p.account_id)?.platform) && p.action === "post" && p.visibility === "public";
const wcAt = (p) => (p.web_check_at ? hm(parse(p.web_check_at)) : "");
const wcReport = () => (S.state?.report?.enabled ? S.state.report.at : "");
const wcBtn = (p, label) => (wcCheckable(p) && !["pending", "running"].includes(p.web_check_status)
  ? `<button class="btn sm" data-action="web-check" data-id="${p.id}" title="Claude mở trang hồ sơ TikTok công khai, tìm video theo caption và giờ đăng">${ic("search")}${label}</button>`
  : "");

// Ghi chú ngắn trong danh sách bài (postNote của app.js)
globalThis.webCheckNote = (p) => {
  if (p.status !== "unverified") return null;
  switch (p.web_check_status) {
    case "pending": return { cls: "wait", text: "Claude sắp kiểm tra trên trang hồ sơ…" };
    case "running": return { cls: "wait", text: "Claude đang kiểm tra trên trang hồ sơ…" };
    case "not_found": return { cls: "warn", text: `Claude không thấy trên web: ${p.web_check_detail}` };
    case "error": return { cls: "warn", text: `Claude chưa kiểm tra được: ${p.web_check_detail}` };
    case "skipped": return { cls: "warn", text: p.web_check_detail };
    default: return null;
  }
};

// Khối trong drawer, dưới callout "Cần bạn kiểm tra trên máy"
globalThis.webCheckInfo = (p) => {
  if (p.status !== "unverified") return "";
  const s = p.web_check_status, d = esc(p.web_check_detail || "");
  const box = (cls, icon, title, body = "", btn = "") => `<div class="callout ${cls}" id="wc-info">${ic(icon)}<div class="grow" style="min-width:0">
    <b>${title}</b>${body ? `<p class="small">${body}</p>` : ""}${btn ? `<div class="row" style="margin-top:10px">${btn}</div>` : ""}</div></div>`;
  const page = acc(p.account_id) ? `tiktok.com/@${esc(acc(p.account_id).username)}` : "trang hồ sơ";
  if (s === "pending") return box("info", "clock", "Claude sắp kiểm tra trên web",
    `Mở ${page} bằng trình duyệt, tìm video theo caption và giờ đăng. Thấy thì bài tự chuyển “Đã đăng” kèm link video.`);
  if (s === "running") return box("info", "search", "Claude đang kiểm tra trên trang hồ sơ…",
    `Đang đọc ${page} — thường mất dưới 1 phút.<span class="bar indet brand" style="display:block;margin-top:8px"><i></i></span>`);
  if (s === "not_found") return box("warn", "alert", `Claude không thấy video trên web${wcAt(p) ? ` (${wcAt(p)})` : ""}`, d, wcBtn(p, "Nhờ Claude kiểm tra lại"));
  if (s === "error") return box("warn", "alert", `Claude chưa kiểm tra được${wcAt(p) ? ` (${wcAt(p)})` : ""}`, d, wcBtn(p, "Nhờ Claude kiểm tra lại"));
  if (s === "skipped") return box("info", "info", "Không tự kiểm tra trên web", d);
  const at = wcReport();
  if (at && wcCheckable(p)) return box("info", "clock", `Claude sẽ kiểm tra lúc ${at} (báo cáo cuối ngày)`,
    `Claude mở ${page} bằng trình duyệt, tìm video theo caption và giờ đăng. Thấy thì bài tự chuyển “Đã đăng” kèm link video.`,
    wcBtn(p, "Nhờ Claude kiểm tra ngay"));
  const btn = wcBtn(p, "Nhờ Claude kiểm tra trên web");
  return btn ? box("info", "search", "Claude có thể kiểm tra giúp", `Claude mở ${page} bằng trình duyệt và tìm video theo caption, giờ đăng.`, btn) : "";
};

// Dòng trong Lịch sử của drawer
globalThis.webCheckHist = (p) => {
  const at = p.web_check_at, d = p.web_check_detail || "";
  switch (p.web_check_status) {
    case "pending": return [{ cls: "next", t: "Claude kiểm tra trên web", at }];
    case "running": return [{ cls: "now", t: "Claude đang kiểm tra trên web", at }];
    case "found": return [{ cls: "ok", t: "Claude thấy video trên web", at }];
    case "not_found": return [{ cls: "err", t: "Claude không thấy video trên web", sub: d, at }];
    case "error": return [{ cls: "err", t: "Claude kiểm tra lỗi", sub: d, at }];
    default: return [];
  }
};

Object.assign(ACTIONS, {
  "web-check": (el) => act(() => api(`/api/posts/${el.dataset.id}/web-check`, { method: "POST" }), "Đã nhờ Claude kiểm tra — thường mất dưới 1 phút"),
});
