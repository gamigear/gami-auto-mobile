// ============================================================ THEO DÕI KÊNH
// Danh sách trang user Douyin / Xiaohongshu (rednote) đang theo dõi (gami/app/follows.py): mỗi ngày Gami quét video mới
// của từng kênh, video mới
// đi qua đúng luồng "Từ link" (tải, lồng tiếng hoặc không, chuyển khung 9:16, caption gợi ý + hashtag kênh) và thành
// bài nháp — không tự hẹn giờ, không tự đăng. Nạp sau link.js (dùng chung LK, LK_FRAMES, LK_STYLES, lkAccounts…).

const FW = {
  data: null, json: "", timer: 0, err: "", busy: new Set(),
  open: new Set(),            // kênh đang mở danh sách video
  videos: {},                 // id kênh → video đã thấy (GET /api/follows/<id>/videos)
  form: { url: "", account: null, dub: false, style: "dialogue", frame: "blur", visibility: "public", max: 5, at: "", backfill: 5 },
};
const FW_MAX = 30;
const fwList = () => FW.data?.follows || [];
const fwBad = (f) => f.enabled && ["error", "need_login"].includes(f.last_status);
// số trên thanh bên: kênh lỗi (đỏ), không thì số kênh đang theo dõi
function fwNav() {
  const bad = fwList().filter(fwBad).length;
  return { count: bad || fwList().filter((f) => f.enabled).length || "", alert: bad > 0, title: bad ? `${bad} kênh theo dõi quét lỗi` : "" };
}
const fwName = (f) => f.nickname || "Đang lấy tên kênh…";
// nền tảng: tên hiện, đường dẫn API đăng nhập, cách mở máy quét QR trong app
const FW_SITES = {
  douyin: { name: "Douyin", api: "douyin", login: "login", scan: "Mở app Douyin → Tôi → ☰ → Quét mã." },
  xhs: { name: "rednote", api: "xhs", login: "xhs_login", scan: "Mở app 小红书 (Xiaohongshu / rednote) → ☰ góc trên trái → 扫一扫 (Quét) rồi quét mã trong cửa sổ." },
};
const fwSite = (f) => FW_SITES[f.platform] || FW_SITES.douyin;
const fwDate = (t) => { const d = new Date(t * 1000); return `${pad(d.getDate())}/${pad(d.getMonth() + 1)} ${hm(d)}`; };
const fwWhen = (iso) => { const d = parse(iso); return d ? `${hm(d)} ${dayLc(d)}` : ""; };

// ------------------------------------------------------------ tải dữ liệu
async function fwPoll() {
  clearTimeout(FW.timer);
  const here = route().path === "follow";
  if (!document.hidden) {
    try {
      const d = await api("/api/follows");
      FW.err = "";
      fwApply(d);
      if (here) await Promise.all([...FW.open].map(fwLoadVideos));
    } catch (e) { FW.err = e.message; if (here) fwRenderHead(); }
  }
  const busy = FW.data?.scanner?.current || FW.data?.scanner?.inflight || FW.data?.login?.window || FW.data?.xhs_login?.window;
  clearTimeout(FW.timer);         // fwCall cũng gọi fwPoll: giữ đúng 1 vòng hỏi
  FW.timer = setTimeout(fwPoll, here ? (busy ? 3000 : 8000) : 60000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden && route().path === "follow") fwPoll(); });

function fwApply(d) {
  const json = JSON.stringify(d);
  if (json === FW.json) return;
  Object.assign(FW, { data: d, json });
  renderNav();
  if (route().path === "follow") { fwRenderHead(); fwRenderList(); }
}
async function fwLoadVideos(id) {
  try { FW.videos[id] = await api(`/api/follows/${id}/videos`); } catch (e) { FW.videos[id] = { error: e.message }; }
  fwFillVideos(fwList().find((f) => f.id === id));
}
// danh sách video của 1 kênh: chỉ vẽ lại khi đổi (giữ vị trí cuộn, ảnh bìa đã tải)
function fwFillVideos(f) {
  const box = f && $(`#fw-vids-${f.id}`);
  if (!box) return;
  const html = fwVideos(f);
  if (box._html === html) return;
  const top = box.querySelector(".fw-vids")?.scrollTop || 0;
  box.innerHTML = box._html = html;
  const v = box.querySelector(".fw-vids");
  if (v) v.scrollTop = top;
}

// ------------------------------------------------------------ trang
VIEWS.follow = (q, first) => {
  if (!first && $("#fw-page")) { fwRenderHead(); fwRenderList(); return; }
  const F = FW.form;
  if (F.account && !lkAccounts().some((a) => a.id === F.account)) F.account = null;
  if (!F.at) F.at = FW.data?.scanner?.default_at || "06:00";
  $("#view").innerHTML = `
    <div class="page-head" id="fw-page">
      <div><h1>Theo dõi kênh</h1><p>Mỗi ngày Gami quét trang user Douyin / Xiaohongshu (rednote) bạn theo dõi. Video mới tự đi qua luồng “Từ link” — tải, lồng tiếng (nếu bật), chuyển khung 9:16, caption gợi ý + hashtag kênh — và thành <b>bài nháp</b>. Không tự hẹn giờ, không tự đăng.</p></div>
      <div class="spacer"></div>
      <div class="page-actions"><button class="btn" data-action="fw-scan-all" id="fw-scan-all">${ic("refresh")}Quét tất cả ngay</button></div>
    </div>
    <div id="fw-head"></div>
    <div class="fw-layout">
      <section class="card step fw-add" id="fw-form">
        <div class="step-head"><span class="step-no">${ic("plus", "sm")}</span><div class="grow"><h2>Thêm kênh</h2><p>Dán link trang user Douyin (douyin.com/user/…, v.douyin.com/…) hoặc Xiaohongshu / rednote (xiaohongshu.com/user/profile/…, rednote.com/user/profile/…, xhslink.com/…)</p></div></div>
        <input class="input" id="fw-url" value="${esc(F.url)}" placeholder="https://www.douyin.com/user/MS4wLjABAAAA… hoặc https://www.xiaohongshu.com/user/profile/…" autocomplete="off">
        <p class="small faint fw-note">${ic("info", "sm")}rednote chỉ cho xem bài của user khi đã đăng nhập: bấm “Đăng nhập rednote” phía trên, quét QR bằng app 小红书. Chỉ kéo bài video, bỏ qua bài ảnh.</p>
        <div class="grid2" style="margin-top:14px">
          <div class="field"><label for="fw-acc">Kênh nhận bài</label><select class="select" id="fw-acc">${fwAccOptions(F.account)}</select>
            <span class="hint">Hashtag kênh (trang Tài khoản) tự thêm vào caption, cả caption tối đa ${tagLimit() || 4} hashtag</span></div>
          <div class="field"><label>Ai được xem</label>${fwSeg("fw-vis", F.visibility, Object.entries(VIS).map(([k, v]) => [k, v.label, v.icon]))}</div>
        </div>
        <label class="row lk-dub" style="cursor:pointer;margin-top:16px"><span class="switch"><input type="checkbox" id="fw-dub" ${F.dub ? "checked" : ""}><span></span></span><span><b>Dịch &amp; lồng tiếng Việt</b> <span class="small faint">· qua KrillinAI, chỉ gửi khi Krillin rảnh — việc dán tay được làm trước</span></span></label>
        <div class="field" id="fw-style-box" style="margin-top:12px" ${F.dub ? "" : "hidden"}><label>Loại video</label>${fwSeg("fw-style", F.style, Object.entries(LK_STYLES).map(([k, [l]]) => [k, l]))}<span class="hint" id="fw-style-hint">${esc(LK_STYLES[F.style][1])}</span></div>
        <div class="field" style="margin-top:12px"><label>Video ngang → khung dọc 9:16</label>${fwSeg("fw-frame", F.frame, Object.entries(LK_FRAMES).map(([k, [l]]) => [k, l]))}<span class="hint" id="fw-frame-hint">${esc(LK_FRAMES[F.frame][1])}</span></div>
        <div class="fw-nums">
          <div class="field"><label for="fw-max">Tối đa mỗi lần quét</label><div class="row" style="gap:8px">${fwNum("fw-max", F.max, 1)}<span class="small muted">video mới nhất</span></div></div>
          <div class="field"><label for="fw-at">Giờ quét mỗi ngày</label><input class="input fw-time" type="time" id="fw-at" value="${esc(F.at)}"></div>
          <div class="field"><label for="fw-backfill">Lần đầu lấy luôn</label><div class="row" style="gap:8px">${fwNum("fw-backfill", F.backfill, 0)}<span class="small muted">video mới nhất đang có</span></div></div>
        </div>
        <p class="small faint" style="margin:10px 0 0">Lần đầu = 0: chỉ ghi mốc, từ mai mới lấy video đăng sau hôm nay. Video quá số mỗi lần quét được ghi lại, bấm “Kéo về” trong danh sách video nếu muốn.</p>
        <div class="row" style="margin-top:16px;gap:10px"><button class="btn primary" data-action="fw-add" id="fw-add">${ic("plus")}Theo dõi kênh này</button><span class="small lk-err" id="fw-add-err"></span></div>
      </section>
      <div class="fw-items" id="fw-list"></div>
    </div>`;
  fwRenderHead(); fwRenderList();
  if (first || !FW.data) fwPoll();
};

const fwSeg = (name, val, opts) => `<div class="seg block" role="radiogroup">${opts.map(([v, l, i]) => `<label><input type="radio" name="${name}" value="${v}" ${v === val ? "checked" : ""}>${i ? ic(i, "sm") : ""}${l}</label>`).join("")}</div>`;
const fwNum = (id, val, min, attrs = "") => `<div class="num"><button type="button" data-action="fw-step" data-arg="${id}:-1" ${attrs} aria-label="Giảm">−</button><input type="number" id="${id}" min="${min}" max="${FW_MAX}" value="${val}" ${attrs}><button type="button" data-action="fw-step" data-arg="${id}:1" ${attrs} aria-label="Tăng">+</button></div>`;
function fwAccOptions(sel, gone) {
  const list = lkAccounts();
  return `<option value="" ${sel ? "" : "selected"}>Nháp chung — chọn kênh sau</option>
    ${gone ? `<option value="${gone.id}" selected disabled>${esc(handle(gone))} (đã xoá / không dùng được)</option>` : ""}
    ${list.map((a) => `<option value="${a.id}" ${a.id === sel ? "selected" : ""} ${a.active || a.id === sel ? "" : "disabled"}>${esc(handle(a))} · ${esc(appName(a.platform))}${a.label ? ` · ${esc(a.label)}` : ""}${a.active ? "" : " (đang tắt)"}</option>`).join("")}`;
}

// trạng thái chung: đăng nhập Douyin / rednote, luồng quét, video đang làm
function fwRenderHead() {
  const box = $("#fw-head");
  if (!box) return;
  const d = FW.data, sc = d?.scanner || {}, parts = [], line = [];
  if (FW.err) parts.push(`<div class="callout err">${ic("alert")}<div class="grow"><b>Không tải được danh sách theo dõi</b><p class="small">${esc(FW.err)}</p></div></div>`);
  if (!d) { box.innerHTML = parts.join("") || `<p class="small faint">Đang tải…</p>`; return; }
  if (!sc.enabled) parts.push(`<div class="callout warn">${ic("pause")}<div class="grow"><b>Lịch quét đang tắt</b><p class="small">App chạy với GAMI_FOLLOW=0 — chỉ quản lý danh sách, không tự quét.</p></div></div>`);
  for (const [key, s] of Object.entries(FW_SITES)) {
    const lg = d[s.login] || {}, arg = `data-arg="${key}"`;
    // nhắc đăng nhập to chỉ khi có kênh của nền tảng đó (Douyin: cả khi chưa theo dõi kênh nào)
    const used = fwList().some((f) => fwSite(f) === s) || (key === "douyin" && !fwList().length);
    if (lg.window) parts.push(`<div class="callout info">${ic("phone")}<div class="grow"><b>Quét mã QR ${s.name} trong cửa sổ Chrome vừa mở</b>
        <p class="small">${s.scan} Đăng nhập xong cửa sổ tự đóng, các kênh đang chờ đăng nhập được quét lại ngay.</p></div>
        <button class="btn sm ghost" data-action="fw-login-close" ${arg}>Đóng cửa sổ</button></div>`);
    else if (!lg.logged_in && used) parts.push(`<div class="callout warn">${ic("lock")}<div class="grow"><b>Cần đăng nhập ${s.name}</b>
        <p class="small">${s.name} chỉ cho xem danh sách video của user khi đã đăng nhập. Gami mở 1 cửa sổ Chrome riêng để bạn quét QR bằng app ${key === "xhs" ? "小红书" : "Douyin"} — nên dùng tài khoản phụ.${lg.error ? `<br>Lần trước: ${esc(lg.error)}` : ""}</p></div>
        <button class="btn sm primary" data-action="fw-login" ${arg}>${ic("phone")}Đăng nhập ${s.name}</button></div>`);
    else if (lg.logged_in) line.push(`${ic("check-circle", "sm")}Đã đăng nhập ${s.name}${lg.nickname ? ` · ${esc(lg.nickname)}` : ""} <button class="link small" data-action="fw-login" ${arg} title="Mở lại cửa sổ Chrome của Gami: đăng nhập tài khoản khác hoặc tự xác minh captcha">Đăng nhập lại</button>`);
    else line.push(`${ic("lock", "sm")}Chưa đăng nhập ${s.name} <button class="link small" data-action="fw-login" ${arg} title="Cần khi theo dõi kênh ${s.name}">Đăng nhập ${s.name}</button>`);
  }
  const cur = sc.current && fwList().find((f) => f.id === sc.current);
  if (cur) line.push(`${ic("refresh", "sm spin")}Đang quét ${esc(fwName(cur))}${cur.progress?.scanned ? ` · đã xem ${cur.progress.scanned} video` : ""}`);
  else if (sc.waiting) line.push(`${ic("clock", "sm")}${esc(sc.waiting)}`);
  if (sc.inflight) {
    const f = fwList().find((x) => x.id === sc.inflight.follow_id);
    line.push(`${ic("link", "sm")}Đang làm 1 video${f ? ` của ${esc(fwName(f))}` : ""} · <a class="link" href="#/link">việc #${sc.inflight.job_id}</a>`);
  }
  const q = fwList().reduce((n, f) => n + f.counts.queued, 0);
  if (q) line.push(`${ic("list", "sm")}${q} video chờ đưa sang Từ link — mỗi lần 1 video, khi không còn việc Từ link nào chạy và Krillin rảnh`);
  if (line.length) parts.push(`<div class="small muted fw-line">${line.map((l) => `<span>${l}</span>`).join("")}</div>`);
  box.innerHTML = parts.join("");
  const all = $("#fw-scan-all");
  if (all) all.disabled = !fwList().some((f) => f.enabled);
}

// mỗi kênh 1 thẻ; thẻ đang có ô số / giờ đang sửa thì chưa vẽ lại để khỏi mất chữ đang gõ
const fwEditing = (el) => el.contains(document.activeElement) && document.activeElement.matches("input[type=number], input[type=time]");
function fwRenderList() {
  const box = $("#fw-list");
  if (!box) return;
  const list = fwList();
  if (!FW.data) { box.innerHTML = `<div class="card skel" style="height:180px"></div>`; return; }
  if (!list.length) {
    box.innerHTML = `<div class="card">${emptyBox("users", "Chưa theo dõi kênh nào", "Dán link trang user Douyin hoặc Xiaohongshu (rednote) vào ô bên cạnh. Mỗi ngày Gami tự quét kênh đó và kéo video mới về thành bài nháp.")}</div>`;
    return;
  }
  if (!box.querySelector("[data-fw-item]")) box.innerHTML = "";
  const keep = new Set(list.map((f) => String(f.id)));
  for (const el of box.querySelectorAll("[data-fw-item]")) if (!keep.has(el.dataset.fwItem)) el.remove();
  let prev = null;
  for (const f of list) {
    let el = box.querySelector(`[data-fw-item="${f.id}"]`);
    const html = fwItem(f);
    if (!el) {
      const tmp = document.createElement("div");
      tmp.innerHTML = html;
      el = tmp.firstElementChild;
      el._html = html;
      if (prev) prev.after(el); else box.prepend(el);
    } else if (el._html !== html && !fwEditing(el)) {
      el.outerHTML = html;
      el = box.querySelector(`[data-fw-item="${f.id}"]`);
      el._html = html;
    }
    fwFillVideos(f);
    prev = el;
  }
}

function fwItem(f) {
  const o = f.options || {}, c = f.counts, a = f.account, busy = FW.busy.has(f.id), open = FW.open.has(f.id), site = fwSite(f);
  const live = a && !a.deleted_at && lkAccounts().some((x) => x.id === a.id);
  const av = `<span class="fw-av">${esc(initials(f.nickname || "?"))}${f.avatar ? `<img alt="" referrerpolicy="no-referrer" src="${esc(f.avatar)}" onerror="this.remove()">` : ""}</span>`;
  // lần quét gần nhất / lỗi
  let last;
  if (f.scanning) last = `<span class="fw-ok">${ic("refresh", "sm spin")}Đang quét${f.progress?.scanned ? ` · đã xem ${f.progress.scanned} video` : "…"}</span>`;
  else if (f.last_status === "need_login") last = `<span class="lk-err">${ic("lock", "sm")}${esc(f.last_error || `Chưa đăng nhập ${site.name}`)} — đăng nhập xong Gami quét lại ngay</span>`;
  else if (f.last_status === "error") last = `<span class="lk-err">${ic("alert", "sm")}Quét lỗi ${f.last_scan_at ? `<span data-rel="${f.last_scan_at}">${rel(f.last_scan_at)}</span>` : ""}${f.fails > 1 ? ` (lần ${f.fails})` : ""}: ${esc(f.last_error)}${f.next_try_at ? ` · thử lại ${fwWhen(f.next_try_at)}` : " · thôi thử lại hôm nay"}</span>`;
  else if (f.last_status === "ok") last = `<span>Quét <span data-rel="${f.last_scan_at}">${rel(f.last_scan_at)}</span> · ${f.last_new ? `<b>${f.last_new} video mới</b>` : "không có video mới"}</span>`;
  else last = `<span class="faint">Chưa quét lần nào</span>`;
  const next = !f.enabled ? `<span class="faint">Tạm dừng theo dõi</span>`
    : f.scanning || (f.last_status === "error" && f.next_try_at) ? "" : `<span class="faint">Lần quét tới: ${f.next_scan && parse(f.next_scan) <= new Date() ? "ngay khi tới lượt" : esc(fwWhen(f.next_scan))}</span>`;
  const stats = [c.queued && `${c.queued} chờ`, c.active && `${c.active} đang làm`, c.done && `${c.done} đã thành bài`, c.failed && `<span class="lk-err">${c.failed} lỗi/huỷ</span>`, c.skipped && `${c.skipped} bỏ qua`].filter(Boolean);
  const sel = (key, opts, val, dis = "") => `<select class="select sm" data-fw="${f.id}" data-fk="${key}" ${dis}>${opts.map(([v, l]) => `<option value="${v}" ${v === val ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  return `<article class="card fw-item ${f.enabled ? "" : "off"} ${fwBad(f) ? "bad" : ""}" data-fw-item="${f.id}">
    <div class="fw-top">${av}
      <div class="grow" style="min-width:0">
        <div class="row" style="gap:8px;min-width:0"><a class="fw-name ellipsis" href="${esc(f.url)}" target="_blank" rel="noopener noreferrer" title="Mở trang user trên ${site.name}">${esc(fwName(f))}</a>
          <span class="small faint nowrap">${site.name}${f.video_count ? ` · ${f.video_count} ${f.platform === "xhs" ? "bài" : "video"}` : ""}</span></div>
        <div class="small muted fw-status">${last}${next}</div>
      </div>
      <label class="switch" title="${f.enabled ? "Đang theo dõi — bấm để tạm dừng" : "Đang tạm dừng — bấm để theo dõi lại"}"><input type="checkbox" data-fw="${f.id}" data-fk="enabled" ${f.enabled ? "checked" : ""} aria-label="Theo dõi kênh"><span></span></label>
    </div>
    <div class="fw-set">
      <div class="field"><label>Kênh nhận bài</label><select class="select sm" data-fw="${f.id}" data-fk="account">${fwAccOptions(live ? a.id : null, a && !live ? a : null)}</select></div>
      <div class="field"><label>Lồng tiếng</label><label class="row small" style="cursor:pointer;gap:8px;min-height:32px"><span class="switch"><input type="checkbox" data-fw="${f.id}" data-fk="dub" ${f.dub ? "checked" : ""}><span></span></span>${f.dub ? "Dịch &amp; lồng tiếng" : "Giữ tiếng gốc"}</label></div>
      ${f.dub ? `<div class="field"><label>Loại video</label>${sel("style", Object.entries(LK_STYLES).map(([k, [l]]) => [k, l]), o.style || "dialogue")}</div>` : ""}
      <div class="field"><label>Khung 9:16</label>${sel("frame", Object.entries(LK_FRAMES).map(([k, [l]]) => [k, l]), o.frame || "blur")}</div>
      <div class="field"><label>Ai được xem</label>${sel("visibility", Object.entries(VIS).map(([k, v]) => [k, v.label]), f.visibility)}</div>
      <div class="field"><label>Tối đa / lần</label><input class="input sm fw-n" type="number" min="1" max="${FW_MAX}" value="${f.max_videos}" data-fw="${f.id}" data-fk="max_videos"></div>
      <div class="field"><label>Giờ quét</label><input class="input sm fw-time" type="time" value="${esc(f.scan_at)}" data-fw="${f.id}" data-fk="scan_at"></div>
    </div>
    <div class="row fw-acts">
      <button class="btn sm ghost fw-toggle" data-action="fw-videos" data-id="${f.id}" aria-expanded="${open}">${ic("right", "sm")}Video đã thấy${stats.length ? ` <span class="small faint">· ${stats.join(" · ")}</span>` : ""}</button>
      <span class="spacer"></span>
      <button class="btn sm" data-action="fw-scan" data-id="${f.id}" ${!f.enabled || f.scanning || busy ? "disabled" : ""} title="${f.enabled ? "Quét kênh này ngay, không đợi tới giờ" : "Bật theo dõi để quét"}">${ic("refresh")}Quét ngay</button>
      <button class="btn sm ghost danger icon-only" data-action="fw-delete" data-id="${f.id}" title="Bỏ theo dõi kênh" aria-label="Bỏ theo dõi">${ic("trash")}</button>
    </div>
    ${open ? `<div class="fw-vids-box" id="fw-vids-${f.id}"></div>` : ""}
  </article>`;
}

function fwVideos(f) {
  const vs = f && FW.videos[f.id];
  if (!vs) return `<p class="small faint">Đang tải…</p>`;
  if (vs.error) return `<p class="small lk-err">${esc(vs.error)}</p>`;
  if (!vs.length) return `<p class="small faint">${f.last_scan_at ? "Chưa kéo video nào. Lần quét đầu chỉ ghi mốc khi “Lần đầu lấy luôn” = 0 — video đăng sau mốc sẽ hiện ở đây." : "Chưa quét lần nào."}</p>`;
  return `<div class="fw-vids">${vs.map((v) => {
    let st = "", act = "";
    if (v.status === "queued") {
      st = `<span class="pill info">${ic("clock", "sm")}Chờ đưa sang Từ link</span>`;
      act = `<button class="link small" data-action="fw-video" data-id="${f.id}" data-arg="${v.id}:drop">Bỏ</button>`;
    } else if (v.status === "job") {
      const s = !f.dub && v.job_status === "submitted" ? { label: "Chờ tải video", cls: "s-scheduled" } : LK[v.job_status] || { label: v.job_status || "Việc đã xoá", cls: "s-draft" };
      st = `<span class="status ${s.cls}">${esc(s.label)}</span>${LK_ACTIVE.has(v.job_status) && v.job_stage ? `<span class="small faint ellipsis">${esc(v.job_stage)}</span>` : ""}`;
      if (v.post_id && post(v.post_id)) act = `<button class="link small" data-action="open-post" data-id="${v.post_id}">Bài #${v.post_id}</button>`;
      else if (v.link_job_id) act = `<a class="link small" href="#/link">Việc #${v.link_job_id}</a>`;
      if (v.job_status === "failed" && v.job_error) st += `<span class="small lk-err ellipsis" title="${esc(v.job_error)}">${esc(v.job_error)}</span>`;
    } else if (v.status === "skipped" && v.reason === "taken") {
      st = `<span class="pill ok" title="Video này đã làm qua Từ link — không kéo trùng">${ic("check", "sm")}Đã có việc Từ link${v.link_job_id ? ` #${v.link_job_id}` : ""}</span>`;
    } else if (v.status === "skipped") {
      st = `<span class="pill" title="Quá số video mỗi lần quét">Bỏ qua · quá số mỗi lần</span>`;
      act = `<button class="link small" data-action="fw-video" data-id="${f.id}" data-arg="${v.id}:pull">Kéo về</button>`;
    } else if (v.status === "canceled") {
      st = `<span class="pill">Đã bỏ</span>`;
      act = `<button class="link small" data-action="fw-video" data-id="${f.id}" data-arg="${v.id}:pull">Kéo về</button>`;
    }
    return `<div class="fw-vid">
      <span class="dy-cover">${v.cover ? `<img loading="lazy" referrerpolicy="no-referrer" alt="" src="${esc(v.cover)}" onerror="this.remove()">` : ""}${v.duration ? `<span class="dy-dur">${duration(v.duration)}</span>` : ""}</span>
      <span class="grow" style="min-width:0"><span class="small clamp2">${esc(v.descr) || '<span class="faint">(không có mô tả)</span>'}</span>
        <span class="row small faint" style="gap:6px;margin-top:4px;flex-wrap:wrap">${v.create_time ? `<span>${fwDate(v.create_time)}</span>` : ""}${st}${act}</span></span>
      <a class="dy-open" href="${esc(v.url)}" target="_blank" rel="noopener noreferrer" title="Mở trên ${fwSite(f).name}" aria-label="Mở trên ${fwSite(f).name}">${ic("external", "sm")}</a>
    </div>`;
  }).join("")}</div>`;
}

// ------------------------------------------------------------ thao tác
async function fwCall(path, opts, id) {
  if (id) { FW.busy.add(id); fwRenderList(); }
  try { return await api(path, opts); } catch (e) { fail(e); return null; } finally { if (id) FW.busy.delete(id); await fwPoll(); }
}
async function fwPatch(id, body) {
  const r = await fwCall(`/api/follows/${id}`, { method: "PATCH", body });
  if (r) toast(`Đã lưu cài đặt ${r.nickname || "kênh"}`);
  return r;
}
function fwReadForm() {
  const F = FW.form, v = (n) => $(`input[name=${n}]:checked`)?.value;
  const num = (id, min) => Math.max(min, Math.min(FW_MAX, Math.round(Number($(`#${id}`)?.value)) || min));
  Object.assign(F, { url: $("#fw-url").value.trim(), account: Number($("#fw-acc").value) || null, dub: $("#fw-dub").checked,
    style: v("fw-style") || F.style, frame: v("fw-frame") || F.frame, visibility: v("fw-vis") || F.visibility,
    max: num("fw-max", 1), at: $("#fw-at").value || F.at, backfill: num("fw-backfill", 0) });
  return F;
}
Object.assign(ACTIONS, {
  "fw-add": async (el) => {
    const F = fwReadForm(), err = $("#fw-add-err");
    if (!F.url) { err.textContent = "Dán link trang user Douyin hoặc Xiaohongshu (rednote)"; $("#fw-url").focus(); return; }
    el.disabled = true; err.textContent = "";
    try {
      const r = await api("/api/follows", { method: "POST", body: { url: F.url, account_id: F.account, dub: F.dub, style: F.style, frame: F.frame,
        visibility: F.visibility, max_videos: F.max, scan_at: F.at, backfill: F.backfill } });
      F.url = ""; $("#fw-url").value = "";
      toast(`Đã theo dõi kênh — đang quét lần đầu${F.backfill ? `, lấy luôn ${F.backfill} video mới nhất` : ""}`);
      FW.open.add(r.id);
    } catch (e) { err.textContent = e.message; }
    el.disabled = false;
    await fwPoll();
  },
  "fw-scan": (el) => fwCall(`/api/follows/${el.dataset.id}/scan`, { method: "POST" }, Number(el.dataset.id)),
  "fw-scan-all": async () => { const r = await fwCall("/api/follows/scan-all", { method: "POST" }); if (r) toast(`Quét ${r.count} kênh — lần lượt từng kênh`); },
  "fw-delete": async (el) => {
    const f = fwList().find((x) => x.id === Number(el.dataset.id));
    if (!f || !(await confirmBox({ title: `Bỏ theo dõi ${fwName(f)}?`, body: "Video đang chờ chưa kéo về sẽ bị bỏ. Bài nháp đã tạo giữ nguyên, và video đã thấy vẫn được nhớ — theo dõi lại kênh này cũng không kéo trùng.", ok: "Bỏ theo dõi", danger: true, icon: "trash" }))) return;
    if (await fwCall(`/api/follows/${f.id}`, { method: "DELETE" })) { FW.open.delete(f.id); delete FW.videos[f.id]; toast(`Đã bỏ theo dõi ${fwName(f)}`); }
  },
  "fw-videos": (el) => {
    const id = Number(el.dataset.id);
    if (FW.open.has(id)) FW.open.delete(id); else { FW.open.add(id); fwLoadVideos(id); }
    fwRenderList();
  },
  "fw-video": async (el) => {
    const id = Number(el.dataset.id), [vid, act] = el.dataset.arg.split(":");
    el.disabled = true;
    if (await fwCall(`/api/follows/${id}/videos/${vid}/${act}`, { method: "POST" })) {
      toast(act === "pull" ? "Đã xếp hàng video — Gami đưa sang Từ link khi tới lượt" : "Đã bỏ video");
      await fwLoadVideos(id);
    }
  },
  "fw-step": (el) => {
    const [id, d] = el.dataset.arg.split(":"), i = $(`#${id}`);
    i.value = Math.max(Number(i.min), Math.min(FW_MAX, (Number(i.value) || 0) + Number(d)));
  },
  "fw-login": async (el) => {
    const s = FW_SITES[el.dataset.arg] || FW_SITES.douyin, r = await fwCall(`/api/${s.api}/login`, { method: "POST" });
    if (r?.login?.window) toast(`Đã mở cửa sổ đăng nhập ${s.name}`, { type: "info" });
  },
  "fw-login-close": (el) => fwCall(`/api/${(FW_SITES[el.dataset.arg] || FW_SITES.douyin).api}/login/close`, { method: "POST" }),
});

// form thêm kênh: công tắc lồng tiếng / chữ phụ theo lựa chọn
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "fw-dub") { FW.form.dub = t.checked; $("#fw-style-box")?.toggleAttribute("hidden", !t.checked); }
  if (t.name === "fw-style") { FW.form.style = t.value; $("#fw-style-hint").textContent = LK_STYLES[t.value][1]; }
  if (t.name === "fw-frame") { FW.form.frame = t.value; $("#fw-frame-hint").textContent = LK_FRAMES[t.value][1]; }
  if (t.name === "fw-vis") FW.form.visibility = t.value;
  if (t.id === "fw-acc") FW.form.account = Number(t.value) || null;
  // cài đặt từng kênh: lưu ngay khi đổi
  const id = Number(t.dataset?.fw), k = t.dataset?.fk;
  if (!id || !k) return;
  if (k === "enabled" || k === "dub") fwPatch(id, { [k]: t.checked });
  else if (k === "account") fwPatch(id, t.value ? { account_id: Number(t.value) } : { clear_account: true });
  else if (k === "max_videos") {
    const n = Math.max(1, Math.min(FW_MAX, Math.round(Number(t.value)) || 1));
    t.value = n;
    fwPatch(id, { max_videos: n });
  } else if (k === "scan_at") { if (t.value) fwPatch(id, { scan_at: t.value }); }
  else fwPatch(id, { [k]: t.value });
});
document.addEventListener("input", (e) => { if (e.target.id === "fw-url") FW.form.url = e.target.value; });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  if (e.target.id === "fw-url") { e.preventDefault(); ACTIONS["fw-add"]($("#fw-add")); }
  else if (e.target.dataset?.fw && e.target.matches("input")) e.target.blur();
});

fwPoll();
