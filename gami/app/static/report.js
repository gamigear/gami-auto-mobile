// ============================================================ BÁO CÁO CUỐI NGÀY
// 23:30 Claude kiểm tra một lượt bài "Cần kiểm tra", Gami gom bài còn treo + bài lỗi thành báo cáo (gami/app/day_report.py).
// Thẻ trên Tổng quan + hộp báo cáo: bài Claude không thấy → Đã lên / Không lên; bài lỗi (kể cả bài vừa bấm Không lên)
// → Lên lịch lại / Về nháp. Nạp sau app.js, dùng chung S, ACTIONS, api(), openModal(), doSchedule()…

const rpLatest = () => S.state?.report?.latest || null;
const rpItems = (r, kind) => r.items.filter((i) => i.kind === kind && post(i.post_id));
const rpOpen = (r) => r.items.map((i) => post(i.post_id)).filter((p) => p && ["unverified", "failed"].includes(p.status));
const rpFailed = (r) => r.items.map((i) => post(i.post_id)).filter((p) => p?.status === "failed");
const rpWhen = (r) => { const d = parse(r.created_at); return `${hm(d)} ${dayLc(d)}`; };
function rpSummary(r, html = true) {
  const s = r.summary || {}, need = rpOpen(r).length, b = (x) => (html ? `<b>${x}</b>` : x);
  return [`${b(s.posted || 0)} bài đã đăng`, s.found ? `Claude xác nhận thêm ${b(s.found)}` : "",
    need ? `${b(need)} bài cần xử lý` : "không còn bài nào cần xử lý"].filter(Boolean).join(" · ");
}

// thẻ trên trang Tổng quan (app.js gọi khi vẽ trang)
globalThis.reportCard = () => {
  const r = rpLatest();
  if (!r) return "";
  if (r.status === "running") return `<section class="card" id="report-card">
    <div class="card-head"><h2>Báo cáo cuối ngày</h2></div>
    <p class="small muted">Claude đang kiểm tra ${r.summary.checking || 0} bài “Cần kiểm tra” trên trang hồ sơ TikTok…</p>
    <span class="bar indet brand" style="display:block;margin-top:10px"><i></i></span></section>`;
  const open = rpOpen(r).length;
  if (r.seen_at && !open) return "";
  return `<section class="card" id="report-card">
    <div class="card-head"><h2>Báo cáo cuối ngày</h2><span class="spacer"></span>
      <button class="btn sm ${open ? "primary" : ""}" data-action="report-open">${ic("list")}Xem báo cáo</button></div>
    <p class="small muted">Lúc ${rpWhen(r)} · ${rpSummary(r)}</p></section>`;
};

function rpRow(i) {
  const p = post(i.post_id), a = acc(p.account_id);
  let btns = "", note = "";
  if (p.status === "unverified") {
    btns = `<button class="btn sm" data-action="report-resolve" data-id="${p.id}" data-arg="1" title="Bài đã lên hồ sơ">${ic("check")}Đã lên</button>
      <button class="btn sm ghost" data-action="report-resolve" data-id="${p.id}" data-arg="0" title="Bài không lên: sau đó lên lịch lại hoặc về nháp">Không lên</button>`;
    note = p.web_check_detail || i.detail;
  } else if (p.status === "failed") {
    btns = `<button class="btn sm" data-action="report-schedule" data-id="${p.id}">${ic("clock")}Lên lịch lại</button>
      <button class="btn sm ghost" data-action="report-draft" data-id="${p.id}">${ic("undo")}Về nháp</button>`;
    note = p.last_error || i.detail;
  } else {
    if (p.video_url) btns = `<a class="btn sm ghost" href="${esc(p.video_url)}" target="_blank" rel="noopener noreferrer">${ic("external")}Mở video</a>`;
    note = i.kind === "found" ? p.web_check_detail || i.detail : "";
  }
  return `<div class="li click" tabindex="0" data-action="report-post" data-id="${p.id}">${thumb(p, "sm")}
    <div class="grow" style="min-width:0"><div class="row" style="gap:8px">${statusPill(p)}<span class="small faint">${esc(handle(a))} · ${when(p.finished_at || p.updated_at)}</span></div>
    <div class="ellipsis" style="font-weight:500;margin-top:4px">${p.caption ? esc(p.caption) : '<span class="faint">Không có caption</span>'}</div>
    ${note ? `<div class="small muted" style="margin-top:2px">${esc(note)}</div>` : ""}</div>
    <div class="row" style="flex-wrap:nowrap">${btns}</div></div>`;
}

function rpModalHtml(r) {
  const sec = (title, kind, sub = "") => {
    const its = rpItems(r, kind);
    return its.length ? `<div class="side-label" style="margin:14px 0 6px">${title} · ${its.length}${sub ? ` <span class="faint">— ${sub}</span>` : ""}</div>
      <div class="list-plain">${its.map(rpRow).join("")}</div>` : "";
  };
  const failed = rpFailed(r);
  const body = sec("Cần bạn xác nhận", "unverified", "Claude không thấy hoặc không kiểm tra được") + sec("Bài lỗi", "failed")
    + sec("Claude đã xác nhận", "found", "tự chuyển “Đã đăng”");
  return `<div id="rp-modal" class="modal-head"><div><h2>Báo cáo cuối ngày · ${rpWhen(r)}</h2>
      <p>Bài chạy xong ${when(r.since)} → ${when(r.until)} · ${rpSummary(r)}</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body">${body || `<div class="empty compact"><p class="faint">Không có bài nào cần xử lý — mọi bài đều đã lên.</p></div>`}</div>
    <div class="modal-foot">
      <button class="btn ghost" data-action="report-run" title="Claude kiểm tra ngay các bài “Cần kiểm tra” chưa kiểm tra, rồi lập báo cáo mới">${ic("refresh")}Chạy báo cáo ngay</button>
      <span class="spacer"></span>
      ${failed.length ? `<button class="btn" data-action="report-bulk-draft">${ic("undo")}Về nháp ${failed.length} bài lỗi</button>
        <button class="btn primary" data-action="report-bulk-schedule">${ic("clock")}Lên lịch lại ${failed.length} bài lỗi</button>`
      : `<button class="btn" data-action="modal-close">Đóng</button>`}
    </div>`;
}

let rpShown = false, rpSig = "";
async function openReport() {
  const r = rpLatest();
  if (!r || r.status !== "done") return;
  if (!r.seen_at) api(`/api/reports/${r.id}/seen`, { method: "POST" }).then(() => refresh()).catch(() => {});
  rpShown = true;
  await openModal(rpModalHtml(r), { size: "wide" });
  rpShown = false;
}
const rpSigOf = (r) => JSON.stringify([r, r.items.map((i) => { const p = post(i.post_id); return p && [p.status, p.web_check_detail]; })]);

// app.js gọi sau mỗi lần tải dữ liệu: vẽ lại hộp báo cáo đang mở, báo khi có báo cáo mới
globalThis.reportTick = () => {
  const r = rpLatest();
  if (!r) return;
  const sig = rpSigOf(r);
  if (rpShown && modal.open && $("#rp-modal", modalBox) && sig !== rpSig && r.status === "done") modalBox.innerHTML = rpModalHtml(r);
  rpSig = sig;
  if (r.status === "done" && !r.seen_at && localStorage.getItem("gami-report-toast") !== String(r.id)) {
    localStorage.setItem("gami-report-toast", String(r.id));
    toast(`Báo cáo cuối ngày: ${rpSummary(r, false)}`, { type: "info", action: "Xem", onAction: openReport });
  }
};

async function rpSchedule(ids) {
  closeModal(null);
  if (ids.length) await doSchedule(ids);
  openReport();
}

Object.assign(ACTIONS, {
  "report-open": () => openReport(),
  "report-post": (el) => { closeModal(null); openPost(Number(el.dataset.id)); },
  "report-resolve": (el) => {
    const ok = el.dataset.arg === "1";
    act(() => api(`/api/posts/${el.dataset.id}/resolve`, { method: "POST", body: { ok } }), ok ? "Đã đánh dấu: bài đã lên" : "Đã đánh dấu: bài không lên — lên lịch lại hoặc về nháp");
  },
  "report-draft": (el) => act(() => api(`/api/posts/${el.dataset.id}/unschedule`, { method: "POST" }), "Đã chuyển về nháp"),
  "report-schedule": (el) => rpSchedule([Number(el.dataset.id)]),
  "report-bulk-schedule": () => rpSchedule(rpFailed(rpLatest()).map((p) => p.id)),
  "report-bulk-draft": async () => {
    const ps = rpFailed(rpLatest());
    let n = 0;
    for (const p of ps) {
      try { await api(`/api/posts/${p.id}/unschedule`, { method: "POST" }); n++; } catch (e) { fail(new Error(`#${p.id}: ${e.message}`)); }
    }
    if (n) toast(`Đã chuyển ${n} bài về nháp`);
    await refresh({ force: true });
  },
  "report-run": () => act(() => api("/api/reports/run", { method: "POST" }), "Đã chạy báo cáo — Claude đang kiểm tra các bài treo"),
});
