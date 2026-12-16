// ============================================================ PROXY
// Danh sách proxy; mỗi máy Android gán 1 proxy, mỗi tài khoản app Android gán được proxy riêng (thay proxy của máy
// cho việc của tài khoản đó). Chạy bằng app sing-box trên máy (gami/proxy.py).
// Nạp sau app.js, dùng chung S, VIEWS, ACTIONS, api()…

const PX = { text: "", scheme: "socks5", adding: false, checking: new Set(), checkingAll: false, busy: {} };
const pxName = (p) => (p ? p.label || `${p.host}:${p.port}` : "");
const pxAddr = (p) => `${p.scheme === "http" ? "HTTP" : "SOCKS5"} · ${p.host}:${p.port}${p.username ? ` · ${p.username}` : ""}`;
const pxById = (id) => (S.proxies || []).find((p) => p.id === id);
const pxState = (p) => (p.check_ok === 1 ? { dot: "ok", text: "Dùng được" } : p.check_ok === 0 ? { dot: "off", text: "Lỗi" } : { dot: "", text: "Chưa kiểm tra" });

VIEWS.proxies = () => {
  const list = S.proxies || [];
  const nOk = list.filter((p) => p.check_ok === 1).length, nBad = list.filter((p) => p.check_ok === 0).length;
  $("#view").innerHTML = `
    <div class="page-head">
      <div><h1>Proxy</h1><p>Máy Android ra mạng qua proxy trong danh sách — mọi app trên máy, cả lúc TikTok tải video lên. Gán proxy cho máy ở trang <a class="link" href="#/devices">Thiết bị</a>, hoặc proxy riêng cho từng tài khoản ở trang <a class="link" href="#/accounts">Tài khoản</a>.</p></div>
      <div class="spacer"></div>
      <div class="page-actions"><button class="btn" data-action="px-check-all" ${list.length && !PX.checkingAll ? "" : "disabled"}>${ic("refresh", PX.checkingAll ? "spin" : "")}${PX.checkingAll ? "Đang kiểm tra…" : "Kiểm tra tất cả"}</button></div>
    </div>
    <section class="card px-add">
      <div class="card-head"><h2>Thêm proxy</h2></div>
      <div class="card-pad" style="display:flex;flex-direction:column;gap:12px">
        <textarea class="textarea" id="px-text" rows="5" spellcheck="false" autocomplete="off" placeholder="Mỗi dòng 1 proxy, ví dụ:
1.2.3.4:1080:user:pass  VN Viettel 1
socks5://user:pass@1.2.3.4:1080
http://5.6.7.8:3128">${esc(PX.text)}</textarea>
        <div class="row" style="flex-wrap:wrap;gap:10px">
          <label class="small muted row" for="px-scheme">Dòng không ghi kiểu là
            <select class="select sm" id="px-scheme" style="width:auto"><option value="socks5" ${PX.scheme === "socks5" ? "selected" : ""}>SOCKS5</option><option value="http" ${PX.scheme === "http" ? "selected" : ""}>HTTP</option></select></label>
          <span class="small faint grow">Nhận host:port, host:port:user:pass, user:pass@host:port, socks5://…, http://… Chữ sau khoảng trắng là nhãn.</span>
          <button class="btn primary" data-action="px-add" ${PX.adding ? "disabled" : ""}>${ic("plus")}Thêm vào danh sách</button>
        </div>
      </div>
    </section>
    <section class="card px-list-card">
      <div class="card-head"><h2>Danh sách</h2><span class="small faint">${list.length} proxy${nOk ? ` · ${nOk} dùng được` : ""}${nBad ? ` · ${nBad} lỗi` : ""}</span></div>
      ${list.length ? `<div class="px-list">${list.map(pxRow).join("")}</div>` : emptyBox("globe", "Chưa có proxy", "Dán danh sách proxy vào ô phía trên. Gami kiểm tra từng proxy từ máy Mac rồi bạn gán cho từng điện thoại.")}
    </section>
    <div class="callout" style="margin-top:16px">${ic("info")}<div><b>Proxy chạy trên máy thế nào?</b><p>Gami nạp proxy vào app <b>sing-box</b> trên điện thoại (VPN), nên mọi kết nối của máy đi qua proxy, kể cả DNS. Trước mỗi bài Gami kiểm tra IP máy thấy; proxy chết hoặc máy không đi qua proxy thì bài không đăng và thử lại sau 10 phút. Điện thoại chỉ chạy 1 VPN một lúc: tài khoản có proxy riêng thì Gami nạp proxy đó trước mỗi việc của tài khoản (~15 giây khi đổi proxy), tài khoản khác dùng proxy của máy.</p></div></div>`;
};

function pxRow(p) {
  const st = pxState(p), busy = PX.checking.has(p.id);
  const devs = p.devices.map((s) => devName(deviceOf(s)) || s);
  return `<div class="px-row">
    <span class="dot ${busy ? "busy" : st.dot}" title="${esc(st.text)}"></span>
    <div class="grow">
      <input class="acc-label px-label" value="${esc(p.label)}" placeholder="${esc(`${p.host}:${p.port}`)} — thêm nhãn…" data-px="${p.id}" aria-label="Nhãn proxy">
      <div class="small muted ellipsis">${esc(pxAddr(p))}${p.has_password ? " · ••••" : ""}</div>
      <div class="small ${p.check_ok === 0 ? "px-err" : "faint"}">${busy ? "Đang kiểm tra…" : p.check_ok === 1 ? `IP ${esc(p.check_ip)}${p.check_info ? ` · ${esc(p.check_info)}` : ""} · ${esc(rel(p.checked_at))}` : p.check_ok === 0 ? `${esc(p.check_error)} · ${esc(rel(p.checked_at))}` : "Chưa kiểm tra"}</div>
    </div>
    <div class="px-acts">
      ${devs.length ? `<span class="pill info" title="Đang gán cho máy">${ic("phone")}${esc(devs.join(", "))}</span>` : ""}
      ${(p.accounts || []).length ? `<span class="pill info" title="Đang gán cho tài khoản">${ic("users")}${esc(p.accounts.map((x) => x.split(":").slice(1).join(":")).join(", "))}</span>` : ""}
      <button class="btn sm" data-action="px-check" data-id="${p.id}" ${busy ? "disabled" : ""}>${ic("refresh", busy ? "spin" : "")}Kiểm tra</button>
      <button class="btn sm ghost icon-only" data-action="px-delete" data-id="${p.id}" aria-label="Xoá proxy" title="Xoá proxy">${ic("trash")}</button>
    </div>
  </div>`;
}

// Ô proxy trên thẻ thiết bị (trang Thiết bị). Chỉ máy Android.
function devProxyBox(d) {
  if (isIOSDevice(d)) return "";
  const list = S.proxies || [], cur = pxById(d.proxy_id), busy = PX.busy[d.serial];
  const others = (p) => p.devices.filter((s) => s !== d.serial).map((s) => devName(deviceOf(s)) || s);
  const opts = list.map((p) => {
    const o = others(p), bad = p.check_ok === 0;
    return `<option value="${p.id}" ${p.id === d.proxy_id ? "selected" : ""}>${esc(pxName(p))} · ${p.scheme === "http" ? "HTTP" : "SOCKS5"}${p.check_ip ? ` · ${esc(p.check_ip)}` : ""}${bad ? " · lỗi" : ""}${o.length ? ` · đang dùng cho ${esc(o.join(", "))}` : ""}</option>`;
  }).join("");
  let status;
  if (busy) status = `<span class="muted">${ic("refresh", "spin sm")}${esc(busy)}</span>`;
  else if (!cur) status = `<span class="faint">Máy dùng mạng của chính nó (wifi/4G).</span>`;
  else if (d.proxy_error) status = `<span class="px-err">${ic("alert", "sm")}${esc(d.proxy_error)}${d.proxy_at ? ` · ${esc(rel(d.proxy_at))}` : ""}</span>`;
  else if (d.proxy_ip) status = `<span style="color:var(--s-verified)">${ic("check-circle", "sm")}Máy ra mạng bằng IP ${esc(d.proxy_ip)} · kiểm tra ${esc(rel(d.proxy_at))}</span>`;
  else status = `<span class="faint">Chưa nạp lên máy — Gami nạp trước bài đầu tiên.</span>`;
  return `<div class="dev-proxy">
    <div class="row">${ic("globe")}<b style="font-weight:550">Proxy</b>
      <select class="select sm grow" data-dev-proxy="${esc(d.serial)}" ${busy || d.busy ? "disabled" : ""} aria-label="Proxy của máy">
        <option value="">Không dùng proxy</option>${opts}
      </select>
      ${cur ? `<button class="btn sm ghost" data-action="dev-proxy-check" data-arg="${esc(d.serial)}" ${busy || d.busy || d.state !== "device" ? "disabled" : ""} title="Kiểm tra máy có đang ra mạng qua proxy không (nạp lại nếu cần)">${ic("refresh")}Kiểm tra</button>` : ""}
    </div>
    <div class="small dev-proxy-st">${status}${!list.length ? ` <a class="link" href="#/proxies">Thêm proxy</a>` : ""}</div>
  </div>`;
}
globalThis.devProxyBox = devProxyBox;

// Ô proxy riêng trên thẻ tài khoản (trang Tài khoản). Chỉ app Android trên máy: kênh Chrome có ô riêng (xpost.js),
// iPhone chưa hỗ trợ. App ở hồ sơ Island không gán được (VPN sing-box chỉ phủ hồ sơ chính).
function accProxyField(a) {
  if (isBrowserApp(a.platform) || isIOSApp(a.platform) || a.device_serial === S.state?.web_serial) return "";
  const list = S.proxies || [], cur = pxById(a.proxy_id), dev = deviceOf(a.device_serial), devPx = pxById(dev?.proxy_id);
  const busy = PX.busy[`acc-${a.id}`];
  const island = S.state?.apps?.[a.platform]?.profile || "";
  const me = `${a.platform}:${a.username}`;
  const users = (p) => [...p.devices.map((s) => devName(deviceOf(s)) || s), ...(p.accounts || []).filter((x) => x !== me).map((x) => x.split(":").slice(1).join(":"))];
  const opts = list.map((p) => {
    const u = users(p);
    return `<option value="${p.id}" ${p.id === a.proxy_id ? "selected" : ""}>${esc(pxName(p))}${p.check_ip ? ` · ${esc(p.check_ip)}` : ""}${p.check_ok === 0 ? " · lỗi" : ""}${u.length ? ` · đang dùng cho ${esc(u.join(", "))}` : ""}</option>`;
  }).join("");
  const fallback = devPx ? `Theo proxy của máy (${pxName(devPx)})` : "Theo máy — không dùng proxy";
  let hint;
  if (busy) hint = `<span class="muted">${ic("refresh", "spin sm")}${esc(busy)}</span>`;
  else if (island && !cur) hint = `<span class="faint">App ở hồ sơ ${esc(island)}: VPN sing-box chỉ phủ hồ sơ chính nên không gán proxy được.</span>`;
  else if (island) hint = `<span class="px-err">${ic("alert", "sm")}App ở hồ sơ ${esc(island)} không đi qua proxy — bài sẽ bị chặn. Chọn “Theo máy”.</span>`;
  else if (a.proxy_id && !cur) hint = `<span class="px-err">${ic("alert", "sm")}Proxy đã gán không còn trong danh sách — chọn lại.</span>`;
  else if (cur) hint = `<span class="faint">Gami nạp proxy này vào sing-box trên máy trước mỗi bài của tài khoản (~15 giây khi máy đang dùng proxy khác).</span>`;
  else hint = `<span class="faint">${devPx ? "Dùng proxy gán cho máy ở trang Thiết bị." : "Máy chưa gán proxy: tài khoản ra mạng bằng wifi/4G của máy."}</span>`;
  return `<div class="field acc-proxy"><label class="small" for="acc-proxy-${a.id}">${ic("globe", "sm")}Proxy <span class="faint">· riêng cho tài khoản này</span></label>
    <div class="row" style="gap:6px"><select class="select sm grow" id="acc-proxy-${a.id}" data-acc-proxy="${a.id}" ${(island && !a.proxy_id) || busy ? "disabled" : ""} aria-label="Proxy của tài khoản">
      <option value="">${esc(fallback)}</option>${island ? "" : opts}</select>
      ${cur && !island ? `<button class="btn sm ghost" type="button" data-action="acc-proxy-check" data-id="${a.id}" ${busy || dev?.busy || dev?.state !== "device" ? "disabled" : ""} title="Nạp proxy này vào sing-box trên máy ngay và xem máy ra mạng bằng IP nào">${ic("refresh")}Kiểm tra</button>` : ""}</div>
    <span class="hint">${hint}${!list.length && !island ? ` <a class="link" href="#/proxies">Thêm proxy</a>` : ""}</span></div>`;
}
globalThis.accProxyField = accProxyField;

async function pxSetAccount(id, proxyId) {
  const a = acc(id), p = pxById(proxyId);
  try {
    await api(`/api/accounts/${id}/proxy`, { method: "PUT", body: { proxy_id: proxyId } });
    toast(proxyId ? `${handle(a)} sẽ ra mạng qua ${pxName(p)} — Gami nạp trước bài kế tiếp` : `${handle(a)} dùng proxy của máy`);
  } catch (e) { fail(e); }
  await refresh({ force: true });
}

async function pxSetDevice(serial, proxyId) {
  const p = pxById(proxyId);
  PX.busy[serial] = proxyId ? "Đang nạp proxy vào sing-box trên máy… (~30 giây)" : "Đang tắt proxy trên máy…";
  renderView();
  try {
    const r = await api(`/api/devices/${encodeURIComponent(serial)}/proxy`, { method: "PUT", body: { proxy_id: proxyId } });
    if (!r.applied) toast(proxyId ? `Đã gán ${pxName(p)} — máy chưa kết nối, Gami nạp khi máy cắm lại` : "Đã bỏ proxy — máy chưa kết nối");
    else toast(proxyId ? `Máy đã ra mạng qua ${pxName(p)} (IP ${r.ip})` : "Đã bỏ proxy, máy về mạng thường");
  } catch (e) { fail(e); }
  delete PX.busy[serial];
  await refresh({ force: true });
}

Object.assign(ACTIONS, {
  "px-add": async () => {
    const text = $("#px-text").value;
    if (!text.trim()) { toast("Dán danh sách proxy vào ô trước", { type: "err" }); return; }
    PX.adding = true;
    try {
      const r = await api("/api/proxies", { method: "POST", body: { text, scheme: $("#px-scheme").value } });
      const parts = [`Đã thêm ${r.added.length} proxy`];
      if (r.duplicates) parts.push(`${r.duplicates} trùng`);
      if (r.errors.length) parts.push(`${r.errors.length} dòng lỗi (${r.errors.slice(0, 3).map((e) => `dòng ${e.line}: ${e.error}`).join("; ")})`);
      toast(parts.join(" · "), { type: r.errors.length ? "err" : "ok", ms: r.errors.length ? 9000 : 4200 });
      if (!r.errors.length) PX.text = "";
      await refresh({ force: true });
      if (r.added.length) for (const id of r.added) pxCheck(id);     // kiểm tra luôn các proxy mới
    } catch (e) { fail(e); }
    PX.adding = false;
    renderView();
  },
  "px-check": (el) => pxCheck(Number(el.dataset.id)),
  "px-check-all": async () => {
    PX.checkingAll = true; renderView();
    try { const r = await api("/api/proxies/check-all", { method: "POST" }); toast(`Đã kiểm tra ${r.checked} proxy · ${r.ok} dùng được`); } catch (e) { fail(e); }
    PX.checkingAll = false;
    await refresh({ force: true });
  },
  "px-delete": async (el) => {
    const p = pxById(Number(el.dataset.id));
    if (!p || !(await confirmBox({ title: `Xoá proxy ${pxName(p)}?`, body: esc(pxAddr(p)), ok: "Xoá", danger: true }))) return;
    act(() => api(`/api/proxies/${p.id}`, { method: "DELETE" }), "Đã xoá proxy");
  },
  "acc-proxy-check": async (el) => {
    const id = Number(el.dataset.id), key = `acc-${id}`;
    PX.busy[key] = "Đang nạp proxy vào sing-box trên máy và kiểm tra IP… (~30 giây)";
    renderView();
    try {
      const r = await api(`/api/accounts/${id}/proxy/check`, { method: "POST" });
      toast(r.proxy ? `${r.applied ? "Đã nạp proxy · " : "Proxy ổn · "}máy ra mạng bằng IP ${r.ip}` : "Tài khoản không dùng proxy");
    } catch (e) { fail(e); }
    delete PX.busy[key];
    await refresh({ force: true });
  },
  "dev-proxy-check": async (el) => {
    const serial = el.dataset.arg;
    PX.busy[serial] = "Đang kiểm tra proxy trên máy…";
    renderView();
    try {
      const r = await api(`/api/devices/${encodeURIComponent(serial)}/proxy/check`, { method: "POST" });
      toast(r.applied ? `Đã nạp lại proxy · máy ra mạng bằng IP ${r.ip}` : `Proxy ổn · máy ra mạng bằng IP ${r.ip}`);
    } catch (e) { fail(e); }
    delete PX.busy[serial];
    await refresh({ force: true });
  },
});

async function pxCheck(id) {
  PX.checking.add(id); renderView();
  try {
    const r = await api(`/api/proxies/${id}/check`, { method: "POST" });
    if (!r.ok) toast(`${pxName(pxById(id))}: ${r.error}`, { type: "err" });
  } catch (e) { fail(e); }
  PX.checking.delete(id);
  await refresh({ force: true });
}

document.addEventListener("input", (e) => { if (e.target.id === "px-text") PX.text = e.target.value; });
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.id === "px-scheme") PX.scheme = t.value;
  if (t.dataset.accProxy) {
    const id = Number(t.dataset.accProxy), pid = t.value ? Number(t.value) : null;
    if (pid !== (acc(id)?.proxy_id ?? null)) pxSetAccount(id, pid);
  }
  if (t.dataset.devProxy) {
    const id = t.value ? Number(t.value) : null, d = deviceOf(t.dataset.devProxy);
    if (id === (d?.proxy_id ?? null)) return;
    pxSetDevice(t.dataset.devProxy, id);
  }
});
document.addEventListener("keydown", (e) => {
  if (!e.target.matches?.(".px-label")) return;
  if (e.key === "Enter") e.target.blur();
  if (e.key === "Escape") { e.target.value = e.target.defaultValue; e.target.blur(); }
});
document.addEventListener("focusout", async (e) => {
  const t = e.target;
  if (!t.matches?.(".px-label") || t.value === t.defaultValue) return;
  try { await api(`/api/proxies/${t.dataset.px}`, { method: "PATCH", body: { label: t.value } }); t.defaultValue = t.value; toast("Đã lưu nhãn"); refresh(); } catch (err) { fail(err); }
});
