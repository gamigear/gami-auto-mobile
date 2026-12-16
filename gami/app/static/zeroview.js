// ============================================================ VIDEO 0 LƯỢT XEM
// Nút "Ẩn video 0 view" trên thẻ tài khoản: máy ẩn (chuyển "Chỉ mình tôi") mọi video công khai 0 lượt xem đăng
// trên 1 ngày. Không xoá video. Cửa sổ kèm theo hiện tiến độ / kết quả, và cho "Chỉ quét" để xem trước.
// Nạp sau app.js, dùng chung S, ACTIONS, api(), openModal()… (gami/app/zero_views.py)

const ZV_APPS = new Set(["tiktok", "studio", "lite", "tiktok_island", "studio_island", "lite_island", "tiktok_xspace", "studio_xspace", "lite_xspace"]);
const ZV = { acc: null, data: null, timer: null, wasRunning: false };

// Nút trên thẻ tài khoản (trang Tài khoản)
globalThis.zvButton = (a) => (ZV_APPS.has(a.platform)
  ? `<button class="btn sm ghost" data-action="zv-hide" data-id="${a.id}" title="Chuyển các video công khai 0 lượt xem đăng trên 1 ngày sang “Chỉ mình tôi” (không xoá)">${ic("ban")}Ẩn video 0 view</button>`
  : "");

const zvRunning = () => ZV.data?.job?.status === "running";
const zvAge = (h) => (h == null ? "không rõ giờ đăng" : h < 24 ? `${Math.round(h)} giờ trước` : `${Math.round(h / 24)} ngày trước`);

async function zvLoad() {
  try { ZV.data = await api(`/api/accounts/${ZV.acc}/zero-views`); } catch (e) { fail(e); }
  zvRender();
  clearTimeout(ZV.timer);
  if (zvRunning() && modal.open && ZV.acc) ZV.timer = setTimeout(zvLoad, 2500);
  else if (ZV.wasRunning) refresh({ force: true });   // thiết bị hết bận
  ZV.wasRunning = zvRunning();
}

function zvItem(it, kind) {
  const h = it.hide;
  const state = h?.ok ? `<span class="pill ok">${ic("lock")}Đã ẩn</span>`
    : h ? `<span class="pill err" title="${esc(h.detail)}">${ic("alert")}Ẩn lỗi</span>`
    : it.too_new ? `<span class="pill warn" title="Chưa đủ ${ZV.data.min_age_hours} giờ — TikTok có thể chưa đếm lượt xem">${ic("clock")}Còn mới · để nguyên</span>`
    : kind === "scan" ? `<span class="pill">Sẽ ẩn</span>` : "";
  return `<div class="zv-item">
    ${it.shot ? `<img src="/${esc(it.shot)}" alt="" loading="lazy">` : `<span class="zv-noimg">${ic("video")}</span>`}
    <span class="grow" style="min-width:0">
      <span class="zv-cap">${esc(it.caption || "(không có mô tả)")}</span>
      <span class="small faint">${esc(it.posted_label || "")} · ${esc(zvAge(it.age_hours))} · 0 lượt xem</span>
      ${h ? `<span class="small ${h.ok ? "muted" : "zv-err"}">${esc(h.detail)}${h.shot ? ` · <a class="link" href="/${esc(h.shot)}" target="_blank">ảnh</a>` : ""}</span>` : ""}
    </span>${state}
  </div>`;
}

function zvRender() {
  if (!modal.open || !ZV.acc) return;
  const a = acc(ZV.acc), d = ZV.data, j = d?.job, busy = zvRunning();
  const items = j?.items || [], hidden = items.filter((it) => it.hide?.ok).length;
  const verb = j?.kind === "hide" ? "Ẩn" : "Quét";
  let status;
  if (!d) status = `<span class="faint">Đang tải…</span>`;
  else if (!j) status = `<span class="faint">Chưa chạy lần nào.</span>`;
  else if (busy) status = `<span class="muted">${ic("refresh", "spin sm")}${j.kind === "hide" ? "Đang ẩn" : "Đang quét"} · ${esc(j.step || "")}</span>`;
  else {
    const found = items.length ? `<b>${items.length}</b> video công khai 0 lượt xem` : "không có video công khai nào 0 lượt xem";
    status = `<span class="muted">${verb} ${esc(rel(j.finished_at || j.created_at))}: ${found}${j.kind === "hide" ? `, đã ẩn <b>${hidden}</b>` : ""}.</span>`;
    if (j.status === "failed") status += `<br><span class="zv-err">${ic("alert", "sm")}Dừng giữa chừng: ${esc(j.error)}</span>`;
  }
  const devBusy = !busy && d?.busy ? `<br><span class="small faint">Máy đang bận: ${esc(d.busy)}</span>` : "";
  const off = busy || d?.busy ? "disabled" : "";
  modalBox.innerHTML = `<div class="modal-head"><span class="modal-ic">${ic("ban")}</span>
      <div><h2>Video 0 lượt xem · ${esc(handle(a))}</h2><p>${esc(appName(a?.platform))} · video công khai 0 lượt xem đăng từ ${d?.min_age_hours ?? 24} giờ trở lên được chuyển sang <b>Chỉ mình tôi</b>. Không xoá video.</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body">
      <div class="small">${status}${devBusy}</div>
      ${items.length ? `<div class="zv-list">${items.map((it) => zvItem(it, j.kind)).join("")}</div>` : ""}
    </div>
    <div class="modal-foot"><button class="btn" data-action="zv-scan" ${off} title="Chỉ xem có những video nào, không đổi gì">${ic("search")}Chỉ quét</button>
      <span class="spacer"></span>
      <button class="btn danger-solid" data-action="zv-hide" data-id="${ZV.acc}" ${off}>${ic("lock")}Ẩn video 0 view</button></div>`;
}

function zvOpen(id) {
  if (ZV.acc === id && modal.open) return;
  Object.assign(ZV, { acc: id, data: null });
  openModal("", { size: "wide" }).then(() => { ZV.acc = null; clearTimeout(ZV.timer); });
  zvRender();
}

async function zvStart(id, kind) {
  zvOpen(id);
  try { await api(`/api/accounts/${id}/zero-views/${kind}`, { method: "POST" }); } catch (e) { fail(e); }
  zvLoad();
}

Object.assign(ACTIONS, {
  "zv-hide": (el) => zvStart(Number(el.dataset.id), "hide"),
  "zv-scan": () => zvStart(ZV.acc, "scan"),
});
