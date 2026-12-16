/* Gami · giao diện quản lý đăng bài (vanilla JS, không build) */
"use strict";

// ============================================================ tiện ích
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ic = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const pad = (n) => String(n).padStart(2, "0");
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const fileName = (p) => String(p || "").split("/").pop();

const DOW = ["CN", "T2", "T3", "T4", "T5", "T6", "T7"];
const DOW_LONG = ["Chủ nhật", "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy"];
const CAPTION_MAX = 2200;

const parse = (iso) => (iso ? new Date(iso) : null);
const dayKey = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const toInput = (d) => `${dayKey(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
const startOfDay = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
const addMin = (d, m) => new Date(d.getTime() + m * 60000);
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const hm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const mondayOf = (d) => { const x = startOfDay(d); x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); return x; };

function dayLabel(d) {
  const diff = Math.round((startOfDay(d) - startOfDay(new Date())) / 864e5);
  if (diff === 0) return "Hôm nay";
  if (diff === 1) return "Ngày mai";
  if (diff === -1) return "Hôm qua";
  return `${DOW[d.getDay()]} ${pad(d.getDate())}/${pad(d.getMonth() + 1)}`;
}
const dayLc = (d) => { const l = dayLabel(d); return /^(Hôm|Ngày)/.test(l) ? l.toLowerCase() : l; };
const when = (iso) => { const d = parse(iso); return d ? `${hm(d)} · ${dayLabel(d)}` : ""; };
const fullWhen = (iso) => { const d = parse(iso); return d ? `${hm(d)}, ${DOW_LONG[d.getDay()]} ${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}` : "—"; };

function rel(iso) {
  const d = parse(iso);
  if (!d) return "";
  const s = Math.round((d - Date.now()) / 1000), a = Math.abs(s);
  let t;
  if (a < 45) return s >= 0 ? "sắp tới" : "vừa xong";
  if (a < 3600) t = `${Math.round(a / 60)} phút`;
  else if (a < 86400) { const h = Math.floor(a / 3600), m = Math.round((a % 3600) / 60); t = m && h < 6 ? `${h} giờ ${m} phút` : `${Math.round(a / 3600)} giờ`; }
  else t = `${Math.round(a / 86400)} ngày`;
  return s >= 0 ? `còn ${t}` : `${t} trước`;
}
function duration(sec) {
  sec = Math.max(0, Math.round(sec));
  return sec >= 60 ? `${Math.floor(sec / 60)}:${pad(sec % 60)}` : `0:${pad(sec)}`;
}
const mb = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);
const hashtags = (s) => String(s || "").match(/#[\p{L}\p{N}_]+/gu) || [];
const fmtCaption = (s) => esc(s).replace(/#[\p{L}\p{N}_]+/gu, (m) => `<span class="hashtag">${m}</span>`);
// TikTok không đăng bài quá S.state.max_hashtags hashtag (gami/hashtags.py); 0 = app không giới hạn. Chưa chọn kênh = TikTok
const tagLimit = (plat) => (!plat || (S.state?.tiktok_apps || []).includes(plat) ? S.state?.max_hashtags || 0 : 0);
const tagsOver = (text, plat) => { const n = hashtags(text).length, max = tagLimit(plat); return max && n > max ? n : 0; };
const tagsMsg = (n, plat) => `Caption có ${n} hashtag — TikTok chỉ nhận tối đa ${tagLimit(plat)}, bài sẽ không đăng được`;
// Ô mô tả có giới hạn ký tự (S.state.caption_limits ← gami/posters.py CAPTION_LIMITS: TikTok Lite 150). Poster tự cắt lúc
// đăng; giao diện báo trước kèm đoạn sẽ đăng (shortenCaption ở caption.js cắt y bản Python). null = vừa ô / app không giới hạn
const capLimit = (plat) => S.state?.caption_limits?.[plat] || 0;
function capFit(text, plat) {
  const max = capLimit(plat), full = capStrip(text || "").length;
  return max && full > max ? { max, full, short: shortenCaption(text, max) } : null;
}
const capCutMsg = (f, plat) => `${appName(plat)} chỉ nhận mô tả tối đa ${f.max} ký tự — mô tả này ${f.full} ký tự, lúc đăng sẽ tự cắt còn ${f.short.length}`;
// Cảnh báo + đoạn sẽ đăng; `use` = data-action của nút điền bản rút gọn vào ô caption (để sửa tiếp trước khi lưu)
const capCutBox = (f, plat, use) => `<div class="cap-cut">${ic("alert", "sm")}<div class="grow"><div>${esc(capCutMsg(f, plat))}:</div>
  <div class="cap-cut-text">${fmtCaption(f.short)}</div>${use ? `<button class="btn sm" type="button" data-action="${use}">${ic("edit", "sm")}Dùng bản rút gọn này</button>` : ""}</div></div>`;

// ============================================================ API
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.body && !(o.body instanceof FormData)) { o.headers = { "Content-Type": "application/json" }; o.body = JSON.stringify(o.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && location.hostname !== "127.0.0.1" && location.hostname !== "localhost") {
    location.href = `/login?next=${encodeURIComponent(location.pathname + location.search + location.hash)}`;   // phiên hết hạn (truy cập từ xa)
  }
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    throw new Error(msg);
  }
  return r.status === 204 ? null : r.json();
}

// ============================================================ trạng thái
const S = {
  state: null, accounts: [], posts: [], loaded: false,
  sel: new Set(), search: "",
  syncing: {}, syncResult: {}, screens: {}, controlling: {},
  drawerDirty: false, lastJSON: "",
};

const STATUS = {
  draft: { label: "Nháp", icon: "file" },
  scheduled: { label: "Đã lên lịch", icon: "clock" },
  running: { label: "Đang chạy", icon: "play" },
  verified: { label: "Đã đăng", icon: "check-circle" },
  posted: { label: "Đã đăng (chưa xác minh)", icon: "check" },
  drafted: { label: "Đã lưu nháp app", icon: "file" },
  unverified: { label: "Cần kiểm tra", icon: "alert" },
  failed: { label: "Lỗi", icon: "alert" },
  canceled: { label: "Đã huỷ", icon: "ban" },
};
const EDITABLE = new Set(["draft", "scheduled", "failed", "canceled"]);
const TABS = [
  { key: "all", label: "Tất cả", st: null },
  { key: "queue", label: "Hàng chờ", st: ["scheduled", "running"] },
  { key: "draft", label: "Nháp", st: ["draft"] },
  { key: "review", label: "Cần xử lý", st: ["unverified", "failed"], alert: true },
  { key: "done", label: "Đã xong", st: ["verified", "posted", "drafted"] },
  { key: "canceled", label: "Đã huỷ", st: ["canceled"] },
];
const VIS = {
  public: { label: "Công khai", icon: "globe" },
  friends: { label: "Bạn bè", icon: "friends" },
  private: { label: "Chỉ mình tôi", icon: "lock" },
};
const ACTION = { post: "Đăng bài", tiktok_draft: "Lưu nháp trong app" };
const APP_KEYS = ["tiktok", "lite", "studio", "facebook", "youtube"];
// Danh sách app lấy từ server (có cả app iPhone như ios_tiktok); APP_KEYS chỉ dùng khi chưa tải xong state.
const appKeys = () => (S.state?.apps ? Object.keys(S.state.apps) : APP_KEYS);
const isIOSApp = (k) => (S.state?.ios_apps || ["ios_tiktok"]).includes(k);
const isIOSDevice = (d) => /^iP(hone|ad|od)/.test(d?.model || "");
const APP_SHORT = { tiktok: "TT", lite: "L", studio: "S", facebook: "FB", youtube: "YT", ios_tiktok: "TT", tiktok_island: "TT", lite_island: "L", studio_island: "S", tiktok_xspace: "TT", lite_xspace: "L", studio_xspace: "S", tiktok_mod: "TT", youtube_web: "YT", instagram_web: "IG" };
// Tên quyền xem theo nền tảng: YouTube không có "Bạn bè", mức giữa là "Không công khai".
const visLabel = (k, plat) => (plat === "youtube" || plat === "youtube_web" ? { friends: "Không công khai", private: "Riêng tư" }[k] : "") || VIS[k]?.label || "";
const canDraft = (plat) => !plat || (S.state?.draft_apps || ["tiktok", "lite", "studio"]).includes(plat);
const canAiLabel = (plat) => !plat || (S.state?.ai_label_apps || ["tiktok", "lite", "studio"]).includes(plat);
// kênh chưa hỗ trợ nhãn AI: công tắc khoá ở tắt; bài đang bật (vd. bài sao chép từ TikTok) thì vẫn tắt được
const AI_SWITCH = (name, on, plat) => `<label class="row small muted" style="cursor:pointer;margin-top:14px" ${canAiLabel(plat) ? "" : `title="Chưa hỗ trợ nhãn AI trên ${esc(appName(plat))}${on ? " — tắt nhãn AI để đăng" : ""}"`}><span class="switch"><input type="checkbox" id="${name}" ${on ? "checked" : ""} ${canAiLabel(plat) || on ? "" : "disabled"}><span></span></span>Gắn nhãn “Nội dung do AI tạo”</label>`;

const appName = (k) => S.state?.apps?.[k]?.name || { tiktok: "TikTok", lite: "TikTok Lite", studio: "TikTok Studio", facebook: "Facebook", youtube: "YouTube", ios_tiktok: "TikTok (iPhone)", youtube_web: "YouTube (web)", instagram_web: "Instagram (web)" }[k] || k;
// acc: cả tài khoản đã xoá (bài cũ vẫn cần tên); liveAcc: chỉ tài khoản đang dùng (chọn để tạo / đăng bài)
const acc = (id) => S.accounts.find((a) => a.id === id) || S.goneAccounts?.find((a) => a.id === id);
const liveAcc = (id) => S.accounts.find((a) => a.id === id);
const post = (id) => S.posts.find((p) => p.id === id);
const handle = (a) => (!a ? "" : ["tiktok", "lite", "youtube", "ios_tiktok", "tiktok_island", "lite_island", "tiktok_xspace", "lite_xspace", "tiktok_mod", "youtube_web", "instagram_web"].includes(a.platform) ? `@${a.username}` : a.username);
// thiết bị "web": Chrome trên Mac cho kênh YouTube / Instagram đăng bằng trình duyệt (không phải điện thoại)
const isWebDev = (d) => !!d?.web || d?.serial === S.state?.web_serial;
const initials = (name) => {
  const w = String(name || "?").replace(/^@/, "").replace(/[._-]+/g, " ").trim().split(/\s+/);
  return (w.length > 1 ? w[0][0] + w[w.length - 1][0] : w[0].slice(0, 2)).toUpperCase();
};
const avatar = (a, cls = "") => (a ? `<span class="avatar a-${a.platform} ${cls}" title="${esc(appName(a.platform))}">${esc(initials(a.username))}</span>` : `<span class="avatar ${cls}" style="--app-c:var(--text-3)">?</span>`);
const appTag = (k) => `<span class="app-tag a-${k}"><span class="app-dot"></span>${esc(appName(k))}</span>`;
const statusPill = (p) => {
  let label = STATUS[p.status]?.label || p.status;
  if (p.status === "scheduled" && !p.scheduled_at) label = "Chờ chạy ngay";
  return `<span class="status s-${p.status}">${esc(label)}</span>`;
};
const deviceOf = (serial) => S.state?.devices?.find((d) => d.serial === serial);
const devName = (d) => (d ? d.name || d.model || d.serial : "");
const isToday = (iso) => iso && iso.slice(0, 10) === dayKey(new Date());

function thumb(p, cls = "") {
  const name = fileName(p.video_path);
  return `<span class="thumb ${cls}"><span class="ph">${ic("video", "sm")}</span><img loading="lazy" alt="" src="/api/thumb/${encodeURIComponent(name)}" onerror="this.remove()"></span>`;
}
const accChip = (a, sub = true) => (a
  ? `<span class="acc-chip">${avatar(a, "sm")}<span class="stack" style="gap:0;min-width:0"><b class="ellipsis">${esc(handle(a))}</b>${sub ? `<span class="app-tag a-${a.platform} small">${esc(appName(a.platform))}${a.deleted_at ? " · đã xoá" : ""}</span>` : ""}</span></span>`
  : `<span class="faint">Chưa chọn tài khoản</span>`);

// Thời điểm hiển thị chính của bài
function postTime(p) {
  if (p.status === "scheduled") return p.run_at;
  if (p.status === "running") return p.started_at;
  if (["verified", "posted", "drafted", "unverified", "failed"].includes(p.status)) return p.finished_at || p.started_at || p.updated_at;
  return p.updated_at;
}

// Lý do / ghi chú ngắn của bài
function postNote(p) {
  const st = S.state;
  if (p.status === "scheduled") {
    if (p.waiting) return { cls: "wait", text: `Đang chờ: ${p.waiting}` };
    if (!st?.worker_enabled && parse(p.run_at) <= new Date()) return { cls: "wait", text: "Bộ chạy lịch đang tắt" };
    if (p.last_error) return { cls: "warn", text: `Lần ${p.attempts} lỗi, sẽ thử lại ${rel(p.run_at)}` };
  }
  if (p.status === "running") return { cls: "wait", text: st?.progress?.[p.id]?.step || "Đang chạy trên máy…" };
  if (p.status === "unverified") return globalThis.webCheckNote?.(p) || { cls: "warn", text: p.result_detail || "Không xác nhận được bài đã lên — kiểm tra tay" };
  if (p.status === "failed") return { cls: "err", text: p.last_error || p.result_detail || "Lỗi" };
  return null;
}

// Video đã đẩy sẵn lên hub chưa (gami/app/hub_stage.py) — chỉ bài nháp / hẹn giờ của máy ở hub
function stageInfo(p) {
  if (!["draft", "scheduled"].includes(p.status) || !p.stage_status) return null;
  const d = p.stage_detail || "";
  if (p.stage_status === "ready") return { cls: "ok", icon: "check", text: "Sẵn trên hub", title: d };
  if (p.stage_status === "uploading") return { cls: "wait", icon: "upload", text: `Đang đẩy lên hub${(d.match(/ (\d+)%/) || [])[1] ? ` ${d.match(/ (\d+)%/)[1]}%` : "…"}`, title: d };
  return { cls: "warn", icon: "alert", text: "Chưa đẩy được lên hub", title: `${d}\nLúc chạy bài sẽ chuyển video như cũ.` };
}
const stageTag = (p, s = stageInfo(p)) => s ? `<span class="m-stage ${s.cls}" title="${esc(s.title)}">${ic(s.icon, "sm")}${s.text}</span>` : "";

// ============================================================ toast · modal · menu
// Dialog mở bằng showModal() nằm trên "top layer" và làm phần còn lại inert,
// nên toast/menu phải được gắn vào dialog đang mở trên cùng thì mới hiện và bấm được.
const topHost = () => ($("#modal").open ? $("#modal") : $("#drawer").open ? $("#drawer") : document.body);
function toast(msg, { type = "ok", action, onAction, ms = action ? 8000 : 4200 } = {}) {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.innerHTML = `${ic(type === "err" ? "alert" : type === "info" ? "info" : "check-circle")}<span>${esc(msg)}</span>${action ? `<button class="t-act">${esc(action)}</button>` : ""}`;
  const close = () => { el.classList.add("out"); setTimeout(() => el.remove(), 170); };
  if (action) el.querySelector(".t-act").onclick = () => { close(); onAction?.(); };
  const box = $("#toasts"), host = topHost();
  if (box.parentNode !== host) host.append(box);
  box.append(el);
  setTimeout(close, type === "err" ? 7000 : ms);
}
const fail = (e) => toast(e.message || String(e), { type: "err" });

const modal = $("#modal"), modalBox = $("#modal-box");
let modalResolve = null;
function openModal(html, { size = "", onMount } = {}) {
  return new Promise((resolve) => {
    modalResolve = resolve;
    modalBox.className = `modal ${size}`;
    modalBox.innerHTML = html;
    modal.showModal();
    onMount?.(modalBox);
    const f = modalBox.querySelector("[autofocus]") || modalBox.querySelector(".modal-foot .btn.primary, .modal-foot .btn.danger-solid");
    f?.focus();
  });
}
function closeModal(val) {
  if (!modal.open) return;
  modal.close();
  const r = modalResolve; modalResolve = null; r?.(val);
}
modal.addEventListener("cancel", (e) => { e.preventDefault(); closeModal(null); });
// dialog đóng → đưa toast về lớp phía dưới để không mất thông báo
for (const d of [modal, $("#drawer")]) d.addEventListener("close", () => { closeMenu(); topHost().append($("#toasts")); });
modal.addEventListener("click", (e) => { if (e.target === modal) closeModal(null); });

function confirmBox({ title, body = "", ok = "Đồng ý", danger = false, icon = "alert" }) {
  return openModal(`
    <div class="modal-head">
      <span class="modal-ic" ${danger ? "" : 'style="background:var(--s-scheduled-bg);color:var(--s-scheduled)"'}>${ic(icon)}</span>
      <div><h2>${esc(title)}</h2>${body ? `<p>${body}</p>` : ""}</div>
    </div>
    <div class="modal-foot">
      <button class="btn" data-action="modal-close">Thôi</button>
      <button class="btn ${danger ? "danger-solid" : "primary"}" data-action="modal-ok">${esc(ok)}</button>
    </div>`, { size: "sm" });
}

let menuEl = null;
function closeMenu() { menuEl?.remove(); menuEl = null; }
function openMenu(anchor, items) {
  closeMenu();
  menuEl = document.createElement("div");
  menuEl.className = "menu";
  menuEl.setAttribute("role", "menu");
  menuEl.innerHTML = items.map((it) => (it === "-" ? "<hr>" :
    `<button role="menuitem" class="${it.danger ? "danger" : ""}" data-action="${it.action}" data-id="${it.id ?? ""}" ${it.arg != null ? `data-arg="${esc(it.arg)}"` : ""}>${ic(it.icon)}${esc(it.label)}</button>`)).join("");
  topHost().append(menuEl);
  const r = anchor.getBoundingClientRect(), m = menuEl.getBoundingClientRect();
  let top = r.bottom + 6, left = r.right - m.width;
  if (top + m.height > innerHeight - 8) top = r.top - m.height - 6;
  menuEl.style.top = `${Math.max(8, top)}px`;
  menuEl.style.left = `${Math.max(8, left)}px`;
  menuEl.querySelector("button")?.focus();
}
addEventListener("scroll", closeMenu, true);
addEventListener("resize", closeMenu);

// ============================================================ router
function route() {
  const h = location.hash.replace(/^#\/?/, "");
  const [path, qs] = h.split("?");
  return { path: path || "", q: Object.fromEntries(new URLSearchParams(qs || "")) };
}
function go(path, q = {}, { replace = false } = {}) {
  const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v !== undefined && v !== null && v !== "")).toString();
  const h = `#/${path}${qs ? "?" + qs : ""}`;
  if (replace) history.replaceState(null, "", h); else location.hash = h;
  if (replace) onRoute();
}
function setQ(patch, opts) { const r = route(); go(r.path, { ...r.q, ...patch }, opts); }

let lastPath = null;
function onRoute() {
  const r = route();
  closeMenu();
  if (r.path !== lastPath) { S.sel.clear(); window.scrollTo(0, 0); stopScreenAuto(); }
  lastPath = r.path;
  renderNav();
  renderView(true);
  syncDrawer();
}
addEventListener("hashchange", onRoute);

// ============================================================ tải dữ liệu
async function load() {
  const [state, all, posts, proxies] = await Promise.all([api("/api/state"), api("/api/accounts?deleted=1"), api("/api/posts"), api("/api/proxies")]);
  const json = JSON.stringify([state.devices.map(({ last_seen, ...d }) => d), state.hubs, state.counts, state.waiting, state.progress, state.report, all, posts, proxies]);
  const changed = json !== S.lastJSON;
  const accounts = all.filter((a) => !a.deleted_at), goneAccounts = all.filter((a) => a.deleted_at);
  Object.assign(S, { state, accounts, goneAccounts, posts, proxies, loaded: true, lastJSON: json });
  for (const id of [...S.sel]) if (!post(id)) S.sel.delete(id);
  return changed;
}

function viewBusy() {
  const a = document.activeElement;
  const inView = a && $("#view").contains(a) && a.matches("input, textarea, select, [contenteditable]");
  return inView || route().path === "new" || dragging || modal.open || !!menuEl;
}

async function refresh({ force = false } = {}) {
  try {
    const changed = await load();
    renderNav();
    renderSide();
    globalThis.reportTick?.();
    if (force || (changed && !viewBusy())) renderView();
    else if (changed) pendingRender = true;
    const ae = document.activeElement;
    const typing = drawer.contains(ae) && ae.matches("input, textarea, select");
    if (drawer.open && !S.drawerDirty && !typing && drawerSig() !== drawerSigLast) renderDrawer();
    updateTicking();
  } catch (e) {
    $("#side-sync").textContent = "Mất kết nối server";
  }
}
let pendingRender = false;
document.addEventListener("focusout", () => setTimeout(() => { if (pendingRender && !viewBusy()) { pendingRender = false; renderView(); } }, 50));

let pollTimer = null;
function schedulePoll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => { if (!document.hidden) await refresh(); schedulePoll(); }, 5000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); schedulePoll(); } });

// đồng hồ: cập nhật "còn x phút", thời gian chạy… mỗi 15s mà không vẽ lại cả trang
function updateTicking() {
  $$("[data-rel]").forEach((el) => { el.textContent = rel(el.dataset.rel); });
  $$("[data-elapsed]").forEach((el) => { el.textContent = duration((Date.now() - parse(el.dataset.elapsed)) / 1000); });
}
setInterval(updateTicking, 1000);

// ============================================================ sidebar
function counts() {
  const c = S.state?.counts || {};
  const n = (...k) => k.reduce((s, x) => s + (c[x] || 0), 0);
  return { c, n, review: n("unverified", "failed"), queue: n("scheduled", "running"), drafts: n("draft"), total: Object.values(c).reduce((a, b) => a + b, 0) };
}
function renderNav() {
  const r = route(), k = counts();
  const items = [
    { path: "", label: "Tổng quan", icon: "home" },
    { path: "posts", label: "Bài đăng", icon: "list", count: k.review ? k.review : k.total || "", alert: k.review > 0 },
    { path: "calendar", label: "Lịch", icon: "calendar", count: k.queue || "" },
    { path: "new", label: "Tạo bài", icon: "plus", mobileOnly: true },
    { path: "link", label: "Từ link", icon: "link", count: globalThis.lkActiveCount?.() || "" },
    { path: "follow", label: "Theo dõi kênh", icon: "eye", ...globalThis.fwNav?.() },
    { path: "accounts", label: "Tài khoản", icon: "users", count: S.accounts.length || "" },
    { path: "devices", label: "Thiết bị", icon: "phone" },
    { path: "proxies", label: "Proxy", icon: "globe", count: S.proxies?.length || "" },
  ];
  $("#nav").innerHTML = items.map((it) => `
    <a href="#/${it.path}" class="${r.path === it.path ? "active" : ""} ${it.mobileOnly ? "mobile-only" : ""}" ${r.path === it.path ? 'aria-current="page"' : ""}>
      ${ic(it.icon)}<span>${it.label}</span>${it.count !== undefined && it.count !== "" ? `<span class="count ${it.alert ? "alert" : ""}" ${it.alert ? `title="${it.title || `${it.count} bài cần xử lý`}"` : ""}>${it.count}</span>` : ""}
    </a>`).join("");
}
function renderSide() {
  const devs = (S.state?.devices || []).filter((d) => !isWebDev(d));
  $("#side-devices").innerHTML = devs.length ? devs.map((d) => {
    const st = devState(d);
    return `<a class="side-dev" href="#/devices"><span class="dot ${st.dot}"></span><span style="min-width:0"><b class="ellipsis">${esc(devName(d))}</b><small>${esc(st.short)}</small></span></a>`;
  }).join("") : `<a class="side-dev" href="#/devices"><span class="dot off"></span><span><b>Chưa có thiết bị</b><small>Cắm máy qua USB</small></span></a>`;
  $("#side-sync").textContent = S.state?.worker_enabled === false ? "Bộ chạy lịch: TẮT" : "";
  const dark = document.documentElement.dataset.theme === "dark";
  $("#theme-btn").innerHTML = ic(dark ? "sun" : "moon");
}
function devState(d) {
  if (d.state !== "device") return { dot: "off", short: d.state === "unauthorized" ? "Chưa cho phép gỡ lỗi USB" : "Mất kết nối", long: d.state === "unauthorized" ? "Mở khoá máy và bấm Cho phép gỡ lỗi USB" : d.hub ? `Không thấy máy qua hub ${d.hub} — kiểm tra cáp USB ở máy ${d.hub} và kết nối tới hub` : "Không thấy máy qua adb — kiểm tra cáp USB" };
  if (d.busy) return { dot: "busy", short: `Đang ${d.busy}`, long: `Đang ${d.busy}` };
  return { dot: "ok", short: "Đã kết nối · rảnh", long: "Đã kết nối, sẵn sàng" };
}

// ============================================================ vẽ view
const VIEWS = {};
function renderView(first = false) {
  if (!S.loaded) { $("#view").innerHTML = skeleton(); return; }
  const r = route();
  const fn = VIEWS[r.path] || VIEWS[""];
  const keepFocus = document.activeElement?.id;
  fn(r.q, first);
  if (keepFocus && !first) document.getElementById(keepFocus)?.focus();
  renderBulk();
  updateTicking();
}
const skeleton = () => `<div class="page-head"><div class="skel" style="width:220px;height:30px"></div></div>
  <div class="kpis">${'<div class="card skel" style="height:104px"></div>'.repeat(4)}</div><div class="card skel" style="height:320px"></div>`;

function banners() {
  const st = S.state, out = [];
  if (st && !st.worker_enabled) out.push(`<div class="banner">${ic("pause")}<div><b>Bộ chạy lịch đang tắt</b><p>Server chạy với GAMI_NO_WORKER=1 — bài đến giờ sẽ không được đăng. Dùng để thử giao diện.</p></div></div>`);
  const offline = (st?.devices || []).filter((d) => d.state !== "device");
  if (st && (!st.devices.length || offline.length === st.devices.length)) out.push(`<div class="banner" style="background:var(--s-failed-bg);color:var(--s-failed)">${ic("phone")}<div><b>Không có thiết bị nào kết nối</b><p>Cắm điện thoại qua USB và bật gỡ lỗi USB. Bài đến giờ sẽ chờ tới khi máy kết nối lại.</p></div></div>`);
  return out.join("");
}
const emptyBox = (icon, title, text, btn = "") => `<div class="empty"><div class="empty-ic">${ic(icon, "lg")}</div><h3>${title}</h3><p>${text}</p>${btn}</div>`;

// ============================================================ TỔNG QUAN
VIEWS[""] = () => {
  const now = new Date(), h = now.getHours();
  const greet = h < 11 ? "Chào buổi sáng" : h < 14 ? "Chào buổi trưa" : h < 18 ? "Chào buổi chiều" : "Chào buổi tối";
  const k = counts();
  const postedToday = S.posts.filter((p) => ["verified", "posted"].includes(p.status) && p.action === "post" && isToday(p.finished_at)).length;
  const upcoming = S.posts.filter((p) => p.status === "scheduled").sort((a, b) => a.run_at.localeCompare(b.run_at));
  const in24 = upcoming.filter((p) => parse(p.run_at) - now < 864e5);
  const due = upcoming.filter((p) => parse(p.run_at) <= now).length;
  const review = S.posts.filter((p) => ["unverified", "failed"].includes(p.status));
  const running = S.posts.filter((p) => p.status === "running");
  const recent = S.posts.filter((p) => ["verified", "posted", "drafted"].includes(p.status)).sort((a, b) => (b.finished_at || "").localeCompare(a.finished_at || "")).slice(0, 5);

  if (!S.accounts.length) {
    $("#view").innerHTML = `${banners()}
      <div class="page-head"><div><h1>${greet} 👋</h1><p>Bắt đầu bằng việc kết nối điện thoại và đọc tài khoản trong app.</p></div></div>
      <div class="card">${emptyBox("phone", "Chưa có tài khoản nào", "Mở trang Thiết bị, bấm <b>Đồng bộ tài khoản</b> — Gami sẽ đọc các tài khoản đã đăng nhập trong TikTok, TikTok Lite và TikTok Studio trên máy.", `<a class="btn primary" href="#/devices">${ic("phone")}Tới trang Thiết bị</a>`)}</div>`;
    return;
  }

  const kpi = (cls, icon, label, val, sub, href) => `
    <a class="card kpi ${cls}" href="${href}"><span class="kpi-top"><span class="kpi-ic ${cls.split(" ")[0]}">${ic(icon)}</span>${label}</span><b>${val}</b><small>${sub}</small></a>`;
  const next = upcoming.find((p) => parse(p.run_at) > now);
  const sub = [
    running.length ? `<b>${running.length} bài đang chạy</b>` : "",
    due ? `${due} bài đến giờ đang chờ máy` : "",
    next ? `bài tiếp theo lúc <b>${hm(parse(next.run_at))}</b> ${dayLc(parse(next.run_at))}` : !due && !running.length ? "chưa có bài nào trong hàng chờ" : "",
  ].filter(Boolean).join(" · ");
  $("#view").innerHTML = `${banners()}
    <div class="page-head">
      <div><h1>${greet}</h1><p>${DOW_LONG[now.getDay()]}, ${now.getDate()} tháng ${now.getMonth() + 1} · ${sub}</p></div>
      <div class="spacer"></div>
      <div class="page-actions hide-m"><a class="btn" href="#/calendar">${ic("calendar")}Xem lịch</a><a class="btn primary" href="#/new">${ic("plus")}Tạo bài</a></div>
    </div>
    <div class="kpis">
      ${kpi("s-verified", "check-circle", "Đã đăng hôm nay", postedToday, `trên ${S.accounts.filter((a) => a.active).length} tài khoản đang bật`, "#/posts?tab=done")}
      ${kpi("s-scheduled", "clock", "Sắp đăng 24h", in24.length, due ? `${due} bài đã đến giờ, đang chờ chạy` : in24[0] ? `gần nhất <span data-rel="${in24[0].run_at}"></span>` : "không có bài nào", "#/posts?tab=queue")}
      ${kpi(`s-unverified ${k.review ? "alert" : ""}`, "alert", "Cần xử lý", k.review, k.review ? "bài cần bạn kiểm tra" : "mọi thứ ổn", "#/posts?tab=review")}
      ${kpi("s-draft", "file", "Bản nháp", k.drafts, k.drafts ? "chưa lên lịch" : "không có nháp", "#/posts?tab=draft")}
    </div>
    <div class="dash">
      <div>
        ${globalThis.reportCard?.() || ""}
        ${running.map(runningCard).join("")}
        ${review.length ? `<section class="card">
          <div class="card-head"><h2>Cần xử lý</h2><span class="pill warn">${review.length}</span><span class="spacer"></span><a class="more" href="#/posts?tab=review">Xem tất cả ${ic("right", "sm")}</a></div>
          <div class="list-plain">${review.slice(0, 4).map(reviewItem).join("")}</div>
        </section>` : ""}
        <section class="card">
          <div class="card-head"><h2>Sắp đăng</h2><span class="spacer"></span><a class="more" href="#/posts?tab=queue">Hàng chờ ${ic("right", "sm")}</a></div>
          ${upcoming.length ? `<div class="timeline">${timeline(upcoming.slice(0, 8))}</div>` : `<div class="empty compact"><p>Chưa có bài nào được lên lịch.</p><a class="btn sm" href="#/new">${ic("plus")}Tạo bài</a></div>`}
        </section>
      </div>
      <div>
        ${globalThis.krillinCard?.() || ""}
        <section class="card">
          <div class="card-head"><h2>Hạn mức hôm nay</h2><span class="spacer"></span><a class="more" href="#/accounts">Tài khoản ${ic("right", "sm")}</a></div>
          <div class="quota">${[...S.accounts].sort((a, b) => b.active - a.active).map(quotaRow).join("")}</div>
        </section>
        <section class="card">
          <div class="card-head"><h2>Vừa xong</h2></div>
          ${recent.length ? `<div class="list-plain">${recent.map((p) => `
            <div class="li click" tabindex="0" data-action="open-post" data-id="${p.id}">${thumb(p, "sm")}
              <div class="grow"><div class="ellipsis" style="font-weight:500">${p.caption ? esc(p.caption) : '<span class="faint">Không có caption</span>'}</div>
              <div class="small faint">${esc(handle(acc(p.account_id)))} · ${when(p.finished_at)}</div></div>${statusPill(p)}</div>`).join("")}</div>`
            : `<div class="empty compact"><p class="faint">Chưa có bài nào chạy xong.</p></div>`}
        </section>
      </div>
    </div>`;
};

function runningCard(p) {
  const pr = S.state?.progress?.[p.id], a = acc(p.account_id);
  return `<section class="card running" data-action="open-post" data-id="${p.id}" style="cursor:pointer">
    ${thumb(p)}
    <div class="grow">
      <div class="row"><span class="status s-running">Đang chạy</span><span class="small muted">${esc(handle(a))} · ${esc(appName(a?.platform))}</span><span class="spacer grow"></span><span class="small faint tnum">${pr?.started || p.started_at ? `<span data-elapsed="${pr?.started || p.started_at}"></span>` : ""}</span></div>
      <div class="ellipsis" style="font-weight:550;margin-top:6px">${p.caption ? esc(p.caption) : "Không có caption"}</div>
      <div class="bar indet brand" style="margin:10px 0 6px"><i></i></div>
      <div class="small muted ellipsis">${esc(pr?.step || "Đang chuẩn bị…")}</div>
    </div>
  </section>`;
}

function reviewItem(p) {
  const a = acc(p.account_id), n = postNote(p);
  const btns = p.status === "unverified"
    ? `<button class="btn sm" data-action="resolve" data-id="${p.id}" data-arg="1" title="Bài đã lên hồ sơ">${ic("check")}Đã lên</button><button class="btn sm ghost" data-action="resolve" data-id="${p.id}" data-arg="0" title="Bài không lên">Không lên</button>`
    : `<button class="btn sm" data-action="schedule" data-id="${p.id}">${ic("refresh")}Thử lại</button>`;
  return `<div class="li click" tabindex="0" data-action="open-post" data-id="${p.id}">${thumb(p, "sm")}
    <div class="grow"><div class="row" style="gap:8px">${statusPill(p)}<span class="small faint">${esc(handle(a))} · ${when(p.finished_at || p.updated_at)}</span></div>
    <div class="ellipsis" style="font-weight:500;margin-top:4px">${p.caption ? esc(p.caption) : '<span class="faint">Không có caption</span>'}</div>
    ${n ? `<div class="small ellipsis" style="color:var(--s-${p.status})">${esc(n.text)}</div>` : ""}</div>
    <div class="row">${btns}</div></div>`;
}

function timeline(list) {
  let out = "", last = "";
  for (const p of list) {
    const d = parse(p.run_at), k = dayKey(d), a = acc(p.account_id);
    if (k !== last) { out += `<div class="tl-day">${dayLabel(d)}${/\d/.test(dayLabel(d)) ? "" : ` · ${pad(d.getDate())}/${pad(d.getMonth() + 1)}`}</div>`; last = k; }
    const n = postNote(p);
    out += `<div class="tl-item" tabindex="0" data-action="open-post" data-id="${p.id}">
      <span class="tl-time">${p.scheduled_at ? hm(d) : "Ngay"}<small>${p.jitter_min ? `±${Math.abs(Math.round(p.jitter_min))}′` : ""}</small></span>
      ${thumb(p, "sm")}
      <div class="grow" style="min-width:0"><div class="ellipsis" style="font-weight:500">${p.caption ? esc(p.caption) : '<span class="faint">Không có caption</span>'}</div>
      <div class="small faint row tl-meta" style="gap:6px">${a ? `<span class="app-dot a-${a.platform}"></span>${esc(handle(a))}` : "—"} · ${ic(VIS[p.visibility].icon, "sm")} ${visLabel(p.visibility, a?.platform)}${p.action === "tiktok_draft" ? " · lưu nháp" : ""}${p.ai_label ? " · nhãn AI" : ""}</div>
      ${n ? `<div class="small" style="color:var(--s-running)">${esc(n.text)}</div>` : ""}</div>
      <span class="small faint nowrap tl-rel" data-rel="${p.run_at}"></span>
    </div>`;
  }
  return out;
}

function quotaRow(a) {
  const pct = a.daily_limit ? Math.min(100, (a.posted_today / a.daily_limit) * 100) : 100;
  const cls = !a.active ? "" : a.posted_today >= a.daily_limit ? "full" : pct >= 66 ? "warn" : "";
  return `<div class="quota-row" ${a.active ? "" : 'style="opacity:.55"'}>
    <span class="acc-chip">${avatar(a, "sm")}<span class="ellipsis"><b>${esc(handle(a))}</b> <span class="faint small">${esc(appName(a.platform))}</span></span></span>
    <span class="small tnum" style="text-align:right">${a.active ? `<b>${a.posted_today}</b><span class="faint">/${a.daily_limit} bài</span>` : '<span class="faint">đang tắt</span>'}</span>
    <div class="bar ${cls}"><i style="width:${a.active ? pct : 0}%"></i></div>
  </div>`;
}

// ============================================================ BÀI ĐĂNG
VIEWS.posts = (q) => {
  const tab = TABS.find((t) => t.key === q.tab) || TABS[0];
  // số trên tab theo bộ lọc app/tài khoản đang chọn
  const base = S.posts.filter((p) => (!q.app || p.platform === q.app) && (!q.account || String(p.account_id) === q.account));
  const tabCount = (t) => (t.st ? base.filter((p) => t.st.includes(p.status)).length : base.length);
  const accOpts = S.accounts.map((a) => `<option value="${a.id}" ${String(a.id) === q.account ? "selected" : ""}>${esc(handle(a))} · ${esc(appName(a.platform))}</option>`).join("");
  $("#view").innerHTML = `${banners()}
    <div class="page-head">
      <div><h1>Bài đăng</h1><p>Mọi bài đã tạo — nháp, hàng chờ và kết quả chạy trên máy.</p></div>
      <div class="spacer"></div>
      <div class="page-actions hide-m"><a class="btn primary" href="#/new">${ic("plus")}Tạo bài</a></div>
    </div>
    <div class="tabs" role="tablist">${TABS.map((t) => {
      const n = tabCount(t);
      return `<button role="tab" aria-selected="${t === tab}" class="${t === tab ? "on" : ""}" data-action="tab" data-arg="${t.key}">${t.label}${n ? `<span class="n ${t.alert && n ? "alert" : ""}">${n}</span>` : ""}</button>`;
    }).join("")}</div>
    <div class="toolbar">
      <label class="input-icon">${ic("search", "sm")}<input class="input sm" id="post-search" type="search" placeholder="Tìm caption, tên file…" value="${esc(S.search)}" aria-label="Tìm bài"><kbd>/</kbd></label>
      <div class="seg" role="group" aria-label="Lọc theo app">
        ${["", ...appKeys()].map((x) => `<button class="${(q.app || "") === x ? "on" : ""}" data-action="filter-app" data-arg="${x}">${x ? `<span class="app-dot a-${x}"></span>${esc(appName(x).replace("TikTok ", ""))}` : "Mọi app"}</button>`).join("")}
      </div>
      <select class="select sm" style="width:auto" data-action-change="filter-account" aria-label="Lọc theo tài khoản"><option value="">Mọi tài khoản</option>${accOpts}</select>
    </div>
    <div class="card plist" id="plist"></div>`;
  renderRows();
};

function filteredPosts() {
  const q = route().q, tab = TABS.find((t) => t.key === q.tab) || TABS[0];
  const s = S.search.trim().toLowerCase();
  let list = S.posts.filter((p) =>
    (!tab.st || tab.st.includes(p.status)) &&
    (!q.app || p.platform === q.app) &&
    (!q.account || String(p.account_id) === q.account) &&
    (!s || `${p.caption} ${p.video_name} ${p.username} #${p.id}`.toLowerCase().includes(s)));
  // đang chạy → cần xử lý → hàng chờ (sớm nhất trước) → nháp → còn lại (mới nhất trước)
  const rank = (p) => ({ running: 0, unverified: 1, failed: 1, scheduled: 2, draft: 3 }[p.status] ?? 4);
  list.sort((a, b) => rank(a) - rank(b) || (a.status === "scheduled"
    ? (a.run_at || "").localeCompare(b.run_at || "")
    : (postTime(b) || "").localeCompare(postTime(a) || "") || b.id - a.id));
  return list;
}

function renderRows() {
  const box = $("#plist");
  if (!box) return;
  const list = filteredPosts(), q = route().q;
  if (!list.length) {
    const filtered = S.search || q.app || q.account;
    box.innerHTML = filtered
      ? emptyBox("search", "Không có bài khớp bộ lọc", "Thử bỏ bớt bộ lọc hoặc đổi từ khoá.", `<button class="btn sm" data-action="clear-filters">Xoá bộ lọc</button>`)
      : emptyBox("video", q.tab === "review" ? "Không có bài nào cần xử lý" : "Chưa có bài nào ở đây", q.tab === "review" ? "Tuyệt — mọi bài đều chạy ổn." : "Tạo bài mới để bắt đầu: tải video, viết caption, chọn tài khoản và giờ đăng.", q.tab === "review" ? "" : `<a class="btn primary" href="#/new">${ic("plus")}Tạo bài</a>`);
    return;
  }
  const allSel = list.every((p) => S.sel.has(p.id)), someSel = list.some((p) => S.sel.has(p.id));
  box.innerHTML = `
    <div class="plist-head">
      <input type="checkbox" class="check" data-action="select-all" aria-label="Chọn tất cả" ${allSel ? "checked" : ""}>
      <span>Bài</span><span class="c-acc">Tài khoản</span><span>Trạng thái</span><span class="c-when">Thời gian</span><span></span>
    </div>
    ${list.map(postRow).join("")}`;
  const all = box.querySelector("[data-action=select-all]");
  if (all) all.indeterminate = someSel && !allSel;
}

function postRow(p) {
  const a = acc(p.account_id), n = postNote(p), t = postTime(p);
  const prim = primaryAction(p);
  const whenLabel = p.status === "scheduled" ? (p.scheduled_at ? "Lịch" : "Chạy ngay") : p.status === "running" ? "Bắt đầu" : ["draft", "canceled"].includes(p.status) ? "Sửa" : "Xong";
  return `<div class="prow ${S.sel.has(p.id) ? "sel" : ""}" tabindex="0" data-action="open-post" data-id="${p.id}">
    <input type="checkbox" class="check c-check" data-action="select" data-id="${p.id}" aria-label="Chọn bài #${p.id}" ${S.sel.has(p.id) ? "checked" : ""}>
    <div class="pmain">${thumb(p)}
      <div style="min-width:0">
        <div class="cap clamp2 ${p.caption ? "" : "none"}">${p.caption ? esc(p.caption) : "Không có caption"}</div>
        <div class="meta"><span>${ic(VIS[p.visibility]?.icon || "globe", "sm")}${visLabel(p.visibility, a?.platform)}</span>${p.action === "tiktok_draft" ? `<span>${ic("file", "sm")}Lưu nháp</span>` : ""}${p.ai_label ? `<span>Nhãn AI</span>` : ""}${stageTag(p)}<span class="faint">#${p.id}</span>${t ? `<span class="m-when">${ic("clock", "sm")}${whenLabel} ${hm(parse(t))} · ${dayLc(parse(t))}</span>` : ""}</div>
      </div>
    </div>
    <div class="c-acc">${accChip(a)}</div>
    <div class="c-status">${statusPill(p)}${n ? `<div class="note ${n.cls} clamp2" title="${esc(n.text)}">${esc(n.text)}</div>` : ""}</div>
    <div class="when">${t ? `<b>${hm(parse(t))}</b><small>${whenLabel} · ${dayLabel(parse(t))}</small>` : ""}</div>
    <div class="acts">${prim ? `<button class="btn sm" data-action="${prim.action}" data-id="${p.id}" ${prim.arg != null ? `data-arg="${prim.arg}"` : ""}>${ic(prim.icon)}${prim.label}</button>` : ""}
      <button class="btn sm ghost icon-only" data-action="menu" data-id="${p.id}" aria-label="Thao tác khác">${ic("more")}</button></div>
  </div>`;
}

function primaryAction(p) {
  switch (p.status) {
    case "draft": return { action: "schedule", label: "Lên lịch", icon: "clock" };
    case "scheduled": return p.scheduled_at ? { action: "schedule", label: "Đổi giờ", icon: "clock" } : null;
    case "failed": return { action: "schedule", label: "Thử lại", icon: "refresh" };
    case "unverified": return { action: "resolve", label: "Đã lên", icon: "check", arg: 1 };
    case "canceled": return { action: "restore", label: "Khôi phục", icon: "undo" };
    default: return null;
  }
}

function postMenu(p) {
  const id = p.id, it = [];
  it.push({ action: "open-post", id, icon: "edit", label: EDITABLE.has(p.status) ? "Xem & sửa" : "Xem chi tiết" });
  if (["draft", "failed", "canceled"].includes(p.status)) it.push({ action: "schedule", id, icon: "clock", label: "Lên lịch…" });
  if (p.status === "scheduled") it.push({ action: "schedule", id, icon: "clock", label: "Đổi giờ…" });
  if (EDITABLE.has(p.status) && !(p.status === "scheduled" && !p.scheduled_at)) it.push({ action: "run-now", id, icon: "zap", label: "Chạy ngay" });
  if (p.status === "scheduled") it.push({ action: "unschedule", id, icon: "undo", label: "Chuyển về nháp" });
  if (p.status === "unverified") { it.push({ action: "resolve", id, arg: 1, icon: "check", label: "Đánh dấu đã lên" }); it.push({ action: "resolve", id, arg: 0, icon: "x", label: "Đánh dấu không lên" }); }
  if (p.screenshot) it.push({ action: "shot", id, icon: "image", label: "Ảnh màn hình cuối" });
  it.push({ action: "duplicate", id, icon: "copy", label: "Nhân bản thành nháp" });
  if (["draft", "scheduled", "failed"].includes(p.status)) it.push({ action: "cancel", id, icon: "ban", label: "Huỷ bài" });
  if (p.status !== "running") { it.push("-"); it.push({ action: "delete", id, icon: "trash", label: "Xoá khỏi danh sách", danger: true }); }
  return it;
}

// ---------- chọn nhiều
function renderBulk() {
  const bar = $("#bulkbar");
  const ids = [...S.sel].filter((id) => post(id));
  if (route().path !== "posts" || !ids.length) { bar.classList.remove("show"); return; }
  const ps = ids.map(post);
  const can = (f) => ps.filter(f).length;
  const nSched = can((p) => EDITABLE.has(p.status));
  const nDraft = can((p) => ["scheduled", "canceled", "failed"].includes(p.status));
  const nCancel = can((p) => ["draft", "scheduled", "failed"].includes(p.status));
  const nDel = can((p) => p.status !== "running");
  bar.innerHTML = `<b>Đã chọn ${ids.length}</b>
    <button class="btn sm primary" data-action="bulk-edit" ${nSched ? "" : "disabled"}>${ic("edit")}<span>Sửa nhanh</span></button>
    <button class="btn sm" data-action="bulk-schedule" ${nSched ? "" : "disabled"}>${ic("clock")}<span>Lên lịch</span></button>
    <button class="btn sm" data-action="bulk-now" ${nSched ? "" : "disabled"}>${ic("zap")}<span>Chạy ngay</span></button>
    <button class="btn sm" data-action="bulk-draft" ${nDraft ? "" : "disabled"}>${ic("undo")}<span>Về nháp</span></button>
    <button class="btn sm" data-action="bulk-cancel" ${nCancel ? "" : "disabled"}>${ic("ban")}<span>Huỷ</span></button>
    <button class="btn sm danger" data-action="bulk-delete" ${nDel ? "" : "disabled"}>${ic("trash")}<span>Xoá</span></button>
    <span class="sep"></span>
    <button class="btn sm icon-only" data-action="bulk-clear" aria-label="Bỏ chọn">${ic("x")}</button>`;
  bar.classList.add("show");
}

// Sửa nhanh nhiều bài: chỉ đổi mục nào người dùng chọn, mục "Giữ nguyên" không đụng tới.
async function bulkEdit() {
  const ps = [...S.sel].map(post).filter((p) => p && EDITABLE.has(p.status));
  if (!ps.length) return;
  const seg = (name, opts) => `<div class="seg block" role="radiogroup">${opts.map(([v, l, i], k) => `<label><input type="radio" name="${name}" value="${v}" ${k ? "" : "checked"}>${i ? ic(i, "sm") : ""}${l}</label>`).join("")}</div>`;
  const keep = ["", "Giữ nguyên"];
  const accOpts = S.accounts.filter((x) => x.active).map((x) => `<option value="${x.id}">${esc(handle(x))} · ${esc(appName(x.platform))}</option>`).join("");
  let values = null;
  const res = await openModal(`
    <div class="modal-head"><div><h2>Sửa nhanh ${ps.length} bài</h2><p>Chỉ đổi mục bạn chọn; mục “Giữ nguyên” để như cũ.</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body">
      <div class="field"><label for="b-acc">Tài khoản</label><select class="select" id="b-acc"><option value="">Giữ nguyên</option>${accOpts}</select></div>
      <div class="field" style="margin-top:14px"><label>Hành động</label>${seg("b-action", [keep, ["post", "Đăng bài"], ["tiktok_draft", "Lưu nháp app"]])}</div>
      <div class="field" style="margin-top:14px"><label>Ai được xem</label>${seg("b-vis", [keep, ...Object.entries(VIS).map(([k, v]) => [k, v.label, v.icon])])}</div>
      <div class="field" style="margin-top:14px"><label>Nhãn “Nội dung do AI tạo”</label>${seg("b-ai", [keep, ["1", "Bật"], ["0", "Tắt"]])}</div>
      ${globalThis.soundBulkMount ? `<div class="field" style="margin-top:14px"><label>Âm thanh</label><div class="snd-panel" id="b-sound"></div></div>` : ""}
      <div class="field" style="margin-top:14px"><label>Khi nào</label>${seg("b-when", [["keep", "Giữ nguyên"], ["now", "Chạy ngay", "zap"], ["schedule", "Lên lịch", "clock"]])}</div>
      <div id="b-sched" class="grid2 hidden" style="margin-top:10px">
        <div class="field"><label for="b-at">Bài đầu tiên lúc</label><input class="input" type="datetime-local" id="b-at" value="${toInput(suggestTime())}" min="${toInput(new Date())}"></div>
        <div class="field"><label for="b-gap">Mỗi bài cách nhau (phút)</label><input class="input" type="number" id="b-gap" min="0" step="5" value="60"></div>
      </div>
      <div id="b-preview"></div>
    </div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok" id="b-ok">${ic("check")}Áp dụng</button></div>`,
  { onMount: (box) => {
    const sndAcc = () => acc(Number($("#b-acc", box).value));     // null: sound.js lấy kênh của các bài
    let readSnd = () => "keep";
    const read = () => ({
      sound: readSnd(),
      account_id: Number($("#b-acc", box).value) || null,
      action: $("input[name=b-action]:checked", box).value || null,
      visibility: $("input[name=b-vis]:checked", box).value || null,
      ai_label: { 1: true, 0: false }[$("input[name=b-ai]:checked", box).value] ?? null,
      when: $("input[name=b-when]:checked", box).value,
      at: $("#b-at", box).value, gap: Number($("#b-gap", box).value || 0),
    });
    const upd = () => {
      const v = read(), ok = $("#b-ok", box);
      $("#b-sched", box).classList.toggle("hidden", v.when !== "schedule");
      const changed = v.account_id || v.action || v.visibility || v.ai_label !== null || v.when !== "keep" || (v.sound !== "keep" && v.sound !== null);
      const noAcc = v.when !== "keep" && !v.account_id ? ps.filter((p) => !p.account_id).length : 0;
      const past = v.when === "schedule" && (!v.at || new Date(v.at) < addMin(new Date(), -1));
      const notes = [];
      if (noAcc) notes.push(["warn", `${noAcc} bài chưa có tài khoản sẽ bị bỏ qua — chọn Tài khoản để chạy cả các bài đó.`]);
      if (v.when === "now") notes.push(["warn", `Các bài sẽ chạy lần lượt trên máy ngay, bỏ qua giới hạn số bài/ngày và giãn cách${v.visibility === "public" || (!v.visibility && ps.some((p) => p.visibility === "public")) ? " — có bài đăng Công khai" : ""}.`]);
      if (past) notes.push(["warn", "Thời gian đã qua — chọn giờ trong tương lai."]);
      notes.push(...(globalThis.soundBulkNotes?.(v.sound, ps, v.account_id) || []));
      const platOf = (p) => acc(v.account_id || p.account_id)?.platform, cut = ps.filter((p) => capFit(p.caption, platOf(p)));
      if (cut.length) {         // kênh TikTok Lite: mô tả dài bị cắt lúc đăng — cho xem trước bài đầu tiên
        const f = capFit(cut[0].caption, platOf(cut[0]));
        notes.push(["warn", `${cut.length === ps.length && ps.length > 1 ? "Cả" : ""} ${cut.length} bài có mô tả dài quá ${f.max} ký tự — ${appName(platOf(cut[0]))} sẽ tự cắt lúc đăng. Bài #${cut[0].id} sẽ còn ${f.short.length} ký tự:`.trim(),
          `<div class="cap-cut-text">${fmtCaption(f.short)}</div>`]);
      }
      $("#b-preview", box).innerHTML = notes.map(([c, t, html = ""]) => `<div class="callout ${c}" style="margin-top:10px">${ic("alert")}<div class="grow">${esc(t)}${html}</div></div>`).join("");
      ok.disabled = !changed || past || noAcc === ps.length || v.sound === null;
      ok.innerHTML = `${ic(v.when === "now" ? "zap" : v.when === "schedule" ? "clock" : "check")}${v.when === "now" ? "Áp dụng & chạy ngay" : v.when === "schedule" ? "Áp dụng & lên lịch" : "Áp dụng"}`;
    };
    if ($("#b-sound", box)) {
      readSnd = globalThis.soundBulkMount($("#b-sound", box), sndAcc, upd, ps);
      $("#b-acc", box).addEventListener("change", () => $("#b-sound", box)._sndRender());
    }
    box.addEventListener("input", upd);
    box.addEventListener("change", upd);
    box.addEventListener("click", (e) => { if (e.target.closest("[data-action=modal-ok]")) values = read(); }, true);
    upd();
  } });
  if (!res || !values) return;
  const body = { ids: ps.map((p) => p.id), when: values.when, spacing_min: values.gap };
  for (const k of ["account_id", "action", "visibility", "ai_label"]) if (values[k] !== null) body[k] = values[k];
  if (values.sound !== "keep" && values.sound !== null) body.sound = values.sound;
  if (values.when === "schedule") body.scheduled_at = values.at;
  try {
    const r = await api("/api/posts/bulk", { method: "POST", body });
    const parts = [`Đã sửa ${r.updated.length} bài`];
    if (r.errors.length) parts.push(`${r.errors.length} bài lỗi`);
    toast(parts.join(" · "), { type: r.errors.length ? "info" : "ok" });
    for (const e of r.errors.slice(0, 3)) fail(new Error(`#${e.id}: ${e.error}`));
  } catch (e) { fail(e); return; }
  S.sel.clear();
  await refresh({ force: true });
}

async function bulkRun(filter, fn, verb) {
  const ps = [...S.sel].map(post).filter(Boolean);
  const ok = ps.filter(filter);
  let done = 0;
  for (const p of ok) { try { await fn(p); done++; } catch (e) { fail(new Error(`#${p.id}: ${e.message}`)); } }
  const skipped = ps.length - ok.length;
  toast(`${verb} ${done} bài${skipped ? ` · bỏ qua ${skipped} bài không phù hợp` : ""}`);
  S.sel.clear();
  await refresh({ force: true });
}

// ============================================================ DRAWER chi tiết bài
const drawer = $("#drawer"), drawerPanel = $("#drawer-panel");
let drawerId = null;
function syncDrawer() {
  const id = Number(route().q.post) || null;
  if (id && post(id)) {
    if (drawerId !== id) { drawerId = id; S.drawerDirty = false; renderDrawer(); }
    if (!drawer.open) drawer.showModal();
  } else if (drawer.open) { drawerId = null; drawer.close(); }
}
function openPost(id) { setQ({ post: id }); }
async function closeDrawer() {
  if (S.drawerDirty) {
    const ok = await confirmBox({ title: "Bỏ thay đổi chưa lưu?", body: "Caption hoặc cài đặt bạn vừa sửa sẽ mất.", ok: "Bỏ thay đổi", danger: true });
    if (!ok) return;
  }
  S.drawerDirty = false;
  const r = route(); delete r.q.post; go(r.path, r.q);
}
drawer.addEventListener("cancel", (e) => { e.preventDefault(); if (!modal.open) closeDrawer(); });
drawer.addEventListener("click", (e) => { if (e.target === drawer) closeDrawer(); });

let drawerSigLast = "";
const drawerSig = () => JSON.stringify([post(drawerId), S.state?.progress?.[drawerId]?.step, S.accounts.map((a) => [a.id, a.active])]);
function renderDrawer() {
  drawerSigLast = drawerSig();
  const p = post(drawerId);
  if (!p) { drawerPanel.innerHTML = emptyBox("info", "Không tìm thấy bài", "Bài có thể đã bị xoá."); return; }
  const a = acc(p.account_id), n = postNote(p), editable = EDITABLE.has(p.status), stg = stageInfo(p);
  const prog = S.state?.progress?.[p.id];
  const gid = p.video_path?.startsWith("gdrive:") ? p.video_path.slice(7) : "";
  let vm = {};
  try { vm = JSON.parse(p.video_meta || "{}"); } catch {}
  const playing = drawerPanel.querySelector("video");
  const keepTime = playing && Number(playing.dataset.id) === p.id ? playing.currentTime : 0;

  let callout = "";
  if (p.status === "unverified") callout = `<div class="callout warn">${ic("alert")}<div><b>${["pending", "running"].includes(p.web_check_status) ? "Máy chưa xác nhận được bài" : "Cần bạn kiểm tra trên máy"}</b><p>${esc(p.result_detail || "Đã bấm Đăng nhưng không xác nhận được bài trên hồ sơ.")}${p.last_error ? `<br><span class="small">${esc(p.last_error)}</span>` : ""}</p>
      <div class="row" style="margin-top:10px"><button class="btn sm" data-action="resolve" data-id="${p.id}" data-arg="1">${ic("check")}Bài đã lên</button><button class="btn sm ghost" data-action="resolve" data-id="${p.id}" data-arg="0">Không lên</button></div></div></div>`;
  else if (p.status === "failed") callout = `<div class="callout err">${ic("alert")}<div><b>Chạy lỗi${p.attempts > 1 ? ` sau ${p.attempts} lần thử` : ""}</b><p>${esc(p.last_error || p.result_detail || "Không rõ lỗi")}</p>${p.result_detail?.startsWith("Kiểm tra tay") ? `<p class="small">${esc(p.result_detail)}</p>` : `<p class="small">Lỗi xảy ra trước khi bấm Đăng nên chưa có bài nào lên. Có thể lên lịch lại.</p>`}</div></div>`;
  else if (p.status === "running") callout = `<div class="callout info">${ic("play")}<div><b>Đang chạy trên máy · <span data-elapsed="${prog?.started || p.started_at}"></span></b><p>${esc(prog?.step || "Đang chuẩn bị…")}</p><div class="bar indet brand" style="margin-top:10px"><i></i></div></div></div>`;
  else if (p.status === "scheduled" && n) callout = `<div class="callout ${n.cls === "warn" ? "warn" : "info"}">${ic(n.cls === "warn" ? "alert" : "clock")}<div><b>${esc(n.text)}</b>${p.last_error ? `<p class="small">${esc(p.last_error)}</p>` : ""}</div></div>`;
  else if (["verified", "posted", "drafted"].includes(p.status)) callout = `<div class="callout ok">${ic("check-circle")}<div><b>${esc(STATUS[p.status].label)}</b>${p.result_detail ? `<p>${esc(p.result_detail)}</p>` : ""}${p.video_url ? `<p><a class="link" href="${esc(p.video_url)}" target="_blank" rel="noopener noreferrer">${ic("external", "sm")}Mở video trên TikTok</a></p>` : ""}</div></div>`;

  const accOpts = S.accounts.map((x) => `<option value="${x.id}" ${x.id === p.account_id ? "selected" : ""} ${x.active ? "" : "disabled"}>${esc(handle(x))} · ${esc(appName(x.platform))}${x.active ? "" : " (đang tắt)"}</option>`).join("");
  const seg = (name, val, opts) => `<div class="seg block" role="radiogroup">${opts.map(([v, l, i]) => `<label><input type="radio" name="${name}" value="${v}" ${v === val ? "checked" : ""}>${i ? ic(i, "sm") : ""}${l}</label>`).join("")}</div>`;

  const edit = editable ? `
    <section class="section" id="d-form">
      <h3>Nội dung</h3>
      <div class="field cap-box"><textarea class="textarea" id="d-caption" rows="5" placeholder="Viết caption… #hashtag">${esc(p.caption)}</textarea><span class="counter" id="d-counter"></span></div>
      <div class="cap-warn" id="d-tags-warn" hidden></div>
      <div id="d-cap-cut" hidden></div>
      <div class="grid2" style="margin-top:14px">
        <div class="field"><label for="d-account">Tài khoản</label><select class="select" id="d-account"><option value="">— Chọn tài khoản —</option>${accOpts}</select></div>
        <div class="field"><label>Hành động</label>${seg("d-action", p.action, [["post", "Đăng bài"], ...(canDraft(a?.platform) || p.action === "tiktok_draft" ? [["tiktok_draft", "Lưu nháp app"]] : [])])}</div>
      </div>
      <div class="field" style="margin-top:14px"><label>Ai được xem</label>${seg("d-vis", p.visibility, Object.entries(VIS).map(([k, v]) => [k, visLabel(k, a?.platform), v.icon]))}</div>
      ${AI_SWITCH("d-ai", !!p.ai_label, a?.platform)}
      ${globalThis.soundField?.("d-sound", p.sound || "", a, { accFrom: "#d-account", dubbed: p.source === "krillin" }) || ""}
    </section>` : `
    <section class="section"><h3>Caption</h3><div class="cap-text">${p.caption ? fmtCaption(p.caption) : '<span class="faint">Không có caption</span>'}</div></section>`;

  const hist = [];
  hist.push({ cls: "ok", t: "Tạo bài", at: p.created_at });
  if (p.scheduled_at) hist.push({ cls: p.status === "scheduled" ? "next" : "ok", t: `Hẹn lúc ${hm(parse(p.scheduled_at))}`, sub: p.run_at && p.status === "scheduled" ? `chạy thực tế ${hm(parse(p.run_at))} (lệch ${p.jitter_min > 0 ? "+" : ""}${p.jitter_min} phút để tự nhiên hơn)` : "", at: p.scheduled_at });
  else if (p.status === "scheduled") hist.push({ cls: "next", t: "Chờ chạy ngay", sub: "bỏ qua giới hạn ngày & giãn cách", at: p.run_at });
  if (p.started_at) hist.push({ cls: p.status === "running" ? "now" : "ok", t: `Bắt đầu chạy${p.attempts > 1 ? ` (lần ${p.attempts})` : ""}`, at: p.started_at });
  if (p.finished_at) hist.push({ cls: ["failed", "unverified"].includes(p.status) ? "err" : "ok", t: STATUS[p.status]?.label || p.status, at: p.finished_at });
  hist.push(...(globalThis.webCheckHist?.(p) || []));
  if (p.status === "canceled") hist.push({ cls: "err", t: "Đã huỷ", at: p.updated_at });

  const foot = drawerFoot(p, editable);
  drawerPanel.innerHTML = `
    <div class="drawer-head">
      <div class="grow"><div class="row"><h2>Bài #${p.id}</h2>${statusPill(p)}</div></div>
      <button class="btn ghost icon-only sm" data-action="menu" data-id="${p.id}" aria-label="Thao tác khác">${ic("more")}</button>
      <button class="btn ghost icon-only sm" data-action="drawer-close" aria-label="Đóng (Esc)">${ic("x")}</button>
    </div>
    <div class="drawer-body">
      ${callout}
      ${globalThis.webCheckInfo?.(p) || ""}
      ${globalThis.krillinPostInfo?.(p) || ""}
      ${globalThis.xpPostInfo?.(p) || ""}
      <div class="media-row">
        ${gid ? `<a class="player drive" href="https://drive.google.com/file/d/${encodeURIComponent(gid)}/view${vm.resource_key ? `?resourcekey=${encodeURIComponent(vm.resource_key)}` : ""}" target="_blank" rel="noopener" title="Mở video trên Google Drive"><img alt="" src="${driveThumb({ id: gid, resource_key: vm.resource_key })}" onerror="this.remove()"><span class="drive-play">${ic("external", "sm")}Xem trên Drive</span></a>`
          : `<div class="player"><video data-id="${p.id}" src="/media/${encodeURIComponent(fileName(p.video_path))}" controls playsinline preload="metadata" muted loop></video></div>`}
        <div class="facts">
          <div class="fact"><span>Tài khoản</span><div>${accChip(a)}</div></div>
          ${a ? `<div class="fact"><span>Thiết bị</span><b>${esc(devName(deviceOf(a.device_serial)) || a.device_serial)}</b></div>` : ""}
          ${p.run_serial ? `<div class="fact"><span>Lần chạy gần nhất</span><b>${esc(devName(deviceOf(p.run_serial)) || p.run_serial)} · ${esc(appName(p.run_platform))}</b><span class="small faint">máy của kênh chưa kết nối, chạy bằng tài khoản cùng kênh</span></div>` : ""}
          <div class="fact"><span>${p.status === "scheduled" ? "Sẽ chạy" : p.finished_at ? "Hoàn tất" : "Cập nhật"}</span><b>${esc(fullWhen(p.status === "scheduled" ? p.run_at : p.finished_at || p.updated_at))}</b>${p.status === "scheduled" ? `<span class="small faint" data-rel="${p.run_at}"></span>` : ""}</div>
          <div class="fact"><span>Quyền xem · hành động</span><b>${visLabel(p.visibility, a?.platform)} · ${ACTION[p.action]}</b></div>
          ${globalThis.soundFact?.(p, a) || ""}
          <div class="fact"><span>File</span><b class="ellipsis small" title="${esc(p.video_name)}">${gid ? DRIVE_TAG : ""}${esc(p.video_name)}</b>${gid ? `<span class="small faint">${[vm.duration && duration(vm.duration), vm.size && mb(vm.size), vm.width && `${vm.width}×${vm.height}`, p.stage_status === "ready" ? "" : "tải về lúc chạy bài"].filter(Boolean).join(" · ")}</span>` : ""}</div>
          ${stg ? `<div class="fact"><span>Video trên hub</span><b class="m-stage ${stg.cls}">${ic(stg.icon, "sm")}${stg.text}</b>${stg.title ? `<span class="small faint pre">${esc(stg.title)}</span>` : ""}</div>` : ""}
        </div>
      </div>
      ${edit}
      ${p.screenshot ? `<section class="section"><h3>Màn hình cuối trên máy</h3><img class="shot" src="/${esc(p.screenshot)}" alt="Ảnh màn hình" data-action="shot" data-id="${p.id}"></section>` : ""}
      <section class="section"><h3>Lịch sử</h3><div class="history">${hist.map((h) => `<div class="hist ${h.cls}"><b>${esc(h.t)}</b><small>${esc(fullWhen(h.at))}${h.sub ? ` · ${esc(h.sub)}` : ""}</small></div>`).join("")}</div></section>
    </div>
    ${foot ? `<div class="drawer-foot">${foot}</div>` : ""}`;

  const v = drawerPanel.querySelector("video");
  if (keepTime && v) v.addEventListener("loadedmetadata", () => { v.currentTime = keepTime; }, { once: true });
  if (editable) bindDrawerForm(p);
}

function drawerFoot(p, editable) {
  const b = [];
  if (editable) b.push(`<button class="btn primary" data-action="drawer-save" data-id="${p.id}" id="d-save" disabled>${ic("check")}Lưu thay đổi</button>`);
  if (["draft", "failed", "canceled"].includes(p.status)) b.push(`<button class="btn" data-action="schedule" data-id="${p.id}">${ic("clock")}${p.status === "failed" ? "Lên lịch lại" : "Lên lịch"}</button>`);
  if (p.status === "scheduled" && p.scheduled_at) b.push(`<button class="btn" data-action="schedule" data-id="${p.id}">${ic("clock")}Đổi giờ</button>`);
  if (editable && !(p.status === "scheduled" && !p.scheduled_at)) b.push(`<button class="btn" data-action="run-now" data-id="${p.id}">${ic("zap")}Chạy ngay</button>`);
  if (p.status === "scheduled") b.push(`<button class="btn ghost" data-action="unschedule" data-id="${p.id}">Về nháp</button>`);
  if (p.status === "canceled") b.push(`<button class="btn" data-action="restore" data-id="${p.id}">${ic("undo")}Khôi phục</button>`);
  if (["verified", "posted", "drafted", "unverified"].includes(p.status)) b.push(`<button class="btn" data-action="duplicate" data-id="${p.id}">${ic("copy")}Nhân bản</button>`);
  return b.join("");
}

function bindDrawerForm(p) {
  const cap = $("#d-caption"), counter = $("#d-counter"), save = $("#d-save"), tagWarn = $("#d-tags-warn"), cut = $("#d-cap-cut");
  const val = () => ({
    caption: cap.value,
    account_id: Number($("#d-account").value) || null,
    action: $("input[name=d-action]:checked").value,
    visibility: $("input[name=d-vis]:checked").value,
    ai_label: $("#d-ai").checked,
    sound: $("#d-sound")?.value ?? (p.sound || ""),
  });
  const check = () => {
    const v = val();
    const plat = acc(v.account_id)?.platform, over = tagsOver(v.caption, plat), fit = capFit(v.caption, plat);
    counter.textContent = `${v.caption.length}/${capLimit(plat) || CAPTION_MAX}`;
    counter.classList.toggle("over", v.caption.length > CAPTION_MAX);
    counter.classList.toggle("cut", !!fit);
    tagWarn.hidden = !over;
    tagWarn.textContent = over ? `${tagsMsg(over, plat)}. Bớt ${over - tagLimit(plat)} hashtag rồi lưu.` : "";
    cut.hidden = !fit;      // TikTok Lite: báo trước mô tả bị cắt (vẫn lưu được — app tự cắt lúc đăng)
    cut.innerHTML = fit ? capCutBox(fit, plat, "d-cap-short") : "";
    S.drawerDirty = v.caption !== p.caption || v.account_id !== p.account_id || v.action !== p.action || v.visibility !== p.visibility || v.ai_label !== !!p.ai_label || v.sound !== (p.sound || "");
    save.disabled = !S.drawerDirty || v.caption.length > CAPTION_MAX || !!over || !!globalThis.soundIssue?.(v.sound, acc(v.account_id));
    save.classList.toggle("primary", S.drawerDirty);
    save.classList.toggle("ghost", !S.drawerDirty);
    save.innerHTML = `${ic("check")}${S.drawerDirty ? "Lưu thay đổi" : "Đã lưu"}`;
  };
  $("#d-form").addEventListener("input", check);
  $("#d-form").addEventListener("change", check);
  $("#d-account").addEventListener("change", () => globalThis.soundRefresh?.("d-sound", null, acc(Number($("#d-account").value))));
  cap.addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !save.disabled) save.click(); });
  check();
  save.innerHTML = `${ic("check")}Đã lưu`;
  drawerForm = val;
}
let drawerForm = null;

// ============================================================ hộp thoại lên lịch
function suggestTime(a, after = new Date()) {
  // giờ tròn kế tiếp, sau ít nhất 15 phút
  const d = addMin(after, 15);
  d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
  return d;
}

// Cảnh báo theo giới hạn tài khoản cho danh sách giờ dự kiến (bài hẹn giờ; worker sẽ tự dời chứ không bỏ)
function limitWarnings(a, times, excludeIds = []) {
  if (!a) return [];
  const w = [];
  const others = S.posts.filter((p) => p.account_id === a.id && !excludeIds.includes(p.id) && p.action === "post" &&
    ((p.status === "scheduled" && p.scheduled_at) || (["verified", "posted", "unverified"].includes(p.status) && p.finished_at)));
  const all = [...others.map((p) => ({ t: parse(p.status === "scheduled" ? p.run_at : p.finished_at), mine: false })), ...times.map((t) => ({ t, mine: true }))].sort((x, y) => x.t - y.t);
  const perDay = {};
  for (const x of all) { const k = dayKey(x.t); perDay[k] = (perDay[k] || 0) + 1; }
  const overDays = Object.entries(perDay).filter(([k, n]) => n > a.daily_limit && times.some((t) => dayKey(t) === k));
  for (const [k, n] of overDays) w.push(`${dayLabel(parse(k + "T12:00"))} sẽ có ${n} bài, vượt giới hạn ${a.daily_limit} bài/ngày — bài dư sẽ chờ sang ngày sau.`);
  let tight = 0;
  for (let i = 1; i < all.length; i++) if ((all[i].mine || all[i - 1].mine) && (all[i].t - all[i - 1].t) / 60000 < a.min_gap_min) tight++;
  if (tight) w.push(`${tight} bài cách bài khác dưới ${a.min_gap_min} phút — sẽ bị dời cho đủ giãn cách.`);
  if (!a.active) w.unshift("Tài khoản đang tắt — bài sẽ không chạy cho tới khi bật lại.");
  return w;
}

async function scheduleDialog(ids, { date } = {}) {
  const ps = ids.map(post).filter(Boolean);
  if (!ps.length) return;
  const multi = ps.length > 1;
  const first = ps[0];
  const needAcc = ps.some((p) => !p.account_id);
  const curAcc = () => acc(Number($("#s-acc")?.value) || first.account_id);
  const a0 = acc(first.account_id);
  let base = date ? (() => { const d = new Date(date + "T09:00"); return d < new Date() ? suggestTime() : d; })()
    : first.status === "scheduled" && first.scheduled_at && !multi ? parse(first.scheduled_at) : suggestTime(a0);
  const defGap = Math.max(a0?.min_gap_min || 60, 30);

  const chips = [
    ["+30 phút", () => addMin(new Date(), 30)], ["+1 giờ", () => addMin(new Date(), 60)], ["+3 giờ", () => addMin(new Date(), 180)],
    ["20:00 tối nay", () => { const d = new Date(); d.setHours(20, 0, 0, 0); return d; }],
    ["9:00 sáng mai", () => { const d = addDays(new Date(), 1); d.setHours(9, 0, 0, 0); return d; }],
    ["19:00 mai", () => { const d = addDays(new Date(), 1); d.setHours(19, 0, 0, 0); return d; }],
  ];
  const accOpts = S.accounts.filter((x) => x.active).map((x) => `<option value="${x.id}">${esc(handle(x))} · ${esc(appName(x.platform))}</option>`).join("");
  let values = null;
  const res = await openModal(`
    <div class="modal-head"><div><h2>${multi ? `Lên lịch ${ps.length} bài` : first.status === "scheduled" ? "Đổi giờ đăng" : "Lên lịch đăng"}</h2>
      <p>${multi ? "Các bài được xếp lần lượt, cách nhau theo khoảng bạn chọn." : esc(first.caption?.slice(0, 80) || "Không có caption")}</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body">
      <div class="seg block" role="radiogroup"><label><input type="radio" name="s-mode" value="schedule" checked>${ic("clock", "sm")}Hẹn giờ</label><label><input type="radio" name="s-mode" value="now">${ic("zap", "sm")}Chạy ngay</label></div>
      ${needAcc ? `<div class="field"><label for="s-acc">Tài khoản đăng</label><select class="select" id="s-acc">${accOpts}</select><span class="hint">${multi ? "Áp dụng cho các bài chưa chọn tài khoản." : "Bài này chưa chọn tài khoản."}</span></div>` : ""}
      <div id="s-when">
        <div class="field"><label for="s-at">${multi ? "Bài đầu tiên lúc" : "Thời gian"}</label><input class="input" type="datetime-local" id="s-at" value="${toInput(base)}" min="${toInput(new Date())}"></div>
        <div class="chips" style="margin-top:10px">${chips.map(([l], i) => `<button class="chip" type="button" data-chip="${i}">${l}</button>`).join("")}</div>
        ${multi ? `<div class="field" style="margin-top:14px"><label for="s-gap">Mỗi bài cách nhau (phút)</label><input class="input" type="number" id="s-gap" min="0" step="5" value="${defGap}"></div>` : ""}
      </div>
      <div id="s-preview"></div>
    </div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok" id="s-ok">${ic("clock")}Lên lịch</button></div>`,
  { onMount: (box) => {
    const upd = () => {
      const mode = $("input[name=s-mode]:checked", box).value;
      $("#s-when", box).classList.toggle("hidden", mode === "now");
      const a = curAcc();
      const at = new Date($("#s-at", box).value);
      const gap = Number($("#s-gap", box)?.value || 0);
      const ok = $("#s-ok", box);
      let html = "";
      if (mode === "now") {
        html = `<div class="callout warn">${ic("zap")}<div><b>${multi ? `${ps.length} bài sẽ chạy liên tiếp ngay` : "Bài sẽ chạy ngay trên máy"}</b><p>Bỏ qua giới hạn số bài/ngày và giãn cách của tài khoản.</p></div></div>`;
        ok.innerHTML = `${ic("zap")}Chạy ngay`;
        ok.disabled = false;
      } else if (isNaN(at)) {
        ok.disabled = true;
      } else {
        const times = ps.map((_, i) => addMin(at, gap * i));
        const past = at < addMin(new Date(), -1);
        const warn = past ? ["Thời gian đã qua — chọn giờ trong tương lai."] : limitWarnings(a, times, ids);
        const j = a?.jitter_min || 0;
        html = `${multi ? `<div class="plan">${times.slice(0, 6).map((t, i) => `<div class="plan-row"><span class="idx">${i + 1}</span><span class="ellipsis">${esc(ps[i].caption || ps[i].video_name)}</span><b class="tnum">${hm(t)} <span class="faint small">${dayLabel(t)}</span></b></div>`).join("")}${times.length > 6 ? `<div class="plan-row"><span></span><span class="faint">… và ${times.length - 6} bài nữa, tới ${hm(times.at(-1))} ${dayLc(times.at(-1))}</span><span></span></div>` : ""}</div>` :
          `<div class="callout info">${ic("clock")}<div><b>${fullWhen(toInput(at))}</b><p>${j ? `Chạy ngẫu nhiên trong khoảng ${hm(addMin(at, -j))}–${hm(addMin(at, j))} (±${j} phút) cho tự nhiên.` : "Chạy đúng giờ đã chọn."}</p></div></div>`}
          ${warn.map((x) => `<div class="callout warn" style="margin-top:10px">${ic("alert")}<div>${esc(x)}</div></div>`).join("")}`;
        ok.innerHTML = `${ic("clock")}Lên lịch${multi ? ` ${ps.length} bài` : ""}`;
        ok.disabled = past;
      }
      $("#s-preview", box).innerHTML = html;
    };
    box.addEventListener("input", upd);
    box.addEventListener("change", upd);
    box.addEventListener("click", (e) => {
      const c = e.target.closest("[data-chip]");
      if (c) { $("#s-at", box).value = toInput(chips[c.dataset.chip][1]()); upd(); }
      // đọc giá trị ngay khi bấm OK (chạy trước handler đóng modal)
      if (e.target.closest("[data-action=modal-ok]")) values = {
        mode: $("input[name=s-mode]:checked", box).value,
        at: $("#s-at", box).value, gap: Number($("#s-gap", box)?.value || 0),
        acc: Number($("#s-acc", box)?.value) || null,
      };
    }, true);
    upd();
  } });
  return res ? values : null;
}

// Mở dialog lên lịch rồi áp dụng cho các bài
async function doSchedule(ids, opts) {
  const values = await scheduleDialog(ids, opts);
  if (!values) return false;
  const ps = ids.map(post).filter(Boolean);
  let n = 0;
  for (const [i, p] of ps.entries()) {
    try {
      if (!p.account_id && values.acc) await api(`/api/posts/${p.id}`, { method: "PATCH", body: { account_id: values.acc } });
      const at = values.mode === "now" ? null : toInput(addMin(new Date(values.at), values.gap * i));
      await api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: at } });
      n++;
    } catch (e) { fail(new Error(`#${p.id}: ${e.message}`)); }
  }
  if (n) toast(values.mode === "now" ? `Đã đưa ${n} bài vào hàng chạy ngay` : n > 1 ? `Đã lên lịch ${n} bài từ ${hm(new Date(values.at))}` : `Đã lên lịch lúc ${hm(new Date(values.at))} ${dayLc(new Date(values.at))}`, { action: "Xem lịch", onAction: () => go("calendar", { week: dayKey(mondayOf(new Date(values.at || Date.now()))) }) });
  await refresh({ force: true });
  return n > 0;
}

// ============================================================ LỊCH
VIEWS.calendar = (q) => {
  const mon = q.week ? mondayOf(new Date(q.week + "T12:00")) : mondayOf(new Date());
  const days = [...Array(7)].map((_, i) => addDays(mon, i));
  const end = addDays(mon, 7);
  const todayK = dayKey(new Date());
  const evTime = (p) => parse(p.status === "scheduled" ? p.run_at : p.status === "running" ? p.started_at : p.finished_at);
  const events = S.posts.filter((p) => !["draft", "canceled"].includes(p.status)).map((p) => ({ p, t: evTime(p) })).filter((e) => e.t && e.t >= mon && e.t < end).sort((a, b) => a.t - b.t);
  const byDay = {};
  for (const e of events) (byDay[dayKey(e.t)] ||= []).push(e);
  const drafts = S.posts.filter((p) => ["draft", "failed"].includes(p.status));
  const fmtRange = `${mon.getDate()}/${mon.getMonth() + 1} – ${addDays(mon, 6).getDate()}/${addDays(mon, 6).getMonth() + 1}/${addDays(mon, 6).getFullYear()}`;
  const isThisWeek = dayKey(mon) === dayKey(mondayOf(new Date()));

  const ev = (p, t) => {
    const a = acc(p.account_id), drag = p.status === "scheduled" && p.scheduled_at;
    return `<div class="cal-ev a-${a?.platform || "tiktok"}" tabindex="0" data-action="open-post" data-id="${p.id}" ${drag ? `draggable="true" data-drag="${p.id}"` : ""} title="${esc(`${handle(a)} · ${appName(a?.platform)}\n${p.caption || p.video_name}`)}">
      <div style="min-width:0;flex:1"><div class="row" style="gap:6px"><b>${t ? hm(t) : ""}</b><span class="faint ellipsis small">${esc(handle(a))}</span></div>
      <div class="ev-cap">${p.caption ? esc(p.caption) : '<i class="faint">Không có caption</i>'}</div>
      ${p.status !== "scheduled" ? statusPill(p) : p.waiting ? `<div class="small" style="color:var(--s-running)">${esc(p.waiting)}</div>` : ""}</div></div>`;
  };

  $("#view").innerHTML = `${banners()}
    <div class="page-head">
      <div><h1>Lịch đăng</h1><p><span class="only-fine">Kéo thả bài để đổi ngày (giữ nguyên giờ). Kéo bản nháp vào một ngày để lên lịch.</span><span class="only-touch">Chạm vào bài để xem, đổi giờ hoặc lên lịch.</span></p></div>
      <div class="spacer"></div>
      <div class="page-actions">
        <button class="btn icon-only" data-action="week" data-arg="-1" aria-label="Tuần trước">${ic("left")}</button>
        <button class="btn" data-action="week" data-arg="0" ${isThisWeek ? "disabled" : ""}>Tuần này</button>
        <button class="btn icon-only" data-action="week" data-arg="1" aria-label="Tuần sau">${ic("right")}</button>
        <b class="tnum cal-range">${fmtRange}</b>
      </div>
    </div>
    <div class="legend" style="margin-bottom:12px">${appKeys().map((k) => appTag(k)).join("")}<span class="spacer grow"></span><span>${events.length} bài trong tuần</span></div>
    <div class="cal-wrap">
      <aside class="card tray">
        <div class="row"><h2>Chưa lên lịch</h2><span class="faint small">${drafts.length ? `${drafts.length} bài<span class="only-fine"> · kéo vào một ngày để hẹn giờ</span>` : "Không có bản nháp nào"}</span></div>
        <div class="cal-list">${drafts.map((p) => {
          const a = acc(p.account_id);
          return `<div class="cal-ev a-${a?.platform || "tiktok"}" tabindex="0" draggable="true" data-drag="${p.id}" data-action="open-post" data-id="${p.id}">
            ${thumb(p)}<div style="min-width:0;flex:1"><div class="faint small ellipsis">${a ? esc(handle(a)) : "Chưa chọn tài khoản"}</div><div class="ev-cap">${p.caption ? esc(p.caption) : '<i class="faint">Không có caption</i>'}</div>${p.status === "failed" ? statusPill(p) : ""}</div></div>`;
        }).join("")}</div>
        ${drafts.length ? "" : `<a class="btn sm block" href="#/new" style="margin-top:4px">${ic("plus")}Tạo bài</a>`}
      </aside>
      <div class="cal">${days.map((d) => {
        const k = dayKey(d), list = byDay[k] || [], past = k < todayK;
        return `<div class="cal-day ${k === todayK ? "today" : ""} ${past ? "past" : ""} ${list.length ? "" : "empty-day"}" data-day="${k}">
          <div class="cal-dh"><span>${DOW[d.getDay()]}</span><b>${d.getDate()}</b>${list.length ? `<span class="cal-n" title="${list.length} bài">${list.length}</span>` : ""}
            ${past ? "" : `<a class="btn ghost sm icon-only add" href="#/new?date=${k}" aria-label="Tạo bài ngày ${d.getDate()}">${ic("plus", "sm")}</a>`}</div>
          <div class="cal-list">${list.map((e) => ev(e.p, e.t)).join("")}</div>
        </div>`;
      }).join("")}</div>

    </div>`;
};

// kéo thả trên lịch
let dragging = null;
document.addEventListener("dragstart", (e) => {
  const el = e.target.closest?.("[data-drag]");
  if (!el) return;
  dragging = Number(el.dataset.drag);
  el.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", String(dragging));
});
document.addEventListener("dragend", (e) => { e.target.closest?.("[data-drag]")?.classList.remove("dragging"); $$(".cal-day.over").forEach((x) => x.classList.remove("over")); dragging = null; });
document.addEventListener("dragover", (e) => {
  const day = e.target.closest?.(".cal-day");
  if (!day || dragging == null || day.classList.contains("past")) return;
  e.preventDefault();
  $$(".cal-day.over").forEach((x) => x !== day && x.classList.remove("over"));
  day.classList.add("over");
});
document.addEventListener("dragleave", (e) => { const day = e.target.closest?.(".cal-day"); if (day && !day.contains(e.relatedTarget)) day.classList.remove("over"); });
document.addEventListener("drop", async (e) => {
  const day = e.target.closest?.(".cal-day");
  if (!day || dragging == null) return;
  e.preventDefault();
  day.classList.remove("over");
  const p = post(dragging); dragging = null;
  if (!p) return;
  const k = day.dataset.day;
  if (p.status === "scheduled" && p.scheduled_at) {
    const old = parse(p.scheduled_at), d = new Date(`${k}T${hm(old)}`);
    if (dayKey(old) === k) return;
    if (d < new Date()) return toast(`${hm(old)} ${dayLc(d)} đã qua — mở bài để chọn giờ khác`, { type: "err" });
    try {
      await api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: toInput(d) } });
      toast(`Đã dời sang ${hm(d)} ${dayLc(d)}`, { action: "Hoàn tác", onAction: async () => { await api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: toInput(old) } }); refresh({ force: true }); } });
      refresh({ force: true });
    } catch (err) { fail(err); }
  } else {
    doSchedule([p.id], { date: k });
  }
});

// ============================================================ TẠO BÀI
const C = { files: [], caption: "", perVideo: false, active: 0, account: null, visibility: "public", action: "post", aiLabel: false, sound: "", when: "schedule", at: "", gap: null, uploading: false };
let cid = 0;
// Video trong khung soạn: file chọn từ máy ({file, url}) hoặc video Google Drive ({drive: kết quả /api/drive/resolve})
// video lấy từ thư mục con: tên kèm thư mục con (nhiều thư mục con có file trùng tên)
const driveLabel = (d) => (d.dir ? `${d.dir}/${d.name}` : d.name);
const vName = (f) => (f.drive ? driveLabel(f.drive) : f.file.name);
const vSize = (f) => (f.drive ? f.drive.size || 0 : f.file.size);
const driveThumb = (d) => `/api/thumb/${encodeURIComponent(`gdrive:${d.id}`)}${d.resource_key ? `?rk=${encodeURIComponent(d.resource_key)}` : ""}`;
const DRIVE_TAG = `<span class="drive-tag">${ic("cloud", "sm")}Drive</span>`;

VIEWS.new = (q) => {
  if (q.account && liveAcc(Number(q.account))) C.account = Number(q.account);
  if (q.date) { const d = new Date(q.date + "T09:00"); C.when = "schedule"; C.at = toInput(d < new Date() ? suggestTime() : d); }
  if (q.account || q.date) history.replaceState(null, "", "#/new");
  if (C.account && !liveAcc(C.account)) C.account = null;
  if (!C.account) C.account = (S.accounts.find((a) => a.active) || {}).id || null;
  if (!C.at) C.at = toInput(suggestTime());

  const activeAccs = [...S.accounts].sort((a, b) => b.active - a.active);
  $("#view").innerHTML = `
    <div class="page-head"><div><h1>Tạo bài</h1><p>Tải video, viết caption, chọn tài khoản và thời gian. Có thể tạo nhiều bài một lúc.</p></div></div>
    <div class="composer">
      <div class="steps-col">
        <section class="card step" id="c-step-video">
          <div class="step-head"><span class="step-no">1</span><div class="grow"><h2>Video</h2><p>MP4, MOV hoặc M4V · khuyên dùng dọc 9:16 · từ máy hoặc Google Drive</p></div></div>
          <div id="c-files"></div>
          <input type="file" id="c-input" accept="video/mp4,video/quicktime,.mp4,.mov,.m4v" multiple hidden>
        </section>
        <section class="card step" id="c-step-cap">
          <div class="step-head"><span class="step-no">2</span><div class="grow"><h2>Caption</h2><p id="c-cap-sub">Hashtag viết liền sau dấu #, cách nhau bằng dấu cách.</p></div>
            <label class="row small muted" style="cursor:pointer" id="c-per-wrap"><span class="switch"><input type="checkbox" id="c-per" ${C.perVideo ? "checked" : ""}><span></span></span>Riêng từng video</label></div>
          <div class="cap-box"><textarea class="textarea" id="c-caption" rows="5" placeholder="Viết caption… ví dụ: Review nhanh tai nghe mới #review #congnghe"></textarea><span class="counter" id="c-counter"></span></div>
          <div id="c-tags" style="margin-top:10px"></div>
        </section>
        <section class="card step" id="c-step-acc">
          <div class="step-head"><span class="step-no">3</span><div class="grow"><h2>Đăng lên</h2><p>Tài khoản đang đăng nhập trong app trên máy</p></div><a class="link" href="#/accounts">Quản lý</a></div>
          ${activeAccs.length ? `<div class="acc-grid" role="radiogroup">${activeAccs.map((a) => {
            const full = a.posted_today >= a.daily_limit;
            return `<label class="acc-opt"><input type="radio" name="c-acc" value="${a.id}" ${a.id === C.account ? "checked" : ""} ${a.active ? "" : "disabled"}>
              ${avatar(a)}<span style="min-width:0"><b class="ellipsis">${esc(handle(a))}</b><small>${esc(appName(a.platform))}${a.label ? ` · ${esc(a.label)}` : ""}</small>
              <small class="${full && a.active ? "" : "faint"}" ${full && a.active ? 'style="color:var(--s-unverified)"' : ""}>${a.active ? `Hôm nay ${a.posted_today}/${a.daily_limit} bài` : "Đang tắt"}</small></span><span class="tick">${ic("check", "sm")}</span></label>`;
          }).join("")}</div>` : `<div class="callout warn">${ic("alert")}<div><b>Chưa có tài khoản</b><p>Vào <a class="link" href="#/devices">Thiết bị</a> và bấm Đồng bộ tài khoản. Vẫn có thể lưu nháp.</p></div></div>`}
          <div class="grid2" style="margin-top:16px">
            <div class="field"><label>Ai được xem</label><div class="seg block" role="radiogroup">${Object.entries(VIS).map(([k, v]) => `<label><input type="radio" name="c-vis" value="${k}" ${C.visibility === k ? "checked" : ""}>${ic(v.icon, "sm")}<span class="vis-t">${visLabel(k, composerAcc()?.platform)}</span></label>`).join("")}</div></div>
            <div class="field"><label>Trên máy sẽ</label><div class="seg block" role="radiogroup"><label><input type="radio" name="c-action" value="post" ${C.action === "post" ? "checked" : ""}>${ic("send", "sm")}Đăng bài</label><label ${canDraft(composerAcc()?.platform) ? "" : `title="${esc(appName(composerAcc()?.platform))} không có lưu nháp trong app"`}><input type="radio" name="c-action" value="tiktok_draft" ${C.action === "tiktok_draft" ? "checked" : ""} ${canDraft(composerAcc()?.platform) ? "" : "disabled"}>${ic("file", "sm")}Lưu nháp app</label></div></div>
          </div>
          ${AI_SWITCH("c-ai", C.aiLabel, composerAcc()?.platform)}
          ${globalThis.soundField?.("c-sound", C.sound, composerAcc(), { accFrom: "input[name=c-acc]:checked" }) || ""}
        </section>
        <section class="card step" id="c-step-when">
          <div class="step-head"><span class="step-no">4</span><div class="grow"><h2>Thời gian</h2><p>Bài hẹn giờ tuân theo giới hạn & giãn cách của tài khoản</p></div></div>
          <div class="seg block" role="radiogroup" style="margin-bottom:14px">
            <label><input type="radio" name="c-when" value="schedule" ${C.when === "schedule" ? "checked" : ""}>${ic("clock", "sm")}Hẹn giờ</label>
            <label><input type="radio" name="c-when" value="now" ${C.when === "now" ? "checked" : ""}>${ic("zap", "sm")}Chạy ngay</label>
            <label><input type="radio" name="c-when" value="draft" ${C.when === "draft" ? "checked" : ""}>${ic("file", "sm")}Lưu nháp</label>
          </div>
          <div id="c-when-body"></div>
        </section>
      </div>
      <div class="preview-col">
        <div class="phone" aria-hidden="true"><div class="phone-notch"></div><div class="phone-screen" id="c-phone"></div></div>
        <div class="card summary" id="c-summary"></div>
      </div>
    </div>`;
  $("#c-caption").value = C.perVideo && C.files[C.active] ? C.files[C.active].caption : C.caption;
  bindComposer();
  renderComposer();
};

function composerAcc() { return acc(C.account); }
function plannedTimes() {
  const base = new Date(C.at), gap = C.gap ?? Math.max(composerAcc()?.min_gap_min || 60, 30);
  return C.files.map((_, i) => addMin(base, gap * i));
}
function capOf(i) { return C.perVideo ? C.files[i]?.caption || "" : C.caption; }

// Vẽ lại toàn bộ khung soạn (danh sách video + phần giờ) rồi phần nhẹ
function renderComposer() {
  const box = $("#c-files");
  if (!box) return;
  box.innerHTML = C.files.length ? `
    <div class="vlist">${C.files.map((f, i) => `
      <div class="vitem ${C.perVideo && i === C.active ? "active" : ""}" data-vi="${i}">
        <span class="thumb" data-action="c-pick" data-arg="${i}" title="Xem trước">${f.drive ? `<span class="ph">${ic("video", "sm")}</span><img src="${driveThumb(f.drive)}" alt="" loading="lazy" onerror="this.remove()">` : `<video src="${f.url}#t=0.5" muted preload="metadata"></video>`}</span>
        <div style="min-width:0"><b class="ellipsis">${f.drive ? DRIVE_TAG : ""}${esc(vName(f))}</b>
          <div class="vmeta">${f.dur ? duration(f.dur) : f.drive ? "chưa rõ thời lượng" : "…"} · ${vSize(f) ? mb(vSize(f)) : "?"}${f.w ? ` · ${f.w}×${f.h}` : ""}${f.w && f.w > f.h ? ' · <span style="color:var(--s-unverified)">video ngang</span>' : ""}${f.bad ? ` · <span class="bad">${esc(f.bad)}</span>` : ""}</div>
          ${C.perVideo ? `<div class="small ${f.caption ? "muted" : "faint"} ellipsis vcap" style="margin-top:2px">${f.caption ? esc(f.caption) : "Chưa có caption — bấm để viết"}</div>` : ""}
          ${f.progress != null ? `<div class="bar brand" style="margin-top:6px"><i style="width:${f.progress}%"></i></div>` : ""}
        </div>
        <div class="row">${C.perVideo ? `<button class="btn sm ghost" data-action="c-pick" data-arg="${i}">${ic("edit")}Caption</button>` : ""}<button class="btn sm ghost icon-only" data-action="c-remove" data-arg="${i}" aria-label="Bỏ video ${esc(vName(f))}" ${C.uploading ? "disabled" : ""}>${ic("x")}</button></div>
      </div>`).join("")}</div>
    <div class="drop slim" data-action="c-browse" style="margin-top:10px" tabindex="0" role="button"><span class="drop-ic">${ic("plus")}</span><span>Thêm video</span></div>${DRIVE_ROW}`
    : `<div class="drop" data-action="c-browse" tabindex="0" role="button"><span class="drop-ic">${ic("upload", "lg")}</span><b>Kéo thả video vào đây</b><span class="small">hoặc bấm để chọn — được chọn nhiều video, mỗi video thành 1 bài</span></div>${DRIVE_ROW}`;
  $("#c-per-wrap").classList.toggle("hidden", C.files.length < 2);
  $("#c-cap-sub").textContent = C.perVideo && C.files.length ? `Đang viết cho video ${C.active + 1}/${C.files.length}: ${vName(C.files[C.active])}` : "Hashtag viết liền sau dấu #, cách nhau bằng dấu cách.";
  renderWhenInputs();
  renderComposerLight();
}

// Ô nhập giờ: chỉ dựng lại khi đổi chế độ / số video, để không mất focus khi đang gõ
function renderWhenInputs() {
  const wb = $("#c-when-body");
  const sig = `${C.when}|${C.files.length > 1}`;
  if (wb.dataset.sig === sig) {
    const at = $("#c-at");
    if (at && document.activeElement !== at && at.value !== C.at) at.value = C.at;
    return;
  }
  wb.dataset.sig = sig;
  if (C.when !== "schedule") { wb.innerHTML = `<div id="c-when-info"></div>`; return; }
  const gap = C.gap ?? Math.max(composerAcc()?.min_gap_min || 60, 30);
  wb.innerHTML = `
    <div class="grid2"><div class="field"><label for="c-at">${C.files.length > 1 ? "Bài đầu tiên lúc" : "Đăng lúc"}</label><input class="input" type="datetime-local" id="c-at" value="${esc(C.at)}" min="${toInput(new Date())}"></div>
    ${C.files.length > 1 ? `<div class="field"><label for="c-gap">Mỗi bài cách nhau</label><div class="row"><input class="input" type="number" id="c-gap" min="0" step="5" value="${gap}" style="width:110px"><span class="muted">phút</span></div></div>` : `<div class="field"><label>&nbsp;</label><span class="muted small" id="c-jitter" style="line-height:38px"></span></div>`}</div>
    <div class="chips" style="margin-top:10px">${QUICK.map(([l], i) => `<button class="chip" type="button" data-action="c-quick" data-arg="${i}">${l}</button>`).join("")}</div>
    <div id="c-when-info"></div>`;
}

// Phần nhẹ: xem trước, tóm tắt, cảnh báo, hashtag gợi ý — không đụng tới ô nhập
function renderComposerLight() {
  if (!$("#c-files")) return;
  const a = composerAcc(), n = Math.max(C.files.length, 1);
  const text = $("#c-caption").value, fit = capFit(text, a?.platform);
  $("#c-counter").textContent = `${text.length}/${capLimit(a?.platform) || CAPTION_MAX}`;
  $("#c-counter").classList.toggle("over", text.length > CAPTION_MAX);
  $("#c-counter").classList.toggle("cut", !!fit);
  const used = new Set(hashtags(text).map((t) => t.toLowerCase()));
  const freq = {};
  for (const p of S.posts) for (const t of new Set(hashtags(p.caption))) freq[t] = (freq[t] || 0) + 1;
  const max = tagLimit(a?.platform), over = tagsOver(text, a?.platform), full = max && hashtags(text).length >= max;
  const top = full ? [] : Object.entries(freq).sort((x, y) => y[1] - x[1]).map(([t]) => t).filter((t) => !used.has(t.toLowerCase())).slice(0, 10);
  $("#c-tags").innerHTML = (over ? `<div class="cap-warn">${esc(tagsMsg(over, a?.platform))}.</div>` : "") + (fit ? capCutBox(fit, a.platform, "c-cap-short") : "") + (top.length ? `<div class="tags"><span class="small faint" style="align-self:center">Hay dùng:</span>${top.map((t) => `<button class="tag" type="button" data-action="c-tag" data-arg="${esc(t)}">${esc(t)}</button>`).join("")}</div>` : "");
  if (C.perVideo) { const v = $(`[data-vi="${C.active}"] .vcap`); if (v) { const c = C.files[C.active]?.caption; v.textContent = c || "Chưa có caption — bấm để viết"; v.classList.toggle("faint", !c); } }

  const info = $("#c-when-info");
  if (C.when === "schedule") {
    const times = plannedTimes(), at = new Date(C.at), past = isNaN(at) || at < addMin(new Date(), -1);
    const warn = past ? ["Thời gian đã qua — chọn giờ trong tương lai."] : limitWarnings(a, times.length ? times : [at]);
    if ($("#c-jitter")) $("#c-jitter").textContent = a?.jitter_min ? `Chạy lệch ngẫu nhiên ±${a.jitter_min} phút` : "";
    info.innerHTML = `${C.files.length > 1 && !past ? `<div class="plan" style="margin-top:14px">${times.map((t, i) => `<div class="plan-row"><span class="idx">${i + 1}</span><span class="ellipsis">${esc(vName(C.files[i]))}</span><b class="tnum">${hm(t)} <span class="faint small">${dayLabel(t)}</span></b></div>`).join("")}</div>` : ""}
      ${warn.map((x) => `<div class="callout warn" style="margin-top:10px">${ic("alert")}<div>${esc(x)}</div></div>`).join("")}`;
  } else if (C.when === "now") {
    info.innerHTML = `<div class="callout warn">${ic("zap")}<div><b>${n > 1 ? `${n} bài sẽ chạy liên tiếp ngay khi tạo xong` : "Bài sẽ chạy trên máy ngay khi tạo xong"}</b><p>Bỏ qua giới hạn số bài/ngày và giãn cách.${a ? ` Máy: ${esc(devName(deviceOf(a.device_serial)))}.` : ""}</p></div></div>`;
  } else {
    info.innerHTML = `<div class="callout">${ic("file")}<div><b>Lưu thành nháp trong Gami</b><p>Chưa chạy gì trên máy. Lên lịch sau ở trang Bài đăng hoặc kéo vào Lịch.</p></div></div>`;
  }

  $("#c-step-video").classList.toggle("done", C.files.length > 0);
  $("#c-step-cap").classList.toggle("done", C.files.length > 0 && C.files.every((_, i) => capOf(i).trim()));
  $("#c-step-acc").classList.toggle("done", !!a);
  // Tên quyền xem và "Lưu nháp app" đổi theo nền tảng của tài khoản đang chọn
  $$("input[name=c-vis]").forEach((i) => { const t = i.parentElement.querySelector(".vis-t"); if (t) t.textContent = visLabel(i.value, a?.platform); });
  const dr = $("input[name=c-action][value=tiktok_draft]");
  if (dr) {
    const ok = canDraft(a?.platform);
    dr.disabled = !ok;
    dr.parentElement.title = ok ? "" : `${appName(a.platform)} không có lưu nháp trong app`;
    if (!ok && C.action === "tiktok_draft") C.action = "post";
    $(`input[name=c-action][value=${C.action}]`).checked = true;
  }
  const ai = $("#c-ai");
  if (ai) {
    const ok = canAiLabel(a?.platform);
    ai.disabled = !ok;
    ai.closest("label").title = ok ? "" : `Chưa hỗ trợ nhãn AI trên ${appName(a.platform)}`;
    if (!ok) C.aiLabel = false;
    ai.checked = C.aiLabel;
  }
  if (C.sndAcc !== a?.id) { C.sndAcc = a?.id; globalThis.soundRefresh?.("c-sound", C.sound, a); }   // đổi kênh: danh sách nhạc khác
  $("#c-step-when").classList.toggle("done", C.when !== "schedule" || !isNaN(new Date(C.at)));
  renderPhone();
  renderSummary();
}
const QUICK = [
  ["+30 phút", () => addMin(new Date(), 30)], ["+1 giờ", () => addMin(new Date(), 60)],
  ["12:00 trưa", () => { const d = new Date(); d.setHours(12, 0, 0, 0); return d < new Date() ? addDays(d, 1) : d; }],
  ["20:00 tối", () => { const d = new Date(); d.setHours(20, 0, 0, 0); return d < new Date() ? addDays(d, 1) : d; }],
  ["9:00 sáng mai", () => { const d = addDays(new Date(), 1); d.setHours(9, 0, 0, 0); return d; }],
];

function renderPhone() {
  const ph = $("#c-phone");
  if (!ph) return;
  const f = C.files[C.active] || C.files[0], a = composerAcc();
  const cur = ph.querySelector("[data-key]");
  if (f && cur && cur.dataset.key === String(f.id)) {
    // giữ video đang phát, chỉ đổi lớp chữ
  } else {
    // video Drive: chỉ có ảnh bìa (không tải video về Mac để xem trước)
    ph.innerHTML = !f ? `<div class="ph">${ic("video", "xl")}<span>Xem trước video</span></div>`
      : f.drive ? `<img data-key="${f.id}" src="${driveThumb(f.drive)}" alt="">`
      : `<video data-key="${f.id}" src="${f.url}" autoplay muted loop playsinline></video>`;
  }
  ph.querySelector(".phone-ui")?.remove();
  ph.querySelector(".phone-vis")?.remove();
  const raw = capOf(C.files.indexOf(f) === -1 ? 0 : C.files.indexOf(f)), cap = capFit(raw, a?.platform)?.short ?? raw;    // Lite: đoạn sẽ đăng
  ph.insertAdjacentHTML("beforeend", `
    <span class="phone-vis pill" style="background:rgba(0,0,0,.45);color:#fff">${ic(VIS[C.visibility].icon)}${visLabel(C.visibility, a?.platform)}</span>
    <div class="phone-side"><i></i><i></i><i></i></div>
    <div class="phone-ui"><b>${a ? esc(handle(a)) : "@tai_khoan"}</b><div class="pc">${cap ? fmtCaption(cap).replace(/class="hashtag"/g, 'style="font-weight:700"') : '<span style="opacity:.6">Caption sẽ hiện ở đây</span>'}</div></div>`);
}

function renderSummary() {
  const box = $("#c-summary");
  if (!box) return;
  const a = composerAcc(), n = C.files.length;
  const issues = [];
  if (!n) issues.push("Chọn ít nhất 1 video");
  if (C.files.some((f) => f.bad)) issues.push("Bỏ video không hợp lệ");
  if (C.when !== "draft" && !a) issues.push("Chọn tài khoản");
  if (C.files.some((_, i) => capOf(i).length > CAPTION_MAX)) issues.push(`Caption tối đa ${CAPTION_MAX} ký tự`);
  const tagN = C.files.map((_, i) => tagsOver(capOf(i), a?.platform)).find(Boolean);
  if (tagN) issues.push(tagsMsg(tagN, a?.platform));
  const sndIssue = globalThis.soundIssue?.(C.sound, a);
  if (sndIssue) issues.push(sndIssue);
  if (C.when === "schedule" && (isNaN(new Date(C.at)) || new Date(C.at) < addMin(new Date(), -1))) issues.push("Chọn giờ trong tương lai");
  const times = plannedTimes();
  const whenTxt = C.when === "now" ? "Ngay khi tạo xong" : C.when === "draft" ? "Lưu nháp, chưa hẹn" : n > 1 ? `${hm(times[0])} ${dayLc(times[0])} → ${hm(times.at(-1))} ${dayLc(times.at(-1))}` : isNaN(new Date(C.at)) ? "—" : `${hm(new Date(C.at))} ${dayLc(new Date(C.at))}`;
  const label = C.when === "now" ? `Chạy ngay${n > 1 ? ` ${n} bài` : ""}` : C.when === "draft" ? `Lưu ${n > 1 ? `${n} ` : ""}nháp` : `Lên lịch${n > 1 ? ` ${n} bài` : ""}`;
  const missingCap = C.files.filter((_, i) => !capOf(i).trim()).length;
  const cutN = a ? C.files.filter((_, i) => capFit(capOf(i), a.platform)).length : 0;
  box.innerHTML = `
    <div class="sum-row"><span>Video</span><span>${n ? `${n} video` : "—"}</span></div>
    <div class="sum-row"><span>Tài khoản</span><span>${a ? `${esc(handle(a))}` : "—"}</span></div>
    ${a ? `<div class="sum-row"><span>App · máy</span><span>${esc(appName(a.platform))} · ${esc(devName(deviceOf(a.device_serial)))}</span></div>` : ""}
    <div class="sum-row"><span>Quyền xem</span><span>${visLabel(C.visibility, a?.platform)}${C.action === "tiktok_draft" ? " · lưu nháp" : ""}${C.aiLabel ? " · nhãn AI" : ""}</span></div>
    ${globalThis.soundSummary && (C.sound || (S.state?.sound_apps || []).includes(a?.platform)) ? `<div class="sum-row"><span>Âm thanh</span><span class="ellipsis" title="${esc(soundSummary(C.sound, a))}">${esc(soundSummary(C.sound, a))}</span></div>` : ""}
    <div class="sum-row"><span>Thời gian</span><span>${whenTxt}</span></div>
    ${missingCap && n ? `<div class="small" style="color:var(--s-unverified)">${missingCap} video chưa có caption</div>` : ""}
    ${cutN ? `<div class="small" style="color:var(--s-unverified)">${n > 1 ? `${cutN} caption` : "Caption"} dài quá ${capLimit(a.platform)} ký tự — ${esc(appName(a.platform))} sẽ tự cắt lúc đăng</div>` : ""}
    <button class="btn primary lg block" data-action="c-submit" ${issues.length || C.uploading ? "disabled" : ""} style="margin-top:6px">${C.uploading ? `${ic("refresh", "spin")}${C.files.some((f) => f.file) ? "Đang tải lên…" : "Đang tạo bài…"}` : `${ic(C.when === "now" ? "zap" : C.when === "draft" ? "file" : "clock")}${label}`}</button>
    ${issues.length ? `<div class="small faint" style="text-align:center">${esc(issues[0])}</div>` : ""}
    ${n && !C.uploading ? `<button class="link small" data-action="c-reset" style="align-self:center">Làm lại từ đầu</button>` : ""}`;
}

function bindComposer() {
  const cap = $("#c-caption"), input = $("#c-input");
  cap.addEventListener("input", () => {
    if (C.perVideo && C.files[C.active]) C.files[C.active].caption = cap.value; else C.caption = cap.value;
    debounceComposer();
  });
  input.addEventListener("change", () => { addFiles([...input.files]); input.value = ""; });
}
const debounceComposer = debounce(() => { if (route().path === "new") renderComposerLight(); }, 150);

// Các listener cấp trang của khung soạn: gắn 1 lần (#view tồn tại suốt vòng đời trang)
(() => {
  const view = $("#view"), onNew = () => route().path === "new";
  view.addEventListener("change", (e) => {
    if (!onNew()) return;
    const t = e.target;
    if (t.name === "c-acc") { C.account = Number(t.value); if (!canDraft(composerAcc()?.platform)) C.action = "post"; }
    else if (t.name === "c-vis") C.visibility = t.value;
    else if (t.name === "c-action") C.action = t.value;
    else if (t.id === "c-ai") C.aiLabel = t.checked;
    else if (t.id === "c-sound") C.sound = t.value;
    else if (t.name === "c-when") C.when = t.value;
    else if (t.id === "c-per") {
      C.perVideo = t.checked;
      if (C.perVideo) C.files.forEach((f) => { if (!f.caption) f.caption = C.caption; });
      $("#c-caption").value = C.perVideo ? C.files[C.active]?.caption || "" : C.caption;
    } else return;
    renderComposer();
  });
  view.addEventListener("input", (e) => {
    if (!onNew()) return;
    if (e.target.id === "c-at") { C.at = e.target.value; debounceComposer(); }
    if (e.target.id === "c-gap") { C.gap = Math.max(0, Number(e.target.value) || 0); debounceComposer(); }
  });
  view.addEventListener("dragover", (e) => { if (onNew() && e.dataTransfer?.types?.includes("Files")) { e.preventDefault(); $(".drop")?.classList.add("over"); } });
  view.addEventListener("dragleave", (e) => { if (!view.contains(e.relatedTarget)) $(".drop")?.classList.remove("over"); });
  view.addEventListener("drop", (e) => {
    if (!onNew() || !e.dataTransfer?.files?.length) return;
    e.preventDefault();
    $(".drop")?.classList.remove("over");
    addFiles([...e.dataTransfer.files]);
  });
})();

const VIDEO_RE = /\.(mp4|mov|m4v)$/i;
function addFiles(files) {
  let skipped = 0;
  for (const file of files) {
    if (!VIDEO_RE.test(file.name)) { skipped++; continue; }
    const f = { id: ++cid, file, url: URL.createObjectURL(file), caption: C.perVideo ? C.caption : "", dur: 0, w: 0, h: 0 };
    C.files.push(f);
    const v = document.createElement("video");
    v.preload = "metadata"; v.muted = true; v.src = f.url;
    v.onloadedmetadata = () => {
      f.dur = v.duration; f.w = v.videoWidth; f.h = v.videoHeight;
      if (v.duration > 600) f.bad = "dài hơn 10 phút";
      if (route().path === "new") renderComposer();
    };
    v.onerror = () => { f.bad = "không đọc được video"; if (route().path === "new") renderComposer(); };
  }
  if (skipped) toast(`Bỏ qua ${skipped} file không phải video MP4/MOV/M4V`, { type: "err" });
  if (C.files.length && C.active >= C.files.length) C.active = 0;
  renderComposer();
}

function resetComposer() {
  C.files.forEach((f) => f.url && URL.revokeObjectURL(f.url));
  Object.assign(C, { files: [], caption: "", perVideo: false, active: 0, at: toInput(suggestTime()), gap: null, uploading: false, when: "schedule" });
  if ($("#c-caption")) $("#c-caption").value = "";
  if ($("#c-per")) $("#c-per").checked = false;
  if (route().path === "new") renderComposer();
}

// ---------- Google Drive ----------
const DRIVE_ROW = `<div class="drive-row"><button class="btn sm" type="button" data-action="c-drive">${ic("cloud")}Lấy từ Google Drive</button><span class="small faint">Video không lưu trên Mac, đến giờ đăng mới tải (máy ở hub thì hub tự tải)</span></div>`;

function addDriveFiles(list) {
  for (const d of list) {
    if (C.files.some((f) => f.drive?.id === d.id)) continue;
    const f = { id: ++cid, drive: d, caption: C.perVideo ? C.caption : "", dur: d.duration || 0, w: d.width || 0, h: d.height || 0 };
    if (d.duration > 600) f.bad = "dài hơn 10 phút";
    C.files.push(f);
  }
  if (C.files.length && C.active >= C.files.length) C.active = 0;
  renderComposer();
}

async function driveDialog() {
  let found = [];
  const picked = new Set();
  const have = new Set(C.files.filter((f) => f.drive).map((f) => f.drive.id));
  const a = composerAcc(), accFolder = a?.drive_folder || "";     // thư mục riêng của tài khoản (trang Tài khoản)
  const lastFolder = localStorage.getItem("gami-drive-folder") || "";
  const ok = await openModal(`
    <div class="modal-head"><span class="modal-ic" style="background:var(--s-scheduled-bg);color:var(--s-scheduled)">${ic("cloud")}</span>
      <div><h2>Lấy video từ Google Drive</h2><p id="g-mode">Đang xem cấu hình Drive…</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body">
      <div class="field"><label for="g-links">Link video hoặc link thư mục</label>
        <textarea class="textarea" id="g-links" rows="4" autofocus placeholder="https://drive.google.com/file/d/…/view&#10;Dán nhiều link được, mỗi dòng một link">${esc(accFolder)}</textarea>
        <span class="hint">Gami chỉ đọc tên, dung lượng, thời lượng và ảnh bìa, không tải video về Mac. Mỗi video thành 1 bài.${a && !accFolder ? ` ${esc(handle(a))} chưa có thư mục Drive riêng: đặt ở trang Tài khoản để lần sau mở sẵn.` : ""}</span></div>
      <div class="row" style="flex-wrap:wrap"><button class="btn" type="button" id="g-check">${ic("search")}Kiểm tra link</button>
        ${accFolder ? `<button class="chip" type="button" id="g-acc" title="${esc(accFolder)}">${ic("cloud", "sm")}Thư mục của ${esc(handle(a))}</button>` : ""}
        ${lastFolder && lastFolder !== accFolder ? `<button class="chip" type="button" id="g-last" title="${esc(lastFolder)}">${ic("refresh", "sm")}Thư mục lần trước</button>` : ""}
        <span class="small faint" id="g-busy"></span></div>
      <div id="g-result"></div>
    </div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok" id="g-ok" disabled>${ic("plus")}Thêm video</button></div>`,
  { onMount: (box) => {
    const okBtn = $("#g-ok", box), area = $("#g-links", box);
    const upd = () => { okBtn.disabled = !picked.size; okBtn.innerHTML = `${ic("plus")}Thêm ${picked.size || ""} video`; };
    api("/api/drive/status").then((s) => {
      $("#g-mode", box).innerHTML = (s.mode === "service_account"
        ? `Đọc bằng tài khoản dịch vụ <b>${esc(s.account)}</b>: file/thư mục đã chia sẻ cho email này, hoặc file công khai.`
        : "Dùng được file chia sẻ “Bất kỳ ai có đường liên kết”. Muốn dùng file riêng tư hoặc duyệt thư mục: cấu hình tài khoản dịch vụ (README).")
        + (s.error ? `<br><span style="color:var(--err)">${esc(s.error)}</span>` : "");
    }).catch(() => { $("#g-mode", box).textContent = "Không đọc được cấu hình Drive"; });
    const render = (r) => {
      const item = (d) => {
        const dup = have.has(d.id), long = d.duration > 600, used = d.posts > 0;
        return `<label class="g-item ${dup ? "dim" : ""}"><input type="checkbox" data-gid="${esc(d.id)}" ${picked.has(d.id) ? "checked" : ""} ${dup ? "disabled" : ""}>
          <span class="thumb"><span class="ph">${ic("video", "sm")}</span><img loading="lazy" alt="" src="${driveThumb(d)}" onerror="this.remove()"></span>
          <span style="min-width:0"><b class="ellipsis" title="${esc(driveLabel(d))}">${esc(driveLabel(d))}</b><span class="vmeta">${d.duration ? duration(d.duration) : "chưa rõ thời lượng"} · ${d.size ? mb(d.size) : "?"}${d.width ? ` · ${d.width}×${d.height}` : ""}${d.width > d.height ? ' · <span style="color:var(--s-unverified)">video ngang</span>' : ""}${long ? ' · <span class="bad">dài hơn 10 phút</span>' : ""}${used ? ` · <span style="color:var(--s-unverified)">đã có ${d.posts} bài</span>` : ""}${dup ? " · đã thêm" : ""}${d.folder ? ` · ${esc(d.folder)}` : ""}</span></span></label>`;
      };
      $("#g-result", box).innerHTML = `
        ${found.length > 1 ? `<div class="row small" style="justify-content:space-between"><span class="muted">${found.length} video${r.folders.length ? ` trong ${r.folders.map((f) => esc(f.name) + (f.dirs ? ` (${f.dirs} thư mục con)` : "")).join(", ")}` : ""}${found.some((d) => d.posts) ? ` · ${found.filter((d) => !d.posts).length} chưa có bài` : ""}</span><button class="link small" type="button" id="g-all">Chọn / bỏ chọn tất cả</button></div>` : ""}
        ${found.length ? `<div class="g-list">${found.map(item).join("")}</div>` : r.errors.length ? "" : `<div class="callout">${ic("info")}<div>Không có video MP4/MOV/M4V nào.</div></div>`}
        ${r.errors.map((e) => `<div class="callout warn" style="margin-top:8px">${ic("alert")}<div><b class="ellipsis small">${esc(e.link)}</b><p>${esc(e.error)}</p></div></div>`).join("")}`;
      upd();
    };
    const check = async () => {
      const links = area.value.trim();
      if (!links) { area.focus(); return; }
      const btn = $("#g-check", box);
      btn.disabled = true;
      $("#g-busy", box).textContent = "Đang đọc video trên Drive (cả thư mục con)…";
      try {
        const r = await api("/api/drive/resolve", { method: "POST", body: { links } });
        found = r.files;
        picked.clear();
        found.forEach((d) => { if (!have.has(d.id) && !(d.duration > 600) && !d.posts) picked.add(d.id); });   // video đã có bài: không chọn sẵn
        if (r.folders.length) localStorage.setItem("gami-drive-folder", links.split(/\s+/).find((l) => /folders\/|folderview/.test(l)) || lastFolder);
        render(r);
        $("#g-busy", box).textContent = "";
      } catch (e) { $("#g-busy", box).textContent = ""; $("#g-result", box).innerHTML = `<div class="callout err">${ic("alert")}<div>${esc(e.message)}</div></div>`; }
      btn.disabled = false;
    };
    $("#g-check", box).addEventListener("click", check);
    $("#g-last", box)?.addEventListener("click", () => { area.value = lastFolder; check(); });
    $("#g-acc", box)?.addEventListener("click", () => { area.value = accFolder; check(); });
    if (accFolder) check();
    area.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); check(); } });
    box.addEventListener("change", (e) => {
      const id = e.target.dataset?.gid;
      if (id) { if (e.target.checked) picked.add(id); else picked.delete(id); upd(); }
    });
    box.addEventListener("click", (e) => {
      if (e.target.id !== "g-all") return;
      const free = found.filter((d) => !have.has(d.id)).map((d) => d.id);
      const all = free.every((id) => picked.has(id));
      free.forEach((id) => (all ? picked.delete(id) : picked.add(id)));
      $$("input[data-gid]", box).forEach((i) => { if (!i.disabled) i.checked = picked.has(i.dataset.gid); });
      upd();
    });
  } });
  if (ok) addDriveFiles(found.filter((d) => picked.has(d.id)));
}

function uploadOne(f, fields) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("files", f.file, f.file.name);
    for (const [k, v] of Object.entries(fields)) if (v !== null && v !== undefined) fd.append(k, v);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/posts");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) { f.progress = Math.round((e.loaded / e.total) * 100); const bar = $(`[data-vi="${C.files.indexOf(f)}"] .bar i`); if (bar) bar.style.width = f.progress + "%"; } };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(JSON.parse(xhr.responseText));
      else { let m = xhr.statusText; try { m = JSON.parse(xhr.responseText).detail; } catch {} reject(new Error(m)); }
    };
    xhr.onerror = () => reject(new Error("Mất kết nối khi tải lên"));
    xhr.send(fd);
  });
}

async function submitComposer() {
  const a = composerAcc(), n = C.files.length;
  if (C.when === "now") {
    const ok = await confirmBox({ title: n > 1 ? `Chạy ngay ${n} bài?` : "Chạy ngay bài này?", body: `Gami sẽ mở ${esc(appName(a.platform))} trên ${esc(devName(deviceOf(a.device_serial)))} và ${C.action === "post" ? `đăng bài <b>${visLabel(C.visibility, a.platform).toLowerCase()}</b>` : "lưu nháp trong app"} cho <b>${esc(handle(a))}</b>, bỏ qua giới hạn ngày.`, ok: "Chạy ngay", icon: "zap" });
    if (!ok) return;
  }
  C.uploading = true;
  C.files.forEach((f) => { f.progress = 0; });
  renderComposer();
  const times = plannedTimes();
  const created = [];
  const failed = [];
  for (const [i, f] of C.files.entries()) {
    const fields = {
      caption: capOf(i), visibility: C.visibility, action: C.action, ai_label: C.aiLabel, sound: C.sound,
      account_id: a ? a.id : null, when: C.when,
      scheduled_at: C.when === "schedule" ? toInput(times[i]) : null, spacing_min: 0,
    };
    try {
      // video Drive: chỉ gửi mã file, Gami lưu tham chiếu (không tải video về Mac)
      const r = f.drive ? await api("/api/posts/drive", { method: "POST", body: { ...fields, files: [{ id: f.drive.id, resource_key: f.drive.resource_key || "", dir: f.drive.dir || "" }] } })
        : await uploadOne(f, fields);
      created.push(...r.created);
      f.done = true;
    } catch (e) { failed.push(f); f.progress = null; fail(new Error(`${vName(f)}: ${e.message}`)); }
  }
  C.uploading = false;
  if (created.length) {
    const tab = C.when === "draft" ? "draft" : "queue";
    toast(C.when === "draft" ? `Đã lưu ${created.length} nháp` : C.when === "now" ? `Đã đưa ${created.length} bài vào hàng chạy` : `Đã lên lịch ${created.length} bài`, { action: "Xem", onAction: () => go("posts", { tab }) });
    // giữ lại các video lỗi để thử lại
    C.files.filter((f) => f.done && f.url).forEach((f) => URL.revokeObjectURL(f.url));
    C.files = failed;
    C.active = 0;
    if (!failed.length) {
      Object.assign(C, { caption: "", perVideo: false, at: toInput(suggestTime()), gap: null });
      await refresh({ force: true });
      go("posts", { tab });
      return;
    }
  }
  await refresh();
  if (route().path === "new") renderComposer();
}
addEventListener("beforeunload", (e) => { if (C.files.length || C.uploading) { e.preventDefault(); e.returnValue = ""; } });

// ============================================================ TÀI KHOẢN
VIEWS.accounts = () => {
  const groups = {};
  // đang bật & còn trên máy lên trước
  const order = (a) => (a.active ? 0 : 2) + (a.on_device ? 0 : 1);
  for (const a of [...S.accounts].sort((x, y) => order(x) - order(y))) (groups[a.device_serial] ||= []).push(a);
  $("#view").innerHTML = `
    <div class="page-head">
      <div><h1>Tài khoản</h1><p>Mỗi tài khoản là 1 tài khoản đang đăng nhập trong app trên máy. Giới hạn chỉ áp dụng cho bài hẹn giờ.</p></div>
      <div class="spacer"></div><div class="page-actions">
        <div class="seg" role="group" aria-label="Kiểu xem">${[["cards", "grid", "Thẻ"], ["list", "list", "Danh sách"]].map(([v, i, l]) => `<button type="button" class="${accView() === v ? "on" : ""}" aria-pressed="${accView() === v}" data-action="acc-view" data-arg="${v}">${ic(i)}${l}</button>`).join("")}</div>
        ${globalThis.webAddButton?.() || ""}<a class="btn" href="#/devices">${ic("refresh")}Đồng bộ từ máy</a></div>
    </div>
    ${S.accounts.length ? Object.entries(groups).map(([serial, list]) => {
      const d = deviceOf(serial), st = d ? devState(d) : { dot: "off", short: "Không rõ" }, web = isWebDev(d);
      return `<section class="dev-group">
        <div class="dev-group-head">${ic(web ? "globe" : "phone")}<h2>${esc(devName(d) || serial)}</h2><span class="dot ${st.dot}"></span><span class="small faint">${esc(web ? "YouTube / Instagram đăng bằng Chrome trên máy Mac" : st.short)}</span></div>
        ${accView() === "list" ? `<div class="card acc-list">${list.map(accRow).join("")}</div>` : `<div class="acc-cards">${list.map(accCard).join("")}</div>`}
      </section>`;
    }).join("") : `<div class="card">${emptyBox("users", "Chưa có tài khoản", "Gami đọc tài khoản trực tiếp từ app trên điện thoại. Đăng nhập tài khoản trong TikTok / TikTok Lite / TikTok Studio, rồi đồng bộ.", `<a class="btn primary" href="#/devices">${ic("refresh")}Đồng bộ tài khoản</a>`)}</div>`}
    <div class="callout" style="margin-top:8px">${ic("info")}<div><b>Giới hạn hoạt động thế nào?</b><p><b>Bài/ngày</b>: số bài tối đa đăng trong một ngày. <b>Giãn cách</b>: khoảng tối thiểu giữa 2 bài. <b>Lệch giờ</b>: chạy sớm/muộn ngẫu nhiên quanh giờ hẹn cho tự nhiên. Bài “Chạy ngay” bỏ qua các giới hạn này.</p></div></div>`;
};

function accCard(a) {
  const pct = a.daily_limit ? Math.min(100, (a.posted_today / a.daily_limit) * 100) : 100;
  const num = (key, label, val, step, unit, hint) => `<div class="field"><label title="${esc(hint)}">${label}${unit ? ` <span class="faint">${unit}</span>` : ""}</label>
    <div class="num"><button type="button" data-action="acc-step" data-id="${a.id}" data-arg="${key}:-${step}" aria-label="Giảm">−</button><input type="number" min="0" step="${step}" value="${val}" data-acc="${a.id}" data-key="${key}" aria-label="${label}"><button type="button" data-action="acc-step" data-id="${a.id}" data-arg="${key}:${step}" aria-label="Tăng">+</button></div>
    </div>`;
  return `<article class="card acc-card ${a.active ? "" : "off"}" data-acc-card="${a.id}">
    <div class="acc-top">${avatar(a, "lg")}
      <div class="grow"><b class="ellipsis">${esc(handle(a))}</b>
        <input class="acc-label" value="${esc(a.label)}" placeholder="Thêm ghi chú (vd: kênh review)…" data-acc="${a.id}" data-key="label" aria-label="Ghi chú tài khoản">
      </div>
      <label class="switch" title="${a.active ? "Đang bật — bấm để tạm dừng" : "Đang tắt — bấm để bật"}"><input type="checkbox" data-acc="${a.id}" data-key="active" ${a.active ? "checked" : ""} aria-label="Bật tài khoản"><span></span></label>
    </div>
    <div class="row acc-badges" style="gap:8px;flex-wrap:wrap">${appTag(a.platform)}${a.on_device ? "" : `<span class="pill warn" title="Lần đồng bộ gần nhất không thấy tài khoản này trong app">${ic("alert")}Không thấy trên máy</span>`}${a.scheduled ? `<span class="pill info">${ic("clock")}${a.scheduled} bài chờ</span>` : ""}<span class="saved" id="saved-${a.id}">${ic("check", "sm")}Đã lưu</span></div>
    <div class="acc-today"><div class="row small" style="justify-content:space-between;margin-bottom:6px"><span class="muted">Hôm nay</span><span class="tnum"><b>${a.posted_today}</b><span class="faint">/${a.daily_limit} bài</span></span></div>
      <div class="bar ${a.posted_today >= a.daily_limit ? "full" : pct >= 66 ? "warn" : ""}"><i style="width:${pct}%"></i></div></div>
    <div class="acc-settings">
      ${num("daily_limit", "Bài/ngày", a.daily_limit, 1, "", "Số bài hẹn giờ tối đa mỗi ngày")}
      ${num("min_gap_min", "Giãn cách", a.min_gap_min, 15, "phút", "Khoảng tối thiểu giữa 2 bài")}
      ${num("jitter_min", "Lệch giờ", a.jitter_min, 5, "± phút", "Chạy sớm/muộn ngẫu nhiên quanh giờ hẹn")}
    </div>
    ${globalThis.xpCard?.(a) || ""}
    ${globalThis.accProxyField?.(a) || ""}
    ${globalThis.sndCard?.(a) || ""}
    ${canAiLabel(a.platform) || (S.state?.xpost_targets || []).includes(a.platform) ? `<div class="field"><label class="small" for="acc-tags-${a.id}">${ic("hash", "sm")}Hashtag kênh <span class="faint">· thêm vào caption bài “Từ link”${(S.state?.xpost_targets || []).includes(a.platform) ? " và bài sao chép từ TikTok" : ""}${tagLimit(a.platform) ? `, tối đa ${tagLimit(a.platform)}` : ""}</span></label><input class="input sm acc-tags" id="acc-tags-${a.id}" value="${esc(a.hashtags || "")}" placeholder="#review #douyin" data-acc="${a.id}" data-key="hashtags" autocomplete="off"></div>${globalThis.wmField?.(a) || ""}` : ""}
    <div class="field"><label class="small" for="acc-drive-${a.id}">${ic("cloud", "sm")}Thư mục Drive <span class="faint">· “Lấy từ Google Drive” mở sẵn thư mục này</span></label>
      <div class="row" style="gap:6px"><input class="input sm acc-drive" style="flex:1;min-width:0" id="acc-drive-${a.id}" value="${esc(a.drive_folder || "")}" placeholder="https://drive.google.com/drive/folders/…" data-acc="${a.id}" autocomplete="off"><button class="btn sm" type="button" data-action="acc-drive-pick" data-id="${a.id}">${ic("folder")}Chọn</button>${a.drive_folder ? `<a class="btn sm ghost icon-only" href="${esc(a.drive_folder)}" target="_blank" rel="noopener" title="Mở thư mục trên Drive" aria-label="Mở thư mục trên Drive">${ic("external")}</a>` : ""}</div>
      ${accDriveNote(a)}</div>
    <div class="field"><label class="small" for="acc-notes-${a.id}">${ic("edit", "sm")}Ghi chú <span class="faint">· chỉ để bạn đọc</span></label>
      <textarea class="textarea acc-notes" id="acc-notes-${a.id}" rows="${Math.min(10, Math.max(2, (a.notes || "").split("\n").length))}" data-acc="${a.id}" placeholder="Vd: user Douyin lấy video clone, link video chưa chuyển (mỗi dòng một link)…">${esc(a.notes || "")}</textarea>
      <div id="acc-note-links-${a.id}">${accNoteLinks(a)}</div></div>
    <div class="row" style="gap:6px;flex-wrap:wrap"><a class="btn sm" href="#/new?account=${a.id}">${ic("plus")}Tạo bài</a><a class="btn sm ghost" href="#/posts?account=${a.id}">Xem bài</a>${globalThis.zvButton?.(a) || ""}<button class="btn sm ghost danger" type="button" data-action="acc-delete" data-id="${a.id}" style="margin-left:auto" title="Xoá tài khoản khỏi Gami">${ic("trash")}Xoá</button></div>
  </article>`;
}

// kiểu xem trang Tài khoản: thẻ (mặc định) hoặc danh sách ngang, nhớ trong trình duyệt
const accView = () => (localStorage.getItem("gami-acc-view") === "list" ? "list" : "cards");
const accOpen = new Set();      // hàng đang mở đủ cài đặt (kiểu danh sách)

// mỗi tài khoản một hàng ngang; bấm vào hàng để mở đủ cài đặt (chính là thẻ ở kiểu xem thẻ)
function accRow(a) {
  const open = accOpen.has(a.id), note = (a.notes || "").trim();
  return `<div class="acc-row ${a.active ? "" : "off"} ${open ? "open" : ""}" data-acc-row="${a.id}">
    <div class="acc-row-main" data-action="acc-expand" data-id="${a.id}">
      ${avatar(a)}
      <div class="acc-row-name"><b class="ellipsis">${esc(handle(a))}</b><span class="small faint ellipsis">${esc(a.label || appName(a.platform))}</span></div>
      <div class="acc-row-tags">${appTag(a.platform)}${a.active ? "" : `<span class="pill">${ic("pause")}Tạm dừng</span>`}${a.on_device ? "" : `<span class="pill warn" title="Lần đồng bộ gần nhất không thấy tài khoản này trong app">${ic("alert")}Không thấy trên máy</span>`}${a.scheduled ? `<span class="pill info">${ic("clock")}${a.scheduled} chờ</span>` : ""}</div>
      <span class="acc-row-today small tnum" title="Bài hôm nay / giới hạn mỗi ngày"><b class="${a.posted_today >= a.daily_limit ? "bad" : ""}">${a.posted_today}</b><span class="faint">/${a.daily_limit} bài</span></span>
      <div class="acc-row-note small clamp2" id="acc-row-note-${a.id}" title="${esc(note)}">${note ? linkify(note) : `<span class="faint">Chưa có ghi chú</span>`}</div>
      <div class="acc-row-act"><span class="saved" data-saved-row="${a.id}" title="Đã lưu">${ic("check", "sm")}</span><a class="btn sm ghost icon-only" href="#/new?account=${a.id}" title="Tạo bài cho kênh này" aria-label="Tạo bài">${ic("plus")}</a>
        <button class="btn sm ghost icon-only acc-chev" type="button" aria-expanded="${open}" aria-label="${open ? "Thu gọn" : "Mở cài đặt"}">${ic("right")}</button></div>
    </div>
    ${open ? `<div class="acc-row-detail">${accCard(a)}</div>` : ""}
  </div>`;
}
function toggleAccRow(id) {
  if (accOpen.has(id)) accOpen.delete(id); else accOpen.add(id);
  const row = $(`[data-acc-row="${id}"]`), a = acc(id);
  if (row && a) row.outerHTML = accRow(a);
}

// link trong ghi chú bấm mở được
const linkify = (text) => esc(text).replace(/https?:\/\/[^\s<]+/g, (u) => `<a href="${u}" target="_blank" rel="noopener">${u}</a>`);
const noteLinks = (text) => [...new Set(String(text || "").match(/https?:\/\/[^\s"'<>]*douyin\.com[^\s"'<>]*/gi) || [])];
function accNoteLinks(a) {
  const n = noteLinks(a.notes).length;
  return n ? `<div class="row small" style="gap:8px;margin-top:6px;flex-wrap:wrap"><span class="muted">${n} link Douyin trong ghi chú</span><button class="btn sm" type="button" data-action="acc-notes-link" data-id="${a.id}">${ic("link")}Đưa sang Từ link</button></div>` : "";
}
// ghi chú lưu xong: cập nhật nút "Đưa sang Từ link" và dòng ghi chú ở kiểu danh sách
function accNotesSaved(a) {
  const box = $(`#acc-note-links-${a.id}`), row = $(`#acc-row-note-${a.id}`), note = (a.notes || "").trim();
  if (box) box.innerHTML = accNoteLinks(a);
  if (row) { row.innerHTML = note ? linkify(note) : `<span class="faint">Chưa có ghi chú</span>`; row.title = note; }
}
const fitNotes = (t) => { t.style.height = "auto"; t.style.height = `${Math.min(t.scrollHeight + 2, 360)}px`; };

// kết quả đọc thử thư mục Drive lúc lưu (server trả về), giữ lại để vẽ lại thẻ vẫn còn
const accDrive = {};
function accDriveNote(a) {
  const r = a.drive_folder && accDrive[a.id];
  if (!r) return "";
  return r.error ? `<span class="hint" style="color:var(--err)">${esc(r.error)}</span>`
    : `<span class="hint">${ic("check", "sm")}Đọc được thư mục <b>${esc(r.name)}</b> · ${r.count} video</span>`;
}

// Xoá tài khoản (lỗi, không còn trên máy…). Server chỉ đánh dấu xoá: bài đã chạy giữ lịch sử, bài chưa chạy thành nháp
// chưa chọn tài khoản. Số bài ở đây đếm trên danh sách bài đã tải (500 bài gần nhất); server trả số thật.
async function deleteAccount(a) {
  const mine = S.posts.filter((p) => p.account_id === a.id);
  if (mine.some((p) => p.status === "running")) return fail(new Error(`${handle(a)} đang chạy bài — chờ chạy xong rồi xoá`));
  const pending = mine.filter((p) => EDITABLE.has(p.status)), sched = pending.filter((p) => p.status === "scheduled").length;
  const done = mine.length - pending.length;
  const body = [
    `${esc(handle(a))} · ${esc(appName(a.platform))} trên ${esc(devName(deviceOf(a.device_serial)) || a.device_serial)} sẽ biến khỏi Gami.`,
    done ? `${done} bài đã chạy vẫn giữ trong lịch sử.` : "",
    pending.length ? `<b>${pending.length} bài chưa chạy</b>${sched ? ` (có ${sched} bài hẹn giờ)` : ""} chuyển thành nháp chưa chọn tài khoản — chọn kênh khác để đăng.` : "",
    a.on_device ? "Tài khoản vẫn còn đăng nhập trên máy nên lần <b>Đồng bộ</b> sau sẽ hiện lại. Chỉ muốn ngừng đăng thì tắt công tắc." : "",
  ].filter(Boolean).join("<br>");
  if (!(await confirmBox({ title: `Xoá ${handle(a)}?`, body, ok: "Xoá tài khoản", danger: true, icon: "trash" }))) return;
  try {
    const r = await api(`/api/accounts/${a.id}`, { method: "DELETE" });
    toast(`Đã xoá ${handle(a)}${r.moved ? ` · ${r.moved} bài về nháp chưa chọn tài khoản` : ""}`);
  } catch (e) { fail(e); }
  refresh({ force: true });
}

const accSaveTimers = {};
async function saveAccount(id, patch, { quiet = false } = {}) {
  try {
    const r = await api(`/api/accounts/${id}`, { method: "PATCH", body: patch });
    const a = acc(id); if (a) Object.assign(a, patch.active !== undefined ? { ...patch, active: patch.active ? 1 : 0 } : patch);
    const marks = document.querySelectorAll(`#saved-${id}, [data-saved-row="${id}"]`);     // thẻ, và hàng ở kiểu danh sách
    if (marks.length) { marks.forEach((s) => s.classList.add("show")); clearTimeout(accSaveTimers[id]); accSaveTimers[id] = setTimeout(() => marks.forEach((s) => s.classList.remove("show")), 1600); }
    if (!quiet && patch.active !== undefined) toast(patch.active ? `Đã bật ${handle(a)}` : `Đã tạm dừng ${handle(a)} — bài hẹn giờ sẽ chờ`);
    return r;
  } catch (e) { fail(e); refresh({ force: true }); return null; }
}

const folderIdOf = (link) => (String(link || "").match(/folders\/([\w-]+)/) || [])[1] || "";

// Chọn thư mục Drive cho tài khoản bằng cách duyệt (thay vì dán link): bắt đầu từ các thư mục được chia sẻ cho
// tài khoản dịch vụ, bấm để đi vào thư mục con. Thư mục đã gán cho kênh khác được ghi rõ để khỏi gán nhầm.
async function pickDriveFolder(a) {
  const stack = [{ id: "", name: "Được chia sẻ cho Gami", rk: "" }];
  const mine = folderIdOf(a.drive_folder);
  const usedBy = (id) => S.accounts.filter((x) => x.id !== a.id && folderIdOf(x.drive_folder) === id);
  let cur = null, email = "", seq = 0;
  const ok = await openModal(`
    <div class="modal-head"><span class="modal-ic" style="background:var(--s-scheduled-bg);color:var(--s-scheduled)">${ic("folder")}</span>
      <div><h2>Chọn thư mục Drive cho ${esc(handle(a))}</h2><p id="gf-mode">Đang xem cấu hình Drive…</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body"><nav class="gf-crumbs" id="gf-crumbs" aria-label="Đường dẫn thư mục"></nav><div id="gf-body"></div></div>
    <div class="modal-foot"><span class="small faint" id="gf-sel" style="margin-right:auto;align-self:center"></span>
      <button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok" id="gf-ok" disabled>${ic("check")}Chọn thư mục này</button></div>`,
  { onMount: (box) => {
    const body = $("#gf-body", box);
    const crumbs = () => {
      $("#gf-crumbs", box).innerHTML = stack.map((f, i) => `${i ? ic("right", "sm") : ""}<button type="button" data-gf-up="${i}" ${i === stack.length - 1 ? 'aria-current="page"' : ""}>${esc(f.name)}</button>`).join("");
    };
    const foot = () => {
      const other = cur?.id ? usedBy(cur.id) : [];
      $("#gf-ok", box).disabled = !cur?.id;
      $("#gf-sel", box).innerHTML = !cur?.id ? "Mở một thư mục rồi bấm Chọn"
        : `${esc(cur.name)} · ${cur.videos} video${other.length ? ` · <span style="color:var(--s-unverified)">đang gán cho ${other.map((x) => esc(handle(x))).join(", ")}</span>` : ""}`;
    };
    const load = async () => {
      const top = stack[stack.length - 1], my = ++seq;
      cur = null; crumbs(); foot();
      body.innerHTML = `<p class="small faint">Đang đọc Drive…</p>`;
      try {
        const r = await api(`/api/drive/folders?parent=${encodeURIComponent(top.id)}&rk=${encodeURIComponent(top.rk)}`);
        if (my !== seq) return;      // đã bấm sang thư mục khác
        cur = r.id ? r : null;
        const row = (f) => {
          const other = usedBy(f.id);
          return `<button type="button" class="gf-item" data-gf-open="${esc(f.id)}" data-rk="${esc(f.resource_key || "")}" data-name="${esc(f.name)}">
            <span class="gf-ic">${ic("folder")}</span><span style="min-width:0"><b class="ellipsis">${esc(f.name)}</b>${f.id === mine ? '<span class="vmeta">đang dùng cho kênh này</span>' : ""}${other.length ? `<span class="vmeta" style="color:var(--s-unverified)">đang gán cho ${other.map((x) => esc(handle(x))).join(", ")}</span>` : ""}</span>${ic("right", "sm")}</button>`;
        };
        body.innerHTML = r.folders.length ? `${r.id ? `<p class="small muted">${r.videos} video, tính cả thư mục con · ${r.folders.length} thư mục con</p>` : ""}<div class="g-list">${r.folders.map(row).join("")}</div>`
          : r.id ? `<p class="small muted">${r.videos} video trong thư mục này · không có thư mục con</p>`
          : `<div class="callout info">${ic("info")}<div><b>Chưa có thư mục nào được chia sẻ cho Gami</b>
              <p>Trên Google Drive, chia sẻ <b>một thư mục mẹ</b> (vd. “Gami”, trong đó mỗi kênh một thư mục con) cho
              <b>${esc(email || "tài khoản dịch vụ")}</b>, quyền <b>Người xem</b>. Thư mục con tự được chia sẻ theo.</p>
              <div class="row" style="gap:6px;margin-top:8px">${email ? `<button class="btn sm" type="button" id="gf-copy">${ic("copy")}Chép email</button>` : ""}<button class="btn sm" type="button" id="gf-reload">${ic("refresh")}Tải lại</button></div></div></div>`;
        foot();
      } catch (e) {
        if (my === seq) body.innerHTML = `<div class="callout err">${ic("alert")}<div>${esc(e.message)}</div></div>`;
      }
    };
    api("/api/drive/status").then((s) => {
      email = s.account || "";
      $("#gf-mode", box).innerHTML = s.mode === "service_account"
        ? `Gami chỉ thấy thư mục đã chia sẻ cho <b>${esc(email)}</b>.` : "Chưa cấu hình tài khoản dịch vụ (README, mục Google Drive): chỉ dán link được.";
      load();
    }).catch(() => load());
    box.addEventListener("click", (e) => {
      const open = e.target.closest("[data-gf-open]"), up = e.target.closest("[data-gf-up]");
      if (open) { stack.push({ id: open.dataset.gfOpen, name: open.dataset.name, rk: open.dataset.rk }); load(); }
      else if (up && !up.hasAttribute("aria-current")) { stack.length = Number(up.dataset.gfUp) + 1; load(); }
      else if (e.target.closest("#gf-reload")) load();
      else if (e.target.closest("#gf-copy")) navigator.clipboard.writeText(email).then(() => toast("Đã chép email"), () => toast(email, { type: "info" }));
    });
  } });
  if (!ok || !cur?.id) return;
  const input = $(`#acc-drive-${a.id}`);
  if (!input) { await saveAccount(a.id, { drive_folder: cur.link }); return refresh({ force: true }); }
  input.value = cur.link;
  await saveAccDrive(input);
}

// thư mục Drive của kênh: lưu khi rời ô / Enter; server đọc thử thư mục rồi báo lại ngay dưới ô
async function saveAccDrive(t) {
  const id = Number(t.dataset.acc), v = t.value.trim();
  if (v === t.defaultValue) return;
  const r = await saveAccount(id, { drive_folder: v });
  if (!r) return;
  const a = acc(id);
  if (a) a.drive_folder = r.drive_folder;
  if (r.drive) accDrive[id] = r.drive; else delete accDrive[id];
  const card = $(`[data-acc-card="${id}"]`);
  if (card && a) card.outerHTML = accCard(a);
  if (!r.drive_folder) toast(`Đã bỏ thư mục Drive của ${handle(a)}`);
  else if (r.drive?.error) toast(`Đã lưu thư mục, nhưng Gami chưa đọc được — xem dưới ô Thư mục Drive`);
  else toast(`Đã lưu thư mục ${r.drive?.name || ""} cho ${handle(a)}`);
}
const accNumSave = {};
function queueAccNum(id, key, val) {
  clearTimeout(accNumSave[id + key]);
  accNumSave[id + key] = setTimeout(() => saveAccount(id, { [key]: val }), 500);
}

// ============================================================ THIẾT BỊ
VIEWS.devices = () => {
  const devs = (S.state?.devices || []).filter((d) => !isWebDev(d));
  $("#view").innerHTML = `
    <div class="page-head"><div><h1>Thiết bị</h1><p>Điện thoại cắm qua USB vào máy này hoặc vào hub (máy khác qua Tailscale). Gami điều khiển app trên máy như người dùng thật.</p></div></div>
    ${(S.state?.hubs || []).map(hubBox).join("")}
    ${devs.length ? `<div class="dev-cards">${devs.map(devCard).join("")}</div>` :
      `<div class="card">${emptyBox("phone", "Chưa thấy thiết bị nào", "Cắm điện thoại Android qua USB, bật <b>Gỡ lỗi USB</b> trong Tuỳ chọn nhà phát triển, rồi bấm Cho phép trên máy. Trang này tự cập nhật.")}</div>`}`;
};

// Hub: máy khác cắm điện thoại, Gami điều khiển qua đường hầm SSH (gami/hub.py).
function hubBox(h) {
  const adbOk = h.adb === "ok", n = h.devices.length;
  const parts = [h.adb ? `Android: ${adbOk ? "đã kết nối" : h.adb}` : "", h.usbmux ? `iPhone: ${h.usbmux === "ok" ? "đã kết nối" : h.usbmux}` : ""].filter(Boolean);
  return `<div class="callout ${adbOk ? (n ? "ok" : "info") : "err"}" style="margin-bottom:14px">${ic(adbOk ? "monitor" : "alert")}<div>
    <b>Hub ${esc(h.name)} · ${n ? `${n} máy` : "chưa có máy nào cắm"}</b><p>${esc(parts.join(" · "))}${adbOk ? "" : ` — kiểm tra laptop ${esc(h.name)} và đường hầm SSH (LaunchAgent com.gami.hub-${esc(h.name)})`}</p></div></div>`;
}

function devCard(d) {
  const st = devState(d), connected = d.state === "device";
  const accs = S.accounts.filter((a) => a.device_serial === d.serial);
  const running = S.posts.find((p) => p.status === "running" && (p.run_serial || acc(p.account_id)?.device_serial) === d.serial);
  const pr = running && S.state.progress?.[running.id];
  const syncing = S.syncing[d.serial], res = S.syncResult[d.serial];
  const scr = S.screens[d.serial], ctl = S.controlling[d.serial];
  return `<article class="card dev-card">
    <div class="dev-top"><span class="dev-ic">${ic("phone", "lg")}</span>
      <div class="grow"><input class="dev-name" value="${esc(d.name)}" placeholder="${esc(d.model || "Đặt tên máy")}" data-dev="${esc(d.serial)}" aria-label="Tên thiết bị">
        <div class="small faint">${esc(d.model || "Android")} · ${esc(d.serial)}${d.hub ? ` · qua hub ${esc(d.hub)}` : ""}</div></div>
      <span class="pill ${st.dot === "ok" ? "ok" : st.dot === "busy" ? "warn" : "err"}"><span class="dot ${st.dot}" style="box-shadow:none"></span>${st.dot === "ok" ? "Sẵn sàng" : st.dot === "busy" ? "Đang bận" : "Mất kết nối"}</span>
    </div>
    ${connected ? "" : `<div style="padding:0 20px 14px"><div class="callout err">${ic("alert")}<div>${esc(st.long)}</div></div></div>`}
    ${running ? `<div style="padding:0 20px 14px"><div class="callout info" data-action="open-post" data-id="${running.id}" style="cursor:pointer">${ic("play")}<div class="grow"><b>Đang chạy bài #${running.id} · <span data-elapsed="${pr?.started || running.started_at}"></span></b><p class="ellipsis">${esc(pr?.step || "")}</p><div class="bar indet brand" style="margin-top:8px"><i></i></div></div></div></div>`
      : d.busy ? `<div style="padding:0 20px 14px"><div class="callout info">${ic("refresh", "spin")}<div><b>Đang ${esc(d.busy)}</b></div></div></div>` : ""}
    ${globalThis.devProxyBox?.(d) || ""}
    <div class="dev-apps">${appKeys().filter((k) => isIOSApp(k) === isIOSDevice(d))
      // app Island / song song / TikTok mod chỉ hiện khi máy có (đồng bộ thấy app hoặc đã có tài khoản)
      .filter((k) => !(k.endsWith("_island") || k.endsWith("_xspace") || k === "tiktok_mod") || accs.some((a) => a.platform === k) || res?.apps?.[k]).map((k) => {
      const list = accs.filter((a) => a.platform === k).sort((x, y) => y.on_device - x.on_device), r = res?.apps?.[k];
      return `<div class="dev-app"><span class="avatar sm a-${k}"><span style="font-size:10px">${APP_SHORT[k] || k.slice(0, 2).toUpperCase()}</span></span>
        <div class="grow"><b style="font-weight:550">${esc(appName(k))}</b>
          <div class="small ${list.length ? "muted" : "faint"} ellipsis">${list.length ? list.map((a) => a.on_device ? esc(handle(a)) : `<span class="faint" title="Lần đồng bộ gần nhất không thấy trong app">${esc(handle(a))} (không thấy)</span>`).join(", ") : r?.error ? "" : "Chưa có tài khoản"}</div>
          ${r?.error ? `<div class="small" style="color:var(--s-failed)">${esc(r.error)}</div>` : r ? `<div class="small" style="color:var(--s-verified)">Đồng bộ: ${r.accounts.length} tài khoản${r.current ? ` · đang dùng ${esc(r.current)}` : ""}</div>` : ""}
        </div><span class="small faint">${list.filter((a) => a.on_device).length || ""}</span></div>`;
    }).join("")}</div>
    <div class="dev-actions">
      <button class="btn" data-action="dev-sync" data-arg="${esc(d.serial)}" ${!connected || syncing || d.busy ? "disabled" : ""}>${ic("refresh", syncing ? "spin" : "")}${syncing ? "Đang đọc tài khoản… (~1 phút)" : "Đồng bộ tài khoản"}</button>
      <button class="btn ghost" data-action="dev-screen" data-arg="${esc(d.serial)}" ${connected ? "" : "disabled"}>${ic("monitor")}${scr ? "Ẩn màn hình" : "Xem màn hình"}</button>
      ${isIOSDevice(d) ? "" : `<button class="btn ${d.control ? "" : "ghost"}" data-action="dev-control" data-arg="${esc(d.serial)}" title="Mở cửa sổ điều khiển máy (scrcpy) trên màn hình Mac chạy Gami — để tự bấm trên máy: đăng nhập, cấp quyền…" ${ctl || (!connected && !d.control) ? "disabled" : ""}>${ic(ctl ? "refresh" : "cursor", ctl ? "spin" : "")}${ctl ? (d.control ? "Đang đóng…" : "Đang mở cửa sổ…") : d.control ? "Đóng điều khiển" : "Điều khiển"}</button>`}
    </div>
    ${d.control ? `<div class="small muted" style="padding:0 20px 14px;margin-top:-6px">Cửa sổ điều khiển đang mở trên màn hình Mac${d.hub ? " (bản nhẹ, màn hình thật của máy tắt)" : ""}. Gami vẫn chạy bài hẹn giờ trên máy này nếu tới giờ.</div>` : ""}
    ${scr ? `<div class="screen-box">
      <img id="screen-${esc(d.serial)}" src="${scr.src}" alt="Màn hình điện thoại">
      <div class="row small muted"><button class="btn sm" data-action="dev-screen-refresh" data-arg="${esc(d.serial)}">${ic("refresh")}Chụp lại</button>
        <label class="row" style="cursor:pointer"><span class="switch"><input type="checkbox" data-screen-auto="${esc(d.serial)}" ${scr.auto ? "checked" : ""}><span></span></span>Tự cập nhật</label>
        <span class="faint" id="screen-at-${esc(d.serial)}">${scr.at ? `lúc ${scr.at}` : ""}</span></div>
      ${scr.err ? `<div class="small" style="color:var(--s-failed)">${esc(scr.err)}</div>` : ""}
    </div>` : ""}
  </article>`;
}

async function loadScreen(serial) {
  const s = S.screens[serial];
  if (!s || s.loading) return;
  s.loading = true;
  try {
    const r = await fetch(`/api/devices/${encodeURIComponent(serial)}/screen`);
    if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail; } catch {} throw new Error(m); }
    const blob = await r.blob();
    if (s.src?.startsWith("blob:")) URL.revokeObjectURL(s.src);
    s.src = URL.createObjectURL(blob); s.at = hm(new Date()); s.err = "";
  } catch (e) { s.err = e.message; }
  s.loading = false;
  const img = document.getElementById(`screen-${serial}`);
  if (img && s.src) { img.src = s.src; const at = document.getElementById(`screen-at-${serial}`); if (at) at.textContent = `lúc ${s.at}`; }
  if (s.err || !img) renderView();
}
let screenTimer = null;
function stopScreenAuto() { clearInterval(screenTimer); screenTimer = null; Object.values(S.screens).forEach((s) => { s.auto = false; }); }
function startScreenAuto() {
  clearInterval(screenTimer);
  screenTimer = setInterval(() => {
    if (document.hidden || route().path !== "devices") return;
    for (const [serial, s] of Object.entries(S.screens)) if (s.auto) loadScreen(serial);
  }, 4000);
}

// ============================================================ hành động (event delegation)
async function act(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); await refresh({ force: true }); return r; } catch (e) { fail(e); }
}

async function runNow(ids) {
  const ps = ids.map(post).filter((p) => p && EDITABLE.has(p.status));
  if (!ps.length) return;
  const noAcc = ps.filter((p) => !p.account_id);
  if (noAcc.length) return doSchedule(ps.map((p) => p.id));
  const a = acc(ps[0].account_id);
  const ok = await confirmBox({
    title: ps.length > 1 ? `Chạy ngay ${ps.length} bài?` : "Chạy ngay bài này?",
    body: ps.length > 1 ? "Các bài sẽ chạy lần lượt trên máy, bỏ qua giới hạn ngày và giãn cách." : `Gami sẽ mở ${esc(appName(a?.platform))} trên máy và ${ps[0].action === "post" ? `đăng bài (<b>${visLabel(ps[0].visibility, a?.platform).toLowerCase()}</b>)` : "lưu nháp trong app"} cho <b>${esc(handle(a))}</b>, bỏ qua giới hạn ngày.`,
    ok: "Chạy ngay", icon: "zap",
  });
  if (!ok) return;
  let n = 0;
  for (const p of ps) { try { await api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: null } }); n++; } catch (e) { fail(e); } }
  if (n) toast(`Đã đưa ${n} bài vào hàng chạy ngay`);
  S.sel.clear();
  refresh({ force: true });
}

async function deletePosts(ids) {
  const ps = ids.map(post).filter((p) => p && p.status !== "running");
  if (!ps.length) return;
  const posted = ps.filter((p) => ["verified", "posted", "unverified", "drafted"].includes(p.status)).length;
  const ok = await confirmBox({
    title: ps.length > 1 ? `Xoá ${ps.length} bài khỏi danh sách?` : "Xoá bài khỏi danh sách?",
    body: `Bài và file video trong Gami sẽ bị xoá, không hoàn tác được.${posted ? ` <b>Bài đã đăng trên TikTok vẫn giữ nguyên</b> — muốn gỡ thì xoá trong app trên máy.` : ""}`,
    ok: "Xoá", danger: true, icon: "trash",
  });
  if (!ok) return;
  let n = 0;
  for (const p of ps) { try { await api(`/api/posts/${p.id}`, { method: "DELETE" }); n++; S.sel.delete(p.id); } catch (e) { fail(e); } }
  if (n) toast(`Đã xoá ${n} bài`);
  if (drawerId && ps.some((p) => p.id === drawerId)) { S.drawerDirty = false; const r = route(); delete r.q.post; go(r.path, r.q); }
  refresh({ force: true });
}

const ACTIONS = {
  "modal-close": () => closeModal(null),
  "modal-ok": () => closeModal(true),
  "drawer-close": () => closeDrawer(),
  "open-post": (el) => openPost(Number(el.dataset.id)),
  theme: () => {
    const dark = document.documentElement.dataset.theme !== "dark";
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("gami-theme", dark ? "dark" : "light");
    renderSide();
  },
  menu: (el) => {
    const p = post(Number(el.dataset.id));
    if (p) openMenu(el, postMenu(p).filter((it) => !(drawer.contains(el) && it.action === "open-post")));
  },
  tab: (el) => { S.sel.clear(); setQ({ tab: el.dataset.arg === "all" ? "" : el.dataset.arg }); },
  "filter-app": (el) => setQ({ app: el.dataset.arg }),
  "clear-filters": () => { S.search = ""; setQ({ app: "", account: "" }); renderRows(); },
  select: (el, e) => {
    e.stopPropagation();
    const id = Number(el.dataset.id);
    if (e.shiftKey && lastSel != null) {
      const ids = filteredPosts().map((p) => p.id), a = ids.indexOf(lastSel), b = ids.indexOf(id);
      if (a >= 0 && b >= 0) ids.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => (el.checked ? S.sel.add(x) : S.sel.delete(x)));
    } else el.checked ? S.sel.add(id) : S.sel.delete(id);
    lastSel = id;
    renderRows(); renderBulk();
  },
  "select-all": (el) => { const ids = filteredPosts().map((p) => p.id); ids.forEach((x) => (el.checked ? S.sel.add(x) : S.sel.delete(x))); renderRows(); renderBulk(); },
  "bulk-clear": () => { S.sel.clear(); renderRows(); renderBulk(); },
  "bulk-schedule": () => { const ids = [...S.sel].filter((id) => EDITABLE.has(post(id)?.status)); doSchedule(ids).then((ok) => { if (ok) { S.sel.clear(); renderView(); } }); },
  "bulk-now": () => runNow([...S.sel]),
  "bulk-edit": () => bulkEdit(),
  "bulk-draft": () => bulkRun((p) => ["scheduled", "canceled", "failed"].includes(p.status), (p) => api(`/api/posts/${p.id}/unschedule`, { method: "POST" }), "Đã chuyển về nháp"),
  "bulk-cancel": async () => {
    const n = [...S.sel].map(post).filter((p) => p && ["draft", "scheduled", "failed"].includes(p.status)).length;
    if (!(await confirmBox({ title: `Huỷ ${n} bài?`, body: "Bài bị huỷ sẽ không chạy. Có thể khôi phục lại sau.", ok: "Huỷ bài", danger: true, icon: "ban" }))) return;
    bulkRun((p) => ["draft", "scheduled", "failed"].includes(p.status), (p) => api(`/api/posts/${p.id}/cancel`, { method: "POST" }), "Đã huỷ");
  },
  "bulk-delete": () => deletePosts([...S.sel]),
  schedule: (el) => doSchedule([Number(el.dataset.id)]),
  "run-now": (el) => runNow([Number(el.dataset.id)]),
  unschedule: async (el) => {
    const p = post(Number(el.dataset.id)), at = p?.scheduled_at;
    if (!(await act(() => api(`/api/posts/${p.id}/unschedule`, { method: "POST" })))) return;
    toast("Đã chuyển về nháp", { action: at ? "Hoàn tác" : null, onAction: () => act(() => api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: at } })) });
  },
  restore: (el) => act(() => api(`/api/posts/${el.dataset.id}/unschedule`, { method: "POST" }), "Đã khôi phục thành nháp"),
  cancel: async (el) => {
    const p = post(Number(el.dataset.id));
    if (!p) return;
    const prev = p.status, at = p.scheduled_at;
    if (!(await act(() => api(`/api/posts/${p.id}/cancel`, { method: "POST" })))) return;
    toast("Đã huỷ bài", { action: "Hoàn tác", onAction: () => act(() => prev === "scheduled" && at ? api(`/api/posts/${p.id}/schedule`, { method: "POST", body: { scheduled_at: at } }) : api(`/api/posts/${p.id}/unschedule`, { method: "POST" })) });
  },
  duplicate: async (el) => {
    const r = await act(() => api(`/api/posts/${el.dataset.id}/duplicate`, { method: "POST" }));
    if (r) toast(`Đã tạo nháp #${r.id}`, { action: "Mở", onAction: () => openPost(r.id) });
  },
  delete: (el) => deletePosts([Number(el.dataset.id)]),
  resolve: (el) => {
    const ok = el.dataset.arg === "1";
    act(() => api(`/api/posts/${el.dataset.id}/resolve`, { method: "POST", body: { ok } }), ok ? "Đã đánh dấu: bài đã lên" : "Đã đánh dấu: bài không lên");
  },
  shot: (el) => {
    const p = post(Number(el.dataset.id));
    openModal(`<div class="modal-head"><div><h2>Màn hình cuối · bài #${p.id}</h2><p>${esc(when(p.finished_at || p.updated_at))}</p></div><button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
      <div class="modal-body" style="align-items:center"><img src="/${esc(p.screenshot)}" alt="" style="max-width:100%;max-height:72vh;border-radius:14px;border:1px solid var(--border)"></div>`, { size: "wide" });
  },
  "drawer-save": async (el) => {
    const id = Number(el.dataset.id), v = drawerForm?.();
    if (!v) return;
    const p = post(id), patch = {};
    for (const k of ["caption", "account_id", "action", "visibility"]) if (v[k] !== p[k] && v[k] !== null) patch[k] = v[k];
    if (v.ai_label !== !!p.ai_label) patch.ai_label = v.ai_label;
    if (v.sound !== (p.sound || "")) patch.sound = v.sound;
    el.disabled = true;
    try {
      await api(`/api/posts/${id}`, { method: "PATCH", body: patch });
      S.drawerDirty = false;
      toast("Đã lưu thay đổi");
      await refresh({ force: true });
      renderDrawer();
    } catch (e) { fail(e); el.disabled = false; }
  },
  week: (el) => {
    const q = route().q, cur = q.week ? new Date(q.week + "T12:00") : new Date();
    const d = el.dataset.arg === "0" ? new Date() : addDays(mondayOf(cur), 7 * Number(el.dataset.arg));
    setQ({ week: el.dataset.arg === "0" ? "" : dayKey(mondayOf(d)) });
  },
  // composer
  "c-browse": () => $("#c-input")?.click(),
  "c-drive": () => driveDialog(),
  "c-remove": (el) => {
    const i = Number(el.dataset.arg), [f] = C.files.splice(i, 1);
    if (f?.url) URL.revokeObjectURL(f.url);
    if (C.active >= C.files.length) C.active = Math.max(0, C.files.length - 1);
    if (C.files.length < 2 && C.perVideo) { C.perVideo = false; C.caption = C.files[0]?.caption || C.caption; $("#c-caption").value = C.caption; $("#c-per").checked = false; }
    else if (C.perVideo) $("#c-caption").value = C.files[C.active]?.caption || "";
    renderComposer();
  },
  "c-pick": (el) => {
    C.active = Number(el.dataset.arg);
    if (C.perVideo) { $("#c-caption").value = C.files[C.active]?.caption || ""; $("#c-caption").focus(); }
    renderComposer();
  },
  "c-cap-short": () => {     // điền bản rút gọn (đoạn TikTok Lite sẽ đăng) vào ô caption để sửa tiếp
    const cap = $("#c-caption"), f = capFit(cap.value, composerAcc()?.platform);
    if (!f) return;
    cap.value = f.short;
    cap.dispatchEvent(new Event("input"));
    cap.focus();
    renderComposerLight();
  },
  "d-cap-short": () => {
    const cap = $("#d-caption"), f = cap && capFit(cap.value, acc(Number($("#d-account").value))?.platform);
    if (!f) return;
    cap.value = f.short;
    cap.dispatchEvent(new Event("input", { bubbles: true }));     // nút “Lưu thay đổi” sáng
    cap.focus();
  },
  "c-tag": (el) => {
    const cap = $("#c-caption"), t = el.dataset.arg;
    const v = cap.value.replace(/\s*$/, "");
    cap.value = (v ? v + " " : "") + t + " ";
    cap.dispatchEvent(new Event("input"));
    cap.focus();
    renderComposer();
  },
  "c-quick": (el) => { C.at = toInput(QUICK[Number(el.dataset.arg)][1]()); renderComposer(); },
  "c-submit": () => submitComposer(),
  "c-reset": async () => { if (await confirmBox({ title: "Làm lại từ đầu?", body: "Các video và caption đang soạn sẽ bị bỏ.", ok: "Làm lại", danger: true })) resetComposer(); },
  // tài khoản
  "acc-delete": (el) => { const a = liveAcc(Number(el.dataset.id)); if (a) deleteAccount(a); },
  "acc-drive-pick": (el) => { const a = acc(Number(el.dataset.id)); if (a) pickDriveFolder(a); },
  "acc-view": (el) => { localStorage.setItem("gami-acc-view", el.dataset.arg); renderView(); },
  "acc-expand": (el) => toggleAccRow(Number(el.dataset.id)),
  "acc-notes-link": (el) => {
    const a = acc(Number(el.dataset.id));
    const links = noteLinks($(`#acc-notes-${el.dataset.id}`)?.value ?? a?.notes);
    if (a && links.length) globalThis.lkPrefill?.(links.join("\n"), a.id);
  },
  "acc-step": (el) => {
    const [key, d] = el.dataset.arg.split(":"), id = Number(el.dataset.id);
    const input = $(`input[data-acc="${id}"][data-key="${key}"]`);
    const v = Math.max(key === "daily_limit" ? 1 : 0, (Number(input.value) || 0) + Number(d));
    input.value = v;
    queueAccNum(id, key, v);
  },
  // thiết bị
  "dev-sync": async (el) => {
    const serial = el.dataset.arg;
    S.syncing[serial] = true; renderView();
    try {
      const r = await api(`/api/devices/${encodeURIComponent(serial)}/sync`, { method: "POST" });
      S.syncResult[serial] = r;
      const n = Object.values(r.apps).reduce((s, x) => s + (x.accounts?.length || 0), 0);
      toast(`Đã đọc ${n} tài khoản từ ${Object.keys(r.apps).length} app`);
    } catch (e) { fail(e); }
    S.syncing[serial] = false;
    refresh({ force: true });
  },
  "dev-screen": (el) => {
    const serial = el.dataset.arg;
    if (S.screens[serial]) { delete S.screens[serial]; renderView(); return; }
    S.screens[serial] = { src: "", auto: false };
    renderView();
    loadScreen(serial);
  },
  "dev-screen-refresh": (el) => loadScreen(el.dataset.arg),
  "dev-control": async (el) => {
    const serial = el.dataset.arg, open = S.state?.devices?.find((x) => x.serial === serial)?.control;
    const url = `/api/devices/${encodeURIComponent(serial)}/control`;
    S.controlling[serial] = true; renderView();
    try {
      if (open) { await api(url, { method: "DELETE" }); toast("Đã đóng cửa sổ điều khiển"); }
      else {
        const r = await api(url, { method: "POST" });
        toast(r.already ? `Cửa sổ “${r.title}” đang mở sẵn trên Mac` : `Đã mở cửa sổ “${r.title}” trên màn hình Mac`);
      }
    } catch (e) { fail(e); }
    S.controlling[serial] = false;
    refresh({ force: true });
  },
};
let lastSel = null;

document.addEventListener("click", (e) => {
  if (menuEl && !menuEl.contains(e.target) && !e.target.closest("[data-action=menu]")) closeMenu();
  const el = e.target.closest("[data-action]");
  if (!el || el.disabled) return;
  const name = el.dataset.action;
  // bấm vào link/ô nhập bên trong một hàng mở bài → để phần tử đó tự xử lý
  const inner = e.target.closest("a, button, input, select, label, textarea, video");
  if ((name === "open-post" || name === "acc-expand") && inner && inner !== el && el.contains(inner) && !inner.matches(".acc-chev")) return;
  if (menuEl && menuEl.contains(el)) closeMenu();
  ACTIONS[name]?.(el, e);
});
document.addEventListener("keydown", (e) => {
  const el = e.target;
  if ((e.key === "Enter" || e.key === " ") && el.matches?.("[role=button][data-action], .prow, .tl-item, .li.click, .cal-ev")) { e.preventDefault(); el.click(); return; }
  if (e.key === "Escape" && menuEl) { closeMenu(); return; }
  if (el.matches?.("input, textarea, select, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey || modal.open) return;
  if (e.key === "n" || e.key === "N") { e.preventDefault(); go("new"); }
  if (e.key === "/" && route().path === "posts") { e.preventDefault(); $("#post-search")?.focus(); }
});

// input/change chung
document.addEventListener("input", (e) => {
  const t = e.target;
  if (t.id === "post-search") { S.search = t.value; S.sel.clear(); renderRows(); renderBulk(); }
  if (t.matches?.(".acc-notes")) fitNotes(t);
  if (t.dataset.acc && ["daily_limit", "min_gap_min", "jitter_min"].includes(t.dataset.key) && t.value !== "") queueAccNum(Number(t.dataset.acc), t.dataset.key, Math.max(0, Number(t.value)));
});
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.dataset.actionChange === "filter-account") setQ({ account: t.value });
  if (t.dataset.acc && t.dataset.key === "active") { saveAccount(Number(t.dataset.acc), { active: t.checked }); t.closest(".acc-card")?.classList.toggle("off", !t.checked); t.closest(".acc-row")?.classList.toggle("off", !t.checked); }
  if (t.dataset.screenAuto) { S.screens[t.dataset.screenAuto].auto = t.checked; if (t.checked) startScreenAuto(); }
});
// lưu ghi chú / thư mục Drive của tài khoản, tên máy khi rời ô hoặc Enter
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches?.(".acc-label, .acc-drive, .dev-name")) e.target.blur(); if (e.key === "Escape" && e.target.matches?.(".acc-label, .acc-drive, .acc-notes, .dev-name")) { e.target.value = e.target.defaultValue; e.target.blur(); } if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && e.target.matches?.(".acc-notes")) e.target.blur(); });
// bấm vào tên máy để đổi: chọn sẵn cả tên để gõ đè
document.addEventListener("focusin", (e) => { if (e.target.matches?.(".dev-name")) setTimeout(() => e.target.select(), 0); if (e.target.matches?.(".acc-notes")) fitNotes(e.target); });
document.addEventListener("focusout", async (e) => {
  const t = e.target;
  if (t.matches?.(".acc-label") && t.value !== t.defaultValue) { await saveAccount(Number(t.dataset.acc), { label: t.value.trim() }); t.defaultValue = t.value; }
  if (t.matches?.(".acc-drive")) await saveAccDrive(t);
  if (t.matches?.(".acc-notes") && t.value !== t.defaultValue) {
    const id = Number(t.dataset.acc), notes = t.value;
    if (await saveAccount(id, { notes })) { t.defaultValue = notes; accNotesSaved(acc(id)); }
  }
  if (t.matches?.(".dev-name") && t.value !== t.defaultValue) {
    try { await api(`/api/devices/${encodeURIComponent(t.dataset.dev)}`, { method: "PATCH", body: { name: t.value.trim() } }); t.defaultValue = t.value; toast("Đã đổi tên thiết bị"); refresh(); } catch (err) { fail(err); }
  }
});

// ============================================================ khởi động
(async () => {
  renderNav();
  renderView();
  try { await load(); } catch (e) { $("#view").innerHTML = `<div class="card">${emptyBox("alert", "Không kết nối được server", esc(e.message), `<button class="btn" onclick="location.reload()">Thử lại</button>`)}</div>`; return; }
  renderSide();
  onRoute();
  schedulePoll();
})();

// Nút đăng xuất chỉ hiện khi mở Gami từ xa (gami.example.com); trên Mac không cần đăng nhập
document.getElementById("logout-btn").hidden = ["127.0.0.1", "localhost"].includes(location.hostname);
