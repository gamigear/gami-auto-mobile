// ============================================================ TRỢ LÝ CHAT (Claude)
// Nút nổi góc phải dưới, mở khung chat dùng được ở mọi trang. Hỏi về bài / lịch / tài khoản / thiết bị / lỗi, hoặc nhờ
// làm thao tác (lên lịch, bỏ lịch, huỷ, đổi kênh…). Đăng ngay / hẹn giờ bài công khai thì server không tự chạy mà trả
// về `pending`: hiện nút "Đồng ý" ở đây. Lịch sử chỉ lưu trong trình duyệt (localStorage). Nạp sau app.js, dùng chung
// S, api(), refresh(), openPost()… (gami/app/assistant.py)

(() => {
  const KEY = "gami-assistant";
  const MAX_KEEP = 60;
  const SUGGEST = [
    "Hôm nay đã đăng được bao nhiêu bài?",
    "Bài nào đang lỗi, vì sao?",
    "Lịch đăng ngày mai thế nào?",
    "Kênh nào hôm nay chưa đăng bài nào?",
  ];

  const load = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch { return {}; } };
  const st = { messages: [], open: false, busy: false, started: 0, ...load() };
  st.busy = false;
  const save = () => {
    st.messages = st.messages.slice(-MAX_KEEP);
    localStorage.setItem(KEY, JSON.stringify({ messages: st.messages, open: st.open }));
  };

  // ---------- giao diện
  const fab = document.createElement("button");
  fab.className = "ast-fab";
  fab.type = "button";
  fab.title = "Trợ lý Gami (Claude)";
  fab.setAttribute("aria-label", "Mở trợ lý chat");
  fab.innerHTML = ic("chat");

  const panel = document.createElement("section");
  panel.className = "ast-panel";
  panel.setAttribute("aria-label", "Trợ lý Gami");
  panel.innerHTML = `
    <header class="ast-head">
      <span class="ast-logo">${ic("chat", "sm")}</span>
      <div class="grow"><b>Trợ lý Gami</b><small>Claude Sonnet · hỏi đáp và làm thao tác</small></div>
      <button class="btn ghost sm icon-only" type="button" data-ast="clear" title="Xoá hội thoại" aria-label="Xoá hội thoại">${ic("trash")}</button>
      <button class="btn ghost sm icon-only" type="button" data-ast="close" title="Đóng" aria-label="Đóng trợ lý">${ic("x")}</button>
    </header>
    <div class="ast-body" id="ast-body" aria-live="polite"></div>
    <form class="ast-form" id="ast-form">
      <textarea id="ast-input" rows="1" placeholder="Hỏi hoặc nhờ trợ lý làm gì đó…" aria-label="Tin nhắn cho trợ lý"></textarea>
      <button class="btn primary icon-only" type="submit" id="ast-send" title="Gửi (Enter)" aria-label="Gửi">${ic("send")}</button>
    </form>
    <div class="ast-foot faint">Enter để gửi · Shift+Enter xuống dòng · Không xoá bài; đăng công khai sẽ hỏi bạn trước</div>`;
  document.body.append(fab, panel);
  const body = $("#ast-body", panel), input = $("#ast-input", panel), form = $("#ast-form", panel), send = $("#ast-send", panel);

  // ---------- định dạng tin nhắn (markdown rất nhẹ, luôn escape trước)
  function fmt(text) {
    const lines = esc(text).split("\n");
    let html = "", list = false;
    for (const raw of lines) {
      let l = raw
        .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
        .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<i>$2</i>")
        .replace(/`([^`]+)`/g, "<code>$1</code>")
        .replace(/(^|[\s(,])#(\d{1,7})\b/g, (m, pre, id) => `${pre}<a href="#" class="ast-post" data-post="${id}">#${id}</a>`);
      const li = /^\s*(?:[-•*]|\d+\.)\s+(.*)$/.exec(l);
      if (li) { if (!list) { html += "<ul>"; list = true; } html += `<li>${li[1]}</li>`; continue; }
      if (list) { html += "</ul>"; list = false; }
      html += l.trim() ? `<p>${l}</p>` : "";
    }
    return html + (list ? "</ul>" : "");
  }

  const doneRow = (d) => `<div class="ast-act ${d.ok ? "ok" : "err"}">${ic(d.ok ? "check-circle" : "alert", "sm")}<span>${esc(d.summary)}${
    d.errors?.length ? `<small>${esc(d.errors.join(" · "))}</small>` : ""}</span></div>`;
  const pendRow = (p, mi, pi) => {
    if (p.state === "done") return `<div class="ast-act ok">${ic("check-circle", "sm")}<span>Đã đồng ý: ${esc(p.summary)}${p.note ? `<small>${esc(p.note)}</small>` : ""}</span></div>`;
    if (p.state === "skip") return `<div class="ast-act muted">${ic("ban", "sm")}<span>Đã bỏ qua: ${esc(p.summary)}</span></div>`;
    if (p.state === "err") return `<div class="ast-act err">${ic("alert", "sm")}<span>${esc(p.summary)}<small>${esc(p.note || "")}</small></span></div>`;
    return `<div class="ast-pend">${ic("globe", "sm")}<div class="grow"><b>Cần bạn đồng ý</b><span>${esc(p.summary)}</span>
      <div class="row"><button class="btn primary sm" type="button" data-ast="ok" data-m="${mi}" data-p="${pi}" ${p.state === "run" ? "disabled" : ""}>${ic("check", "sm")}${p.state === "run" ? "Đang chạy…" : "Đồng ý"}</button>
      <button class="btn sm" type="button" data-ast="skip" data-m="${mi}" data-p="${pi}" ${p.state === "run" ? "disabled" : ""}>Bỏ qua</button></div></div></div>`;
  };

  function render() {
    panel.classList.toggle("open", st.open);
    fab.classList.toggle("open", st.open);
    fab.setAttribute("aria-expanded", String(st.open));
    if (!st.open) return;
    let html = "";
    if (!st.messages.length) {
      html = `<div class="ast-empty"><span class="ast-logo lg">${ic("chat")}</span><b>Chào bạn, mình là trợ lý Gami</b>
        <p class="small faint">Hỏi về bài, lịch đăng, tài khoản, thiết bị, lỗi — hoặc nhờ mình lên lịch, bỏ lịch, đổi kênh…</p>
        <div class="ast-chips">${SUGGEST.map((s) => `<button class="chip" type="button" data-ast="ask">${esc(s)}</button>`).join("")}</div></div>`;
    }
    st.messages.forEach((m, mi) => {
      if (m.role === "user") { html += `<div class="ast-msg me"><div class="ast-bubble">${esc(m.content).replace(/\n/g, "<br>")}</div></div>`; return; }
      html += `<div class="ast-msg bot ${m.error ? "error" : ""}"><div class="ast-bubble">${fmt(m.content)}
        ${(m.done || []).map(doneRow).join("")}${(m.pending || []).map((p, pi) => pendRow(p, mi, pi)).join("")}</div></div>`;
    });
    if (st.busy) {
      const s = Math.round((Date.now() - st.started) / 1000);
      html += `<div class="ast-msg bot"><div class="ast-bubble ast-typing"><i></i><i></i><i></i><span class="faint small">Claude đang xử lý${s >= 3 ? ` · ${s}s` : ""}</span></div></div>`;
    }
    const atEnd = body.scrollHeight - body.scrollTop - body.clientHeight < 60;
    body.innerHTML = html;
    if (atEnd || st.busy) body.scrollTop = body.scrollHeight;
    send.disabled = st.busy;
  }

  // lịch sử gửi server: kèm thao tác đã chạy / đang chờ để Claude biết bối cảnh lượt sau
  function history() {
    return st.messages.filter((m) => !m.error).map((m) => {
      if (m.role === "user") return { role: "user", content: m.content };
      const extra = [
        ...(m.done || []).map((d) => `(${d.ok ? "Đã chạy" : "Lỗi"}: ${d.summary}${d.errors?.length ? ` — ${d.errors.join("; ")}` : ""})`),
        ...(m.pending || []).map((p) => `(${{ done: "Người dùng đã đồng ý và đã chạy", skip: "Người dùng bỏ qua", err: "Lỗi khi chạy", run: "Đang chạy" }[p.state] || "Đang chờ người dùng đồng ý"}: ${p.summary}${p.note ? ` — ${p.note}` : ""})`),
      ];
      return { role: "assistant", content: [m.content, ...extra].join("\n") };
    });
  }

  let ticker = null;
  async function ask(text) {
    text = text.trim();
    if (!text || st.busy) return;
    st.messages.push({ role: "user", content: text });
    st.busy = true; st.started = Date.now();
    save(); render();
    ticker = setInterval(render, 1000);
    try {
      const r = await api("/api/assistant/chat", { method: "POST", body: { messages: history() } });
      st.messages.push({ role: "assistant", content: r.reply, done: r.done || [], pending: (r.pending || []).map((p) => ({ ...p, state: "wait" })) });
      if (r.changed) refresh({ force: true });
    } catch (e) {
      st.messages.push({ role: "assistant", content: `Không gọi được trợ lý: ${e.message || e}`, error: true });
    } finally {
      clearInterval(ticker);
      st.busy = false;
      save(); render();
      input.focus();
    }
  }

  async function confirmPending(mi, pi, ok) {
    const p = st.messages[mi]?.pending?.[pi];
    if (!p || p.state !== "wait") return;
    if (!ok) { p.state = "skip"; save(); render(); return; }
    p.state = "run"; render();
    try {
      const r = await api("/api/assistant/run", { method: "POST", body: { tool: p.tool, args: p.args } });
      const errs = r.errors || [];
      p.state = r.ok === false ? "err" : "done";
      p.note = errs.length ? errs.join(" · ") : "";
      toast(r.ok === false ? `Không chạy được: ${errs.join(" · ")}` : `Đã chạy: ${r.summary}`, { type: r.ok === false ? "err" : "ok" });
      refresh({ force: true });
    } catch (e) {
      p.state = "err"; p.note = e.message || String(e);
      fail(e);
    }
    save(); render();
  }

  // ---------- sự kiện
  const setOpen = (v) => { st.open = v; save(); render(); if (v) setTimeout(() => input.focus(), 30); };
  fab.addEventListener("click", () => setOpen(!st.open));
  panel.addEventListener("click", async (e) => {
    const link = e.target.closest(".ast-post");
    if (link) { e.preventDefault(); if (innerWidth < 960) setOpen(false); openPost(Number(link.dataset.post)); return; }
    const b = e.target.closest("[data-ast]");
    if (!b) return;
    const a = b.dataset.ast;
    if (a === "close") setOpen(false);
    else if (a === "ask") ask(b.textContent);
    else if (a === "ok" || a === "skip") confirmPending(Number(b.dataset.m), Number(b.dataset.p), a === "ok");
    else if (a === "clear" && !st.busy) {
      if (st.messages.length && !(await confirmBox({ title: "Xoá hội thoại với trợ lý?", body: "Chỉ xoá lịch sử chat trong trình duyệt này, không đụng tới bài hay dữ liệu Gami.", ok: "Xoá hội thoại", icon: "trash" }))) return;
      st.messages = []; save(); render();
    }
  });
  form.addEventListener("submit", (e) => { e.preventDefault(); const t = input.value; input.value = ""; autosize(); ask(t); });
  const autosize = () => { input.style.height = "auto"; input.style.height = `${Math.min(140, input.scrollHeight)}px`; };
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
    if (e.key === "Escape") setOpen(false);
  });

  render();
})();
