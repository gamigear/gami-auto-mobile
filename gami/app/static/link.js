// ============================================================ TỪ LINK (KrillinAI)
// Dán link Douyin → KrillinAI tải, dịch Trung→Việt, lồng tiếng → Gami chuyển khung 9:16 rồi tạo bài.
// Tắt "Dịch & lồng tiếng": không gọi Krillin, Gami tự tải video gốc rồi chỉ chuyển khung 9:16 (bài source "link").
// Bài lồng tiếng bật sẵn nhãn “Nội dung do AI tạo”, bài không lồng tiếng tắt sẵn. Nạp sau app.js, dùng chung S, VIEWS, ACTIONS, api()…
// Bài không lồng tiếng: caption tự điền gợi ý tiếng Việt Claude viết từ mô tả gốc; drawer có “Tạo lại gợi ý”.

const L = {
  jobs: [], health: null, voices: null, voicesErr: "", loaded: false, json: "", submitting: false, rows: new Map(),
  suggesting: new Set(),      // việc đang viết lại caption gợi ý (nút trong drawer)
  fonts: null, fontsErr: "", fontDefault: "BeVietnamPro-ExtraBold", fontsVer: 0,   // font vietsub (GET /api/subs/fonts)
  sample: { key: "", url: "", seq: 0, timer: 0 },   // ảnh mẫu vietsub theo kiểu / font / cỡ đang chọn
  form: { text: "", dub: true, voice: "", quality: "high", style: "dialogue", frame: "blur", autoLow: true, mute: false, subs: false, subStyle: "classic", subFont: "", subSize: 100, subCase: "", subColor: "#FFFFFF", subEdge: "#000000", subFill: "#FFE600", subCover: false, account: null, visibility: "private", action: "post", when: "draft", at: "", gap: 30 },
};
const LK = {
  submitted: { label: "Chờ gửi Krillin", cls: "s-scheduled" },
  processing: { label: "Krillin đang làm", cls: "s-running" },
  awaiting_source_ok: { label: "Chờ xác nhận nguồn", cls: "s-unverified" },
  finishing: { label: "Đang tạo bài", cls: "s-running" },
  done: { label: "Đã tạo bài", cls: "s-verified" },
  failed: { label: "Lỗi", cls: "s-failed" },
  canceled: { label: "Đã huỷ", cls: "s-canceled" },
};
const LK_ACTIVE = new Set(["submitted", "processing", "awaiting_source_ok", "finishing"]);
// việc tắt lồng tiếng (options.dub = false): không qua Krillin, chỉ tải video gốc + chuyển khung
const lkDub = (j) => j?.options?.dub !== false;
const lkS = (j) => (!lkDub(j) && j.status === "submitted" ? { label: "Chờ tải video", cls: "s-scheduled" } : LK[j.status] || { label: j.status, cls: "s-draft" });
const LK_FRAMES = {
  blur: ["Nền mờ", "Video ngang/vuông nằm giữa, nền là chính video đó làm mờ — giữ trọn khung hình."],
  crop: ["Cắt giữa", "Phóng to cho kín khung dọc — mất phần hai bên."],
  keep: ["Giữ nguyên", "Không đổi tỷ lệ, không mã hoá lại (TikTok tự thêm viền đen)."],
};
const LK_QUALITY = { high: "Chất lượng cao", fast: "Nhanh" };
// gắn vietsub vào video (gami/subtitles.py) — tuỳ chọn theo việc, mặc định tắt; tắt thì vẫn tải SRT làm trong CapCut
const LK_SUBS = {
  classic: ["Chữ có viền", "Chữ đậm có viền (mặc định trắng viền đen) — dễ đọc trên mọi nền."],
  box: ["Hộp nền", "Chữ trên hộp nền mờ (mặc định hộp đen) — đọc rõ cả khi nền rối."],
  karaoke: ["Karaoke", "Chữ tô màu dần theo từng từ lúc đọc (mặc định trắng tô vàng; thời gian từng từ là ước lượng)."],
};
// kiểu chữ (subtitles.CASES) và màu mặc định (subtitles.COLORS: chữ / viền hoặc hộp / màu tô Karaoke)
const LK_SUB_CASES = { "": "Như bản dịch", upper: "IN HOA", lower: "chữ thường" };
const LK_SUB_COLORS = { text: "#FFFFFF", edge: "#000000", fill: "#FFE600" };
const LK_SWATCHES = { "#FFFFFF": "Trắng", "#000000": "Đen", "#FFE600": "Vàng", "#FF8A00": "Cam", "#FF3B30": "Đỏ", "#FF5FA2": "Hồng", "#A66BFF": "Tím", "#3FA9FF": "Xanh dương", "#3DDC84": "Xanh lá" };
const LK_COLOR_KEYS = { text: "subColor", edge: "subEdge", fill: "subFill" };       // khoá màu → trường của form
const lkHex = (v) => (/^#[0-9a-f]{6}$/i.test(v || "") ? v.toUpperCase() : "");
const lkColorName = (hex) => LK_SWATCHES[lkHex(hex)] || lkHex(hex) || hex;
// cỡ chữ vietsub (% so với Be Vietnam Pro ExtraBold cỡ 64 — subtitles.SIZES), cân theo chiều cao chữ hoa nên font nào cũng to tương đương
const LK_SUB_SIZES = { 85: "Nhỏ", 100: "Vừa", 120: "Lớn", 140: "Rất lớn" };
// kiểu / font / cỡ vietsub chọn lần trước (công tắc gắn vietsub thì luôn tắt sẵn)
const LK_SUBS_KEY = "gami-lk-subs";
(() => {
  let s = {};
  try { s = JSON.parse(localStorage.getItem(LK_SUBS_KEY)) || {}; } catch {}
  if (LK_SUBS[s.style]) L.form.subStyle = s.style;
  if (typeof s.font === "string") L.form.subFont = s.font;
  if (LK_SUB_SIZES[s.size]) L.form.subSize = Number(s.size);
  if (s.case in LK_SUB_CASES) L.form.subCase = s.case;
  for (const [k, f] of Object.entries(LK_COLOR_KEYS)) if (lkHex(s[k])) L.form[f] = lkHex(s[k]);
})();
const lkSubsSave = () => localStorage.setItem(LK_SUBS_KEY, JSON.stringify({
  style: L.form.subStyle, font: L.form.subFont, size: L.form.subSize, case: L.form.subCase,
  text: L.form.subColor, edge: L.form.subEdge, fill: L.form.subFill,
}));
const lkFont = (id = L.form.subFont) => L.fonts?.find((f) => f.id === id);
// kiểu chữ + màu khác mặc định → ["IN HOA", "chữ Vàng", "viền Đỏ"…] (s: {style, case, colors})
const lkSubExtras = (s) => {
  const parts = [], c = s?.colors || {};
  if (s?.case && LK_SUB_CASES[s.case]) parts.push(LK_SUB_CASES[s.case]);
  if (lkHex(c.text) && lkHex(c.text) !== LK_SUB_COLORS.text) parts.push(`chữ ${lkColorName(c.text)}`);
  if (lkHex(c.edge) && lkHex(c.edge) !== LK_SUB_COLORS.edge) parts.push(`${s.style === "box" ? "hộp" : "viền"} ${lkColorName(c.edge)}`);
  if (s?.style === "karaoke" && lkHex(c.fill) && lkHex(c.fill) !== LK_SUB_COLORS.fill) parts.push(`tô ${lkColorName(c.fill)}`);
  return parts;
};
// font + cỡ + kiểu chữ + màu vietsub của một việc / bài (options.subs hoặc video_info.subs): chỉ ghi phần khác mặc định
const lkSubLook = (s) => {
  const parts = [];
  if (s?.font && s.font !== L.fontDefault) parts.push(s.font_label || lkFont(s.font)?.label || s.font);
  if (s?.size && Number(s.size) !== 100) parts.push(`cỡ ${LK_SUB_SIZES[s.size] || `${s.size}%`}`);
  parts.push(...lkSubExtras(s));
  return parts.length ? ` (${parts.join(", ")})` : "";
};
const lkFormSubs = (F = L.form) => ({ style: F.subStyle, case: F.subCase, colors: { text: F.subColor, edge: F.subEdge, fill: F.subFill } });
const lkEdgeLabel = (style) => (style === "box" ? "Màu hộp nền" : "Màu viền");
// một hàng ô màu (radio) + ô "màu khác" (input type=color); màu đang chọn không có trong bảng thì ô "màu khác" được chọn
function lkColorRow(key) {
  const val = L.form[LK_COLOR_KEYS[key]], custom = !LK_SWATCHES[val];
  return Object.entries(LK_SWATCHES).map(([hex, name]) =>
    `<label class="lk-sw" title="${name}"><input type="radio" name="lk-sub-color-${key}" value="${hex}" ${hex === val ? "checked" : ""} aria-label="${name}"><span style="background:${hex}"></span></label>`).join("")
    + `<label class="lk-sw pick ${custom ? "on" : ""}" title="Màu khác${custom ? ` (${val})` : ""}"><input type="color" id="lk-sub-pick-${key}" value="${val.toLowerCase()}" aria-label="Màu khác"><span style="${custom ? `background:${val}` : ""}">${custom ? "" : "+"}</span></label>`;
}
function lkRenderColors() {
  for (const key of Object.keys(LK_COLOR_KEYS)) { const row = $(`#lk-colors-${key}`); if (row) row.innerHTML = lkColorRow(key); }
  const F = L.form, lab = $("#lk-edge-label"), fill = $("#lk-fill-field"), hint = $("#lk-color-hint");
  if (lab) lab.textContent = lkEdgeLabel(F.subStyle);
  fill?.toggleAttribute("hidden", F.subStyle !== "karaoke");
  if (hint) {
    const clash = F.subColor === F.subEdge ? `Chữ và ${F.subStyle === "box" ? "hộp nền" : "viền"} cùng màu — khó đọc.`
      : F.subStyle === "karaoke" && F.subFill === F.subColor ? "Màu tô trùng màu chữ — không thấy chữ được tô." : "";
    hint.textContent = clash;
    hint.classList.toggle("warn", !!clash);
  }
}
// loại video → mức rút gọn lời cho khớp nhịp và độ nhỏ giọng Trung gốc (krillin.CONTENT_STYLES)
const LK_STYLES = {
  dialogue: ["Đối thoại", "Nhiều nhân vật nói qua lại — lời Việt khớp sát nhịp (trễ tối đa 2 giây), giọng Trung 50%."],
  story: ["Kể chuyện / review", "Một người kể liên tục — khớp tương đối (trễ tới 5 giây chỉ cảnh báo), giọng Trung nhỏ 15%, không rút gọn lời: nhanh và đỡ tốn hơn nhiều."],
  scenery: ["Phong cảnh", "Chủ yếu hình ảnh, ít lời — trễ tối đa 3 giây, giọng Trung 30%, nhạc nền to hơn."],
};
const LK_WHEN = { draft: "Lưu nháp", now: "Đăng khi xong", schedule: "Hẹn giờ" };
const LK_URL_RE = /https?:\/\/[^\s<>"'，。！？、；）)]+/g;

const lkUrls = (t) => [...new Set((String(t || "").match(LK_URL_RE) || []).map((u) => u.replace(/[.,;:!?]+$/, "")))];
// link thành việc: bỏ link trang user Douyin (không thành việc — chọn video trong khung bên dưới, dyuser.js)
const lkJobUrls = (t) => lkUrls(t).filter((u) => !globalThis.dySec?.(u));
const lkPicks = () => globalThis.dyPicked?.() || [];
// giống normalize_hashtags phía server: "a, #b c" -> "#a #b #c"
const lkTags = (t) => {
  const seen = new Set(), out = [];
  for (let w of String(t || "").split(/[\s,;]+/)) {
    w = w.trim().replace(/^#+/, "");
    if (w && !seen.has(w.toLowerCase())) { seen.add(w.toLowerCase()); out.push("#" + w); }
  }
  return out.join(" ");
};
const lkAccounts = () => S.accounts.filter((a) => canAiLabel(a.platform)).sort((a, b) => b.active - a.active);
const lkAcc = () => (L.form.account ? acc(L.form.account) : null);
const krillinUrl = () => L.health?.url || "http://127.0.0.1:8888";
const lkShort = (u) => String(u).replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "");
// mã lỗi quality gate của Krillin → nhãn ngắn; mã lạ giữ nguyên
const LK_REASONS = {
  SEMANTIC_REVIEW_FAILED: "Có câu dịch chưa được duyệt nghĩa",
  SEMANTIC_REVIEW_REJECTED: "Câu dịch bị từ chối khi duyệt nghĩa",
  SEMANTIC_REVIEW_MISSING: "Thiếu bước duyệt nghĩa",
  SEMANTIC_CONTENT_OMISSION: "Bản dịch bỏ sót ý",
  GOLDEN_SEMANTIC_REGRESSION_FAILED: "Dịch kém hơn bản mẫu",
  GLOSSARY_VIOLATION: "Sai thuật ngữ đã khoá",
  SPEAKER_INCONSISTENT: "Xưng hô không nhất quán",
  TRANSLATION_INVALID: "Bản dịch không hợp lệ",
  TRANSLATION_DATA_ERROR: "Lỗi dữ liệu bản dịch",
  MASTER_TRANSLATION_MISSING: "Thiếu bản dịch gốc",
  MASTER_LINE_UNMAPPED: "Có câu chưa ghép với lời thoại",
  NATURAL_SPEECH_EXCESSIVE_DELAY: "Giọng Việt trễ quá mức (đối thoại 2 giây, kể chuyện 5 giây)",
  VIETNAMESE_STARTS_BEFORE_SOURCE: "Giọng Việt nói trước lời gốc",
  VIETNAMESE_AUDIO_BEFORE_SOURCE: "Giọng Việt nói trước lời gốc",
  CANNOT_VERIFY_EARLY_SPEECH: "Không kiểm được giọng nói sớm",
  NO_MATCHING_SOURCE_CUE: "Có câu không khớp lời gốc",
  UNRESOLVED_TIMESTAMP_ANOMALY: "Mốc thời gian lời gốc bất thường",
  OVERLAP_DETECTED: "Các câu thoại chồng lên nhau",
  DUBBING_CONTENT_UNREVIEWED: "Câu lồng tiếng đã đổi nhưng chưa duyệt",
  DUBBING_CONTENT_DUPLICATED: "Câu lồng tiếng bị lặp",
  DUBBING_CUE_COUNT_MISMATCH: "Số câu lồng tiếng không khớp",
  DUBBING_MAPPING_INVALID: "Lời lồng tiếng lệch với lời gốc",
  DUBBING_PLAN_ERROR: "Lỗi kế hoạch lồng tiếng",
  TIMING_REWRITE_REJECTED: "Câu rút gọn cho khớp giờ bị từ chối",
  TIMING_REWRITE_EXPANDED: "Câu rút gọn lại dài hơn",
  TIMING_REVIEW_INVALID: "Lỗi duyệt câu rút gọn",
  TTS_NO_CHUNKS: "Không có đoạn giọng đọc",
  TTS_CHUNK_INVALID: "Đoạn giọng đọc lỗi",
  TTS_CHUNK_COUNT_MISMATCH: "Thiếu đoạn giọng đọc",
  TTS_CHUNK_ID_MISMATCH: "Đoạn giọng đọc lệch thứ tự",
  NATURAL_SCHEDULE_MISSING: "Thiếu lịch căn nhịp giọng",
  NATURAL_SCHEDULE_INVALID: "Lịch căn nhịp giọng lỗi",
  NATURAL_REPORT_ERROR: "Lỗi báo cáo căn nhịp",
  MISSING_NATURAL_REPORT: "Thiếu báo cáo căn nhịp",
  MISSING_VIETNAMESE_SRT: "Thiếu phụ đề Việt",
  HQ_AUDIO_SOURCE_MAPPING_MISSING: "Thiếu ánh xạ âm thanh gốc",
  AUDIO_CLIPPING: "Âm thanh bị vỡ tiếng",
  AUDIO_TRUE_PEAK_CLIPPING: "Âm thanh quá to, bị vỡ",
  AUDIO_TRUE_PEAK_ERROR: "Không đo được độ to",
  AUDIO_MIX_CONFIG_MISMATCH: "Phối âm sai cấu hình",
  AUDIO_MIX_REPORT_ERROR: "Lỗi báo cáo phối âm",
  SEPARATOR_UNAVAILABLE: "Không tách được nhạc nền",
  OUTPUT_MISSING: "Không có video đầu ra",
  OUTPUT_NO_AUDIO: "Video đầu ra không có tiếng",
  OUTPUT_NO_VIDEO: "Video đầu ra không có hình",
  TRANSLATION_MODEL_MISMATCH: "Sai model dịch",
  TASK_MODEL_MISMATCH: "Sai model duyệt",
  LLM_PROFILE_REVISION_MISMATCH: "Sai phiên bản cấu hình AI",
  SELECTIVE_REGENERATION_FAILED: "Tạo lại câu sửa thất bại",
  QUALITY_GATE_ERROR: "Lỗi khi chấm chất lượng",
};
const lkNote = (x) => {
  const s = typeof x === "string" ? x : x?.message || x?.detail || x?.code || JSON.stringify(x);
  return LK_REASONS[s] || s;
};
function lkActiveCount() { return L.jobs.filter((j) => LK_ACTIVE.has(j.status)).length; }

function krillinState() {
  const h = L.health;
  if (!h) return { dot: "off", short: "Đang kiểm tra…", long: "Đang kiểm tra Krillin…", up: false };
  if (!h.reachable) return { dot: "off", short: "Chưa chạy", long: h.error || "Không kết nối được Krillin", up: false };
  const q = h.queue || {};
  if (q.paused) return { dot: "busy", short: "Hàng chờ tạm dừng", long: "Hàng chờ Krillin đang tạm dừng — mở dashboard Krillin để chạy tiếp.", up: true };
  if (q.hold) return { dot: "busy", short: "Đang chờ dịch vụ", long: `Krillin giữ hàng chờ: ${lkNote(q.hold)}`, up: true };
  if (!h.ok) {
    const down = Object.entries(h.services || {}).filter(([, v]) => v !== "ready").map(([k]) => k).join(", ");
    return { dot: "busy", short: "Dịch vụ chưa sẵn sàng", long: `Krillin đang chạy nhưng ${down || "một số dịch vụ"} chưa sẵn sàng.`, up: true };
  }
  const parts = [q.running ? `${q.running} đang làm` : "", q.pending ? `${q.pending} chờ` : ""].filter(Boolean);
  return { dot: parts.length ? "busy" : "ok", short: parts.length ? parts.join(" · ") : "Sẵn sàng", long: parts.length ? `Hàng chờ Krillin: ${parts.join(", ")}.` : "Krillin sẵn sàng.", up: true };
}

// ------------------------------------------------------------ tải dữ liệu
let lkTimer = null;
async function lkPoll() {
  clearTimeout(lkTimer);
  if (!document.hidden) {
    try {
      const [jobs, health] = await Promise.all([api("/api/link-jobs"), api("/api/krillin/health").catch(() => L.health)]);
      lkApply(jobs, health);
    } catch { /* server mất kết nối: app.js đã báo ở sidebar */ }
  }
  const fast = ["link", ""].includes(route().path) || lkActiveCount() > 0;
  lkTimer = setTimeout(lkPoll, fast ? 4000 : 15000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) lkPoll(); });

function lkApply(jobs, health) {
  const json = JSON.stringify([jobs, health]);
  if (json === L.json) return;
  const prev = new Map(L.jobs.map((j) => [j.id, j.status]));
  const first = !L.loaded;
  Object.assign(L, { jobs, health, json, loaded: true });
  const fresh = jobs.filter((j) => j.status === "done" && prev.has(j.id) && prev.get(j.id) !== "done");
  if (fresh.length) {
    refresh();
    const j = fresh[0];
    toast(fresh.length > 1 ? `${fresh.length} video từ link đã thành bài` : `Video từ link đã thành bài #${j.post_id}${j.quality_status === "completed" || !lkDub(j) ? "" : " (nháp — Krillin báo chưa đạt)"}`,
      { action: "Mở bài", onAction: () => openPost(j.post_id) });
  }
  renderNav();
  lkRenderSide();
  const path = route().path;
  if (path === "link") { lkRenderJobs(); lkRenderKrillin(); lkRenderFound(); lkRenderSummary(); }
  if (path === "") { const c = $("#krillin-card"); if (c) c.outerHTML = krillinCard(); }
  if (first && drawer.open && ["krillin", "link"].includes(post(drawerId)?.source) && !S.drawerDirty) renderDrawer();
}

async function lkLoadVoices() {
  try {
    L.voices = await api("/api/krillin/voices");
    L.voicesErr = "";
    if (!L.form.voice) L.form.voice = L.voices.default;
  } catch (e) { L.voicesErr = e.message; }
  if (route().path === "link") lkRenderVoices();
}

// ------------------------------------------------------------ sidebar · tổng quan · drawer
function lkRenderSide() {
  let box = $("#side-krillin");
  if (!box) {
    $("#side-devices").insertAdjacentHTML("afterend", `<div class="side-label lk-side-label">Lồng tiếng</div><div id="side-krillin"></div>`);
    box = $("#side-krillin");
  }
  const st = krillinState(), n = lkActiveCount();
  box.innerHTML = `<a class="side-dev" href="#/link" title="${esc(st.long)}"><span class="dot ${st.dot}"></span><span style="min-width:0"><b class="ellipsis">KrillinAI</b><small>${esc(st.short)}${n ? ` · ${n} việc của Gami` : ""}</small></span></a>`;
}

// thẻ trên trang Tổng quan (app.js gọi khi vẽ trang)
function krillinCard() {
  const st = krillinState();
  const active = L.jobs.filter((j) => LK_ACTIVE.has(j.status));
  const recent = L.jobs.filter((j) => !LK_ACTIVE.has(j.status)).slice(0, Math.max(0, 3 - active.length));
  return `<section class="card" id="krillin-card">
    <div class="card-head"><h2>Từ link · KrillinAI</h2><span class="spacer"></span><a class="more" href="#/link">Mở ${ic("right", "sm")}</a></div>
    <div class="lk-card-state"><span class="dot ${st.dot}"></span><span class="grow small ${st.up ? "muted" : ""}" ${st.up ? "" : 'style="color:var(--s-failed)"'}>${esc(st.long)}</span></div>
    ${active.length || recent.length ? `<div class="list-plain">${[...active.slice(0, 3), ...recent].map(lkMiniRow).join("")}</div>`
      : `<div class="empty compact"><p class="faint">Dán link Douyin để Krillin dịch &amp; lồng tiếng, Gami tự tạo bài.</p><a class="btn sm" href="#/link">${ic("link")}Dán link</a></div>`}
  </section>`;
}
function lkMiniRow(j) {
  const s = lkS(j);
  const running = ["processing", "finishing"].includes(j.status);
  return `<a class="li click" href="${j.post_id && j.status === "done" && post(j.post_id) ? `#/?post=${j.post_id}` : "#/link"}">${lkThumb(j, "sm")}
    <div class="grow"><div class="ellipsis small" style="font-weight:500">${esc(j.post_caption || lkShort(j.url))}</div>
      ${running ? `<div class="bar lk-bar ${j.status === "finishing" || !j.progress ? "indet" : ""}" style="margin:6px 0 2px"><i ${j.status === "finishing" || !j.progress ? "" : `style="width:${j.progress}%"`}></i></div>` : ""}
      <div class="small faint ellipsis">${esc(j.stage || s.label)}</div></div>
    <span class="status ${s.cls}">${esc(s.label)}</span></a>`;
}
function lkThumb(j, cls = "") {
  return j.post_video
    ? `<span class="thumb ${cls}"><span class="ph">${ic("video", "sm")}</span><img loading="lazy" alt="" src="/api/thumb/${encodeURIComponent(fileName(j.post_video))}" onerror="this.remove()"></span>`
    : `<span class="thumb ${cls}"><span class="ph">${ic(j.status === "failed" ? "alert" : "link", "sm")}</span></span>`;
}

// khối "nguồn" trong drawer của bài tạo từ link (app.js gọi)
function krillinPostInfo(p) {
  if (p.source !== "krillin" && p.source !== "link") return "";
  const j = L.jobs.find((x) => x.id === p.link_job_id);
  if (p.source === "link" || (j && !lkDub(j))) {
    // kết quả thật của bước chuyển khung (video dọc không bị làm mờ / cắt dù chọn kiểu nào)
    const fr = { copy: "giữ nguyên khung hình", vertical: "video dọc, chỉ đưa về 1080×1920" }[j?.video_info?.filter]
      || `chuyển khung ${LK_FRAMES[j?.options?.frame]?.[0] || ""}`;
    return `<div class="callout info" id="lk-post-info">${ic("link")}<div class="grow" style="min-width:0">
      <b>Video gốc từ link · không lồng tiếng</b>
      ${j ? `<p class="ellipsis"><a class="link" href="${esc(j.url)}" target="_blank" rel="noopener noreferrer">${esc(lkShort(j.url))}</a></p>
        <p class="small">Không dịch, không lồng tiếng — ${fr}${j.video_info ? ` · ${j.video_info.source.join("×")} → ${j.video_info.out.join("×")}` : ""}. Nhãn AI tắt sẵn.</p>
        ${lkSuggestInfo(j, p)}
        <div class="row" style="margin-top:10px;flex-wrap:wrap">${lkSuggestBtn(j, p)}<a class="btn sm ghost" href="#/link">Việc #${j.id}</a></div>`
        : `<p class="small">Việc tạo bài này đã bị xoá khỏi danh sách “Từ link”.</p>`}
      ${globalThis.wmPostNote?.(p) || ""}
    </div></div>`;
  }
  const notes = j?.quality_notes ? [...(j.quality_notes.reason_codes || []), ...(j.quality_notes.warnings || [])].map(lkNote) : [];
  const bad = j && j.quality_status !== "completed";
  const o = j?.options || {};
  return `<div class="callout ${bad ? "warn" : "info"}">${ic(bad ? "alert" : "link")}<div class="grow" style="min-width:0">
    <b>${!bad ? "Video lồng tiếng từ link" : j.quality_status ? "Krillin báo chưa đạt kiểm tra chất lượng" : "Krillin chưa báo kết quả kiểm tra chất lượng"}</b>
    ${j ? `<p class="ellipsis"><a class="link" href="${esc(j.url)}" target="_blank" rel="noopener noreferrer">${esc(lkShort(j.url))}</a></p>
      <p class="small">Giọng ${esc(o.voice || "Ngọc Huyền")} · ${LK_QUALITY[o.quality] || ""} · ${LK_STYLES[o.style || "dialogue"]?.[0] || ""} · ${LK_FRAMES[o.frame]?.[0] || ""}${o.mute ? " · tắt tiếng gốc" : ""}${j.video_info ? ` · ${j.video_info.source.join("×")} → ${j.video_info.out.join("×")}` : ""}${j.video_info?.subs ? ` · vietsub ${LK_SUBS[j.video_info.subs.style]?.[0] || ""}${esc(lkSubLook(j.video_info.subs))}${j.video_info.subs.cover_asked ? (j.video_info.subs.cover ? " · đã che sub Trung" : " · không thấy sub Trung để che") : ""}` : ""}. Nhãn AI luôn bật cho video này.</p>
      ${notes.length ? `<p class="small">${notes.map(esc).join(" · ")}</p>` : ""}
      ${bad ? `<p class="small">Xem lại video (và câu dịch trên dashboard Krillin nếu cần) trước khi lên lịch.</p>` : ""}
      <div class="row" style="margin-top:10px;flex-wrap:wrap">${j.has_srt ? `<a class="btn sm" href="/api/link-jobs/${j.id}/srt" download>${ic("download")}Phụ đề SRT (cho CapCut)</a>` : ""}<a class="btn sm ghost" href="#/link">Việc #${j.id}</a></div>`
      : `<p class="small">Việc tạo bài này đã bị xoá khỏi danh sách “Từ link”. Nhãn AI luôn bật.</p>`}
    ${globalThis.wmPostNote?.(p) || ""}
  </div></div>`;
}

// caption gợi ý (bài không lồng tiếng): tình trạng + mô tả gốc + nút viết lại
function lkSuggestInfo(j, p) {
  if (j.status !== "done") return "";
  const err = esc(String(j.caption_error || "").replace(/\.$/, ""));
  const line = j.caption ? `Caption được điền sẵn gợi ý tiếng Việt viết từ mô tả gốc (hashtag gốc đã dịch) — sửa thoải mái trước khi đăng.${err ? ` Lần tạo lại gần nhất lỗi: ${err}.` : ""}`
    : err ? `Chưa có caption gợi ý: ${err}. Caption chỉ có hashtag kênh.`
    : "Bài tạo trước khi có gợi ý caption — caption chỉ có hashtag kênh.";
  return `<p class="small">${line}</p>
    ${j.source_caption ? `<details class="lk-src"><summary class="small">Mô tả gốc</summary><p class="small">${esc(j.source_caption)}</p></details>` : ""}`;
}
function lkSuggestBtn(j, p) {
  if (j.status !== "done" || !EDITABLE.has(p.status)) return "";
  const busy = L.suggesting.has(j.id);
  return `<button class="btn sm" data-action="lk-suggest" data-id="${j.id}" data-post="${p.id}" ${busy ? "disabled" : ""}
    title="Claude viết lại caption từ mô tả gốc rồi điền vào ô caption — bấm Lưu thay đổi để giữ">${busy ? `${ic("refresh", "spin")}Đang viết gợi ý…`
    : j.caption ? `${ic("refresh")}Tạo lại gợi ý` : `${ic("edit")}Tạo caption gợi ý`}</button>`;
}
function lkRedrawPostInfo() {
  const box = $("#lk-post-info"), p = post(drawerId);
  if (!box || !p) return;
  const open = box.querySelector(".lk-src")?.open;      // giữ mục “Mô tả gốc” đang mở
  box.outerHTML = krillinPostInfo(p);
  if (open) $("#lk-post-info .lk-src")?.setAttribute("open", "");
}
async function lkSuggest(el) {
  const id = Number(el.dataset.id), pid = Number(el.dataset.post);
  if (L.suggesting.has(id)) return;
  L.suggesting.add(id);
  lkRedrawPostInfo();
  try {
    const account_id = drawerId === pid && $("#d-account") ? Number($("#d-account").value) || null : post(pid)?.account_id ?? null;
    const r = await api(`/api/link-jobs/${id}/suggest`, { method: "POST", body: { account_id } });
    const cap = drawerId === pid ? $("#d-caption") : null;
    if (cap) {
      cap.value = r.caption;
      cap.dispatchEvent(new Event("input", { bubbles: true }));      // ô caption đổi -> nút “Lưu thay đổi” sáng
      toast("Đã điền caption gợi ý — xem lại rồi bấm Lưu thay đổi");
    } else toast("Đã viết caption gợi ý — mở lại bài để dùng", { type: "info" });
  } catch (e) { fail(e); }
  L.suggesting.delete(id);
  await lkPoll();
  lkRedrawPostInfo();
}

// trang Tài khoản → "Đưa sang Từ link": điền sẵn các link trong ghi chú của kênh và chọn kênh đó
function lkPrefill(text, accountId) {
  Object.assign(L.form, { text, account: accountId });
  if (route().path === "link") renderView(true); else go("link");
}

// ------------------------------------------------------------ trang Từ link
VIEWS.link = (q, first) => {
  // lần vẽ lại do dữ liệu bài/tài khoản đổi: chỉ cập nhật phần động, giữ nguyên ô đang nhập
  if (!first && $("#lk-form")) { lkRenderAccounts(); lkRenderAccOpts(); lkRenderWhen(); lkRenderJobs(true); lkRenderSummary(); return; }
  const F = L.form;
  if (F.account && !lkAccounts().some((a) => a.id === F.account)) F.account = null;
  if (!F.at) F.at = toInput(suggestTime());
  const seg = (name, val, opts) => `<div class="seg block" role="radiogroup">${opts.map(([v, l, i, dis, title]) => `<label ${title ? `title="${esc(title)}"` : ""}><input type="radio" name="${name}" value="${v}" ${v === val ? "checked" : ""} ${dis ? "disabled" : ""}>${i ? ic(i, "sm") : ""}${l}</label>`).join("")}</div>`;
  $("#view").innerHTML = `
    <div class="page-head">
      <div><h1>Từ link</h1><p>Dán link Douyin — KrillinAI tải video, dịch sang tiếng Việt và lồng tiếng; Gami chuyển khung 9:16 rồi tạo bài. Tắt lồng tiếng thì Gami chỉ tải video gốc và chuyển khung.</p></div>
      <div class="spacer"></div>
      <div class="page-actions"><a class="btn" href="${esc(krillinUrl())}" target="_blank" rel="noopener">${ic("external")}Mở Krillin</a></div>
    </div>
    <div class="composer" id="lk-form">
      <div class="steps-col">
        <section class="card step">
          <div class="step-head"><span class="step-no">1</span><div class="grow"><h2>Link video</h2><p>Dán link hoặc cả đoạn chia sẻ từ Douyin — mỗi link thành 1 bài. Dán link trang user Douyin để chọn nhiều video của user đó</p></div></div>
          <div class="cap-box"><textarea class="textarea" id="lk-text" rows="4" placeholder="Ví dụ: https://v.douyin.com/AbCdEf/ — dán nhiều link, mỗi dòng 1 link">${esc(F.text)}</textarea></div>
          <div id="lk-found" style="margin-top:10px"></div>
          <div id="dy-user" class="dy-user" hidden></div>
        </section>
        <section class="card step">
          <div class="step-head"><span class="step-no">2</span><div class="grow"><h2>Lồng tiếng &amp; khung hình</h2><p id="lk-step2-hint">${lkStep2Hint()}</p></div></div>
          <label class="row lk-dub" style="cursor:pointer"><span class="switch"><input type="checkbox" id="lk-dub" ${F.dub ? "checked" : ""}><span></span></span><span><b>Dịch &amp; lồng tiếng Việt</b> <span class="small faint">· tắt = chỉ chuyển video ngang sang khung dọc 9:16</span></span></label>
          <div id="lk-dub-opts" ${F.dub ? "" : "hidden"}>
            <div class="grid2" style="margin-top:14px">
              <div class="field"><label for="lk-voice">Giọng lồng tiếng</label><div id="lk-voice-box"></div></div>
              <div class="field"><label>Dịch</label>${seg("lk-quality", F.quality, Object.entries(LK_QUALITY).map(([k, l]) => [k, l]))}</div>
            </div>
            <div class="field" style="margin-top:14px"><label>Loại video</label>${seg("lk-style", F.style, Object.entries(LK_STYLES).map(([k, [l]]) => [k, l]))}<span class="hint" id="lk-style-hint">${esc(LK_STYLES[F.style][1])}</span></div>
            <label class="row" style="cursor:pointer;margin-top:14px"><span class="switch"><input type="checkbox" id="lk-mute" ${F.mute ? "checked" : ""}><span></span></span><span><b>Tắt tiếng gốc</b> <span class="small faint">· video chỉ còn giọng lồng tiếng Việt, bỏ cả nhạc nền lẫn giọng Trung</span></span></label>
            <label class="row" style="cursor:pointer;margin-top:14px"><span class="switch"><input type="checkbox" id="lk-subs" ${F.subs ? "checked" : ""}><span></span></span><span><b>Gắn vietsub vào video</b> <span class="small faint">· tắt = như cũ, tải SRT làm trong CapCut</span></span></label>
            <div id="lk-subs-opts" class="lk-subs" ${F.subs ? "" : "hidden"}>
              <div class="lk-subs-ctl">
                <div class="field"><label>Kiểu phụ đề</label>${seg("lk-sub-style", F.subStyle, Object.entries(LK_SUBS).map(([k, [l]]) => [k, l]))}<span class="hint" id="lk-sub-hint">${esc(LK_SUBS[F.subStyle][1])}</span></div>
                <div class="field"><label>Font chữ</label><div class="lk-fonts" id="lk-fonts" role="radiogroup"></div><span class="hint" id="lk-font-hint"></span></div>
                <div class="field"><label>Cỡ chữ</label>${seg("lk-sub-size", String(F.subSize), Object.entries(LK_SUB_SIZES).map(([k, l]) => [k, l]))}</div>
                <div class="field"><label>Kiểu chữ</label>${seg("lk-sub-case", F.subCase, Object.entries(LK_SUB_CASES).map(([k, l]) => [k, l]))}</div>
                <div class="lk-color-fields">
                  <div class="field"><label>Màu chữ</label><div class="lk-colors" id="lk-colors-text" role="radiogroup" aria-label="Màu chữ"></div></div>
                  <div class="field"><label id="lk-edge-label">${lkEdgeLabel(F.subStyle)}</label><div class="lk-colors" id="lk-colors-edge" role="radiogroup"></div></div>
                  <div class="field" id="lk-fill-field" ${F.subStyle === "karaoke" ? "" : "hidden"}><label>Màu tô (Karaoke)</label><div class="lk-colors" id="lk-colors-fill" role="radiogroup" aria-label="Màu tô"></div></div>
                  <span class="hint" id="lk-color-hint"></span>
                </div>
                <figure class="lk-sample" id="lk-sample"><div class="lk-sample-img"><img alt="Ảnh mẫu vietsub" ${L.sample.url ? `src="${L.sample.url}"` : ""}></div><figcaption class="small faint">${LK_SAMPLE_CAP}</figcaption></figure>
                <label class="row small muted" style="cursor:pointer"><span class="switch"><input type="checkbox" id="lk-sub-cover" ${F.subCover ? "checked" : ""}><span></span></span>Che sub Trung có sẵn trong video <span class="faint">· tự dò vị trí, làm mờ dải đó lúc có thoại</span></label>
              </div>
            </div>
          </div>
          <div class="field" style="margin-top:14px"><label>Video ngang → khung dọc 9:16</label>${seg("lk-frame", F.frame, Object.entries(LK_FRAMES).map(([k, [l]]) => [k, l]))}<span class="hint" id="lk-frame-hint">${esc(LK_FRAMES[F.frame][1])}</span></div>
          <label class="row small muted" id="lk-auto-row" style="cursor:pointer;margin-top:14px" ${F.dub ? "" : "hidden"}><span class="switch"><input type="checkbox" id="lk-auto" ${F.autoLow ? "checked" : ""}><span></span></span>Tự tiếp tục khi nguồn dưới 1080p <span class="faint">· Douyin thường chỉ có 720p</span></label>
        </section>
        <section class="card step">
          <div class="step-head"><span class="step-no">3</span><div class="grow"><h2>Kênh đăng</h2><p><span id="lk-acc-hint">${lkAccHint()}</span> · không chọn kênh → bài vào nháp chung</p></div><a class="link" href="#/accounts">Quản lý</a></div>
          <div class="acc-grid" role="radiogroup" id="lk-accs"></div>
          <div id="lk-acc-opts"></div>
          <label class="row small muted lk-ai" title="Đặt sẵn theo công tắc lồng tiếng — đổi được khi sửa từng bài"><span class="switch"><input type="checkbox" id="lk-ai" ${L.form.dub ? "checked" : ""} disabled><span></span></span>Gắn nhãn “Nội dung do AI tạo” <span class="faint" id="lk-ai-hint">${lkAiHint()}</span></label>
        </section>
        <section class="card step">
          <div class="step-head"><span class="step-no">4</span><div class="grow"><h2>Khi nào đăng</h2><p id="lk-when-hint">${lkWhenHint()}</p></div></div>
          <div id="lk-when"></div>
        </section>
      </div>
      <div class="preview-col">
        <div class="card summary" id="lk-summary"></div>
        <div class="card lk-krillin" id="lk-krillin"></div>
      </div>
    </div>
    <section class="card lk-jobs-card">
      <div class="card-head"><h2>Việc từ link</h2><span class="pill" id="lk-jobs-count"></span><span class="spacer"></span><span class="small faint">Tự cập nhật mỗi vài giây</span></div>
      <div id="lk-jobs" class="lk-jobs"></div>
    </section>`;
  L.rows.clear();
  lkRenderVoices(); lkRenderFonts(); lkRenderColors(); lkRenderFound(); lkRenderAccounts(); lkRenderAccOpts(); lkRenderWhen(); lkRenderSummary(); lkRenderKrillin(); lkRenderJobs();
  if (!L.voices) lkLoadVoices();
  if (!L.fonts) lkLoadFonts(); else lkSampleSoon(0);
  if (first) lkPoll();
};

// chữ phụ thay theo công tắc "Dịch & lồng tiếng Việt"
const lkStep2Hint = () => (L.form.dub ? (L.form.subs ? "Gami gắn vietsub vào video sau khi chuyển khung 9:16 — vẫn tải được file SRT"
    : "Krillin không gắn phụ đề vào video — phụ đề Việt tải file SRT để làm trong CapCut")
  : "Không gọi Krillin: Gami tự tải video gốc, giữ nguyên tiếng gốc. Video dọc giữ khung dọc, video ngang chuyển sang 9:16");
const lkTagsN = (t) => hashtags(lkTags(t)).length;
const lkTagsOverMsg = (n) => `Quá ${tagLimit()} hashtag (đang có ${n}) — chưa lưu. TikTok không đăng bài quá ${tagLimit()} hashtag.`;
const lkTagsHint = () => {
  const n = lkTagsN($("#lk-tags")?.value ?? lkAcc()?.hashtags), max = tagLimit();
  if (max && n > max) return lkTagsOverMsg(n);
  // TikTok Lite chỉ nhận mô tả 150 ký tự: server tạo sẵn caption rút gọn (krillin_jobs.with_hashtags + posters.fit_caption)
  const cap = capLimit(lkAcc()?.platform), short = cap ? ` ${appName(lkAcc().platform)} chỉ nhận mô tả ${cap} ký tự nên caption được rút gọn sẵn (giữ hashtag kênh).` : "";
  return (L.form.dub ? "Thêm vào cuối caption (caption = phụ đề tiếng Việt đã dịch)." + short + " Lưu cho kênh khi rời ô."
    : `Thêm vào cuối caption (caption = gợi ý tiếng Việt viết từ mô tả gốc, sửa được trong bài). Cả caption tối đa ${max} hashtag: hashtag kênh giữ trước, hashtag gợi ý lấp chỗ còn trống.${short} Lưu cho kênh khi rời ô.`);
};
const lkAiHint = () => (L.form.dub ? "· bật sẵn cho video lồng tiếng AI" : "· tắt sẵn cho video gốc, bật được khi sửa bài");
const lkAccHint = () => (L.form.dub ? "Chỉ hiện kênh gắn được nhãn AI" : "Chỉ hiện kênh TikTok");
const lkWhenHint = () => (L.form.dub ? "Chỉ tự đăng khi Krillin báo đạt chất lượng — chưa đạt thì bài nằm ở Nháp kèm cảnh báo"
  : "Không lồng tiếng nên không có kiểm tra chất lượng của Krillin — video xong là bài theo lựa chọn dưới đây");
function lkRenderDub() {
  const F = L.form, set = (sel, txt) => { const el = $(sel); if (el) el.textContent = txt; };
  $("#lk-dub-opts")?.toggleAttribute("hidden", !F.dub);
  $("#lk-auto-row")?.toggleAttribute("hidden", !F.dub);
  set("#lk-step2-hint", lkStep2Hint()); set("#lk-ai-hint", lkAiHint()); set("#lk-when-hint", lkWhenHint());
  set("#lk-tags-hint", lkTagsHint()); set("#lk-acc-hint", lkAccHint());
  const ai = $("#lk-ai");
  if (ai) ai.checked = F.dub;
  lkRenderFound();
  lkSampleSoon(0);
}

// ------------------------------------------------------------ font + ảnh mẫu vietsub (link_subs.py)
async function lkLoadFonts() {
  try {
    const r = await api("/api/subs/fonts");
    L.fontsErr = "";
    lkSetFonts(r.fonts, r.default);
  } catch (e) { L.fontsErr = e.message; lkRenderFonts(); }
}

function lkSetFonts(fonts, def) {
  L.fonts = fonts;
  if (def) L.fontDefault = def;
  // font nhớ từ lần trước đã bị xoá → về font mặc định
  if (!lkFont()) L.form.subFont = lkFont(L.fontDefault) ? L.fontDefault : fonts[0]?.id || "";
  lkFontFaces(); lkRenderFonts(); lkRenderSummary(); lkSampleSoon(0);
}

// @font-face cho từng font để tên font trên nút vẽ bằng chính font đó (id chỉ gồm chữ, số, - _)
function lkFontFaces() {
  let st = $("#lk-font-faces");
  if (!st) { st = document.createElement("style"); st.id = "lk-font-faces"; document.head.append(st); }
  st.textContent = (L.fonts || []).map((f) => `@font-face { font-family: "lkf-${f.id}"; src: url("/api/subs/fonts/${encodeURIComponent(f.id)}/file?v=${L.fontsVer}"); font-display: swap; }`).join("\n");
}

function lkRenderFonts() {
  const box = $("#lk-fonts");
  if (!box) return;
  if (!L.fonts) {
    box.innerHTML = L.fontsErr ? `<span class="small" style="color:var(--s-failed)">Không tải được danh sách font: ${esc(L.fontsErr)}</span><button class="btn sm ghost" type="button" data-action="lk-fonts">${ic("refresh", "sm")}Thử lại</button>`
      : `<span class="small faint">Đang tải font…</span>`;
    return;
  }
  box.innerHTML = L.fonts.map((f) => {
    const miss = f.missing ? ` — thiếu ${[...f.missing].length} chữ tiếng Việt` : "";
    return `<div class="lk-font${f.user ? " user" : ""}${f.missing ? " warn" : ""}" title="${esc(f.label + miss)}">
      <label><input type="radio" name="lk-sub-font" value="${esc(f.id)}" ${f.id === L.form.subFont ? "checked" : ""}><span style="font-family:'lkf-${f.id}',system-ui,sans-serif">${esc(f.label)}</span>${f.missing ? ic("alert", "sm") : ""}</label>
      ${f.user ? `<button type="button" class="lk-font-x" data-action="lk-font-del" data-id="${esc(f.id)}" title="Xoá font ${esc(f.label)}" aria-label="Xoá font ${esc(f.label)}">×</button>` : ""}
    </div>`;
  }).join("") + `<label class="lk-font add" title="Tải lên font .ttf / .otf, hoặc file nén .zip / .rar / .7z chứa font (chọn nhiều file cùng lúc được)"><input type="file" id="lk-font-file" accept=".ttf,.otf,.zip,.rar,.7z" multiple>${ic("plus", "sm")}Thêm font</label>`;
  lkFontHint();
}

function lkFontHint() {
  const h = $("#lk-font-hint"), f = lkFont();
  if (!h) return;
  const miss = [...(f?.missing || "")];
  h.classList.toggle("over", miss.length > 0);
  h.textContent = !f ? "" : miss.length ? `Font này thiếu ${miss.length} chữ tiếng Việt (${miss.slice(0, 10).join(" ")}${miss.length > 10 ? " …" : ""}) — chữ thiếu sẽ hiện bằng font khác.`
    : f.variable ? "Font biến thiên — chỉ dùng được độ đậm mặc định của font."
    : f.user ? "Font bạn tải lên · bấm × trên nút để xoá."
    : "Cỡ chữ tự cân theo chiều cao chữ — đổi font không làm chữ to / nhỏ hẳn đi. Thêm font riêng (.ttf, .otf, hoặc file nén .zip / .rar / .7z) bằng nút “Thêm font”.";
}

const LK_SAMPLE_CAP = "Ảnh mẫu · vùng phụ đề trên khung 9:16, đúng tỷ lệ chữ so với video";
const lkSampleSoon = (ms = 300) => { clearTimeout(L.sample.timer); L.sample.timer = setTimeout(lkSample, ms); };

// ảnh mẫu: một câu phụ đề trên khung hình video Từ link gần nhất (GET /api/subs/sample), vẽ lại khi đổi kiểu / font / cỡ
async function lkSample() {
  const box = $("#lk-sample"), F = L.form, smp = L.sample;
  if (!box || !F.dub || !F.subs || !L.fonts) return;
  const q = new URLSearchParams({ font: F.subFont, size: F.subSize, style: F.subStyle, case: F.subCase, color: F.subColor, edge: F.subEdge, fill: F.subFill }), key = q.toString();
  if (key === smp.key && smp.url) return;
  const my = ++smp.seq, cap = $("figcaption", box);
  box.classList.add("loading");
  try {
    const r = await fetch(`/api/subs/sample?${q}`);
    if (!r.ok) { let m = `${r.status}`; try { m = (await r.json()).detail; } catch {} throw new Error(m); }
    const blob = await r.blob();
    if (my !== smp.seq) return;      // đã chọn tiếp, ảnh này cũ rồi
    if (smp.url) URL.revokeObjectURL(smp.url);
    Object.assign(smp, { key, url: URL.createObjectURL(blob) });
    const img = $("#lk-sample img");
    if (img) img.src = smp.url;
    if (cap) cap.textContent = LK_SAMPLE_CAP;
  } catch (e) {
    if (my === smp.seq && cap) cap.textContent = `Không vẽ được ảnh mẫu: ${e.message}`;
  }
  if (my === smp.seq) $("#lk-sample")?.classList.remove("loading");
}

async function lkFontUpload(input) {
  const files = [...input.files];
  input.value = "";
  if (files.length) await lkFontSend(files, "");
}

const lkIsPack = (name) => /\.(zip|rar|7z)$/i.test(name);

// gửi font / file nén; file nén có mật khẩu → hỏi mật khẩu rồi gửi lại riêng các file đó
async function lkFontSend(files, password) {
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  if (password) fd.append("password", password);
  const what = files.length > 1 ? `${files.length} file` : files[0].name;
  toast(`Đang ${files.some((f) => lkIsPack(f.name)) ? "giải nén và " : ""}kiểm tra ${what}…`, { type: "info" });
  let r;
  try {
    r = await api("/api/subs/fonts", { method: "POST", body: fd });
  } catch (e) { fail(e); return; }
  L.fontsVer = Date.now();
  const last = r.added[r.added.length - 1];
  if (last) { L.form.subFont = last.id; lkSubsSave(); }
  lkSetFonts(r.fonts);
  if (last) {
    const fresh = r.added.filter((f) => f.new);
    toast(fresh.length ? `Đã thêm ${fresh.length > 1 ? `${fresh.length} font` : `font ${fresh[0].label}`}` : `Font ${last.label} đã có sẵn — đã chọn font đó`);
    const miss = r.added.filter((f) => f.missing);
    if (miss.length) toast(`${miss.map((f) => f.label).join(", ")} thiếu chữ tiếng Việt — chữ thiếu sẽ hiện bằng font khác`, { type: "info" });
  }
  for (const e of r.errors) if (!e.password) toast(`${e.file}: ${e.error}`, { type: "err" });
  const locked = r.errors.filter((e) => e.password);
  if (!locked.length) return;
  const again = files.filter((f) => locked.some((e) => e.file === f.name));
  const pw = await lkPackPassword(again.map((f) => f.name), locked.some((e) => e.password === "wrong"));
  if (pw) await lkFontSend(again, pw);
}

async function lkPackPassword(names, wrong) {
  let pw = "";
  const ok = await openModal(`<div class="modal-head"><span class="modal-ic">${ic("lock")}</span>
      <div><h2>${wrong ? "Mật khẩu chưa đúng" : "File nén có mật khẩu"}</h2><p>${names.map((n) => `<b>${esc(n)}</b>`).join(", ")} ${wrong ? "chưa giải nén được với mật khẩu vừa nhập — thử lại." : "cần mật khẩu để giải nén."} Mật khẩu thường ghi ở trang tải font.</p></div></div>
    <div class="modal-body"><div class="field"><label class="small" for="lk-pack-pw">Mật khẩu giải nén</label><input class="input" id="lk-pack-pw" autocomplete="off" spellcheck="false" autofocus></div></div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok">${ic("lock")}Giải nén</button></div>`, {
    size: "sm",
    onMount: (box) => {
      box.addEventListener("click", (e) => { if (e.target.closest("[data-action=modal-ok]")) pw = $("#lk-pack-pw", box).value; }, true);
      $("#lk-pack-pw", box).addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); box.querySelector("[data-action=modal-ok]").click(); }
      });
    },
  });
  return ok && pw ? pw : "";
}

function lkRenderVoices() {
  const box = $("#lk-voice-box");
  if (!box) return;
  const F = L.form, vs = L.voices?.voices || [];
  if (!vs.length) {
    box.innerHTML = `<select class="select" id="lk-voice" disabled><option>${L.voicesErr ? "Ngọc Huyền (mặc định)" : "Đang tải danh sách giọng…"}</option></select>${L.voicesErr ? `<span class="hint">Chưa lấy được danh sách giọng từ Krillin — sẽ dùng Ngọc Huyền. <button class="link small" data-action="lk-voices">Tải lại</button></span>` : ""}`;
    return;
  }
  if (!vs.some((v) => v.id === F.voice)) F.voice = L.voices.default;
  const g = { female: "nữ", male: "nam" };
  box.innerHTML = `<select class="select" id="lk-voice">${vs.map((v) => `<option value="${esc(v.id)}" ${v.id === F.voice ? "selected" : ""} title="${esc(v.description)}">${esc(v.name)}${g[v.gender] ? ` · ${g[v.gender]}` : ""}${v.id === L.voices.default ? " (mặc định)" : ""}</option>`).join("")}</select>`;
}

// Link đã làm trước đây: server so theo mã video (link rút gọn ↔ link đầy đủ, Douyin / Xiaohongshu).
// Kết quả giữ theo từng link để gõ tiếp không nháy; trạng thái việc lấy từ danh sách việc mới nhất.
const LK_SEEN = { byUrl: new Map(), timer: 0 };
function lkCheckSoon() { clearTimeout(LK_SEEN.timer); LK_SEEN.timer = setTimeout(lkCheck, 400); }
async function lkCheck() {
  clearTimeout(LK_SEEN.timer);
  const text = L.form.text;
  if (!lkUrls(text).length) return;
  try {
    for (const r of await api("/api/link-jobs/check", { method: "POST", body: { text } })) LK_SEEN.byUrl.set(r.url, r);
  } catch { return; }     // không kiểm tra được thì thôi cảnh báo — server vẫn bỏ qua link đang xử lý
  if (text === L.form.text) { lkRenderFound(); lkRenderSummary(); }
}
// link → { dup: link phía trên cùng video, jobs: việc cũ cùng video (mới nhất trước), run, done, count }
function lkSeen(urls) {
  const first = new Map(), out = new Map();
  for (const u of urls) {
    const r = LK_SEEN.byUrl.get(u), key = r?.key || u;
    const jobs = (r ? r.jobs : L.jobs.filter((j) => j.url === u)).map((j) => L.jobs.find((x) => x.id === j.id) || j);
    out.set(u, { dup: first.get(key) || null, jobs, count: Math.max(r?.count || 0, jobs.length),
      run: jobs.find((j) => LK_ACTIVE.has(j.status)), done: jobs.find((j) => j.status === "done") });
    if (!first.has(key)) first.set(key, u);
  }
  return out;
}
const lkAgain = (seen) => [...seen].filter(([, s]) => !s.dup && !s.run && s.done).map(([u]) => u);
// "đã lồng tiếng 14:20 hôm qua · bài #39 Đã đăng" (+ link khác nếu lần trước gửi bằng link khác)
function lkDoneInfo(u, j) {
  const d = parse(j.finished_at || j.created_at), p = j.post_id && post(j.post_id);
  return `${lkDub(j) ? "đã lồng tiếng" : "đã làm (không lồng tiếng)"} ${d ? `${hm(d)} ${dayLc(d)}` : ""} · ${j.post_id ? `bài #${j.post_id}${p ? ` ${STATUS[p.status]?.label || ""}` : ""}` : `việc #${j.id}`}${j.url !== u ? ` · gửi bằng link ${lkShort(j.url)}` : ""}`;
}

function lkRenderFound() {
  const box = $("#lk-found");
  if (!box) return;
  const urls = lkUrls(L.form.text);
  if (!urls.length) { box.innerHTML = L.form.text.trim() ? `<div class="small" style="color:var(--s-unverified)">Chưa thấy link nào — link cần bắt đầu bằng http:// hoặc https://</div>` : ""; globalThis.dyRender?.(); return; }
  const jobs = lkJobUrls(L.form.text), seen = lkSeen(jobs), again = lkAgain(seen);
  box.innerHTML = `<div class="lk-found">${urls.map((u) => {
    if (!seen.has(u)) return `<div class="lk-url">${ic("users", "sm")}<span class="ellipsis">${esc(lkShort(u))}</span><span class="pill info" title="Chọn video của user này trong khung bên dưới">trang user</span></div>`;
    if (LK_SEEN.byUrl.get(u)?.key?.startsWith("xhsuser:")) return `<div class="lk-url">${ic("users", "sm")}<span class="ellipsis">${esc(lkShort(u))}</span><a class="pill info" href="#/follow" title="Link trang user rednote không thành việc — theo dõi kênh để Gami tự kéo video mới về, hoặc dán link từng bài">trang user rednote · Theo dõi kênh</a></div>`;
    const s = seen.get(u), last = s.jobs[0], times = s.count > 1 ? ` · ${s.count} lần` : "";
    const note = s.dup ? `<span class="pill" title="Cùng video với ${esc(lkShort(s.dup))} ở trên — sẽ bỏ qua">trùng link trên</span>`
      : s.run ? `<span class="pill warn" title="Video này đang được xử lý${s.run.url !== u ? ` (gửi bằng link ${esc(lkShort(s.run.url))})` : ""} — sẽ bỏ qua">đang làm · việc #${s.run.id}</span>`
      : s.done ? `<span class="pill warn" title="Video này ${esc(lkDoneInfo(u, s.done))} — gửi lại sẽ ${L.form.dub ? "lồng tiếng lần nữa và " : ""}tạo thêm 1 bài">${ic("alert", "sm")}đã làm · ${s.done.post_id ? `bài #${s.done.post_id}` : `việc #${s.done.id}`}${times}</span>`
      : last ? `<span class="pill" title="Lần trước ${last.status === "failed" ? "lỗi" : "đã huỷ"} (việc #${last.id}) — gửi lại sẽ làm lại từ đầu">${last.status === "failed" ? "lần trước lỗi" : "từng huỷ"} · việc #${last.id}</span>` : "";
    return `<div class="lk-url">${ic("link", "sm")}<span class="ellipsis">${esc(lkShort(u))}</span>${note}</div>`;
  }).join("")}</div>
  ${again.length ? `<div class="small lk-again">${ic("alert", "sm")}<span class="grow">${again.length === jobs.length ? (jobs.length > 1 ? "Các video này" : "Video này") : `${again.length} video`} đã làm trước đó — gửi lại sẽ tạo thêm bài.</span><button class="link small" data-action="lk-drop-seen">Bỏ khỏi ô</button></div>` : ""}`;
  globalThis.dyRender?.();
}

function lkRenderAccounts() {
  const box = $("#lk-accs");
  if (!box) return;
  const F = L.form, list = lkAccounts();
  box.innerHTML = `<label class="acc-opt"><input type="radio" name="lk-acc" value="" ${F.account ? "" : "checked"}>
      <span class="avatar" style="--app-c:var(--text-3)">${ic("file", "sm")}</span><span style="min-width:0"><b>Không chọn kênh</b><small>Lưu vào nháp chung, chọn kênh sau</small></span><span class="tick">${ic("check", "sm")}</span></label>
    ${list.map((a) => `<label class="acc-opt"><input type="radio" name="lk-acc" value="${a.id}" ${a.id === F.account ? "checked" : ""} ${a.active ? "" : "disabled"}>
      ${avatar(a)}<span style="min-width:0"><b class="ellipsis">${esc(handle(a))}</b><small>${esc(appName(a.platform))}${a.label ? ` · ${esc(a.label)}` : ""}</small>
      <small class="faint ellipsis">${a.active ? (a.hashtags ? esc(a.hashtags) : "Chưa có hashtag kênh") : "Đang tắt"}</small></span><span class="tick">${ic("check", "sm")}</span></label>`).join("")}`;
}

function lkRenderAccOpts() {
  const box = $("#lk-acc-opts");
  if (!box) return;
  const F = L.form, a = lkAcc();
  const sig = `${a?.id || ""}|${a?.platform || ""}|${JSON.stringify(a?.watermark || "")}`;
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  if (F.action === "tiktok_draft" && a && !canDraft(a.platform)) F.action = "post";
  const draftOk = !a || canDraft(a.platform);
  box.innerHTML = `
    ${a ? `<div class="field" style="margin-top:16px"><label for="lk-tags">${ic("hash", "sm")}Hashtag của ${esc(handle(a))}</label>
      <input class="input${tagLimit() && lkTagsN(a.hashtags) > tagLimit() ? " over" : ""}" id="lk-tags" data-acc="${a.id}" value="${esc(a.hashtags || "")}" placeholder="#review #douyin #longtieng" autocomplete="off">
      <span class="hint${tagLimit() && lkTagsN(a.hashtags) > tagLimit() ? " over" : ""}" id="lk-tags-hint">${lkTagsHint()}</span>${globalThis.wmLinkHint?.(a) || ""}</div>` : ""}
    <div class="lk-opts">
      <div class="field"><label>Ai được xem</label><div class="seg block" role="radiogroup">${Object.entries(VIS).map(([k, v]) => `<label><input type="radio" name="lk-vis" value="${k}" ${F.visibility === k ? "checked" : ""}>${ic(v.icon, "sm")}${visLabel(k, a?.platform)}</label>`).join("")}</div></div>
      <div class="field"><label>Trên máy sẽ</label><div class="seg block" role="radiogroup"><label><input type="radio" name="lk-action" value="post" ${F.action === "post" ? "checked" : ""}>${ic("send", "sm")}Đăng bài</label><label ${draftOk ? "" : `title="${esc(appName(a?.platform))} không có lưu nháp trong app"`}><input type="radio" name="lk-action" value="tiktok_draft" ${F.action === "tiktok_draft" ? "checked" : ""} ${draftOk ? "" : "disabled"}>${ic("file", "sm")}Lưu nháp app</label></div></div>
    </div>`;
}

function lkRenderWhen() {
  const box = $("#lk-when");
  if (!box) return;
  const F = L.form, a = lkAcc(), n = lkJobUrls(F.text).length + lkPicks().length;
  if (!a && F.when !== "draft") F.when = "draft";
  const sig = `${F.when}|${!!a}|${n > 1}`;
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const opt = (v, icon) => `<label ${a || v === "draft" ? "" : 'title="Chọn kênh đăng trước"'}><input type="radio" name="lk-when" value="${v}" ${F.when === v ? "checked" : ""} ${a || v === "draft" ? "" : "disabled"}>${ic(icon, "sm")}${LK_WHEN[v]}</label>`;
  let body = "";
  if (F.when === "draft") body = `<p class="small muted lk-when-note">Bài nằm ở <b>Nháp</b>${a ? ` của ${esc(handle(a))}` : " chung"} — mở bài để xem video, sửa caption rồi lên lịch.</p>`;
  else if (F.when === "now") body = `<p class="small muted lk-when-note">Video xong là bài vào hàng <b>chạy ngay</b> trên máy (bỏ qua giới hạn ngày &amp; giãn cách của kênh).</p>`;
  else body = `<div class="grid2"><div class="field"><label for="lk-at">${n > 1 ? "Bài đầu tiên lúc" : "Đăng lúc"}</label><input class="input" type="datetime-local" id="lk-at" value="${esc(F.at)}" min="${toInput(new Date())}"></div>
      ${n > 1 ? `<div class="field"><label for="lk-gap">Mỗi bài cách nhau</label><div class="row"><input class="input" type="number" id="lk-gap" min="0" step="5" value="${F.gap}" style="width:110px"><span class="muted">phút</span></div></div>` : ""}</div>
    <p class="small muted lk-when-note">Nếu video xử lý xong sau giờ hẹn, bài chạy ngay khi video sẵn sàng. Giờ chạy thực tế lệch ngẫu nhiên theo cài đặt của kênh.</p>`;
  box.innerHTML = `<div class="seg block" role="radiogroup" style="margin-bottom:12px">${opt("draft", "file")}${opt("now", "zap")}${opt("schedule", "clock")}</div>${body}`;
}

function lkIssues() {
  const F = L.form, urls = lkJobUrls(F.text), picks = lkPicks(), out = [];
  if (!urls.length && !picks.length) out.push(lkUrls(F.text).length ? "Chọn video của trang user Douyin" : "Dán ít nhất 1 link");
  if (urls.length > 20) out.push("Tối đa 20 link một lần");
  if (picks.length > 100) out.push("Tối đa 100 video một lần");
  if (F.when !== "draft" && !lkAcc()) out.push("Chọn kênh đăng");
  if (F.when === "schedule" && (isNaN(new Date(F.at)) || new Date(F.at) < addMin(new Date(), -1))) out.push("Chọn giờ hẹn trong tương lai");
  return out;
}

function lkRenderSummary() {
  const box = $("#lk-summary");
  if (!box) return;
  const F = L.form, a = lkAcc(), urls = lkJobUrls(F.text), picks = lkPicks(), who = globalThis.dyName?.() || "user Douyin";
  const seen = lkSeen(urls), fresh = urls.filter((u) => !seen.get(u).dup && !seen.get(u).run), again = lkAgain(seen).length;
  const issues = lkIssues();
  if (urls.length && !fresh.length && !picks.length) issues.push(urls.length > 1 ? "Các link này đang được xử lý hoặc trùng nhau" : "Link này đang được xử lý");
  const voice = L.voices?.voices?.find((v) => v.id === F.voice)?.name || "Ngọc Huyền";
  const n = fresh.length + picks.length;
  const linkTxt = [urls.length ? `${urls.length} link${urls.length > fresh.length ? ` (bỏ qua ${urls.length - fresh.length})` : ""}` : "",
    picks.length ? `${picks.length} video từ ${esc(who)}` : ""].filter(Boolean).join(" · ") || "—";
  const at = new Date(F.at);
  const whenTxt = F.when === "schedule" ? (isNaN(at) ? "—" : `${hm(at)} ${dayLc(at)}${n > 1 ? `, cách ${F.gap}′` : ""}`) : F.when === "now" ? "Ngay khi xong" : "Lưu nháp";
  const st = krillinState();
  box.innerHTML = `
    <div class="sum-row"><span>Link</span><span>${linkTxt}</span></div>
    ${F.dub ? `<div class="sum-row"><span>Giọng · dịch</span><span>${esc(voice)} · ${LK_QUALITY[F.quality]} · ${LK_STYLES[F.style][0]}</span></div>
      <div class="sum-row"><span>Tiếng gốc</span><span>${F.mute ? "Tắt · chỉ giọng lồng tiếng" : "Giữ · trộn dưới giọng lồng tiếng"}</span></div>
      <div class="sum-row"><span>Vietsub</span><span>${F.subs ? `${LK_SUBS[F.subStyle][0]} · ${esc(lkFont()?.label || "font mặc định")} · ${LK_SUB_SIZES[F.subSize]}${lkSubExtras(lkFormSubs()).map((x) => ` · ${esc(x)}`).join("")}${F.subCover ? " · che sub Trung" : ""}` : "Không gắn · SRT cho CapCut"}</span></div>`
      : `<div class="sum-row"><span>Lồng tiếng</span><span>Tắt · giữ tiếng gốc</span></div><div class="sum-row"><span>Caption</span><span>Gợi ý từ mô tả gốc</span></div>`}
    <div class="sum-row"><span>Khung</span><span>9:16 · ${LK_FRAMES[F.frame][0]}</span></div>
    <div class="sum-row"><span>Kênh</span><span>${a ? esc(handle(a)) : "Nháp chung"}</span></div>
    <div class="sum-row"><span>Quyền xem</span><span>${visLabel(F.visibility, a?.platform)}${F.action === "tiktok_draft" ? " · lưu nháp app" : ""}</span></div>
    <div class="sum-row"><span>Khi nào</span><span>${whenTxt}</span></div>
    <div class="sum-row"><span>Nhãn AI</span><span>${F.dub ? "Bật" : "Tắt"}</span></div>
    ${F.visibility === "public" && F.when !== "draft" && F.action === "post" ? `<div class="small" style="color:var(--s-unverified)">${ic("globe", "sm")} Bài sẽ đăng công khai</div>` : ""}
    ${again ? `<div class="small" style="color:var(--s-unverified)">${ic("alert", "sm")} ${again} video đã làm trước đó — sẽ tạo thêm bài</div>` : ""}
    <button class="btn primary lg block" data-action="lk-submit" ${issues.length || L.submitting ? "disabled" : ""} style="margin-top:6px">${L.submitting ? `${ic("refresh", "spin")}Đang gửi…` : `${ic("send")}Gửi ${n > 1 ? `${n} ${picks.length ? "video" : "link"} ` : ""}${F.dub ? "sang Krillin" : "· không lồng tiếng"}`}</button>
    ${issues.length ? `<div class="small faint" style="text-align:center">${esc(issues[0])}</div>` : F.dub && !st.up && L.health ? `<div class="small" style="text-align:center;color:var(--s-unverified)">Krillin chưa chạy — việc sẽ chờ và tự gửi khi Krillin bật</div>` : ""}`;
}

function lkRenderKrillin() {
  const box = $("#lk-krillin");
  if (!box) return;
  const st = krillinState(), h = L.health;
  box.innerHTML = `<div class="row"><span class="dot ${st.dot}"></span><b class="grow">KrillinAI</b><a class="link small" href="${esc(krillinUrl())}" target="_blank" rel="noopener">${esc(lkShort(krillinUrl()))} ${ic("external", "sm")}</a></div>
    <p class="small ${st.up ? "muted" : ""}" ${st.up ? "" : 'style="color:var(--s-failed)"'}>${esc(st.long)}</p>
    ${h && !h.reachable ? `<p class="small muted">Mở Docker Desktop, bật container Krillin (dashboard cổng 8888) rồi đợi vài giây.</p>` : ""}
    ${h?.poller === false ? `<p class="small" style="color:var(--s-unverified)">Server chạy với GAMI_NO_KRILLIN=1 — Gami không gửi việc sang Krillin.</p>` : ""}`;
}

// Danh sách việc: chỉ thay những hàng đổi nội dung (giữ ảnh, hover, nút đang bấm)
function lkRenderJobs(force = false) {
  const box = $("#lk-jobs");
  if (!box) return;
  const cnt = $("#lk-jobs-count"), n = lkActiveCount();
  if (cnt) { cnt.textContent = n ? `${n} đang chạy` : `${L.jobs.length}`; cnt.className = `pill ${n ? "info" : ""}`; }
  if (!L.loaded) { box.innerHTML = `<div class="empty compact"><p class="faint">Đang tải…</p></div>`; return; }
  if (!L.jobs.length) { L.rows.clear(); box.innerHTML = `<div class="empty compact"><p class="faint">Chưa có việc nào. Dán link ở trên rồi bấm Gửi.</p></div>`; return; }
  const ids = L.jobs.map((j) => j.id).join(",");
  if (force || box.dataset.ids !== ids) {
    box.dataset.ids = ids;
    L.rows = new Map(L.jobs.map((j) => [j.id, lkRow(j)]));
    box.innerHTML = [...L.rows.values()].join("");
    return;
  }
  for (const j of L.jobs) {
    const html = lkRow(j);
    if (L.rows.get(j.id) === html) continue;
    L.rows.set(j.id, html);
    const el = box.querySelector(`[data-job="${j.id}"]`);
    if (el) el.outerHTML = html;
  }
}

function lkRow(j) {
  const s = lkS(j), dub = lkDub(j);
  const a = j.account_id ? acc(j.account_id) : null, o = j.options || {};
  const active = LK_ACTIVE.has(j.status);
  const pct = Math.max(0, Math.min(100, j.progress || 0));
  const when = j.post_when === "schedule" && j.scheduled_at ? `hẹn ${hm(parse(j.scheduled_at))} ${dayLc(parse(j.scheduled_at))}` : LK_WHEN[j.post_when];
  const meta = [o.user ? `${o.follow ? "theo dõi" : "từ"} ${o.user}` : "", ...(dub ? [o.voice || "Ngọc Huyền", LK_QUALITY[o.quality], LK_STYLES[o.style]?.[0], o.mute ? "tắt tiếng gốc" : ""] : ["Không lồng tiếng"]), o.subs ? `vietsub ${LK_SUBS[o.subs.style]?.[0] || ""}${lkSubLook(o.subs)}${o.subs.cover ? " + che sub Trung" : ""}` : "", LK_FRAMES[o.frame]?.[0], a ? handle(a) : "Nháp chung", when, visLabel(j.visibility, a?.platform)].filter(Boolean);
  const notes = j.quality_notes ? [...(j.quality_notes.reason_codes || []), ...(j.quality_notes.warnings || [])].map(lkNote) : [];
  const bad = dub && j.status === "done" && j.quality_status !== "completed";
  let detail = "";
  if (active) {
    const indet = j.status === "finishing" || (j.status === "processing" && !pct);
    detail = `${j.status === "submitted" ? "" : `<div class="bar lk-bar ${indet ? "indet" : ""}" style="margin:8px 0 4px"><i ${indet ? "" : `style="width:${pct}%"`}></i></div>`}
      <div class="small muted ellipsis">${esc(j.stage || (j.status === "submitted" ? (dub ? "Chờ gửi sang Krillin" : "Chờ tải video gốc") : "Đang xử lý…"))}${pct && !["finishing", "submitted"].includes(j.status) ? ` · ${pct}%` : ""}</div>`;
    if (j.status === "awaiting_source_ok") detail += `<div class="small" style="color:var(--s-unverified)">Nguồn dưới 1080p — chọn Tiếp tục (dùng nguồn thấp) hoặc Bỏ qua.</div>`;
  }
  if (j.last_error && j.status !== "done") detail += `<div class="small lk-err ${active ? "soft" : ""}">${esc(j.last_error)}</div>`;
  if (j.status === "done") {
    const p = post(j.post_id);
    const ps = p ? `<span class="status s-${p.status}">Bài #${p.id} · ${esc(STATUS[p.status]?.label || p.status)}</span>` : j.post_id ? `<span class="faint small">Bài #${j.post_id} đã bị xoá</span>` : "";
    detail = `<div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px">${ps}${!dub ? `<span class="pill">${ic("video")}Không lồng tiếng</span>` : bad ? `<span class="pill warn" title="${esc(notes.join(" · "))}">${ic("alert")}${j.quality_status ? "Krillin: chưa đạt" : "Chưa rõ chất lượng"}</span>` : `<span class="pill ok">${ic("check")}Đạt chất lượng</span>`}${j.video_info ? `<span class="small faint">${j.video_info.source.join("×")} → ${j.video_info.out.join("×")} · ${duration(j.video_info.duration)}</span>` : ""}</div>
      ${bad && notes.length ? `<div class="small ellipsis" style="color:var(--s-unverified);margin-top:4px" title="${esc(notes.join(" · "))}">${esc(notes.join(" · "))}</div>` : ""}`;
  }
  const b = [];
  if (j.status === "awaiting_source_ok") b.push(`<button class="btn sm primary" data-action="lk-job" data-id="${j.id}" data-arg="continue_low">${ic("play")}Tiếp tục</button>`, `<button class="btn sm ghost" data-action="lk-job" data-id="${j.id}" data-arg="skip_low">Bỏ qua</button>`);
  if (["failed", "canceled"].includes(j.status)) b.push(`<button class="btn sm" data-action="lk-job" data-id="${j.id}" data-arg="retry">${ic("refresh")}Thử lại</button>`);
  if (j.status === "done" && post(j.post_id)) b.push(`<button class="btn sm" data-action="open-post" data-id="${j.post_id}">${ic("edit")}Mở bài</button>`);
  if (j.status === "done" && j.has_srt) b.push(`<a class="btn sm ghost" href="/api/link-jobs/${j.id}/srt" download title="Phụ đề tiếng Việt để làm vietsub trong CapCut">${ic("download")}SRT</a>`);
  b.push(`<button class="btn sm ghost icon-only" data-action="lk-menu" data-id="${j.id}" aria-label="Thao tác khác">${ic("more")}</button>`);
  return `<div class="lk-job ${active ? "active" : ""}" data-job="${j.id}">
    ${lkThumb(j)}
    <div class="grow">
      <div class="row" style="gap:8px;flex-wrap:wrap"><span class="status ${s.cls}">${esc(s.label)}</span><a class="lk-link ellipsis" href="${esc(j.url)}" target="_blank" rel="noopener noreferrer" title="${esc(j.url)}">${esc(lkShort(j.url))}</a><span class="small faint">#${j.id} · <span data-rel="${esc(j.created_at)}"></span></span></div>
      ${j.post_caption ? `<div class="small clamp2" style="margin-top:4px">${esc(j.post_caption)}</div>` : ""}
      <div class="small faint lk-meta">${meta.map(esc).join(" · ")}</div>
      ${detail}
    </div>
    <div class="lk-acts">${b.join("")}</div>
  </div>`;
}

function lkMenu(j) {
  const it = [];
  if (j.status === "done" && post(j.post_id)) it.push({ action: "open-post", id: j.post_id, label: `Mở bài #${j.post_id}`, icon: "edit" });
  if (j.status === "done" && j.has_srt) it.push({ action: "lk-srt", id: j.id, label: "Tải phụ đề SRT (CapCut)", icon: "download" });
  if (j.status === "done" && lkDub(j)) it.push({ action: "lk-job", id: j.id, arg: "refetch", label: "Tải lại video từ Krillin", icon: "refresh" });
  if (["submitted", "processing", "awaiting_source_ok"].includes(j.status)) it.push({ action: "lk-job", id: j.id, arg: "cancel", label: "Huỷ việc", icon: "ban" });
  if (["failed", "canceled"].includes(j.status)) it.push({ action: "lk-job", id: j.id, arg: "retry", label: "Thử lại", icon: "refresh" });
  it.push({ action: "lk-copy", id: j.id, label: "Chép link gốc", icon: "copy" });
  if (j.krillin_batch_id) it.push({ action: "lk-krillin", id: j.id, label: "Mở trên Krillin", icon: "external" });
  if (!LK_ACTIVE.has(j.status)) it.push("-", { action: "lk-del", id: j.id, label: "Xoá khỏi danh sách", icon: "trash", danger: true });
  return it;
}

async function lkSubmit() {
  const F = L.form, a = lkAcc();
  if (lkIssues().length || L.submitting) return;
  if (lkUrls(F.text).some((u) => !LK_SEEN.byUrl.has(u))) {     // vừa dán xong bấm Gửi ngay: kiểm tra link đã làm trước
    L.submitting = true; lkRenderSummary();
    await lkCheck();
    L.submitting = false; lkRenderSummary();
    if (lkIssues().length) return;        // link rút gọn hoá ra là trang user: chưa chọn video nào
  }
  const urls = lkJobUrls(F.text), picks = lkPicks(), total = urls.length + picks.length;
  const seen = lkSeen(urls), again = lkAgain(seen);
  if (again.length) {
    const ok = await confirmBox({
      title: `${again.length > 1 ? `${again.length} video` : "Video"} này đã làm trước đó`,
      body: `${again.slice(0, 5).map((u) => `<b>${esc(lkShort(u))}</b>: ${esc(lkDoneInfo(u, seen.get(u).done))}`).join("<br>")}${again.length > 5 ? "<br>…" : ""}
        <br><br>Gửi lại sẽ ${F.dub ? "lồng tiếng lần nữa và " : ""}tạo thêm ${again.length > 1 ? `${again.length} bài` : "1 bài"}. Không cần thì bấm Thôi rồi chọn “Bỏ khỏi ô”.`,
      ok: "Vẫn gửi lại", icon: "alert",
    });
    if (!ok) return;
  }
  if (a && F.when !== "draft" && F.action === "post" && F.visibility === "public") {
    const ok = await confirmBox({
      title: `Đăng công khai ${total > 1 ? `${total} video` : "video"} lên ${handle(a)}?`,
      body: `${F.dub ? "Khi Krillin xong và đạt chất lượng" : "Khi video chuyển khung xong"}, Gami sẽ ${F.when === "now" ? "đăng ngay" : "đăng theo giờ hẹn"} ở chế độ <b>Công khai</b>${F.dub ? " (có nhãn AI)" : ""}. Muốn thử trước thì chọn <b>Chỉ mình tôi</b>.`,
      ok: "Đăng công khai", icon: "globe",
    });
    if (!ok) return;
  }
  const voice = L.voices?.voices?.find((v) => v.id === F.voice);
  L.submitting = true; lkRenderSummary();
  try {
    const r = await api("/api/link-jobs", { method: "POST", body: {
      text: urls.join("\n"), videos: picks, from_user: picks.length ? globalThis.dyName?.() || "" : "", dub: F.dub, voice_id: voice?.id || "", voice_name: voice?.name || "", quality: F.quality, style: F.style, frame: F.frame, auto_low_source: F.autoLow, mute_original: F.dub && F.mute,
      subs: F.dub && F.subs ? F.subStyle : "", subs_cover: F.dub && F.subs && F.subCover,
      subs_font: F.dub && F.subs ? F.subFont : "", subs_size: F.subSize,
      subs_case: F.subCase, subs_color: F.subColor, subs_edge: F.subEdge, subs_fill: F.subFill,
      account_id: a?.id ?? null, visibility: F.visibility, action: F.action, when: F.when,
      scheduled_at: F.when === "schedule" ? F.at : null, spacing_min: Number(F.gap) || 0,
    } });
    toast(`Đã gửi ${r.created.length} ${picks.length ? "video" : "link"}${r.skipped.length ? ` · bỏ qua ${r.skipped.length} ${picks.length ? "video đã làm, " : "link "}đang xử lý hoặc trùng` : ""}`);
    F.text = "";
    globalThis.dyReset?.();
    const t = $("#lk-text"); if (t) t.value = "";
  } catch (e) { fail(e); }
  L.submitting = false;
  await lkPoll();
  lkRenderFound(); lkRenderWhen(); lkRenderSummary();
}

async function lkJobAction(id, action) {
  const j = L.jobs.find((x) => x.id === id);
  if (action === "refetch") {
    const p = post(j?.post_id);
    const ok = await confirmBox({ title: "Tải lại video từ Krillin?", body: `Gami tải lại video thành phẩm (vd. sau khi bạn sửa câu dịch trên dashboard Krillin), chuyển khung 9:16 và ${p && EDITABLE.has(p.status) ? `thay video của bài #${p.id} — caption giữ nguyên` : "tạo bài nháp mới"}.`, ok: "Tải lại", icon: "refresh" });
    if (!ok) return;
  }
  try {
    const r = await api(`/api/link-jobs/${id}/${action}`, { method: "POST" });
    toast(r.message || { retry: "Đã gửi lại", cancel: "Đã huỷ việc", continue_low: "Đã xác nhận dùng nguồn thấp", skip_low: "Đã bỏ qua video này", refetch: "Đang tải lại từ Krillin" }[action] || "Xong", { type: r.message ? "info" : "ok" });
  } catch (e) { fail(e); }
  lkPoll();
}

Object.assign(ACTIONS, {
  "lk-submit": () => lkSubmit(),
  "lk-drop-seen": () => {     // bỏ các link đã làm trước đó khỏi ô dán (cả link trùng của chúng)
    const F = L.form, drop = new Set([...lkSeen(lkUrls(F.text))].filter(([, s]) => s.done && !s.run).map(([u]) => u));
    F.text = F.text.replace(LK_URL_RE, (m) => (drop.has(m.replace(/[.,;:!?]+$/, "")) ? "" : m)).replace(/[ \t]+$/gm, "").replace(/\n{3,}/g, "\n\n").trim();
    const t = $("#lk-text"); if (t) t.value = F.text;
    lkRenderFound(); lkRenderWhen(); lkRenderSummary();
    toast(`Đã bỏ ${drop.size} link đã làm`);
  },
  "lk-suggest": (el) => lkSuggest(el),
  "lk-voices": () => { L.voicesErr = ""; lkRenderVoices(); lkLoadVoices(); },
  "lk-fonts": () => { L.fontsErr = ""; lkRenderFonts(); lkLoadFonts(); },
  "lk-font-del": async (el) => {
    const f = lkFont(el.dataset.id);
    if (!f) return;
    const ok = await confirmBox({ title: `Xoá font “${f.label}”?`, body: "Việc đang chờ còn dùng font này sẽ gắn vietsub bằng font mặc định. Video đã làm xong không đổi.", ok: "Xoá", danger: true, icon: "trash" });
    if (!ok) return;
    try {
      const r = await api(`/api/subs/fonts/${encodeURIComponent(f.id)}`, { method: "DELETE" });
      lkSetFonts(r.fonts);
      lkSubsSave();
      toast(`Đã xoá font ${f.label}`);
    } catch (e) { fail(e); }
  },
  "lk-job": (el) => lkJobAction(Number(el.dataset.id), el.dataset.arg),
  "lk-menu": (el) => { const j = L.jobs.find((x) => x.id === Number(el.dataset.id)); if (j) openMenu(el, lkMenu(j)); },
  "lk-srt": (el) => { const x = document.createElement("a"); x.href = `/api/link-jobs/${el.dataset.id}/srt`; x.download = ""; document.body.append(x); x.click(); x.remove(); },
  "lk-krillin": () => window.open(krillinUrl(), "_blank", "noopener"),
  "lk-copy": async (el) => {
    const j = L.jobs.find((x) => x.id === Number(el.dataset.id));
    try { await navigator.clipboard.writeText(j.url); toast("Đã chép link"); } catch { toast(j.url, { type: "info" }); }
  },
  "lk-del": async (el) => {
    const j = L.jobs.find((x) => x.id === Number(el.dataset.id));
    if (!j) return;
    const ok = await confirmBox({ title: `Xoá việc #${j.id} khỏi danh sách?`, body: j.post_id && post(j.post_id) ? `Bài #${j.post_id} vẫn giữ nguyên (xoá bài ở trang Bài đăng nếu không cần).` : "File tạm Gami tải từ Krillin cũng bị xoá. Kết quả trên Krillin vẫn còn.", ok: "Xoá", danger: true, icon: "trash" });
    if (!ok) return;
    try { await api(`/api/link-jobs/${j.id}`, { method: "DELETE" }); toast(`Đã xoá việc #${j.id}`); } catch (e) { fail(e); }
    lkPoll();
  },
});

// ô nhập trên trang Từ link: giữ giá trị trong L.form để vẽ lại trang không mất chữ
document.addEventListener("input", (e) => {
  const t = e.target, F = L.form;
  if (t.id === "lk-text") { F.text = t.value; lkRenderFound(); lkRenderWhen(); lkRenderSummary(); lkCheckSoon(); }
  else if (t.id === "lk-at") { F.at = t.value; lkRenderSummary(); }
  else if (t.id === "lk-gap") { F.gap = Math.max(0, Number(t.value) || 0); lkRenderSummary(); }
});
document.addEventListener("change", (e) => {
  const t = e.target, F = L.form;
  if (t.id === "lk-voice") F.voice = t.value;
  else if (t.id === "lk-dub") { F.dub = t.checked; lkRenderDub(); }
  else if (t.id === "lk-auto") F.autoLow = t.checked;
  else if (t.id === "lk-mute") F.mute = t.checked;
  else if (t.id === "lk-subs") { F.subs = t.checked; $("#lk-subs-opts")?.toggleAttribute("hidden", !F.subs); $("#lk-step2-hint").textContent = lkStep2Hint(); lkSampleSoon(0); }
  else if (t.id === "lk-sub-cover") F.subCover = t.checked;
  else if (t.name === "lk-sub-style") { F.subStyle = t.value; $("#lk-sub-hint").textContent = LK_SUBS[F.subStyle][1]; lkRenderColors(); lkSubsSave(); lkSampleSoon(); }
  else if (t.name === "lk-sub-case") { F.subCase = t.value; lkSubsSave(); lkSampleSoon(); }
  else if (t.name?.startsWith("lk-sub-color-") || t.id?.startsWith("lk-sub-pick-")) {
    const key = (t.name || t.id).split("-").pop(), hex = lkHex(t.value);
    if (hex && LK_COLOR_KEYS[key]) { F[LK_COLOR_KEYS[key]] = hex; lkRenderColors(); lkSubsSave(); lkSampleSoon(); }
  }
  else if (t.name === "lk-sub-font") { F.subFont = t.value; lkFontHint(); lkSubsSave(); lkSampleSoon(); }
  else if (t.name === "lk-sub-size") { F.subSize = Number(t.value); lkSubsSave(); lkSampleSoon(); }
  else if (t.id === "lk-font-file") { lkFontUpload(t); return; }
  else if (t.name === "lk-quality") F.quality = t.value;
  else if (t.name === "lk-style") { F.style = t.value; $("#lk-style-hint").textContent = LK_STYLES[F.style][1]; }
  else if (t.name === "lk-frame") { F.frame = t.value; $("#lk-frame-hint").textContent = LK_FRAMES[F.frame][1]; }
  else if (t.name === "lk-acc") { F.account = Number(t.value) || null; lkRenderAccOpts(); lkRenderWhen(); }
  else if (t.name === "lk-vis") F.visibility = t.value;
  else if (t.name === "lk-action") F.action = t.value;
  else if (t.name === "lk-when") { F.when = t.value; if (F.when === "schedule" && new Date(F.at) < new Date()) F.at = toInput(suggestTime()); lkRenderWhen(); }
  else return;
  lkRenderSummary();
});

// hashtag kênh: ô trên trang Từ link (#lk-tags) và ô trong thẻ tài khoản (.acc-tags) — lưu khi rời ô / Enter.
// Quá số hashtag TikTok nhận thì báo ngay khi gõ và không lưu (server cũng chặn).
document.addEventListener("input", (e) => {
  const t = e.target;
  if (!t.matches?.("#lk-tags, .acc-tags")) return;
  const over = tagLimit() && lkTagsN(t.value) > tagLimit();
  t.classList.toggle("over", !!over);
  const h = t.id === "lk-tags" && $("#lk-tags-hint");
  if (h) { h.textContent = lkTagsHint(); h.classList.toggle("over", !!over); }
});
document.addEventListener("keydown", (e) => {
  if (!e.target.matches?.("#lk-tags, .acc-tags")) return;
  if (e.key === "Enter") e.target.blur();
  if (e.key === "Escape") { e.target.value = e.target.defaultValue; e.target.dispatchEvent(new Event("input", { bubbles: true })); e.target.blur(); }
});
document.addEventListener("focusout", async (e) => {
  const t = e.target;
  if (!t.matches?.("#lk-tags, .acc-tags")) return;
  const v = lkTags(t.value);
  t.value = v;
  if (v === lkTags(t.defaultValue)) return;
  if (tagLimit() && lkTagsN(v) > tagLimit()) { toast(lkTagsOverMsg(lkTagsN(v)), { type: "err" }); return; }
  if (!(await saveAccount(Number(t.dataset.acc), { hashtags: v }))) return;
  t.defaultValue = v;
  if (t.id === "lk-tags") { toast(v ? `Đã lưu hashtag cho ${handle(acc(Number(t.dataset.acc)))}` : "Đã xoá hashtag kênh"); lkRenderAccounts(); }
});

lkRenderSide();
lkPoll();
