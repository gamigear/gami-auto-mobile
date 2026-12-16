// ============================================================ LOGO WATERMARK
// Mỗi tài khoản một logo, gắn vào video bài "Từ link" lúc đăng (gami/app/watermarks.py). Ô trên thẻ tài khoản,
// cửa sổ chỉnh (tải logo, vị trí, độ đậm, cỡ, xem trước trên khung hình thật), dòng ghi chú trong drawer bài và
// trang Từ link. Nạp sau app.js, dùng chung S, ACTIONS, api(), openModal()…

const WM_POS = { tl: "Trên trái", tr: "Trên phải", ml: "Giữa trái", mr: "Giữa phải", bl: "Dưới trái", br: "Dưới phải" };
const WM_DEFAULT = { on: false, logo: "", pos: "tl", opacity: 80, size: 22 };
const WM = { id: null, saved: null, draft: null, seq: 0, url: "", timer: null, delArmed: null, opened: 0 };

const wmOf = (a) => ({ ...WM_DEFAULT, ...(a?.watermark || {}) });
const wmDesc = (w) => `${WM_POS[w.pos] || ""} · đậm ${w.opacity}% · rộng ${w.size}%`;
const wmLogoUrl = (id, w) => `/api/accounts/${id}/watermark/logo?v=${encodeURIComponent(w.logo)}`;

// Ô trên thẻ tài khoản (app.js accCard, chỉ tài khoản TikTok — Từ link chỉ đăng lên TikTok)
globalThis.wmField = (a) => {
  const w = wmOf(a);
  const state = !w.logo ? "Chưa có logo" : w.on ? `Bật · ${wmDesc(w)}` : "Đã có logo · đang tắt";
  return `<div class="field"><label class="small">${ic("image", "sm")}Logo watermark <span class="faint">· gắn vào video bài “Từ link” lúc đăng</span></label>
    <div class="wm-sum"><span class="wm-thumb">${w.logo ? `<img src="${wmLogoUrl(a.id, w)}" alt="">` : ic("image", "sm")}</span>
      <span class="grow small ellipsis ${w.on ? "" : "faint"}">${esc(state)}</span>
      <button class="btn sm" type="button" data-action="wm-open" data-id="${a.id}">${ic(w.logo ? "edit" : "upload")}${w.logo ? "Chỉnh" : "Thêm logo"}</button></div></div>`;
};

// Dòng trong drawer của bài Từ link (link.js krillinPostInfo)
globalThis.wmPostNote = (p) => {
  const a = p.account_id && acc(p.account_id), w = wmOf(a);
  if (!a || !w.on || !["krillin", "link"].includes(p.source)) return "";
  return `<p class="small wm-note">${ic("image", "sm")}Gắn logo của ${esc(handle(a))} lúc đăng · ${esc(wmDesc(w))} ·
    <button class="link" type="button" data-action="wm-post-preview" data-id="${p.id}">Xem thử</button></p>`;
};

// Dòng dưới ô hashtag ở trang Từ link (link.js lkRenderAccOpts)
globalThis.wmLinkHint = (a) => {
  const w = wmOf(a);
  return `<span class="hint wm-note">${ic("image", "sm")}${w.on ? `Logo watermark: ${esc(wmDesc(w))} — gắn lúc đăng` : w.logo ? "Logo watermark đang tắt" : "Kênh chưa có logo watermark"} ·
    <button class="link" type="button" data-action="wm-open" data-id="${a.id}">${w.logo ? "Chỉnh" : "Thêm logo"}</button></span>`;
};

// ------------------------------------------------------------ cửa sổ chỉnh
function wmRender() {
  const box = modalBox, a = acc(WM.id), w = WM.saved, d = WM.draft;
  box.innerHTML = `
    <div class="modal-head"><span class="modal-ic" style="background:var(--s-scheduled-bg);color:var(--s-scheduled)">${ic("image")}</span>
      <div><h2>Logo watermark · ${esc(handle(a))}</h2><p>Gắn vào video bài <b>Từ link</b> (lồng tiếng hoặc không) của kênh này lúc đăng. Video lưu trong Gami giữ nguyên; bài tải lên và Google Drive không gắn.</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body wm-body">
      <div class="wm-stage">
        <div class="wm-frame" id="wm-frame">
          <div class="wm-empty" id="wm-empty">${ic("image")}<span>${w.logo ? "Đang tạo ảnh xem trước…" : "Tải logo lên để xem trước"}</span></div>
          <img id="wm-prev" alt="Xem trước video có logo" hidden>
          <div class="wm-guides" id="wm-guides-box" hidden aria-hidden="true"><i class="g-top"></i><i class="g-side"></i><i class="g-cap"></i></div>
        </div>
        <label class="row small muted" style="cursor:pointer"><input type="checkbox" id="wm-guides">Hiện chỗ TikTok đè nút / caption</label>
      </div>
      <div class="wm-controls">
        <div class="field"><label>Logo</label>
          <div class="row" style="gap:12px;align-items:center">
            <span class="wm-logo-box">${w.logo ? `<img src="${wmLogoUrl(WM.id, w)}" alt="Logo hiện tại">` : ic("image")}</span>
            <div class="row" style="gap:6px;flex-wrap:wrap">
              <label class="btn sm" style="cursor:pointer">${ic("upload")}${w.logo ? "Đổi logo" : "Tải logo"}<input type="file" id="wm-file" accept="image/png,image/jpeg,image/webp" hidden></label>
              ${w.logo ? `<button class="btn sm ghost danger" type="button" data-action="wm-del-logo">${ic("trash")}${WM.delArmed ? "Bấm lần nữa để xoá" : "Xoá logo"}</button>` : ""}
            </div>
          </div>
          <span class="hint">PNG nền trong suốt là đẹp nhất (cả JPG, WebP). Gami tự cắt viền trong suốt thừa quanh logo.</span></div>
        <label class="row" style="cursor:pointer;gap:10px" ${w.logo ? "" : 'title="Tải logo lên trước"'}><span class="switch"><input type="checkbox" id="wm-on" ${d.on ? "checked" : ""} ${w.logo ? "" : "disabled"}><span></span></span><b style="font-weight:550">Gắn logo khi đăng</b></label>
        <div class="field"><label>Vị trí</label>
          <div class="wm-pos" role="radiogroup" aria-label="Vị trí logo">${Object.entries(WM_POS).map(([k, v]) => `<label title="${k === "mr" ? "Nút Thích / Bình luận của TikTok đè một phần" : ""}"><input type="radio" name="wm-pos" value="${k}" ${d.pos === k ? "checked" : ""}><span>${v}</span></label>`).join("")}</div>
          <span class="hint">Trên: dưới thanh tab của TikTok. Dưới: phía trên caption.</span></div>
        <div class="field"><label for="wm-opacity">Độ đậm <b class="tnum" id="wm-opacity-v" style="margin-left:auto">${d.opacity}%</b></label>
          <input type="range" class="wm-range" id="wm-opacity" min="10" max="100" step="5" value="${d.opacity}"></div>
        <div class="field"><label for="wm-size">Cỡ <span class="faint">· rộng theo % khung hình</span><b class="tnum" id="wm-size-v" style="margin-left:auto">${d.size}%</b></label>
          <input type="range" class="wm-range" id="wm-size" min="5" max="60" step="1" value="${d.size}"></div>
      </div>
    </div>
    <div class="modal-foot"><span class="small faint" id="wm-msg" style="margin-right:auto;align-self:center"></span>
      <button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="wm-save" id="wm-save">${ic("check")}Lưu</button></div>`;
  const guides = $("#wm-guides", box);
  guides.checked = !!WM.guides;
  $("#wm-guides-box", box).hidden = !WM.guides;
  guides.addEventListener("change", () => { WM.guides = guides.checked; $("#wm-guides-box", box).hidden = !guides.checked; });
  $("#wm-file", box).addEventListener("change", (e) => { const f = e.target.files?.[0]; if (f) wmUpload(f); });
  $("#wm-on", box).addEventListener("change", (e) => { WM.draft.on = e.target.checked; });
  box.querySelectorAll("input[name=wm-pos]").forEach((r) => r.addEventListener("change", () => { WM.draft.pos = r.value; wmPreviewSoon(); }));
  for (const key of ["opacity", "size"]) {
    const input = $(`#wm-${key}`, box);
    input.addEventListener("input", () => { WM.draft[key] = Number(input.value); $(`#wm-${key}-v`, box).textContent = `${input.value}%`; wmPreviewSoon(); });
  }
  if (WM.url) wmShow(WM.url);
  if (w.logo) wmPreviewSoon(0);
}

function wmShow(url) {
  const img = $("#wm-prev", modalBox);
  if (!img) return;
  img.src = url;
  img.hidden = false;
  $("#wm-empty", modalBox).hidden = true;
}

function wmPreviewSoon(ms = 250) {
  clearTimeout(WM.timer);
  WM.timer = setTimeout(wmPreview, ms);
}

async function wmPreview() {
  if (!modal.open || !WM.id || !WM.saved?.logo) return;
  const my = ++WM.seq, d = WM.draft;
  const q = new URLSearchParams({ pos: d.pos, opacity: d.opacity, size: d.size });
  try {
    const r = await fetch(`/api/accounts/${WM.id}/watermark/preview?${q}`);
    if (!r.ok) { let m = `${r.status}`; try { m = (await r.json()).detail; } catch {} throw new Error(m); }
    const blob = await r.blob();
    if (my !== WM.seq) return;      // đã chỉnh tiếp, ảnh này cũ rồi
    if (WM.url) URL.revokeObjectURL(WM.url);
    WM.url = URL.createObjectURL(blob);
    wmShow(WM.url);
  } catch (e) {
    if (my === WM.seq) $("#wm-msg", modalBox).textContent = `Không xem trước được: ${e.message}`;
  }
}

async function wmUpload(file) {
  const msg = $("#wm-msg", modalBox);
  msg.textContent = "Đang tải logo lên…";
  const fd = new FormData();
  fd.append("file", file);
  try {
    const r = await api(`/api/accounts/${WM.id}/watermark/logo`, { method: "POST", body: fd });
    const first = !WM.saved.logo;
    WM.saved = r.watermark;
    if (first) WM.draft.on = true;      // logo đầu tiên: bật sẵn, bấm Lưu mới có hiệu lực
    wmSync();
    wmRender();
    $("#wm-msg", modalBox).textContent = first ? "Đã tải logo — bấm Lưu để bật" : "Đã đổi logo";
  } catch (e) { msg.textContent = ""; fail(e); }
}

// cập nhật tài khoản trong S + vẽ lại chỗ đang hiện (thẻ tài khoản, trang Từ link)
function wmSync() {
  const a = acc(WM.id);
  if (!a) return;
  a.watermark = { ...WM.saved };
  const card = $(`[data-acc-card="${a.id}"]`);
  if (card) card.outerHTML = accCard(a);
  if (typeof lkRenderAccOpts === "function") { const b = $("#lk-acc-opts"); if (b) { delete b.dataset.sig; lkRenderAccOpts(); } }
}

function wmOpen(id) {
  const a = acc(id);
  if (!a) return;
  if (modal.open) closeModal(null);       // mở từ cửa sổ "Xem thử" của bài
  if (WM.url) URL.revokeObjectURL(WM.url);
  Object.assign(WM, { id, saved: wmOf(a), url: "", delArmed: null });
  WM.draft = { on: WM.saved.on, pos: WM.saved.pos, opacity: WM.saved.opacity, size: WM.saved.size };
  const mine = ++WM.opened;
  openModal("", { size: "wide" }).then(() => { if (WM.opened === mine) { WM.id = null; clearTimeout(WM.timer); } });
  wmRender();
}

async function wmSave() {
  const btn = $("#wm-save", modalBox);
  btn.disabled = true;
  try {
    const r = await api(`/api/accounts/${WM.id}/watermark`, { method: "PATCH", body: WM.draft });
    WM.saved = r.watermark;
    const a = acc(WM.id);
    wmSync();
    closeModal(true);
    toast(r.watermark.on ? `Đã lưu logo cho ${handle(a)} — gắn vào bài Từ link lúc đăng` : `Đã tắt logo watermark của ${handle(a)}`);
  } catch (e) { btn.disabled = false; fail(e); }
}

async function wmDeleteLogo() {
  if (!WM.delArmed) {       // bấm 2 lần để xoá (confirmBox sẽ thay mất cửa sổ đang mở)
    WM.delArmed = setTimeout(() => { WM.delArmed = null; if (modal.open && WM.id) wmRender(); }, 3000);
    return wmRender();
  }
  clearTimeout(WM.delArmed);
  WM.delArmed = null;
  try {
    const r = await api(`/api/accounts/${WM.id}/watermark/logo`, { method: "DELETE" });
    WM.saved = r.watermark;
    WM.draft.on = false;
    if (WM.url) URL.revokeObjectURL(WM.url);
    WM.url = "";
    wmSync();
    wmRender();
    $("#wm-msg", modalBox).textContent = "Đã xoá logo";
  } catch (e) { fail(e); }
}

function wmPostPreview(id) {
  const p = post(id), a = p && acc(p.account_id);
  if (!a) return;
  const w = wmOf(a);
  openModal(`<div class="modal-head"><div><h2>Bài #${p.id} khi đăng</h2><p>Logo của ${esc(handle(a))} · ${esc(wmDesc(w))}</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body"><div class="wm-frame" style="margin:0 auto"><div class="wm-empty" id="wm-empty">${ic("image")}<span>Đang tạo ảnh xem trước…</span></div>
      <img id="wm-prev" alt="Khung hình có logo" hidden></div></div>
    <div class="modal-foot"><button class="btn" data-action="wm-open" data-id="${a.id}">${ic("edit")}Chỉnh logo</button><button class="btn primary" data-action="modal-close">Đóng</button></div>`, { size: "sm" });
  const img = $("#wm-prev", modalBox);
  img.onload = () => { img.hidden = false; $("#wm-empty", modalBox).hidden = true; };
  img.onerror = () => { $("#wm-empty span", modalBox).textContent = "Không tạo được ảnh xem trước"; };
  img.src = `/api/accounts/${a.id}/watermark/preview?post_id=${p.id}&t=${Date.now()}`;
}

Object.assign(ACTIONS, {
  "wm-open": (el) => wmOpen(Number(el.dataset.id)),
  "wm-save": () => wmSave(),
  "wm-del-logo": () => wmDeleteLogo(),
  "wm-post-preview": (el) => wmPostPreview(Number(el.dataset.id)),
});
