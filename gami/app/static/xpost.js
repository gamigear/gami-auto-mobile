// ============================================================ SAO CHÉP KÊNH TIKTOK + KÊNH ĐĂNG BẰNG CHROME
// Kênh TikTok đã có tương tác → bài tốt thành nháp ở Facebook / YouTube Shorts / Instagram Reels (gami/app/xposts.py).
// Kênh YouTube / Instagram đăng bằng Chrome trên Mac: thêm kênh, đăng nhập (người dùng tự đăng nhập trong cửa sổ Chrome
// Gami mở), proxy riêng từng kênh (gami/app/web_accounts.py).
// Nạp sau app.js, dùng chung S, ACTIONS, api(), openModal()…

const XP = { acc: null, data: null, timer: null, sel: new Set(), busy: false, ipBusy: {} };
const xpTargets = () => S.state?.xpost_targets || ["facebook", "youtube_web", "instagram_web"];
const isBrowserApp = (k) => (S.state?.browser_apps || ["youtube_web", "instagram_web"]).includes(k);
const isXpSource = (a) => !!a?.xpost;
const xpNum = (n) => (n == null ? "—" : n >= 1e6 ? `${(n / 1e6).toFixed(1).replace(/\.0$/, "")}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1).replace(/\.0$/, "")}K` : String(n));
const xpAccLabel = (a) => `${handle(a)}${a.label ? ` · ${a.label}` : ""}`;

// ---------------------------------------------------------------- thẻ tài khoản
globalThis.xpCard = (a) => {
  if (isXpSource(a)) {
    const cfg = a.xpost, targets = cfg.targets.map((id) => liveAcc(id)).filter(Boolean);
    return `<div class="xp-box">
      <div class="row" style="gap:8px">${ic("copy", "sm")}<b style="font-weight:550">Sao chép sang kênh khác</b><span class="spacer"></span>
        <button class="btn sm" type="button" data-action="xp-open" data-id="${a.id}">${targets.length ? "Mở" : "Thiết lập"}</button></div>
      <div class="small ${targets.length ? "muted" : "faint"}">${targets.length
        ? `${targets.map((t) => `<span class="xp-chip a-${t.platform}"><span class="app-dot"></span>${esc(handle(t))}</span>`).join(" ")}<br>${cfg.auto ? `Tự tạo nháp khi bài đạt ≥ ${xpNum(cfg.min_views)} lượt xem` : "Chỉ sao chép tay"}`
        : "Bài TikTok có lượt xem tốt được đăng lại ở Facebook, YouTube Shorts, Instagram."}</div>
    </div>`;
  }
  if (isBrowserApp(a.platform)) return webBox(a);
  return "";
};

function webBox(a) {
  const w = a.web || {}, list = S.proxies || [], busy = XP.ipBusy[a.id];
  const state = w.window ? `<span class="muted">${ic("refresh", "spin sm")}Cửa sổ Chrome đang mở — đăng nhập ${esc(appName(a.platform).replace(" (web)", ""))} trong cửa sổ đó</span>`
    : w.logged_in ? `<span style="color:var(--s-verified)">${ic("check-circle", "sm")}Đã đăng nhập${w.name ? ` · ${esc(w.name)}` : ""}${w.id ? ` · <span class="faint" title="Mã kênh / người dùng ghi lúc đăng nhập — lúc đăng, Gami chỉ đăng khi trang đang ở đúng mã này">${esc(w.id)}</span>` : ""}${w.at ? ` · ${esc(rel(w.at))}` : ""}</span>`
    : `<span class="px-err">${ic("alert", "sm")}Chưa đăng nhập — bấm Đăng nhập rồi tự đăng nhập trong cửa sổ Chrome</span>`;
  const opts = list.map((p) => `<option value="${p.id}" ${p.id === a.proxy_id ? "selected" : ""}>${esc(pxName(p))}${p.check_ip ? ` · ${esc(p.check_ip)}` : ""}${p.check_ok === 0 ? " · lỗi" : ""}</option>`).join("");
  return `<div class="xp-box">
    <div class="row" style="gap:8px">${ic("globe", "sm")}<b style="font-weight:550">Chrome của kênh</b><span class="spacer"></span>
      ${w.window ? `<button class="btn sm" type="button" data-action="web-login-close" data-id="${a.id}">Đóng cửa sổ</button>`
        : `<button class="btn sm ${w.logged_in ? "" : "primary"}" type="button" data-action="web-login" data-id="${a.id}" title="Mở cửa sổ Chrome riêng của kênh để bạn tự đăng nhập (Gami không lưu mật khẩu)">${w.logged_in ? "Đăng nhập lại" : "Đăng nhập"}</button>`}</div>
    <div class="small">${state}${w.error && !w.window ? `<br><span class="faint">${esc(w.error)}</span>` : ""}</div>
    <div class="row" style="gap:6px;margin-top:6px"><select class="select sm grow" data-web-proxy="${a.id}" aria-label="Proxy của kênh" ${w.window ? "disabled" : ""}>
        <option value="">Không dùng proxy (mạng của Mac)</option>${opts}</select>
      <button class="btn sm ghost" type="button" data-action="web-ip" data-id="${a.id}" ${busy ? "disabled" : ""} title="Xem Chrome của kênh ra mạng bằng IP nào">${ic("refresh", busy ? "spin" : "")}IP</button></div>
    ${w.ip ? `<div class="small faint">Lần đăng nhập gần nhất ra mạng bằng IP ${esc(w.ip)}</div>` : ""}
  </div>`;
}

globalThis.webAddButton = () => `<button class="btn" type="button" data-action="web-add">${ic("plus")}Thêm kênh YouTube / Instagram</button>`;

// bài sao chép: dòng "Sao chép từ bài #…" trong ngăn chi tiết bài
globalThis.xpPostInfo = (p) => {
  if (!p.xpost_of) return "";
  const src = post(p.xpost_of), a = src && acc(src.account_id);
  return `<div class="callout info" style="margin-bottom:12px">${ic("copy")}<div>Sao chép từ <a class="link" href="#" data-action="open-post" data-id="${p.xpost_of}">bài TikTok #${p.xpost_of}</a>${a ? ` · ${esc(handle(a))}` : ""}. Caption đã chuyển cho ${esc(appName(acc(p.account_id)?.platform))}: xem lại rồi hẹn giờ.${p.ai_label && !canAiLabel(acc(p.account_id)?.platform) ? `<br><b>Bài gốc có nhãn AI</b> — ${esc(appName(acc(p.account_id)?.platform))} chưa gắn được nhãn AI tự động: tắt nhãn AI để đăng, hoặc đăng tay.` : ""}</div></div>`;
};

// ---------------------------------------------------------------- hộp sao chép kênh
async function xpLoad() {
  if (!XP.acc) return;
  try { XP.data = await api(`/api/xpost/${XP.acc}`); } catch (e) { fail(e); }
  xpRender();
  clearTimeout(XP.timer);
  if (XP.data?.running && modal.open) XP.timer = setTimeout(xpLoad, 3000);
}

function xpScanLine(d) {
  const s = d.scan;
  if (d.running) return `<span class="muted">${ic("refresh", "spin sm")}Đang đọc lượt xem trên trang TikTok công khai…</span>`;
  if (!s) return `<span class="faint">Chưa quét lần nào.</span>`;
  if (s.status === "failed") return `<span class="px-err">${ic("alert", "sm")}Quét ${esc(rel(s.finished_at || s.created_at))} lỗi: ${esc(s.error)}</span>`;
  const m = s.summary || {}, made = (m.created || []).length, sk = m.skipped || [];
  const why = [...new Set(sk.map((x) => x.reason))].slice(0, 2).join("; ");
  return `<span class="muted">Quét ${esc(rel(s.finished_at || s.created_at))}: ${m.videos ?? 0} video trên trang, khớp ${m.matched ?? 0} bài Gami${made ? `, tạo <b>${made}</b> nháp` : ""}${sk.length ? `, bỏ qua ${sk.length} (${esc(why)})` : ""}.</span>`;
}

function xpCell(p, t) {
  const c = p.copies[t.id] || {};
  if (c.post) {
    const st = c.status ? (STATUS[c.status]?.label || c.status) : "đã xoá";
    return c.status ? `<a href="#" class="xp-done" data-action="open-post" data-id="${c.post}" title="Bài #${c.post} · ${esc(st)}${c.how === "auto" ? " · tự tạo" : ""}">${ic("check", "sm")}${esc(st)}</a>`
      : `<span class="faint" title="Bản sao chép #${c.post} đã bị xoá — tick bài rồi “Sao chép lại”">đã xoá</span>`;
  }
  if (c.too_long) return `<span class="faint" title="${esc(c.too_long)}">quá dài</span>`;
  return `<span class="faint">—</span>`;
}

function xpRender() {
  if (!modal.open || !XP.acc) return;
  const a = acc(XP.acc), d = XP.data;
  if (!d) { modalBox.innerHTML = `<div class="modal-body"><span class="faint">Đang tải…</span></div>`; return; }
  const cfg = d.config, chosen = new Set(cfg.targets);
  const pool = S.accounts.filter((x) => xpTargets().includes(x.platform) && x.id !== a.id && !x.deleted_at && (x.active || chosen.has(x.id)))
    .sort((x, y) => xpTargets().indexOf(x.platform) - xpTargets().indexOf(y.platform));
  const off = S.accounts.filter((x) => xpTargets().includes(x.platform) && !x.deleted_at && !x.active && !chosen.has(x.id)).length;
  const targets = d.targets;
  const rows = d.posts.map((p) => `<tr>
      <td><input type="checkbox" data-xp-sel="${p.id}" ${XP.sel.has(p.id) ? "checked" : ""} aria-label="Chọn bài #${p.id}"></td>
      <td class="xp-cap"><a href="#" data-action="open-post" data-id="${p.id}" class="ellipsis" title="${esc(p.caption)}">${esc(p.caption || p.video_name)}</a>
        <span class="small faint">#${p.id} · ${esc(rel(p.stats?.posted_at || p.finished_at))}${p.ai_label ? " · nhãn AI" : ""}${p.below ? ` · <span title="Chưa tự sao chép: ${esc(p.below)}">${esc(p.below)}</span>` : ""}</span></td>
      <td class="tnum small" title="${p.stats ? `${p.stats.views} xem · ${p.stats.likes} thích · ${p.stats.comments} bình luận · ${p.stats.shares} chia sẻ${p.stats_at ? ` · đọc ${rel(p.stats_at)}` : ""}` : "Chưa đọc được lượt xem"}">${p.stats ? `<b>${xpNum(p.stats.views)}</b> xem<br><span class="faint">${xpNum(p.stats.likes)} thích</span>` : `<span class="faint">—</span>`}</td>
      ${targets.map((t) => `<td class="small">${xpCell(p, t)}</td>`).join("")}
    </tr>`).join("");
  modalBox.innerHTML = `<div class="modal-head"><span class="modal-ic">${ic("copy")}</span>
      <div><h2>Sao chép kênh · ${esc(handle(a))}</h2><p>Bài TikTok đã đăng qua Gami có lượt xem tốt được tạo thành <b>nháp</b> ở các kênh dưới đây (caption chuyển cho từng nền tảng, video gốc không logo TikTok). Bạn xem lại rồi hẹn giờ — Gami không tự đăng.</p></div>
      <button class="btn ghost icon-only sm x" data-action="modal-close" aria-label="Đóng">${ic("x")}</button></div>
    <div class="modal-body xp-body">
      <section><h3>Kênh đích</h3>
        ${pool.length ? `<div class="xp-targets">${pool.map((t) => `<label class="xp-target"><input type="checkbox" data-xp-target="${t.id}" ${chosen.has(t.id) ? "checked" : ""}>
          <span class="avatar sm a-${t.platform}"><span style="font-size:10px">${APP_SHORT[t.platform] || ""}</span></span>
          <span class="grow" style="min-width:0"><b class="ellipsis">${esc(xpAccLabel(t))}</b><span class="small faint">${esc(appName(t.platform))}${isBrowserApp(t.platform) ? (t.web?.logged_in ? "" : " · chưa đăng nhập") : ` · ${esc(devName(deviceOf(t.device_serial)) || t.device_serial)}`}${t.active ? "" : " · đang tắt"}</span></span></label>`).join("")}</div>`
          : `<p class="small faint">Chưa có kênh Facebook / YouTube / Instagram nào.</p>`}
        <div class="row small" style="gap:8px;margin-top:8px;flex-wrap:wrap"><button class="btn sm" type="button" data-action="web-add">${ic("plus")}Thêm kênh YouTube / Instagram</button><span class="faint">Fanpage Facebook: đồng bộ app Facebook trên máy ở trang Thiết bị.${off ? ` ${off} kênh đang tắt không hiện — bật ở trang Tài khoản.` : ""}</span></div>
      </section>
      <section><h3>Tự sao chép</h3>
        <label class="row small" style="gap:8px;cursor:pointer"><span class="switch"><input type="checkbox" data-xp-cfg="auto" ${cfg.auto ? "checked" : ""}><span></span></span>Mỗi ngày lúc ${esc(d.daily_at)} đọc lượt xem trên trang TikTok công khai, bài đạt ngưỡng thành nháp</label>
        <div class="xp-th small">Lượt xem ≥ <input class="input sm" type="number" min="0" step="100" value="${cfg.min_views}" data-xp-cfg="min_views">
          · đăng được ≥ <input class="input sm" type="number" min="0" value="${cfg.min_age_h}" data-xp-cfg="min_age_h"> giờ
          · không quá <input class="input sm" type="number" min="0" value="${cfg.max_age_d}" data-xp-cfg="max_age_d"> ngày</div>
        <div class="row small" style="gap:8px;margin-top:8px">${xpScanLine(d)}<span class="spacer"></span><button class="btn sm" type="button" data-action="xp-scan" ${d.running ? "disabled" : ""}>${ic("search")}Quét ngay</button></div>
      </section>
      <section><h3>Bài đã đăng <span class="small faint">· ${d.posts.length} bài gần nhất của ${esc(handle(a))} đăng qua Gami</span></h3>
        ${d.posts.length ? `<div class="xp-table-wrap"><table class="xp-table"><thead><tr><th></th><th>Bài</th><th>Lượt xem</th>${targets.map((t) => `<th title="${esc(appName(t.platform))}"><span class="app-dot a-${t.platform}"></span>${esc(handle(t))}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`
          : `<p class="small faint">Chưa có bài nào đăng thành công qua Gami.</p>`}
      </section>
    </div>
    <div class="modal-foot"><span class="small faint grow">${XP.sel.size ? `Đã chọn ${XP.sel.size} bài` : "Tick bài để sao chép tay (bỏ qua ngưỡng)"}</span>
      <button class="btn" type="button" data-action="xp-copy" data-arg="again" ${XP.sel.size && targets.length && !XP.busy ? "" : "disabled"} title="Tạo lại bản sao chép đã xoá / huỷ">Sao chép lại</button>
      <button class="btn primary" type="button" data-action="xp-copy" ${XP.sel.size && targets.length && !XP.busy ? "" : "disabled"}>${ic("copy")}Sao chép bài đã chọn</button></div>`;
}

function xpOpen(id) {
  Object.assign(XP, { acc: id, data: null });
  XP.sel.clear();
  openModal("", { size: "wide" }).then(() => { XP.acc = null; clearTimeout(XP.timer); refresh({ force: true }); });
  xpRender();
  xpLoad();
}

async function xpSave(patch) {
  try { await api(`/api/xpost/${XP.acc}`, { method: "PATCH", body: patch }); } catch (e) { fail(e); }
  xpLoad();
}

async function xpCopy(again) {
  XP.busy = true; xpRender();
  try {
    const r = await api("/api/xpost/copy", { method: "POST", body: { posts: [...XP.sel], targets: XP.data.config.targets, again } });
    const skip = r.skipped.length ? ` · bỏ qua ${r.skipped.length} (${[...new Set(r.skipped.map((s) => s.reason))].slice(0, 2).join("; ")})` : "";
    toast(`Đã tạo ${r.created.length} nháp${skip}`, { type: r.created.length ? "ok" : "err" });
    XP.sel.clear();
  } catch (e) { fail(e); }
  XP.busy = false;
  xpLoad();
}

// ---------------------------------------------------------------- kênh web
async function webAdd() {
  let values = null;
  const ok = await openModal(`<div class="modal-head"><span class="modal-ic">${ic("globe")}</span>
      <div><h2>Thêm kênh YouTube / Instagram</h2><p>Kênh đăng bằng Chrome trên máy Mac, mỗi kênh một hồ sơ Chrome riêng. Thêm xong bấm <b>Đăng nhập</b> và tự đăng nhập trong cửa sổ Chrome — Gami không thấy mật khẩu.</p></div></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:12px">
      <div class="field"><label class="small" for="wa-plat">Nền tảng</label><select class="select" id="wa-plat">${["youtube_web", "instagram_web"].filter(isBrowserApp).map((k) => `<option value="${k}">${esc(appName(k))}</option>`).join("")}</select></div>
      <div class="field"><label class="small" for="wa-name">Tên kênh</label><input class="input" id="wa-name" placeholder="YouTube: @handle · Instagram: tên người dùng" autocomplete="off" autofocus></div>
      <div class="field"><label class="small" for="wa-label">Ghi chú <span class="faint">· tuỳ chọn</span></label><input class="input" id="wa-label" placeholder="vd: Kênh mèo" autocomplete="off"></div>
    </div>
    <div class="modal-foot"><button class="btn" data-action="modal-close">Thôi</button><button class="btn primary" data-action="modal-ok">Thêm kênh</button></div>`, {
    size: "sm",
    onMount: (box) => box.addEventListener("click", (e) => {
      if (e.target.closest("[data-action=modal-ok]")) values = { platform: $("#wa-plat", box).value, username: $("#wa-name", box).value, label: $("#wa-label", box).value };
    }, true),
  });
  if (!ok || !values) return;
  try {
    const r = await api("/api/web-accounts", { method: "POST", body: values });
    toast(`Đã thêm kênh ${appName(values.platform)} — bấm Đăng nhập trên thẻ kênh`);
    await refresh({ force: true });
    if (XP.acc) xpLoad();
    else { go("accounts"); setTimeout(() => $(`[data-acc-card="${r.id}"]`)?.scrollIntoView({ block: "center" }), 300); }
  } catch (e) { fail(e); }
}

async function webLogin(id) {
  try {
    await api(`/api/web-accounts/${id}/login`, { method: "POST" });
    toast("Đã mở cửa sổ Chrome của kênh — đăng nhập trong đó, xong Gami tự đóng cửa sổ");
  } catch (e) { fail(e); }
  refresh({ force: true });
}

async function webIp(id) {
  XP.ipBusy[id] = true; renderView();
  try {
    const r = await api(`/api/web-accounts/${id}/proxy/check`, { method: "POST" });
    toast(r.proxy ? `Chrome của kênh ra mạng bằng IP ${r.ip} (qua proxy)` : `Kênh không dùng proxy — ra mạng bằng IP của Mac ${r.ip}`);
  } catch (e) { fail(e); }
  delete XP.ipBusy[id];
  renderView();
}

Object.assign(ACTIONS, {
  "xp-open": (el) => xpOpen(Number(el.dataset.id)),
  "xp-scan": async () => {
    try { await api(`/api/xpost/${XP.acc}/scan`, { method: "POST" }); } catch (e) { fail(e); }
    xpLoad();
  },
  "xp-copy": (el) => xpCopy(el.dataset.arg === "again"),
  "web-add": () => { if (modal.open) closeModal(null); setTimeout(webAdd, 0); },
  "web-login": (el) => webLogin(Number(el.dataset.id)),
  "web-login-close": async (el) => {
    try { await api(`/api/web-accounts/${el.dataset.id}/login`, { method: "DELETE" }); } catch (e) { fail(e); }
    setTimeout(() => refresh({ force: true }), 1500);
  },
  "web-ip": (el) => webIp(Number(el.dataset.id)),
});

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.dataset.xpTarget) {
    const ids = [...modalBox.querySelectorAll("[data-xp-target]:checked")].map((x) => Number(x.dataset.xpTarget));
    xpSave({ targets: ids });
  }
  if (t.dataset.xpCfg) xpSave({ [t.dataset.xpCfg]: t.type === "checkbox" ? t.checked : Number(t.value) });
  if (t.dataset.xpSel) {
    const id = Number(t.dataset.xpSel);
    if (t.checked) XP.sel.add(id); else XP.sel.delete(id);
    xpRender();
  }
  if (t.dataset.webProxy) {
    try {
      await api(`/api/web-accounts/${t.dataset.webProxy}/proxy`, { method: "PUT", body: { proxy_id: t.value ? Number(t.value) : null } });
      toast(t.value ? "Đã gán proxy cho kênh — bấm IP để kiểm tra" : "Kênh dùng mạng của Mac");
    } catch (err) { fail(err); }
    refresh({ force: true });
  }
});
