/* Gami · cắt mô tả cho vừa ô mô tả của app — chép lại caption_len / shorten_caption của gami/tiktok.py.
   TikTok Lite chỉ nhận 150 ký tự (S.state.caption_limits); poster tự cắt lúc đăng bằng shorten_caption, giao diện dùng
   bản chép này để báo trước kèm đoạn sẽ đăng. Sửa một bên thì sửa cả bên kia: tests/test_caption_js.py so hai bản.
   Độ dài đếm như ô nhập Android (UTF-16) = String.length của JS. */
"use strict";

// Khoảng trắng như Python (\s, strip(), split()): khác \s / trim() của JS ở \x1c-\x1f, \x85 và U+FEFF.
const CAP_WS = "\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000";
// Mẫu viết như bên Python: \s / \S theo khoảng trắng Python, $ như Python (cuối chuỗi hoặc trước "\n" cuối chuỗi).
const capRe = (src, flags = "") => new RegExp(src.replaceAll("\\s", `[${CAP_WS}]`).replaceAll("\\S", `[^${CAP_WS}]`)
  .replaceAll("$", () => "(?=\\n?$)"), flags);
const CAP_SENTENCE_END = capRe("[.!?…。！？](?=\\s|$)", "g");
const CAP_TAIL_TAGS = capRe("\\s*#\\S+(?:\\s+#\\S+)*\\s*$");
const CAP_HAS_WS = capRe("\\s");
const CAP_LAST_WORD = capRe("\\s+\\S*$");
const CAP_LEAD_WS = capRe("^\\s+");
const CAP_TRAIL_WS = new RegExp(`[${CAP_WS}]+$`);
const CAP_MIN_BODY = 40;     // còn ít chỗ hơn thế cho lời thì bỏ bớt hashtag cuối

const capStrip = (s) => String(s).replace(CAP_LEAD_WS, "").replace(CAP_TRAIL_WS, "");
const capRstripChars = (s, chars) => { let i = s.length; while (i && chars.includes(s[i - 1])) i--; return s.slice(0, i); };

function capCutBody(body, room) {
  const ends = [...body.matchAll(CAP_SENTENCE_END)].map((m) => m.index + m[0].length).filter((e) => e <= room);
  if (ends.length && ends.at(-1) * 2 > room) return body.slice(0, ends.at(-1));
  let cut = "", n = 0;
  for (const ch of body) {
    n += ch.length;
    if (n > room - 1) break;      // chừa chỗ cho "…"
    cut += ch;
  }
  if (capStrip(body.slice(cut.length, cut.length + 1)) && CAP_HAS_WS.test(cut)) cut = cut.replace(CAP_LAST_WORD, "");
  return capRstripChars(cut, " \t\n,;:-–—") + "…";
}

// Caption vừa `limit` ký tự, giữ khối hashtag cuối; lời cắt ở cuối câu / cuối từ, thiếu chỗ thì bỏ bớt hashtag từ cuối.
function shortenCaption(caption, limit) {
  const text = capStrip(caption);
  if (text.length <= limit) return text;
  const m = CAP_TAIL_TAGS.exec(text);
  const body = m ? text.slice(0, m.index).replace(CAP_TRAIL_WS, "") : text;
  const tags = m ? capStrip(m[0]).split(new RegExp(`[${CAP_WS}]+`)) : [];
  const lead = m ? m[0].slice(0, m[0].length - m[0].replace(CAP_LEAD_WS, "").length) : "";
  const sep = lead.includes("\n") ? "\n\n" : " ";
  for (;;) {
    const tail = tags.length ? (body ? sep : "") + tags.join(" ") : "";
    const room = limit - tail.length;
    if (body.length <= room) return body + tail;
    if (!tags.length || (body && room > CAP_MIN_BODY)) return capCutBody(body, room) + tail;
    tags.pop();
  }
}
