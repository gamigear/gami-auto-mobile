// ============================================================ NHẠC THAY ÂM GỐC
// Chọn nhạc trong danh sách "Yêu thích" / "Gần đây" của tài khoản đăng (đọc trên máy, gami/app/sounds.py) cho bài
// TikTok / Studio: ô "Âm thanh" ở drawer bài + khung soạn, mục trong Sửa nhanh, nhạc mặc định trên thẻ tài khoản.
// Giá trị của bài: "" = theo mặc định kênh, "original" = giữ âm gốc, chuỗi JSON = nhạc chọn
// {title, author, duration, tab, orig, music, fallback}. Nạp sau app.js, dùng chung S, ACTIONS, api(), openModal()…

const SND_TABS = { favorites: "Yêu thích", recent: "Gần đây" };
const SND_DUB_MUSIC = 40;       // bài lồng tiếng theo nhạc kênh: nhạc nhỏ hơn lời thoại (sounds.DUB_MUSIC)
const SND = { refreshing: {} };

const sndApps = () => S.state?.sound_apps || ["tiktok", "studio", "tiktok_island", "studio_island", "tiktok_xspace", "studio_xspace"];
const sndOk = (a) => !!a && sndApps().includes(a.platform);
const sndParse = (v) => {
  if (!v || v === "original" || v === "keep") return v || "";
  try { const o = JSON.parse(v); return o && o.title ? o : ""; } catch { return ""; }
};
const sndVol = (c) => (c.orig === 0 ? `tắt âm gốc · nhạc ${c.music}%` : `trộn · âm gốc ${c.orig}% · nhạc ${c.music}%`);
const sndName = (c) => `${c.title}${c.author ? ` – ${c.author}` : ""}`;

// Mô tả ngắn một giá trị nhạc của bài (theo kênh của tài khoản a)
function sndText(v, a, dubbed = false) {
  const c = sndParse(v);
  if (c === "keep") return "Giữ nguyên";
  if (c === "original") return "Giữ âm gốc";
  if (a && !sndOk(a)) return typeof c === "object" ? `♪ ${sndName(c)}` : "Giữ âm gốc";
  if (typeof c === "object") return `♪ ${sndName(c)} · ${sndVol(c)}`;
  if (!a) return "Theo kênh";
  const d = a.sounds?.default;
  if (!d) return "Theo kênh · giữ âm gốc";
  const dd = dubbed && d.orig === 0 ? { ...d, orig: 100, music: Math.min(d.music, SND_DUB_MUSIC) } : d;
  return `Theo kênh · ♪ ${sndName(d)} · ${sndVol(dd)}`;
}

// Cảnh báo của một giá trị nhạc với tài khoản a (null = ổn)
function sndWarn(v, a, dubbed = false) {
  const c = sndParse(v);
  if (typeof c !== "object") return null;
  if (a && !sndOk(a)) return `Chưa hỗ trợ chọn nhạc trên ${appName(a.platform)} — đổi về “Giữ âm gốc” hoặc chọn kênh TikTok / Studio.`;
  if (dubbed && c.orig === 0) return "Bài lồng tiếng: lời thoại nằm trong âm gốc — tắt âm gốc là mất lời thoại. Nên chọn “Trộn với âm gốc”.";
  if (a && !sndHas(a, c)) return `Nhạc này không có trong danh sách đã đọc của ${handle(a)} — lúc đăng không thấy thì bài ${c.fallback === "original" ? "giữ âm gốc" : "báo lỗi, không đăng"}.`;
  return null;
}
// Lỗi chặn lưu / đăng (nhạc chọn riêng trên app chưa hỗ trợ), null = ổn — dùng ở drawer + khung soạn
globalThis.soundIssue = (v, a) => (a && !sndOk(a) && typeof sndParse(v) === "object" ? `Chưa hỗ trợ chọn nhạc trên ${appName(a.platform)} — đổi âm thanh về “Giữ âm gốc”` : null);
globalThis.soundSummary = (v, a) => sndText(v, a);

// Ghi chú cho cửa sổ Sửa nhanh: v = giá trị bảng nhạc, ps = các bài, accId = kênh mới (null = giữ kênh của từng bài)
globalThis.soundBulkNotes = (v, ps, accId) => {
  if (v === null) return [["warn", "Chọn một bản nhạc trong danh sách, hoặc đổi sang “Giữ nguyên” / “Giữ âm gốc”."]];
  const c = sndParse(v);
  if (typeof c !== "object") return [];
  const out = [];
  const accOf = (p) => acc(accId || p.account_id);
  const bad = ps.filter((p) => accOf(p) && !sndOk(accOf(p))).length;
  if (bad) out.push(["warn", `${bad} bài ở kênh chưa hỗ trợ chọn nhạc (chỉ TikTok / Studio) — các bài đó giữ nguyên.`]);
  const miss = ps.filter((p) => accOf(p) && sndOk(accOf(p)) && !sndHas(accOf(p), c)).length;
  if (miss) out.push(["warn", `${miss} bài ở kênh chưa có nhạc này trong danh sách đã đọc — lúc đăng không thấy thì ${c.fallback === "original" ? "giữ âm gốc" : "báo lỗi, không đăng"}.`]);
  const dub = ps.filter((p) => p.source === "krillin").length;
  if (dub && c.orig === 0) out.push(["warn", `${dub} bài lồng tiếng — tắt âm gốc là mất lời thoại. Nên chọn “Trộn với âm gốc”.`]);
  return out;
};
const sndKey = (s) => `${(s.title || "").trim().toLowerCase()}\u0001${(s.author || "").trim().toLowerCase()}`;
// cùng tên + tác giả vẫn có thể là 2 nhạc khác nhau (khác thời lượng) — như SoundRow.is_ ở gami/tiktok_sound.py
const sndSame = (x, c) => sndKey(x) === sndKey(c) && (!x.duration || !c.duration || x.duration === c.duration);
const sndHas = (a, c) => ["favorites", "recent"].some((t) => (a.sounds?.[t] || []).some((s) => sndSame(s, c)));

// ------------------------------------------------------------ ô "Âm thanh" (drawer, khung soạn)
// id: id của ô ẩn chứa giá trị; opts.accFrom: selector của ô chọn tài khoản; opts.dubbed: bài lồng tiếng
globalThis.soundField = (id, value, a, opts = {}) => {
  const warn = sndWarn(value, a, opts.dubbed);
  const off = a && !sndOk(a) && !sndParse(value);
  return `<div class="field snd-field" data-snd="${id}" data-acc-from="${esc(opts.accFrom || "")}" data-dubbed="${opts.dubbed ? 1 : ""}" style="margin-top:14px">
    <label>${ic("music", "sm")}Âm thanh</label>
    <div class="snd-sum"><span class="grow small ellipsis ${off ? "faint" : ""}" title="${esc(sndText(value, a, opts.dubbed))}">${esc(sndText(value, a, opts.dubbed))}</span>
      <button class="btn sm" type="button" data-action="snd-pick" data-arg="${id}" ${off ? `disabled title="Chưa hỗ trợ chọn nhạc trên ${esc(appName(a.platform))}"` : ""}>${ic("music")}Đổi</button></div>
    ${warn ? `<span class="hint snd-warn">${ic("alert", "sm")}${esc(warn)}</span>` : ""}
    <input type="hidden" id="${id}" value="${esc(value || "")}"></div>`;
};

// Vẽ lại ô (đổi tài khoản / chọn nhạc xong) — giữ giá trị trong ô ẩn
globalThis.soundRefresh = (id, value, a) => {
  const box = $(`[data-snd="${id}"]`);
  if (!box) return;
  box.outerHTML = soundField(id, value ?? $(`#${id}`)?.value ?? "", a, { accFrom: box.dataset.accFrom, dubbed: !!box.dataset.dubbed });
};

// Dòng "Âm thanh" trong phần thông tin của drawer (cả bài đã chạy)
globalThis.soundFact = (p, a) => {
  if (!p.sound && !sndOk(a)) return "";
  return `<div class="fact"><span>Âm thanh</span><b class="small">${esc(sndText(p.sound, a, p.source === "krillin"))}</b></div>`;
};

// Tài khoản đang chọn ở ô chứa field
function sndFieldAcc(box) {
  const sel = box.dataset.accFrom && $(box.dataset.accFrom);
  return sel ? acc(Number(sel.value)) : null;
}

async function sndPickField(id) {
  const box = $(`[data-snd="${id}"]`), input = $(`#${id}`);
  if (!box || !input) return;
  const a = sndFieldAcc(box), dubbed = !!box.dataset.dubbed;
  const v = await pickSound({ value: input.value, account: a, mode: "post", dubbed });
  if (v === null) return;
  soundRefresh(id, v, a);
  $(`#${id}`).dispatchEvent(new Event("change", { bubbles: true }));
}

// ------------------------------------------------------------ bảng chọn nhạc
// mode: post (theo kênh / giữ âm gốc / chọn) · channel (nhạc mặc định: giữ âm gốc / chọn) · bulk (+ giữ nguyên)
function sndState(value, mode, dubbed) {
  const c = sndParse(value);
  const st = { mode: "pick", sel: null, tab: "favorites", q: "", orig: dubbed ? 100 : 0, music: dubbed ? 50 : 100, fallback: "fail", dubbed };
  if (c === "keep") st.mode = "keep";
  else if (c === "original") st.mode = "original";
  else if (c === "") st.mode = mode === "channel" ? "original" : mode === "bulk" ? "keep" : "channel";
  else Object.assign(st, { sel: { title: c.title, author: c.author || "", duration: c.duration || "" }, tab: c.tab || "favorites", orig: c.orig, music: c.music, fallback: c.fallback || "fail" });
  return st;
}

function sndValue(st, mode) {
  if (st.mode === "keep") return "keep";
  if (st.mode === "channel") return "";
  if (st.mode === "original") return mode === "channel" ? "" : "original";
  if (!st.sel) return null;
  return JSON.stringify({ ...st.sel, tab: st.tab, orig: st.orig, music: st.music, fallback: st.fallback });
}

function sndPanelHtml(st, a, mode) {
  const modes = [];
  if (mode === "bulk") modes.push(["keep", "Giữ nguyên"]);
  if (mode !== "channel") modes.push(["channel", "Theo kênh"]);
  modes.push(["original", "Giữ âm gốc"], ["pick", "Chọn nhạc"]);
  const seg = `<div class="seg block" role="radiogroup">${modes.map(([v, l]) => `<label><input type="radio" name="snd-mode" value="${v}" ${st.mode === v ? "checked" : ""}>${l}</label>`).join("")}</div>`;
  let body = "";
  if (st.mode === "channel") {
    body = `<p class="small muted snd-note">${a ? `Lúc chạy bài dùng nhạc mặc định của ${esc(handle(a))}: <b>${esc(sndText("", a, st.dubbed).replace(/^Theo kênh · /, ""))}</b>. Đổi ở thẻ tài khoản.` : "Lúc chạy bài dùng nhạc mặc định của kênh được chọn (đặt ở thẻ tài khoản)."}${st.dubbed && a?.sounds?.default?.orig === 0 ? " Bài lồng tiếng: Gami trộn nhạc với âm gốc thay vì tắt, để giữ lời thoại." : ""}</p>`;
  } else if (st.mode === "original") {
    body = `<p class="small muted snd-note">Không mở bảng nhạc, đăng với âm thanh gốc của video.</p>`;
  } else if (st.mode === "keep") {
    body = `<p class="small muted snd-note">Không đổi âm thanh của các bài.</p>`;
  } else if (!a) {
    body = `<div class="callout warn">${ic("alert")}<div>Chọn tài khoản trước — danh sách nhạc là của tài khoản đăng bài.</div></div>`;
  } else if (!sndOk(a)) {
    body = `<div class="callout warn">${ic("alert")}<div>Chưa hỗ trợ chọn nhạc trên ${esc(appName(a.platform))}. Đang làm cho TikTok và TikTok Studio (cả bản Island).</div></div>`;
  } else {
    const s = a.sounds || {}, busy = SND.refreshing[a.id];
    const list = (s[st.tab] || []).filter((x) => !st.q || `${x.title} ${x.author}`.toLowerCase().includes(st.q.toLowerCase()));
    const missing = st.sel && !sndHas(a, st.sel);
    body = `
      <div class="snd-src small"><span class="grow">Nhạc của <b>${esc(handle(a))}</b> · ${esc(appName(a.platform))}<br><span class="faint">${s.at ? `Đọc trên máy ${esc(when(s.at))}` : "Chưa đọc danh sách trên máy"}${s.error ? ` · lần làm mới gần nhất lỗi: ${esc(s.error)}` : ""}</span></span>
        <button class="btn sm" type="button" data-action="snd-refresh" data-id="${a.id}" ${busy ? "disabled" : ""}>${ic("refresh", busy ? "spin" : "")}${busy ? "Đang đọc trên máy…" : "Làm mới từ máy"}</button></div>
      ${busy ? `<p class="hint">Gami mở ${esc(appName(a.platform))} trên máy, vào màn chỉnh sửa bằng video mẫu, đọc 2 danh sách rồi thoát (không đăng, không lưu nháp) — khoảng 1 phút.</p>` : ""}
      <div class="row snd-tabs"><div class="seg" role="tablist">${Object.entries(SND_TABS).map(([k, l]) => `<label><input type="radio" name="snd-tab" value="${k}" ${st.tab === k ? "checked" : ""}>${l} <span class="faint">${(s[k] || []).length}</span></label>`).join("")}</div>
        <input class="input sm grow" id="snd-q" placeholder="Tìm tên nhạc, tác giả…" value="${esc(st.q)}" autocomplete="off"></div>
      <div class="snd-list" role="radiogroup">${list.length ? list.map((x) => `<label class="snd-row ${st.sel && sndSame(x, st.sel) ? "on" : ""}"><input type="radio" name="snd-sel" value="${esc(JSON.stringify(x))}" ${st.sel && sndSame(x, st.sel) ? "checked" : ""}>
          <span class="snd-ic">${ic("music", "sm")}</span><span class="grow"><b class="ellipsis">${esc(x.title)}</b><span class="small faint ellipsis">${esc(x.author || "—")}${x.duration ? ` · ${esc(x.duration)}` : ""}</span></span></label>`).join("")
        : `<div class="snd-empty small muted">${(s[st.tab] || []).length ? "Không có nhạc khớp ô tìm." : s.at ? `Tab ${SND_TABS[st.tab]} của tài khoản đang trống.` : "Bấm “Làm mới từ máy” để đọc danh sách nhạc của tài khoản (máy phải rảnh)."}</div>`}</div>
      ${missing ? `<div class="callout warn">${ic("alert")}<div>Đang chọn <b>${esc(sndName(st.sel))}</b> — không có trong danh sách vừa đọc của tài khoản này.</div></div>` : ""}
      <div class="field"><label>Âm gốc của video</label><div class="seg block" role="radiogroup">
        <label><input type="radio" name="snd-vmode" value="mute" ${st.orig === 0 ? "checked" : ""}>Tắt âm gốc</label>
        <label><input type="radio" name="snd-vmode" value="mix" ${st.orig > 0 ? "checked" : ""}>Trộn với âm gốc</label></div></div>
      ${st.dubbed && st.orig === 0 ? `<div class="callout warn">${ic("alert")}<div><b>Bài lồng tiếng</b> — lời thoại nằm trong âm gốc, tắt âm gốc là mất lời thoại. Nên chọn “Trộn với âm gốc”.</div></div>` : ""}
      <div class="grid2">
        ${st.orig > 0 ? `<div class="field"><label for="snd-orig">Âm gốc <b class="tnum" id="snd-orig-v" style="margin-left:auto">${st.orig}%</b></label><input type="range" class="snd-range" id="snd-orig" min="5" max="200" step="5" value="${st.orig}"></div>` : ""}
        <div class="field"><label for="snd-music">Nhạc <b class="tnum" id="snd-music-v" style="margin-left:auto">${st.music}%</b></label><input type="range" class="snd-range" id="snd-music" min="5" max="200" step="5" value="${st.music}"></div>
      </div>
      <span class="hint">100% = như TikTok mặc định. Gami đặt 2 thanh “Gốc” / “Âm thanh” ở mục Âm lượng của bảng nhạc.</span>
      <label class="row small" style="cursor:pointer;gap:8px"><input type="checkbox" id="snd-fallback" ${st.fallback === "original" ? "checked" : ""}>Không thấy nhạc này trên máy thì vẫn đăng, giữ âm gốc <span class="faint">(bỏ chọn: báo lỗi, không đăng)</span></label>`;
  }
  return `${seg}<div class="snd-body">${body}</div>`;
}

// Gắn bảng vào box; trả về hàm đọc giá trị (null = chưa chọn nhạc)
function sndMount(box, st, getAcc, mode, onChange) {
  const render = () => {
    box.innerHTML = sndPanelHtml(st, getAcc(), mode);
    const q = $("#snd-q", box);
    if (q && SND.focusQ) { q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
    onChange?.();
  };
  box.addEventListener("change", (e) => {
    const t = e.target;
    if (t.name === "snd-mode") st.mode = t.value;
    else if (t.name === "snd-tab") st.tab = t.value;
    else if (t.name === "snd-sel") st.sel = JSON.parse(t.value);
    else if (t.name === "snd-vmode") { st.orig = t.value === "mute" ? 0 : st.orig || 100; if (t.value === "mix" && st.music === 100) st.music = 50; }
    else if (t.id === "snd-fallback") { st.fallback = t.checked ? "original" : "fail"; onChange?.(); return; }
    else return;
    e.stopPropagation();
    SND.focusQ = false;
    render();
  });
  box.addEventListener("input", (e) => {
    const t = e.target;
    if (t.id === "snd-q") { st.q = t.value; SND.focusQ = true; render(); }
    else if (t.id === "snd-orig" || t.id === "snd-music") {
      st[t.id === "snd-orig" ? "orig" : "music"] = Number(t.value);
      $(`#${t.id}-v`, box).textContent = `${t.value}%`;
      onChange?.();
    }
    e.stopPropagation();
  });
  box._sndRender = render;
  render();
  return () => sndValue(st, mode);
}

// Hộp chọn nhạc riêng (drawer, khung soạn, nhạc mặc định kênh). Trả về giá trị mới, hoặc null nếu bấm Thôi.
async function pickSound({ value, account, mode = "post", dubbed = false }) {
  const st = sndState(value, mode, dubbed);
  let read = null, out = null;
  const title = mode === "channel" ? `Nhạc mặc định · ${esc(handle(account))}` : "Âm thanh của bài";
  const sub = mode === "channel" ? "Bài của kênh này để “Theo kênh” sẽ dùng nhạc này lúc chạy. Bài lồng tiếng: Gami trộn thay vì tắt âm gốc."
    : "Gami mở bảng “Thêm âm thanh” ở màn chỉnh sửa, chọn nhạc trong Yêu thích / Gần đây của tài khoản, đặt âm lượng rồi mới bấm Tiếp.";
  const res = await openModal(`
    <div class="modal-head"><span class="modal-ic" style="background:var(--s-scheduled-bg);color:var(--s-scheduled)">${ic("music")}</span>
      <div><h2>${title}</h2><p>${sub}</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body snd-panel" id="snd-panel"></div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok" id="snd-ok">${ic("check")}Chọn</button></div>`,
  { size: "wide", onMount: (box) => {
    const panel = $("#snd-panel", box);
    SND.openPanel = panel;
    read = sndMount(panel, st, () => acc(account?.id) || account, mode, () => { $("#snd-ok", box).disabled = read?.() === null && st.mode === "pick"; });
    $("#snd-ok", box).disabled = read() === null;
    box.addEventListener("click", (e) => { if (e.target.closest("[data-action=modal-ok]")) out = read(); }, true);
  } });
  SND.openPanel = null;
  return res && out !== null ? out : null;
}

// Bảng nhúng trong cửa sổ Sửa nhanh (app.js bulkEdit): trả về hàm đọc giá trị ("keep" = không đổi).
// Danh sách nhạc: của kênh chọn trong cửa sổ, không thì của kênh đầu tiên (có hỗ trợ chọn nhạc) trong các bài.
globalThis.soundBulkMount = (box, getAcc, onChange, ps = []) => {
  SND.openPanel = box;
  const own = () => { const as = ps.map((p) => acc(p.account_id)).filter(Boolean); return as.find(sndOk) || as[0] || null; };
  return sndMount(box, sndState("keep", "bulk", ps.some((p) => p.source === "krillin")), () => getAcc() || own(), "bulk", onChange);
};

// ------------------------------------------------------------ thẻ tài khoản
globalThis.sndCard = (a) => {
  if (!sndOk(a)) return "";
  const s = a.sounds || {}, d = s.default, busy = SND.refreshing[a.id];
  const n = (s.favorites || []).length, r = (s.recent || []).length;
  return `<div class="field"><label class="small">${ic("music", "sm")}Nhạc mặc định <span class="faint">· bài để “Theo kênh”</span></label>
    <div class="snd-sum"><span class="grow small ellipsis ${d ? "" : "faint"}" title="${esc(d ? `${sndName(d)} · ${sndVol(d)}` : "")}">${d ? `♪ ${esc(sndName(d))} · ${esc(sndVol(d))}` : "Giữ âm gốc"}</span>
      <button class="btn sm" type="button" data-action="snd-default" data-id="${a.id}">${ic("music")}Đổi</button></div>
    <span class="hint">${s.at ? `${n} yêu thích · ${r} gần đây · đọc ${esc(when(s.at))}` : "Chưa đọc danh sách nhạc"}${s.error ? ` · <span class="snd-warn">lỗi: ${esc(s.error)}</span>` : ""} ·
      <button class="link" type="button" data-action="snd-refresh" data-id="${a.id}" ${busy ? "disabled" : ""}>${busy ? "đang đọc trên máy…" : "Làm mới"}</button></span></div>`;
};

function sndSyncAcc(a) {
  const card = $(`[data-acc-card="${a.id}"]`);
  if (card) card.outerHTML = accCard(a);
  if (SND.openPanel?.isConnected) SND.openPanel._sndRender?.();
  for (const box of document.querySelectorAll("[data-snd]")) {
    const fa = sndFieldAcc(box);
    if (fa && fa.id === a.id) soundRefresh(box.dataset.snd, null, fa);
  }
}

async function sndRefresh(id) {
  const a = acc(id);
  if (!a || SND.refreshing[id]) return;
  SND.refreshing[id] = true;
  sndSyncAcc(a);
  try {
    const r = await api(`/api/accounts/${id}/sounds/refresh`, { method: "POST" });
    a.sounds = r;
    toast(`Đã đọc nhạc của ${handle(a)}: ${r.favorites.length} yêu thích, ${r.recent.length} gần đây`);
  } catch (e) {
    fail(e);
    try { a.sounds = await api(`/api/accounts/${id}/sounds`); } catch {}
  } finally {
    SND.refreshing[id] = false;
    sndSyncAcc(acc(id) || a);
  }
}

async function sndDefault(id) {
  const a = acc(id);
  if (!a) return;
  const v = await pickSound({ value: a.sounds?.default ? JSON.stringify(a.sounds.default) : "", account: a, mode: "channel" });
  if (v === null) return;
  try {
    const r = await api(`/api/accounts/${id}/sound-default`, { method: "PUT", body: { sound: v ? JSON.parse(v) : null } });
    a.sounds = { ...(a.sounds || {}), default: r.default };
    sndSyncAcc(a);
    toast(r.default ? `Nhạc mặc định của ${handle(a)}: ${r.default.title}` : `${handle(a)}: giữ âm gốc`);
  } catch (e) { fail(e); }
}

Object.assign(ACTIONS, {
  "snd-pick": (el) => sndPickField(el.dataset.arg),
  "snd-refresh": (el) => sndRefresh(Number(el.dataset.id)),
  "snd-default": (el) => sndDefault(Number(el.dataset.id)),
});
