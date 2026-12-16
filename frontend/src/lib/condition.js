/* HTS [0150] 조건검색 화면의 순수 로직 (DOM 없음 → node --test).
 *
 * 조건 항목: { id, params, on }   params 는 카탈로그 param 이름 → 값 (range 는 {min, max} 문자열)
 * 수식 토큰: { t: "id" | "op" | "(" | ")" | "!", v }   op 의 v 는 "and" | "or"
 * 서버(agent/data/hts_conditions.py)와 같은 규칙: ! > and > or, 사용 체크된 조건은 모두 수식에 있어야 한다. */

export const TAGS = "ABCDEFGHIJKLMNOPQRST";
export const MAX_ITEMS = 20;
export const tagOf = i => TAGS[i];

/* ── 조건 항목 ── */

export function defaultParams(cond) {
  const out = {};
  for (const p of cond.params) {
    if (p.kind === "range") out[p.name] = { min: "", max: "" };
    else out[p.name] = p.default ?? (p.kind === "choice" ? p.choices[0].value : "");
  }
  return out;
}

const blank = v => v === "" || v == null;
const isNum = v => !blank(v) && Number.isFinite(Number(v));

/** 항목 설정의 첫 오류 (없으면 ""). 서버도 같은 검사를 한다 — 보내기 전에 알려 줄 뿐 */
export function paramError(cond, params) {
  if (!cond) return "모르는 조건";
  for (const p of cond.params) {
    const v = params?.[p.name];
    if (p.kind === "choice" && !p.choices.some(c => c.value === v)) return `${p.label}: 값을 고르세요`;
    if (p.kind === "int") {
      if (!isNum(v) || !Number.isInteger(Number(v))) return `${p.label}: 정수`;
      if (Number(v) < p.min || Number(v) > p.max) return `${p.label}: ${p.min}~${p.max}`;
    }
    if (p.kind === "num" && !isNum(v)) return `${p.label}: 숫자`;
    if (p.kind === "range") {
      const { min, max } = v || {};
      if (blank(min) && blank(max)) return "하한이나 상한을 넣으세요";
      if ((!blank(min) && !isNum(min)) || (!blank(max) && !isNum(max))) return "숫자가 아니다";
      if (!blank(min) && !blank(max) && Number(min) > Number(max)) return "하한이 상한보다 크다";
    }
  }
  if (cond.id === "ma_ma" && params.ma1 === params.ma2) return "두 이동평균 기간이 같다";
  return "";
}

const fmt = n => String(Number(n));

function paramText(p, v) {
  if (p.kind === "choice") return p.choices.find(c => c.value === v)?.label ?? String(v);
  if (p.kind === "range") {
    const { min, max } = v || {};
    if (blank(max)) return `${fmt(min)}${p.unit} 이상`;
    if (blank(min)) return `${fmt(max)}${p.unit} 이하`;
    return `${fmt(min)}${p.unit} ~ ${fmt(max)}${p.unit}`;
  }
  if (p.name === "within") return Number(v) === 1 ? "기준봉" : `${v}봉 이내`;
  return String(v);
}

/** 조건 한 줄 설명 — 서버 describe() 와 같은 문장 */
export function describeItem(cond, params) {
  if (!cond) return "";
  let out = cond.sentence;
  for (const p of cond.params) out = out.replace(`{${p.name}}`, paramText(p, params[p.name]));
  return out.replace(" (기준봉)", "");
}

/** 문장을 글자와 입력칸으로 나눈다: ["0봉전 종가가 ", {param}, "일 이동평균 ", ...] */
export function sentenceParts(cond) {
  const byName = Object.fromEntries(cond.params.map(p => [p.name, p]));
  return cond.sentence.split(/(\{\w+\})/).filter(Boolean).map(s => {
    const m = s.match(/^\{(\w+)\}$/);
    return m ? byName[m[1]] : s;
  });
}

/** 서버로 보낼 모양 — 빈 칸은 빼고 숫자는 숫자로 */
export function toRequestItem(item, cond) {
  const params = {};
  for (const p of cond.params) {
    const v = item.params[p.name];
    if (p.kind === "range") {
      const r = {};
      if (!blank(v?.min)) r.min = Number(v.min);
      if (!blank(v?.max)) r.max = Number(v.max);
      params[p.name] = r;
    } else if (p.kind === "int" || p.kind === "num") params[p.name] = Number(v);
    else params[p.name] = v;
  }
  return { id: item.id, params, on: item.on !== false };
}

/** 저장본·추천 조건식 → 편집 가능한 항목 (빠진 설정은 기본값, range 는 문자열 칸) */
export function fromSaved(items, conds) {
  return items.filter(it => conds[it.id]).map(it => {
    const cond = conds[it.id];
    const params = defaultParams(cond);
    for (const p of cond.params) {
      const v = it.params?.[p.name];
      if (v == null) continue;
      params[p.name] = p.kind === "range" ? { min: v.min ?? "", max: v.max ?? "" } : (p.kind === "choice" ? v : String(v));
    }
    return { id: it.id, params, on: it.on !== false };
  });
}

/* ── 수식 ── */

const TOKEN = /\s*(?:(\()|(\))|(!)|(and|or|not)\b|([A-Za-z])\b)/iy;

/** 문자열 → 토큰. 읽지 못하면 { error } */
export function tokenize(text) {
  const tokens = [];
  const s = String(text ?? "");
  let pos = 0;
  while (pos < s.length) {
    if (!s.slice(pos).trim()) break;
    TOKEN.lastIndex = pos;
    const m = TOKEN.exec(s);
    if (!m) return { error: `수식을 읽지 못했다: '${s.slice(pos).trim().slice(0, 10)}' 부근` };
    const [, lp, rp, bang, word, letter] = m;
    if (lp) tokens.push({ t: "(" });
    else if (rp) tokens.push({ t: ")" });
    else if (bang || word?.toLowerCase() === "not") tokens.push({ t: "!" });
    else if (word) tokens.push({ t: "op", v: word.toLowerCase() });
    else tokens.push({ t: "id", v: letter.toUpperCase() });
    pos = TOKEN.lastIndex;
  }
  return { tokens };
}

export function serialize(tokens) {
  let out = "";
  tokens.forEach((tk, i) => {
    const prev = tokens[i - 1];
    const glue = !prev || prev.t === "(" || prev.t === "!" || tk.t === ")";
    out += (glue ? "" : " ") + (tk.t === "id" || tk.t === "op" ? tk.v : tk.t);
  });
  return out;
}

/** 수식 검사 — 오류 문자열 (정상이면 "") */
export function checkExpression(text, enabledTags) {
  const { tokens, error } = tokenize(text);
  if (error) return error;
  if (!tokens.length) return "수식이 비어 있다";
  const allowed = new Set(enabledTags);
  const used = new Set();
  let i = 0;
  const peek = () => tokens[i]?.t;
  const fail = msg => { throw new Error(msg); };
  const shown = () => (i < tokens.length ? (tokens[i].v ?? tokens[i].t) : "끝");
  function orExpr(d) { andExpr(d); while (tokens[i]?.v === "or") { i++; andExpr(d); } }
  function andExpr(d) { unary(d); while (tokens[i]?.v === "and") { i++; unary(d); } }
  function unary(d) {
    if (d > 30) fail("괄호가 너무 깊다");
    if (peek() === "!") { i++; return unary(d + 1); }
    if (peek() === "(") {
      i++;
      orExpr(d + 1);
      if (peek() !== ")") fail(`${shown()} 앞에 ) 가 필요하다`);
      i++;
      return;
    }
    if (peek() === "id") {
      const v = tokens[i].v;
      if (!allowed.has(v)) fail(`${v}: 조건 목록에 없거나 사용 해제된 조건`);
      used.add(v);
      i++;
      return;
    }
    fail(`${shown()} 자리에 조건 문자가 와야 한다`);
  }
  try {
    orExpr(0);
    if (i !== tokens.length) fail(`'${shown()}' 부근`);
  } catch (e) {
    return "수식 오류: " + e.message;
  }
  const missing = enabledTags.filter(t => !used.has(t));
  return missing.length ? `수식에 빠진 조건: ${missing.join(", ")}` : "";
}

/** 사용 체크된 조건으로 기본 수식: "A and B and C" */
export function autoExpression(items) {
  return items.map((it, i) => (it.on === false ? null : tagOf(i))).filter(Boolean).join(" and ");
}

/** 수식의 문자를 바꾼다 (map: 옛 문자 → 새 문자) */
export function remapExpression(text, map) {
  const { tokens, error } = tokenize(text);
  if (error) return text;
  return serialize(tokens.map(tk => (tk.t === "id" && map[tk.v] ? { ...tk, v: map[tk.v] } : tk)));
}

/** 수식에서 조건 하나를 뺀다 — 붙은 연산자·! 도 함께, 빈 괄호는 지운다 (HTS 의 X) */
export function dropFromExpression(text, tag) {
  const { tokens, error } = tokenize(text);
  if (error) return text;
  let list = [...tokens];
  for (;;) {
    const i = list.findIndex(tk => tk.t === "id" && tk.v === tag);
    if (i < 0) break;
    let from = i, to = i;
    while (from > 0 && list[from - 1].t === "!") from--;
    // 앞뒤 연산자 중 더 강하게 묶인 쪽(and)을 함께 뺀다: "B or C and D" 에서 C → "B or D"
    const before = from > 0 && list[from - 1].t === "op" ? list[from - 1].v : null;
    const after = list[to + 1]?.t === "op" ? list[to + 1].v : null;
    if (before && !(after === "and" && before === "or")) from--;
    else if (after) to++;
    list.splice(from, to - from + 1);
  }
  // 빈 괄호 "()" · 하나만 감싼 괄호 "(A)" · 맨 앞 연산자 정리
  let changed = true;
  while (changed) {
    changed = false;
    for (let i = 0; i < list.length; i++) {
      if (list[i].t === "(" && list[i + 1]?.t === ")") { list.splice(i, 2); changed = true; break; }
      if (list[i].t === "(" && list[i + 1]?.t === "id" && list[i + 2]?.t === ")") { list.splice(i + 2, 1); list.splice(i, 1); changed = true; break; }
      if (list[i].t === "(" && list[i + 1]?.t === "!" && list[i + 2]?.t === "id" && list[i + 3]?.t === ")") { list.splice(i + 3, 1); list.splice(i, 1); changed = true; break; }
      if (list[i].t === "(" && list[i + 1]?.t === "op") { list.splice(i + 1, 1); changed = true; break; }
      if (list[i].t === "op" && list[i + 1]?.t === ")") { list.splice(i, 1); changed = true; break; }
      if (list[i].t === "!" && (!list[i + 1] || list[i + 1].t === ")" || list[i + 1].t === "op")) { list.splice(i, 1); changed = true; break; }
    }
    if (list[0]?.t === "op") { list.shift(); changed = true; }
    if (list.at(-1)?.t === "op") { list.pop(); changed = true; }
  }
  return serialize(list);
}

/** 연산자 토큰 하나를 and ↔ or 로 (HTS: 연산자 더블클릭) */
export function toggleOperator(text, tokenIndex) {
  const { tokens, error } = tokenize(text);
  if (error || tokens[tokenIndex]?.t !== "op") return text;
  tokens[tokenIndex] = { t: "op", v: tokens[tokenIndex].v === "and" ? "or" : "and" };
  return serialize(tokens);
}

/** 문자 a 부터 b 까지(토큰 위치)를 괄호로 묶거나 ! 를 붙인다 */
export function wrapRange(text, fromTag, toTag, kind) {
  const { tokens, error } = tokenize(text);
  if (error) return text;
  let a = tokens.findIndex(tk => tk.t === "id" && tk.v === fromTag);
  let b = tokens.findIndex(tk => tk.t === "id" && tk.v === toTag);
  if (a < 0 || b < 0) return text;
  if (a > b) [a, b] = [b, a];
  while (a > 0 && tokens[a - 1].t === "!") a--;
  // 범위 안 괄호의 짝이 맞도록 넓힌다
  let depth = 0;
  for (let i = a; i <= b; i++) {
    if (tokens[i].t === "(") depth++;
    if (tokens[i].t === ")") depth--;
  }
  while (depth > 0 && b < tokens.length - 1) { b++; if (tokens[b].t === ")") depth--; if (tokens[b].t === "(") depth++; }
  while (depth < 0 && a > 0) { a--; if (tokens[a].t === "(") depth++; if (tokens[a].t === ")") depth--; }
  const inner = tokens.slice(a, b + 1);
  const single = inner.length === 1 || (inner.length === 2 && inner[0].t === "!");
  let wrapped;
  if (kind === "paren") wrapped = [{ t: "(" }, ...inner, { t: ")" }];
  else wrapped = single ? [{ t: "!" }, ...inner] : [{ t: "!" }, { t: "(" }, ...inner, { t: ")" }];
  return serialize([...tokens.slice(0, a), ...wrapped, ...tokens.slice(b + 1)]);
}

/** 문자 a~b 범위를 감싼 괄호와 ! 를 푼다 */
export function unwrapRange(text, fromTag, toTag) {
  const { tokens, error } = tokenize(text);
  if (error) return text;
  let a = tokens.findIndex(tk => tk.t === "id" && tk.v === fromTag);
  let b = tokens.findIndex(tk => tk.t === "id" && tk.v === toTag);
  if (a < 0 || b < 0) return text;
  if (a > b) [a, b] = [b, a];
  const drop = new Set();
  // 범위 안의 ! 와 범위 안에서 짝이 맞는 괄호
  const stack = [];
  for (let i = a; i <= b; i++) {
    if (tokens[i].t === "!") drop.add(i);
    if (tokens[i].t === "(") stack.push(i);
    if (tokens[i].t === ")" && stack.length) { drop.add(stack.pop()); drop.add(i); }
  }
  // 범위를 바로 감싼 괄호·!
  let l = a - 1, r = b + 1;
  while (l >= 0 && tokens[l].t === "!") drop.add(l--);
  while (l >= 0 && r < tokens.length && tokens[l].t === "(" && tokens[r].t === ")") {
    drop.add(l--); drop.add(r++);
    while (l >= 0 && tokens[l].t === "!") drop.add(l--);
  }
  return serialize(tokens.filter((_, i) => !drop.has(i)));
}

/* ── 내 조건식 (브라우저 저장) ── */

export const SAVED_KEY = "hts.cond.saved";

/* key 를 바꾸면 다른 목록 — 신호검색의 "내 신호 세트"도 같은 함수를 쓴다 */
export function loadSaved(storage, key = SAVED_KEY) {
  try {
    const list = JSON.parse(storage.getItem(key) || "[]");
    return Array.isArray(list) ? list.filter(s => s && typeof s.name === "string" && Array.isArray(s.items)) : [];
  } catch {
    return [];
  }
}

function writeSaved(storage, list, key) {
  storage.setItem(key, JSON.stringify(list.slice(0, 50)));
  return list.slice(0, 50);
}

/** 같은 이름이면 덮어쓴다 */
export function saveCondition(storage, entry, key = SAVED_KEY) {
  const name = String(entry.name || "").trim().slice(0, 40);
  if (!name) throw new Error("조건식 이름을 넣으세요");
  const list = loadSaved(storage, key).filter(s => s.name !== name);
  return writeSaved(storage, [{ ...entry, name, savedAt: entry.savedAt || Date.now() }, ...list], key);
}

export function renameCondition(storage, from, to, key = SAVED_KEY) {
  const name = String(to || "").trim().slice(0, 40);
  if (!name) throw new Error("새 이름을 넣으세요");
  const list = loadSaved(storage, key);
  if (name !== from && list.some(s => s.name === name)) throw new Error(`"${name}" 은 이미 있다`);
  return writeSaved(storage, list.map(s => (s.name === from ? { ...s, name } : s)), key);
}

export function deleteCondition(storage, name, key = SAVED_KEY) {
  return writeSaved(storage, loadSaved(storage, key).filter(s => s.name !== name), key);
}
