/* 마크다운 → HTML 문자열.
   모델 답변을 innerHTML 로 넣으므로 **먼저 전부 escape** 한 뒤 변환한다.
   표는 .tbl 로 감싸고 숫자 열에 .num 을 붙여야 디자인의 우측정렬·축소 규칙이 걸린다. */
import { esc } from "./format.js";

export function md(src) {
  const lines = String(src ?? "").replace(/\r/g, "").split("\n");
  let out = "", i = 0, inUl = false, inOl = false;
  const closeLists = () => { if (inUl) { out += "</ul>"; inUl = false; } if (inOl) { out += "</ol>"; inOl = false; } };
  const inline = t => esc(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  const isNum = c => /^[+\-]?[\d,.]+\s*%?원?주?$/.test(c.trim()) || /^[+\-][\d,.]/.test(c.trim()) || /^[▲▼]/.test(c.trim());
  while (i < lines.length) {
    const ln = lines[i];
    if (/^```/.test(ln)) {
      closeLists(); i++; const buf = [];
      while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
      i++; out += "<pre><code>" + esc(buf.join("\n")) + "</code></pre>"; continue;
    }
    if (/^\s*\|.*\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      closeLists();
      const cells = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      const head = cells(ln); i += 2; const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      const numCol = head.map((_, c) => rows.length > 0 && rows.every(r => !r[c] || isNum(r[c])));
      // 행이 20개를 넘는 표만 .tall (스크롤 박스 + sticky 헤더)
      out += `<div class="tbl${rows.length > 20 ? " tall" : ""}"><table><thead><tr>`
        + head.map((h, c) => `<th class="${numCol[c] ? "num" : ""}">${inline(h)}</th>`).join("")
        + "</tr></thead><tbody>"
        + rows.map(r => "<tr>" + head.map((_, c) => `<td class="${numCol[c] ? "num" : ""}">${inline(r[c] || "")}</td>`).join("") + "</tr>").join("")
        + "</tbody></table></div>";
      continue;
    }
    let m;
    if ((m = ln.match(/^(#{1,6})\s+(.*)$/))) {
      closeLists();
      out += m[1].length <= 3 ? `<h3>${inline(m[2])}</h3>` : `<h4>${inline(m[2])}</h4>`;
      i++; continue;
    }
    if (/^\s*([-*_])\1{2,}\s*$/.test(ln)) { closeLists(); out += "<hr>"; i++; continue; }
    if ((m = ln.match(/^\s*[-*•]\s+(.*)$/))) {
      if (inOl) { out += "</ol>"; inOl = false; } if (!inUl) { out += "<ul>"; inUl = true; }
      out += `<li>${inline(m[1])}</li>`; i++; continue;
    }
    if ((m = ln.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (inUl) { out += "</ul>"; inUl = false; } if (!inOl) { out += "<ol>"; inOl = true; }
      out += `<li>${inline(m[1])}</li>`; i++; continue;
    }
    if (!ln.trim()) { closeLists(); i++; continue; }
    closeLists();
    const para = [ln]; i++;
    while (i < lines.length && lines[i].trim() && !/^(#{1,6}\s|\s*[-*•]\s|\s*\d+[.)]\s|```|\s*\|)/.test(lines[i])) para.push(lines[i++]);
    out += `<p>${inline(para.join("\n"))}</p>`;
  }
  closeLists();
  return out;
}
