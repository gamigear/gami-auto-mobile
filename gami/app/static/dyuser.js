// ============================================================ TỪ LINK · TRANG USER DOUYIN
// Dán link trang user Douyin (douyin.com/user/… hoặc link rút gọn dẫn tới trang user) → Gami đọc danh sách video bằng
// Chrome riêng đã đăng nhập Douyin (gami/app/douyin_users.py) → chọn video → mỗi video thành 1 việc "Từ link",
// cùng tuỳ chọn lồng tiếng / kênh / giờ đăng của form. Video đã làm (đang chạy / đã xong) không chọn được.
// Nạp sau link.js (dùng chung L, LK_SEEN, lkUrls, lkRender*…); link.js gọi dySec / dyPicked / dyRender qua globalThis.

const DY = {
  status: null,           // GET /api/douyin/status: { login: {logged_in, nickname, window, error…}, scan }
  scan: null,             // lượt đọc gần nhất (GET /api/douyin/user-scan/<id>)
  picked: new Set(),      // mã video đang chọn
  limit: 20, timer: 0, busy: false, err: "", listSig: "",
};
const DY_MAX = 100;
const DY_USER_RE = /^https?:\/\/(?:[a-z0-9-]+\.)?(?:douyin\.com|iesdouyin\.com)\/(?:share\/)?user\/([A-Za-z0-9_-]{16,})/i;

// sec_uid của link trang user: link rút gọn theo kết quả kiểm tra của server (key dyuser:…), link đầy đủ đọc ngay.
// modal_id = đang mở 1 video trên trang user → là link video.
function dySec(u) {
  const key = LK_SEEN.byUrl.get(u)?.key || "";
  if (key) return key.startsWith("dyuser:") ? key.slice(7) : "";
  const m = String(u).match(DY_USER_RE);
  return m && !/[?&]modal_id=\d/.test(u) ? m[1] : "";
}
const dyUsers = () => lkUrls(L.form.text).filter(dySec);
const dySecNow = () => dySec(dyUsers()[0] || "");
const dyScanNow = () => (DY.scan && DY.scan.sec_uid === dySecNow() ? DY.scan : null);
const dyFresh = (s) => (s?.videos || []).filter((v) => v.kind === "video" && !v.taken);
function dyName(s = dyScanNow()) { return s?.user?.nickname || ""; }    // function: link.js gọi qua globalThis
// video đã chọn → gửi kèm POST /api/link-jobs (videos, from_user)
function dyPicked() {
  const s = dyScanNow();
  return s && s.status !== "running" ? dyFresh(s).filter((v) => DY.picked.has(v.id)).map((v) => ({ url: v.url, desc: v.desc })) : [];
}
function dyPickNewest() {
  DY.picked = new Set(dyFresh(dyScanNow()).slice(0, DY.limit).map((v) => v.id));
}
// đổi số video: đã đọc xong thì chọn lại N video mới nhất chưa làm
function dySetLimit(n) {
  DY.limit = Math.max(1, Math.min(DY_MAX, n || 1));
  if (dyScanNow()?.status === "done") dyPickNewest();
  dyAfter();
}
function dyReset() { DY.scan = null; DY.picked.clear(); DY.err = ""; DY.listSig = ""; }

// ------------------------------------------------------------ dữ liệu
async function dyLoad() {
  try {
    DY.status = await api("/api/douyin/status");
    const id = DY.status.scan || (DY.scan?.status === "running" && DY.scan.id);
    if (id) dyTake(await api(`/api/douyin/user-scan/${id}`));
  } catch (e) { DY.err = e.message; }
  dyAfter();
}
function dyTake(s) {
  const was = DY.scan?.id === s.id ? DY.scan.status : "";
  DY.scan = s;
  if (s.status === "done" && was !== "done") {      // vừa đọc xong: chọn sẵn N video mới nhất chưa làm
    DY.limit = s.want;
    dyPickNewest();
  }
}
// vẽ lại + hẹn hỏi tiếp khi đang mở cửa sổ đăng nhập / đang đọc trang user
const dyPolling = () => !!(DY.status?.login?.window || DY.scan?.status === "running");
function dyAfter() {
  clearTimeout(DY.timer);
  DY.timer = 0;
  if (route().path !== "link") return;      // rời trang thì thôi hỏi; quay lại trang, dyRender hỏi tiếp
  dyRender(); lkRenderWhen(); lkRenderSummary();
  if (dyPolling()) DY.timer = setTimeout(dyLoad, 1500);
}

// ------------------------------------------------------------ giao diện (khối dưới ô dán link, bước 1)
function dyRender() {
  const box = $("#dy-user");
  if (!box) return;
  const users = dyUsers();
  if (!users.length) { box.hidden = true; box.innerHTML = ""; DY.listSig = ""; return; }
  box.hidden = false;
  if (!DY.busy && !DY.timer && (!DY.status || dyPolling())) { DY.busy = true; dyLoad().finally(() => { DY.busy = false; }); }
  let head = box.querySelector(".dy-head"), list = box.querySelector(".dy-list");
  if (!head) {
    box.innerHTML = `<div class="dy-head"></div><div class="dy-list"></div>`;
    [head, list] = [box.querySelector(".dy-head"), box.querySelector(".dy-list")];
    DY.listSig = "";
  }
  const html = dyHead(users);
  if (head._html !== html) {
    const focus = document.activeElement?.id === "dy-limit";
    head.innerHTML = head._html = html;
    if (focus) { const i = $("#dy-limit"); i.focus(); i.setSelectionRange?.(i.value.length, i.value.length); }
  }
  // danh sách video: chỉ vẽ lại khi danh sách đổi (giữ vị trí cuộn, ảnh bìa đã tải); chọn / bỏ chọn chỉ cập nhật ô + dòng đếm
  const s = dyScanNow(), sig = s?.videos.length ? JSON.stringify([s.id, s.status, s.videos.map((v) => [v.id, v.taken, v.job?.id, v.job?.status])]) : "";
  if (sig !== DY.listSig) {
    DY.listSig = sig;
    const top = list.querySelector(".dy-vids")?.scrollTop || 0;
    list.innerHTML = sig ? `<div class="dy-bar"></div><div class="dy-vids">${dyRows(s)}</div>` : "";
    const vids = list.querySelector(".dy-vids");
    if (vids) vids.scrollTop = top;
  }
  if (!sig) return;
  for (const i of list.querySelectorAll("input[data-dy]")) i.checked = !i.disabled && DY.picked.has(i.dataset.dy);
  const bar = list.querySelector(".dy-bar"), b = dyBar(s);
  if (bar._html !== b) bar.innerHTML = bar._html = b;
}

function dyHead(users) {
  const st = DY.status, lg = st?.login || {}, s = dyScanNow(), running = s?.status === "running";
  const sec = dySec(users[0]), who = dyName(s);
  const parts = [];
  parts.push(`<div class="dy-title">${ic("users", "sm")}<b>Trang user Douyin${who ? ` · ${esc(who)}` : ""}</b>
    <span class="small faint ellipsis">${esc(sec.slice(0, 14))}…</span>${users.length > 1 ? `<span class="pill warn" title="Mỗi lần đọc 1 trang user — các trang khác dán lại sau">chỉ đọc trang đầu</span>` : ""}</div>`);
  // đăng nhập
  if (!st) parts.push(`<p class="small faint">Đang kiểm tra đăng nhập Douyin…</p>`);
  else if (lg.window) parts.push(`<div class="callout info">${ic("phone")}<div class="grow"><b>Quét mã QR trong cửa sổ Chrome vừa mở</b>
      <p class="small">Mở app Douyin → Tôi → ☰ → Quét mã. Douyin đòi xác minh thêm thì tự làm trong cửa sổ đó. Đăng nhập xong cửa sổ tự đóng.</p></div>
      <button class="btn sm ghost" data-action="dy-login-close">Đóng cửa sổ</button></div>`);
  else if (!lg.logged_in) parts.push(`<div class="callout warn">${ic("lock")}<div class="grow"><b>Cần đăng nhập Douyin</b>
      <p class="small">Douyin chỉ cho xem danh sách video của user khi đã đăng nhập. Gami mở 1 cửa sổ Chrome riêng (không đụng Chrome của bạn) để bạn quét QR bằng app Douyin — nên dùng tài khoản Douyin phụ.${lg.error ? `<br>Lần trước: ${esc(lg.error)}` : ""}</p></div>
      <button class="btn sm primary" data-action="dy-login">${ic("phone")}Đăng nhập Douyin</button></div>`);
  else parts.push(`<div class="small muted dy-login-ok">${ic("check-circle", "sm")}Đã đăng nhập Douyin${lg.nickname ? ` · ${esc(lg.nickname)}` : ""}
      <button class="link small" data-action="dy-login" title="Mở lại cửa sổ Chrome của Gami: đăng nhập tài khoản khác hoặc tự xác minh captcha">Đăng nhập lại</button></div>`);
  // lấy danh sách
  if (st && !lg.window) {
    parts.push(`<div class="dy-ctl">
      <span class="small muted">Lấy</span>
      <div class="num"><button type="button" data-action="dy-step" data-arg="-10" aria-label="Giảm">−</button><input type="number" id="dy-limit" min="1" max="${DY_MAX}" value="${DY.limit}" aria-label="Số video"><button type="button" data-action="dy-step" data-arg="10" aria-label="Tăng">+</button></div>
      <span class="small muted">video mới nhất chưa làm</span><span class="spacer"></span>
      ${running ? `<button class="btn sm" data-action="dy-stop">${ic("pause")}Dừng</button>`
        : `<button class="btn sm ${s ? "" : "primary"}" data-action="dy-scan" ${lg.logged_in ? "" : "disabled title=\"Đăng nhập Douyin trước\""}>${ic(s ? "refresh" : "list")}${s ? "Đọc lại" : "Lấy danh sách video"}</button>`}
    </div>`);
  }
  if (DY.err) parts.push(`<div class="small lk-err">${esc(DY.err)}</div>`);
  if (running) {
    parts.push(`<div class="bar lk-bar indet" style="margin-top:10px"><i></i></div>
      <div class="small muted" style="margin-top:6px">Đang đọc trang user${who ? ` ${esc(who)}` : ""}… ${s.scanned ? `đã xem ${s.scanned} video · ${s.fresh} chưa làm` : s.retry ? `Douyin đang chặn tạm danh sách video — mở lại Chrome để thử lại (lần ${s.retry})` : "mở trang Douyin"}</div>`);
  } else if (s?.status === "failed") {
    parts.push(`<div class="callout err" style="margin-top:10px">${ic("alert")}<div class="grow"><b>Không đọc được trang user</b><p class="small">${esc(s.error)}</p></div>
      ${s.need_login ? `<button class="btn sm" data-action="dy-login">Đăng nhập Douyin</button>` : ""}</div>`);
  } else if (s?.status === "done") {
    const all = s.videos.length, fresh = dyFresh(s).length, imgs = s.videos.filter((v) => v.kind !== "video").length;
    const total = s.user?.aweme_count;
    const end = { want: `còn video cũ hơn — tăng số rồi bấm Đọc lại để xem thêm`, stall: "Douyin ngừng trả thêm video", timeout: "hết thời gian đọc", stop: "đã dừng" }[s.end];
    parts.push(`<p class="small muted dy-sum">Đã đọc ${all}${total ? `/${total}` : ""} video · ${fresh} chưa làm${all - fresh - imgs > 0 ? ` · ${all - fresh - imgs} đã làm / đang làm (bỏ qua)` : ""}${imgs ? ` · ${imgs} bài ảnh (bỏ qua)` : ""}${end ? ` · ${end}` : ""}</p>`);
  }
  return parts.join("");
}

function dyRows(s) {
  return s.videos.map((v) => {
    const j = v.job, img = v.kind !== "video", off = v.taken || img || s.status === "running";
    const d = v.create_time ? new Date(v.create_time * 1000) : null;
    const note = img ? `<span class="pill">bài ảnh</span>`
      : j && LK_ACTIVE.has(j.status) ? `<span class="pill warn">đang làm · việc #${j.id}</span>`
      : j && j.status === "done" ? `<span class="pill ok" title="Đã làm — không tạo lại">${ic("check", "sm")}đã làm · ${j.post_id ? `bài #${j.post_id}` : `việc #${j.id}`}</span>`
      : j ? `<span class="pill" title="Chọn để làm lại">${j.status === "failed" ? "lần trước lỗi" : "từng huỷ"} · việc #${j.id}</span>` : "";
    return `<label class="dy-vid ${off ? "off" : ""}">
      <input type="checkbox" class="check" data-dy="${esc(v.id)}" ${off ? "disabled" : ""}>
      <span class="dy-cover">${v.cover ? `<img loading="lazy" referrerpolicy="no-referrer" alt="" src="${esc(v.cover)}" onerror="this.remove()">` : ""}${v.duration ? `<span class="dy-dur">${duration(v.duration)}</span>` : ""}</span>
      <span class="grow" style="min-width:0"><span class="small clamp2">${esc(v.desc) || '<span class="faint">(không có mô tả)</span>'}</span>
        <span class="row small faint" style="gap:6px;margin-top:3px;flex-wrap:wrap">${d ? `<span>${pad(d.getDate())}/${pad(d.getMonth() + 1)}/${d.getFullYear()}</span>` : ""}${v.pinned ? `<span class="pill">ghim</span>` : ""}${note}</span></span>
      <a class="dy-open" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer" title="Mở trên Douyin" aria-label="Mở trên Douyin">${ic("external", "sm")}</a>
    </label>`;
  }).join("");
}
function dyBar(s) {
  const fresh = dyFresh(s), n = fresh.filter((v) => DY.picked.has(v.id)).length, dis = s.status === "running" ? "disabled" : "";
  return `<span class="small"><b>Đã chọn ${n}</b>/${fresh.length} video chưa làm</span><span class="spacer"></span>
    <button class="link small" data-action="dy-pick" ${dis}>Chọn ${Math.min(DY.limit, fresh.length)} mới nhất</button>
    <button class="link small" data-action="dy-pick-all" ${dis}>Chọn hết${fresh.length > DY_MAX ? ` (tối đa ${DY_MAX})` : ""}</button>
    <button class="link small" data-action="dy-pick-none">Bỏ chọn</button>`;
}

// ------------------------------------------------------------ thao tác
async function dyCall(path, body) {
  try {
    DY.err = "";
    const r = await api(path, { method: "POST", body });
    return r;
  } catch (e) { DY.err = e.message; return null; } finally { dyAfter(); }
}
Object.assign(ACTIONS, {
  "dy-login": async () => { const r = await dyCall("/api/douyin/login"); if (r) { DY.status = r; dyAfter(); } },
  "dy-login-close": async () => { const r = await dyCall("/api/douyin/login/close"); if (r) DY.status = r; dyLoad(); },
  "dy-scan": async () => {
    const url = dyUsers()[0];
    if (!url) return;
    DY.picked.clear();
    const r = await dyCall("/api/douyin/user-scan", { url, limit: DY.limit });
    if (r) { dyTake(r); dyLoad(); }
  },
  "dy-stop": async () => { const s = DY.scan; if (s) { const r = await dyCall(`/api/douyin/user-scan/${s.id}/stop`); if (r) dyTake(r); } },
  "dy-step": (el) => dySetLimit(Math.round((DY.limit + Number(el.dataset.arg)) / 10) * 10),
  "dy-pick": () => { dyPickNewest(); dyAfter(); },
  "dy-pick-all": () => { DY.picked = new Set(dyFresh(dyScanNow()).slice(0, DY_MAX).map((v) => v.id)); dyAfter(); },
  "dy-pick-none": () => { DY.picked.clear(); dyAfter(); },
});
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.dataset?.dy) { if (t.checked) DY.picked.add(t.dataset.dy); else DY.picked.delete(t.dataset.dy); dyAfter(); }
  else if (t.id === "dy-limit") { dySetLimit(Math.round(Number(t.value)) || 20); t.value = DY.limit; }
});
document.addEventListener("keydown", (e) => {
  if (e.target.id === "dy-limit" && e.key === "Enter") { e.preventDefault(); e.target.blur(); }
});
