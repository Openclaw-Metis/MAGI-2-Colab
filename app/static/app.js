// 聲畫台前端。提示詞文字是唯一的真相：時間軸只是把文字裡的時間畫出來，拖動時間軸就是在改文字。
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

const KINDS = { 對白: "dialogue", 音效: "effect", 環境: "room", 音樂: "music" };
const TAG_NAME = { image: "圖片", video: "影片", audio: "聲音" };
const ROLES = { image: ["人物外觀", "場景", "物品", "畫風"], video: ["動作", "運鏡", "人物外觀", "場景"], audio: ["音色", "音樂風格", "環境聲"] };
// 放大模型訓練時的倍率約 2.1，長寬各自取 16 的倍數
const BIG = { wide: { draft: "1360×752", standard: "1920×1088", fine: "2720×1536" }, tall: { draft: "752×1360", standard: "1088×1920", fine: "1536×2720" }, square: { draft: "1024×1024", standard: "1440×1440", fine: "2048×2048" } };
const QUALITIES = { draft: "試片", standard: "標準", fine: "精細" };
const DIMS = { wide: { draft: "640×352", standard: "896×512", fine: "1280×720" }, tall: { draft: "352×640", standard: "512×896", fine: "720×1280" }, square: { draft: "480×480", standard: "672×672", fine: "960×960" } };
const FAULTS = ["動作太慢或一直停", "肢體變形", "動作重複", "人物長得不一樣", "多出人或東西", "道具跑掉或復原", "運鏡呆板", "方向或位置不對", "聲音雜亂", "對白沒說完", "文字糊掉", "畫風或光線跳掉"];

const S = { slots: { first: null, last: null, sound: null }, refs: [], shape: "wide", mode: "advanced", language: "zh", take: null, marks: [], time: 0, server: null, pending: null, after: null, no: null, noStill: null, picks: null };
const assets = new Map();  // 素材都在伺服器上，開網頁時整份拿回來

// ---------- 提示詞解析 ----------
const TIME_LINE = /^\s*(\d+(?:\.\d+)?)\s*[–—\-~～至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s|sec|seconds)?\s*$/i;
const SOUND_LINE = /^(\s*)(\d+(?:\.\d+)?)\s*[–—\-~～至到]\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*(環境|音效|對白|音樂)聲?\s*[｜|：:]\s*(.*)$/;
const span = (a, b) => `${a.toFixed(1)}–${b.toFixed(1)} 秒`;

function parse(text) {
  const lines = text.split("\n"), shots = [], cues = [];
  let current = null, at = 0;
  lines.forEach((line, i) => {
    const t = line.match(TIME_LINE), c = line.match(SOUND_LINE);
    if (t) { current = { a: +t[1], b: +t[2], line: i, from: at, to: at + line.length, text: "" }; shots.push(current); }
    else if (c) { current = null; if (!/^\s*(無|沒有)/.test(c[5])) cues.push({ a: +c[2], b: +c[3], kind: c[4], text: c[5], line: i, from: at, to: at + line.length }); }
    else if (/^\s*【/.test(line)) current = null;
    else if (current && line.trim()) { current.text += (current.text ? " " : "") + line.trim(); current.to = at + line.length; }
    at += line.length + 1;
  });
  return { lines, shots, cues };
}
function rewrite(edit) {
  const p = parse($("prompt").value);
  edit(p);
  for (const s of p.shots) p.lines[s.line] = span(s.a, s.b);
  for (const c of p.cues) if (c.touched) p.lines[c.line] = `${span(c.a, c.b)} ${c.kind}｜${c.text}`;
  setPrompt(p.lines.join("\n"));
}
function setPrompt(text) { $("prompt").value = text; promptChanged(); }

// ---------- 寫稿時的即時檢查 ----------
function lint(p, text) {
  const out = [], length = seconds(), add = (msg, fix, label) => out.push({ msg, fix, label });
  if (p.shots.length) {
    const end = p.shots.at(-1).b;
    if (Math.abs(end - length) > 0.05) add(`畫面寫到 ${end.toFixed(1)} 秒，成片是 ${length} 秒。`, () => stretch(length / end), `縮放到 ${length} 秒`);
    if (p.shots[0].a > 0.05) add("畫面不是從 0 秒開始。");
    p.shots.forEach((s, i) => {
      const n = p.shots[i + 1];
      if (n && Math.abs(n.a - s.b) > 0.05) add(`${s.b.toFixed(1)} 秒和 ${n.a.toFixed(1)} 秒之間${n.a > s.b ? "有空檔" : "重疊"}。`, () => rewrite((q) => { q.shots[i + 1].a = q.shots[i].b; }), "接起來");
    });
  }
  for (const c of p.cues) {
    if (c.b > length + 0.05) add(`「${c.kind}」排到 ${c.b.toFixed(1)} 秒，超過成片長度。`);
    const said = (c.kind === "對白" && c.text.match(/[「"“『]([^」"”』]+)/)) || null;
    if (said) { const chars = (said[1].match(/[\u3400-\u9fff]/g) || []).length || said[1].split(/\s+/).length * 1.6; if (chars / Math.max(0.2, c.b - c.a) > 5.5) add(`「${said[1].slice(0, 10)}…」在 ${(c.b - c.a).toFixed(1)} 秒內說不完。`); }
  }
  const own = assets.get(S.slots.sound)?.duration, top = +$("seconds").max;
  if (own && own > length + 0.35) add(`自備聲音有 ${own.toFixed(1)} 秒，成片只有 ${length} 秒，後面會被切掉。`, own <= top && (() => { $("seconds").value = Math.ceil(own * 2) / 2; lengthChanged(); }), "配合聲音長度");
  const tags = new Set([...text.matchAll(/@(圖片|影片|聲音)\s?(\d+)/g)].map((m) => `@${m[1]}${m[2]}`)), have = S.refs.map((r) => r.tag);
  for (const t of tags) if (!have.includes(t)) add(`提示詞寫了 ${t}，但素材裡沒有。`);
  if (text.trim()) for (const t of have) if (!tags.has(t)) add(`${t} 沒有寫進提示詞，模型不會知道怎麼用它。`);
  return out;
}
function stretch(k) { rewrite((p) => { for (const s of p.shots) { s.a = +(s.a * k).toFixed(1); s.b = +(s.b * k).toFixed(1); } for (const c of p.cues) { c.a = +(c.a * k).toFixed(1); c.b = +(c.b * k).toFixed(1); c.touched = true; } }); }

function promptChanged() {
  const text = $("prompt").value, p = parse(text);
  $("notes").replaceChildren(...(S.review ? S.review.map((msg) => el("li", { textContent: msg })) : []), ...lint(p, text).map((n) => {
    const li = el("li", { textContent: n.msg + " " });
    if (n.fix) li.append(el("button", { type: "button", textContent: n.label, onclick: n.fix }));
    return li;
  }));
  drawLanes(p); saveDraft();
  allow();
}

// ---------- 時間軸 ----------
const seconds = () => +$("seconds").value;
const scale = () => (S.take ? S.take.duration || S.take.seconds : seconds());
const pct = (t) => `${clamp((t / scale()) * 100, 0, 100)}%`;
const wave = (peaks, color) => { const w = peaks.length, d = peaks.map((v, i) => `${i},${20 - Math.max(0.6, v * 18)}`).join("L"), b = peaks.map((v, i) => `${i},${20 + Math.max(0.6, v * 18)}`).reverse().join("L"); return `<svg viewBox="0 0 ${w} 40" preserveAspectRatio="none"><path fill="${color}" d="M${d}L${b}Z"/></svg>`; };

function drawLanes(p = parse($("prompt").value)) {
  const total = scale(), lanes = $("lanes"), ruler = el("div", { className: "ruler" });
  const every = total > 12 ? 2 : 1;
  for (let t = 0; t <= total + 0.01; t += total > 12 ? 1 : 0.5) { const whole = Number.isInteger(t); ruler.append(el("i", { className: whole ? "s" : "", style: `left:${pct(t)}` })); if (whole && t % every === 0) ruler.append(el("span", { textContent: t, style: `left:${pct(t)}` })); }
  const film = el("div", { className: "film" }, el("b", { textContent: "畫面" }));
  if (S.take && !S.take.still) { lanes.classList.add("has-take"); if (S.frames) film.append(S.frames); } else lanes.classList.remove("has-take");
  p.shots.forEach((s, i) => {
    if (s.a >= total) return;
    const b = el("button", { className: "shot", type: "button", title: `${span(s.a, s.b)}\n${s.text}`, style: `left:${pct(s.a)};width:calc(${pct(s.b)} - ${pct(s.a)})` }, el("p", { textContent: s.text || "還沒寫內容" }));
    b.onclick = () => pick(s);
    b.append(grip((t) => rewrite((q) => { const x = clamp(t, q.shots[i].a + 0.3, q.shots[i + 1] ? q.shots[i + 1].b - 0.3 : seconds()); q.shots[i].b = x; if (q.shots[i + 1]) q.shots[i + 1].a = x; })));
    film.append(b);
  });
  const rows = [ruler, film];
  const own = S.slots.sound && assets.get(S.slots.sound);
  if (S.take?.peaks?.length) rows.push(el("div", { className: "optical sound-lane", style: "height:40px", innerHTML: `<b>聲軌</b>${wave(S.take.peaks, "#e9efe6")}` }));
  else if (own?.peaks) rows.push(el("div", { className: "optical sound-lane", style: "height:40px", innerHTML: `<b>自備</b><div style="height:40px;width:${Math.min(100, (own.duration / total) * 100)}%">${wave(own.peaks, "#f0bf2d")}</div>` }));
  for (const [kind, color] of Object.entries(KINDS)) {
    const lane = el("div", { className: "sound-lane" }, el("b", { textContent: kind }));
    p.cues.forEach((c, i) => {
      if (c.kind !== kind || c.a >= total) return;
      const b = el("button", { className: "cue", type: "button", textContent: c.text, title: `${span(c.a, c.b)}\n${c.text}`, style: `left:${pct(c.a)};width:calc(${pct(c.b)} - ${pct(c.a)});background:var(--${color})` });
      b.onclick = () => pick(c);
      b.append(grip((t) => rewrite((q) => { q.cues[i].b = clamp(t, q.cues[i].a + 0.2, seconds()); q.cues[i].touched = true; })));
      lane.append(b);
    });
    rows.push(lane);
  }
  for (const [i, m] of S.marks.entries()) rows.push(el("button", { className: "wax", type: "button", title: `${m.t.toFixed(1)} 秒：${m.label}${m.note ? "，" + m.note : ""}（點一下擦掉）`, style: `left:calc(46px + (100% - 46px) * ${m.t / total})`, innerHTML: '<svg viewBox="0 0 16 60"><path d="M3 3c9 8-3 13 5 22s-6 14 3 31" fill="none" stroke="#f0bf2d" stroke-width="4.5" stroke-linecap="round"/></svg>', onclick: () => { S.marks.splice(i, 1); takeChanged(); } }));
  rows.push(el("div", { className: "head", id: "head" }));
  lanes.replaceChildren(...rows);
  ruler.onpointerdown = film.onpointerdown = (e) => { if (e.target.closest(".shot,.grip")) return; drag(e, seek); seek(timeAt(e)); };
  moveHead();
}
function timeAt(e) { const r = $("lanes").querySelector(".film").getBoundingClientRect(); return clamp(((e.clientX - r.left) / r.width) * scale(), 0, scale()); }
function drag(e, move, done) {
  e.preventDefault(); e.stopPropagation();
  const go = (ev) => move(timeAt(ev)), end = () => { removeEventListener("pointermove", go); removeEventListener("pointerup", end); done?.(); };
  addEventListener("pointermove", go); addEventListener("pointerup", end);
}
function grip(move) { if (S.take) return ""; const g = el("span", { className: "grip" }); g.onpointerdown = (e) => drag(e, (t) => move(Math.round(t * 10) / 10)); g.onclick = (e) => e.stopPropagation(); return g; }
function pick(x) { if (S.take) return seek(x.a + 0.01); const t = $("prompt"); t.focus(); t.setSelectionRange(x.from, x.to); t.scrollTop = Math.max(0, (t.value.slice(0, x.from).split("\n").length - 3) * 24); seek(x.a + 0.01); }
function moveHead() {
  const h = $("head"); if (!h) return;
  h.style.left = `calc(${getComputedStyle($("lanes")).paddingLeft} + (100% - ${getComputedStyle($("lanes")).paddingLeft}) * ${clamp(S.time / scale(), 0, 1)})`;
  $("clock").textContent = S.time.toFixed(1);
  if (S.take) document.querySelectorAll(".shot").forEach((n) => n.classList.toggle("on", false));
}
function seek(t) { S.time = t; const v = $("screen").querySelector("video"); if (v && S.take) v.currentTime = Math.min(t, (v.duration || t) - 0.02); moveHead(); }

$("add-shot").onclick = () => {
  if (S.take) showTake(null);
  const p = parse($("prompt").value), last = p.shots.at(-1), text = $("prompt").value.replace(/\s+$/, "");
  if (!last) return setPrompt(`${text}${text ? "\n\n" : ""}【畫面過程】\n${span(0, seconds())}\n`);
  const a = last.b < seconds() - 0.3 ? last.b : (last.a + last.b) / 2, b = Math.max(last.b, seconds());
  rewrite((q) => { const s = q.shots.at(-1); s.b = +a.toFixed(1); let i = s.line; while (i + 1 < q.lines.length && q.lines[i + 1].trim() && !/^\s*【/.test(q.lines[i + 1])) i++; q.lines.splice(i + 1, 0, "", span(+a.toFixed(1), b), "（寫這一段發生什麼）"); });
};
$("add-sound").onclick = () => {
  if (S.take) showTake(null);
  const text = $("prompt").value, row = `${span(S.take ? 0 : S.time >= seconds() - 0.5 ? 0 : +S.time.toFixed(1), seconds())} 環境｜（寫聽得到什麼）`, p = parse(text);
  if (p.cues.length) { const i = p.cues.at(-1).line; p.lines.splice(i + 1, 0, row); return setPrompt(p.lines.join("\n")); }
  const i = p.lines.findIndex((l) => /^\s*【聲音/.test(l));
  if (i >= 0) { p.lines.splice(i + 1, 0, row); setPrompt(p.lines.join("\n")); } else setPrompt(`${text.replace(/\s+$/, "")}${text.trim() ? "\n\n" : ""}【聲音】\n${row}\n`);
};

// ---------- 素材 ----------
// 標記跟著素材走，拿掉一個，其他的不重新編號，不然提示詞裡的 @圖片2 會變成別張圖。新的補最小的空號
function newRef(a, role, note = "", refs = S.refs) {
  let n = 1; while (refs.some((r) => r.tag === `@${TAG_NAME[a.kind]}${n}`)) n++;
  return { id: a.id, kind: a.kind, tag: `@${TAG_NAME[a.kind]}${n}`, role, note };
}
function withTags(refs) {  // 舊草稿沒有存標記，照當時的排法依序補上
  const n = {};
  return refs.map((r) => { const kind = r.kind || assets.get(r.id)?.kind || Object.keys(TAG_NAME).find((k) => r.tag?.includes(TAG_NAME[k])) || "image"; n[kind] = (n[kind] || 0) + 1; return { ...r, kind, tag: r.tag || `@${TAG_NAME[kind]}${n[kind]}` }; });
}
const partOf = (r) => (r.use && r.use < assets.get(r.id)?.duration ? r.use : null);  // 只用前幾秒時是幾秒，用全長是 null
const seenOf = (a, part) => (part ? a.seen_parts?.[part] : a.seen);  // 助手看到的內容，不同長度分開記
const noteSeen = (a, part, text) => { if (part) (a.seen_parts ||= {})[part] = text; else a.seen = text; };
const USES = { first: { name: "首圖", kinds: ["image"], tip: "影片從這張圖開始" }, last: { name: "尾圖", kinds: ["image"], tip: "影片停在這張圖。實驗功能，建議多試幾個種子" }, sound: { name: "自備聲音", kinds: ["audio"], tip: "保留這段聲音，畫面配合它" }, ref: { name: "參考", kinds: ["image", "video", "audio"], tip: "人物、場景、動作或音色，提示詞裡用 @ 標記叫它" } };
const kindOf = (f) => f.type.split("/")[0];
const isUsed = (a, use) => (use === "ref" ? S.refs.some((r) => r.id === a.id) : S.slots[use] === a.id);

// 素材只有一個入口：全部先進素材盒，再從素材盒選用途。同一個素材可以有好幾個用途
function use(a, as) {
  const gap = as === "ref" && !isUsed(a, as) && S.refs.find((r) => !assets.has(r.id) && r.kind === a.kind);
  if (gap) { Object.assign(gap, { id: a.id, use: null }); toast(`補上 ${gap.tag} 了`); }  // 補在原來的位置，提示詞裡的標記才不會亂掉
  else if (as !== "ref") { if (as === "first") S.after = null; const swap = S.slots[as] && S.slots[as] !== a.id; S.slots[as] = a.id; toast(swap ? `${USES[as].name}換成這個了` : `當${USES[as].name}了`); }
  else if (!isUsed(a, as)) { const r = newRef(a, ROLES[a.kind][0]); S.refs.push(r); toast(new RegExp(`${r.tag}(?!\\d)`).test($("prompt").value) ? `當參考了，提示詞裡的 ${r.tag} 現在指這個` : `當參考了，提示詞裡寫 ${r.tag}`); }
  else toast("它已經是參考了");
  drawTray();
}
function unuse(id, as) { if (as === "ref") S.refs = S.refs.filter((r) => r.id !== id); else S.slots[as] = null; if (as === "first") S.after = null; drawTray(); }
async function upload(files) {
  const fits = [...files].filter((f) => USES.ref.kinds.includes(kindOf(f))); let done = 0, cut = "";
  if (!fits.length) return toast("素材盒收圖片、影片和聲音");
  for (const [i, f] of fits.entries()) {
    toast(`正在上傳 ${f.name}${fits.length > 1 ? `（${i + 1}/${fits.length}）` : ""}`, 60000);
    const r = await fetch(`api/asset?kind=${kindOf(f)}&name=${encodeURIComponent(f.name)}`, { method: "POST", body: f });
    if (!r.ok) { toast(`${f.name}：${await r.text()}`, 6000); continue; }
    const a = await r.json(); assets.set(a.id, a); done++; drawBox();
    if (a.cut_from) cut = `${a.name} 有 ${Math.round(a.cut_from)} 秒，只留前 30 秒，這是模型的上限`;
  }
  if (cut) return toast(cut, 7000);
  if (done) toast(done > 1 ? `${done} 個都放進素材盒了` : "放進素材盒了");
}
const takeIn = (files) => files.length && upload(files).catch(() => toast("上傳中斷了，再試一次", 6000));
$("box-add").onclick = () => { const f = $("file"); f.value = ""; f.onchange = () => takeIn(f.files); f.click(); };
addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); $("tray").classList.add("over"); } });
addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("tray").classList.remove("over"); });
addEventListener("drop", (e) => { $("tray").classList.remove("over"); if (e.dataTransfer.files.length) { e.preventDefault(); takeIn(e.dataTransfer.files); } });
addEventListener("paste", (e) => { if (e.clipboardData.files.length) { e.preventDefault(); takeIn(e.clipboardData.files); } });

const PLAY = '<svg viewBox="0 0 52 40"><path d="M21 13l13 7-13 7z" fill="#fff"/></svg>';
const picture = (a) => el("span", { className: "pic", title: a.name || "", style: a.kind === "image" ? `background-image:url(media/${a.file})` : "", innerHTML: a.peaks ? wave(a.peaks, "#f0bf2d") : a.kind === "video" ? PLAY : "" });
function drawBox() {
  const list = [...assets.values()].sort((a, b) => b.created - a.created), tags = S.refs;
  $("box-empty").hidden = list.length > 0;
  $("box-items").replaceChildren(...list.map((a) => {
    const pic = picture(a), tag = tags.find((r) => r.id === a.id)?.tag; if (tag) pic.append(el("em", { textContent: tag }));
    return el("li", {}, pic, el("span", { className: "name", title: a.name }, el("span", { textContent: a.name }), el("small", { textContent: a.duration ? `${a.duration.toFixed(1)} 秒` : "" })), el("div", { className: "put" },
      ...Object.entries(USES).filter(([, u]) => u.kinds.includes(a.kind)).map(([as, u]) => { const on = isUsed(a, as); return el("button", { type: "button", textContent: u.name, title: on ? "再按一次就不用它" : u.tip, ariaPressed: String(on), onclick: () => (on ? unuse(a.id, as) : use(a, as)) }); }),
      el("button", { type: "button", className: "gone", textContent: "×", title: "從素材盒移除", ariaLabel: `移除 ${a.name}`, onclick: () => discard(a) })));
  }));
}
function undoable(text, ids, back) {  // 伺服器會等 8 秒才真的刪檔案
  toast(text, 7500, "復原", async () => { const { ids: got } = await post("api/undo", { ids }); if (got.length) { await back(); toast("放回來了"); } else toast("太晚了，檔案已經刪掉"); });
}
async function discard(a) {
  const on = Object.keys(USES).filter((as) => isUsed(a, as)).map((as) => USES[as].name);
  if (on.length) return toast(`這支片還拿它當${on.join("、")}，先按掉亮著的按鈕才能移除`, 5000);
  const r = await fetch(`api/asset/${a.id}`, { method: "DELETE" }); if (!r.ok) return toast(await r.text(), 6000);
  assets.delete(a.id); drawTray(); undoable("刪掉了，檔案也會一起刪", [a.id], () => { assets.set(a.id, a); drawTray(); });
}

function seenBox(a, label, part = null) {  // 助手看到、聽到的內容。使用者改過的版本才是寫稿時用的
  const t = el("textarea", { className: "seen", value: seenOf(a, part), rows: 3, ariaLabel: `助手看到的${label}` });
  t.onchange = () => { noteSeen(a, part, t.value); post(`api/asset/${a.id}`, { seen: t.value, use: part }).catch(() => {}); };
  return t;
}
function refMore(a, r, changed) {  // 參考影片很佔記憶體，可以只用前幾秒；它的聲音預設不給模型聽
  if (a.kind === "image") return [];
  const top = Math.floor(a.duration * 2) / 2, n = el("input", { type: "number", min: 2, max: top, step: 0.5, value: r.use || top });
  n.onchange = () => { const v = clamp(Math.round((+n.value || top) * 2) / 2, 2, Math.max(2, top)); n.value = v; r.use = v < top ? v : null; changed(); saveDraft(); estimate(); };
  const box = [...(top > 2 ? [el("label", {}, "用前", n, `秒，全長 ${a.duration.toFixed(1)} 秒`)] : [])];
  if (a.has_audio && a.kind === "video") { const c = el("input", { type: "checkbox", checked: !!r.sound }); c.onchange = () => { r.sound = c.checked; saveDraft(); estimate(); }; box.push(el("label", { title: "打開後，模型也會參考這段影片裡的聲音" }, c, "也參考它的聲音")); }
  return box.length ? [el("div", { className: "more" }, ...box)] : [];
}
function offerLook() { $("look").hidden = ![...Object.values(S.slots).map((id) => [id, null]), ...S.refs.map((r) => [r.id, partOf(r)])].some(([id, part]) => assets.has(id) && !seenOf(assets.get(id), part)); }

function drawTray() {  // 格子只顯示這支片用了什麼，要換東西都從素材盒
  document.querySelectorAll(".slot[data-slot]").forEach((b) => {
    const as = b.dataset.slot, a = assets.get(S.slots[as]); b.classList.toggle("full", !!a); b.style.backgroundImage = a && a.kind === "image" ? `url(media/${a.file})` : ""; b.title = a?.name || "";
    b.querySelectorAll("svg,.drop-x").forEach((n) => n.remove());
    if (a) { if (a.peaks) b.insertAdjacentHTML("afterbegin", wave(a.peaks, "#f0bf2d")); b.append(el("button", { type: "button", className: "drop-x", textContent: "×", title: "拿掉，素材還在素材盒", ariaLabel: `拿掉${USES[as].name}`, onclick: () => unuse(a.id, as) })); }
  });
  $("ref-slot").classList.toggle("has", S.refs.length > 0); $("ref-empty").hidden = S.refs.length > 0;
  $("refs").replaceChildren(...S.refs.map((r) => {
    const a = assets.get(r.id), lost = !a; if (lost) return el("li", {}, picture({ id: r.id }), el("b", { className: "tag", textContent: r.tag }), el("span", { className: "lost", style: "grid-column:3/5", textContent: `${r.name || "素材"} 已經刪掉了，選一個${TAG_NAME[r.kind]}當參考就會補在這裡` }), el("button", { className: "x", type: "button", textContent: "×", ariaLabel: `拿掉 ${r.tag}`, onclick: () => unuse(r.id, "ref") }));
    const role = el("select", { ariaLabel: `${r.tag} 的用途` }, ...ROLES[r.kind].map((x) => el("option", { textContent: x, selected: x === r.role })));
    role.onchange = () => { r.role = role.value; saveDraft(); };
    const note = el("input", { value: r.note || "", placeholder: "例：只要她的臉和外套", ariaLabel: `${r.tag} 的說明` }); note.oninput = () => { r.note = note.value; saveDraft(); };
    const seen = el("div", { className: "seen-by" }), showSeen = () => { seen.replaceChildren(...(seenOf(a, partOf(r)) ? [seenBox(a, r.tag, partOf(r))] : [])); offerLook(); }; showSeen();
    return el("li", {}, picture(a), el("button", { className: "tag", type: "button", textContent: r.tag, title: "插入提示詞", onclick: () => { const t = $("prompt"); t.setRangeText(r.tag, t.selectionStart, t.selectionEnd, "end"); t.focus(); promptChanged(); } }), role, note,
      el("button", { className: "x", type: "button", textContent: "×", title: "拿掉，素材還在素材盒", ariaLabel: `拿掉 ${r.tag}`, onclick: () => unuse(r.id, "ref") }), ...refMore(a, r, showSeen), seen);
  }));
  $("slot-notes").replaceChildren(...["first", "last", "sound"].map((as) => [assets.get(S.slots[as]), USES[as].name]).filter(([a]) => a?.seen).map(([a, n]) => el("label", {}, `助手${a.kind === "audio" ? "聽" : "看"}到的${n}，可以改`, seenBox(a, n))));
  offerLook();
  const past = S.server?.takes.find((t) => t.id === S.after); $("after").hidden = !S.after; $("after-text").textContent = `接在${past ? ` ${clockOf(past)} 那支` : "上一支"}後面拍，從它的最後一格開始`;
  $("idea").placeholder = S.after ? "接下來發生什麼？例：女孩喝了一口湯，抬頭笑著說「好喝」。" : IDEA;
  drawBox(); promptChanged(); estimate();
}
function withEnds() {  // 首尾圖加進參考後的樣子，還沒有真的加
  let refs = S.refs;
  for (const k of ["first", "last"]) { const a = assets.get(S.slots[k]); if (a && !refs.some((r) => r.id === a.id)) refs = [...refs, newRef(a, "人物外觀", `和${USES[k].name}是同一個人`, refs)]; }
  return refs;
}
async function endsRef(mine) {  // 長片只放首圖時，15 秒試片實測兩支都在第三格跳成別的畫面，同一張圖也當參考後兩支都接得住
  const box = $("ends-ref"), refs = withEnds(), due = refs !== S.refs && seconds() >= 8 && !S.no, lack = (k) => assets.has(S.slots[k]) && !isUsed(assets.get(S.slots[k]), "ref"); if (!due) { box.hidden = true; return; }
  const to = await costOf({ ...order(false), refs }).catch(() => null); if (mine !== asking) return;
  const what = lack("first") && lack("last") ? "首尾圖" : lack("first") ? "首圖" : "尾圖", fix = to?.no?.options[0];
  const add = (label, set) => el("button", { type: "button", textContent: label, title: "會多用一點記憶體，每步慢約一成", onclick: () => {
    const had = S.refs.length; S.refs = withEnds(); if (set) change(set); else drawTray();
    toast(`加進參考了。提示詞裡寫 ${S.refs.slice(had).map((r) => r.tag).join("、")} 是同一個人，助手也會照寫`, 6000);
  } });
  box.hidden = !to || !!(to.no && !fix);  // 怎麼改都放不下就不提
  box.replaceChildren(S.slots.first && !S.slots.last ? "長片只放首圖，有時一開頭就跳成別的畫面。" : "長片的人物在中段比較容易走樣。", add(`${what}也當人物參考${to?.no ? `，${fix?.label}` : ""}`, to?.no ? fix?.set : null));
}
const IDEA = $("idea").placeholder, clockOf = (t) => new Date(t.created * 1000).toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
$("after-off").onclick = () => { S.after = null; drawTray(); };

// ---------- 提示詞助手 ----------
const payload = () => ({ prompt: $("prompt").value, idea: $("idea").value, language: S.language, shape: S.shape, seconds: seconds(), first: S.slots.first, last: S.slots.last, sound: S.slots.sound, refs: S.refs, after: S.after });
async function post(url, body) { const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }); if (!r.ok) { toast(await r.text(), 6000); throw new Error(url); } return r.json(); }
async function ask(mode, { from, ...extra } = {}) {  // from：這次是在修哪一支片
  if (S.pending) { await post("api/write/stop"); return; }
  const before = extra.prompt ?? $("prompt").value, { id } = await post("api/write", { ...payload(), ...extra, mode });
  S.pending = id; $("write").textContent = "停止"; $("review").disabled = $("revise").disabled = true;
  const box = $("prompt"), empty = !$("prompt").value.trim(), live = !["review", "look", "revise"].includes(mode) && empty; let stage = "", told = 0;
  box.classList.add("writing"); box.readOnly = true; toast(S.server?.takes ? "助手在寫了，第一次要先載入模型" : "助手在寫了", 5000);
  let w;
  try {
    for (;;) { await new Promise((r) => setTimeout(r, 500)); w = await (await fetch("api/write")).json(); if (live) box.value = w.text.split(w.divider)[0];
      if (w.stage && w.stage !== stage) { stage = w.stage; toast(`助手${stage}`, 20000); }
      const fresh = (w.seen || []).slice(told); told += fresh.length;
      if (fresh.length) { for (const s of fresh) if (assets.has(s.id)) noteSeen(assets.get(s.id), s.use, s.text); const p = box.value; drawTray(); box.value = p; } if (w.id !== id || w.state !== "running") break; }
  } finally { S.pending = null; $("write").textContent = "寫成提示詞"; $("review").disabled = $("revise").disabled = false; box.classList.remove("writing"); box.readOnly = false; }
  if (w.state === "error") { if (live) setPrompt(""); return toast(`助手沒有寫完：${w.error}`, 8000); }
  if (mode === "look") return toast("看完了，內容寫在素材下面，可以改");
  const [text, remark = ""] = w.text.split(w.divider).map((x) => x.trim());
  if (mode === "review") { S.review = text.split("\n").filter(Boolean).map((x) => x.split("｜").join("：")); return promptChanged(); }
  const notes = [...(w.dropped || []).map((q) => `新寫的這版沒有「${q}」這一句，要的話自己補回去。`), ...(remark && remark !== "無" ? remark.split("\n") : [])];
  S.review = null;
  if (live) { if (notes.length) S.review = notes; return setPrompt(text); }
  compare(before, text, notes, from);
}
$("write").onclick = () => { if (!S.pending && !$("idea").value.trim()) { $("idea").focus(); return toast("先寫一句想法"); } ask(S.mode).catch(() => {}); };
$("look").onclick = () => ask("look").catch(() => {});
$("review").onclick = () => { if (!$("prompt").value.trim()) return toast("提示詞還是空的"); ask("review").catch(() => {}); };
$("revise").onclick = () => {  // 提示詞是照那支片的長度、形狀和素材寫的，不能用表單上現在的設定
  const t = S.take, { first, last, sound } = t.assets;
  ask("revise", { take: t.id, marks: S.marks, prompt: t.prompt, seconds: t.seconds, shape: t.shape, first, last, sound, refs: t.refs, after: t.after || null, from: t }).catch(() => {});
};

function diff(a, b) {  // 以行為單位的最長共同子序列
  const n = a.length, m = b.length, L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const keepA = new Set(), keepB = new Set(); let i = 0, j = 0;
  while (i < n && j < m) if (a[i] === b[j]) { keepA.add(i++); keepB.add(j++); } else if (L[i + 1][j] >= L[i][j + 1]) i++; else j++;
  return [keepA, keepB];
}
function compare(before, after, notes, from) {
  const a = before.split("\n"), b = after.split("\n"), [ka, kb] = diff(a, b), fill = (box, lines, keep, cls) => box.replaceChildren(...lines.map((l, i) => el("div", { textContent: l, className: keep.has(i) || !l.trim() ? "" : cls })));
  fill($("old"), a, ka, "del"); fill($("new"), b, kb, "ins");
  $("compare-title").textContent = "助手寫好了，要換嗎？"; $("remark").textContent = notes.length ? `助手的備註：${notes.join("\n")}` : "";
  $("accept").onclick = () => {
    $("compare").close(); if (!from) return setPrompt(after);
    const lost = adopt(from); $("prompt").value = after; lengthChanged(); drawTray();
    toast(`長度、形狀和素材也換回那支片的了${lost.length ? `，但 ${lost.join("、")} 已經刪掉，要重新放` : ""}`, lost.length ? 8000 : 4000);
  }; $("reject").onclick = () => $("compare").close();
  $("compare").showModal();
}

// ---------- 出片 ----------
const order = (still) => ({ ...payload(), still, start: S.refs.length ? "refs" : S.slots.sound ? "sound" : S.slots.first ? "first" : "text", quality: $("quality").value, fps: +$("fps").value, steps: +$("steps").value, variants: +$("variants").value, seed: $("seed").value.trim(), parent: S.take?.id });
async function roll(still) { S.review = null; await post("api/render", order(still)); showTake(null); toast(still ? "先顯影一格給你看" : "排進去了"); tick(); }
$("roll").onclick = (e) => { e.preventDefault(); roll(false).catch(() => {}); };
$("still").onclick = () => roll(true).catch(() => {});
$("order").onsubmit = (e) => e.preventDefault();

const mins = (s) => (s == null ? "" : s < 60 ? `${Math.round(s)} 秒` : `${Math.floor(s / 60)} 分 ${Math.round(s % 60)} 秒`);
const about = (s) => (s < 180 ? mins(s) : `${Math.round(s / 60)} 分鐘`);  // 估的時間不寫到秒
let asking = 0;
const costOf = async (o) => (await fetch("api/estimate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(o) })).json();
async function estimate() {
  const mine = ++asking; await new Promise((r) => setTimeout(r, 120)); if (mine !== asking) return;  // 拉長度時不必每一格都問
  try {
    const { seconds: s, still, no, no_still } = await costOf(order(false)); if (mine !== asking) return;
    S.no = no; S.noStill = no_still; stillCost(s, still); const n = +$("variants").value;
    $("eta").textContent = s && !no ? `約 ${about(s)}${n > 1 ? `，平均一版 ${about(s / n)}` : ""}` : "";
  } catch { $("eta").textContent = ""; }
  allow(); await Promise.all([endsRef(mine), bigger(mine)]);
}
async function bigger(mine) {  // 試片裡人物的臉只有二十幾個像素，長片一動就糊。實測放大一級最有效，跑得動才提
  const b = $("bigger"), due = (S.slots.first || S.slots.last) && seconds() >= 8 && $("quality").value === "draft"; if (!due) { b.hidden = true; return; }
  const to = await costOf({ ...order(false), quality: "standard" }).catch(() => null); if (mine !== asking) return;
  b.hidden = !to || !!to.no; b.textContent = `改用 ${DIMS[S.shape].standard}，人物的臉清楚很多${to?.seconds ? `（約 ${about(to.seconds)}）` : ""}`; b.title = "試片的臉很小，長片裡轉身、走動時容易糊掉走樣"; b.onclick = () => change({ quality: "standard" });
}
function allow() {  // 跑不動的組合直接擋下，說明原因，並給一按就改好的做法
  const empty = !$("prompt").value.trim(), no = S.no; $("roll").disabled = empty || !!no; $("still").disabled = empty || !!S.noStill;
  $("why").hidden = !no; $("why").replaceChildren(...(no ? [no.why, ...no.options.map((o) => el("button", { type: "button", textContent: o.label, onclick: () => change(o.set) }))] : []));
}
function change(set) {
  for (const k of ["variants", "quality", "fps", "seconds"]) if (k in set) $(k).value = set[k];
  if (set.ref) S.refs.find((r) => r.id === set.ref).use = set.use;
  lengthChanged(); drawTray(); saveDraft();
}
function stillCost(clip, still) {  // 模型要從硬碟重讀的機器，靜態畫面省不了多少時間，按之前就要說清楚
  const slow = still && still > clip * 0.6; $("still").textContent = slow ? `先看一格（也要約 ${about(still)}）` : "先看一格";
  $("still").title = slow ? "這台機器的時間幾乎都花在從硬碟讀模型，只出一格省不了多少，直接出片比較划算" : "先生成靜態畫面，確認構圖和風格";
}

// ---------- 螢幕 ----------
function drawNow() {  // 正在出的片永遠看得到，不管畫面上開著什麼
  const st = S.server, job = st?.job; $("now").hidden = !job; if (!job) return;
  const part = job.progress || 0, n = st.queue.length;
  $("now-stage").textContent = job.stage === "顯影" ? `顯影 第 ${job.step}／${job.steps} 步` : job.stage; $("now-bar").value = part;
  $("now-left").textContent = `${Math.round(part * 100)}%，${job.eta ? `約剩 ${mins(job.eta)}` : `已經 ${mins(st.now - job.began)}`}${n ? `，後面還有 ${n} 支` : ""}`;
  $("now-what").textContent = `${job.enlarge ? "放大 " : ""}${QUALITIES[job.quality]} ${job.still ? "一格" : `${job.seconds} 秒`}${job.variants > 1 ? ` ×${job.variants}` : ""}`;
  $("now-back").hidden = !S.take;
}
$("now-look").onclick = () => { if (S.take) showTake(null); $("monitor").scrollIntoView({ block: "center", behavior: "smooth" }); };
$("now-stop").onclick = () => S.server?.job && post(`api/cancel/${S.server.job.id}`).then(() => toast("正在取消")).catch(() => {});
function drawScreen() {
  const st = S.server, job = st?.job, screen = $("screen"), cap = $("caption"), watching = S.take;
  if (watching) {
    if (screen.dataset.take !== watching.id) {
      screen.dataset.take = watching.id;
      if (watching.still) screen.replaceChildren(el("img", { src: `take/${watching.file}`, alt: "試出的一格" }));
      else { const v = el("video", { src: `take/${watching.file}`, playsInline: true, loop: true }); v.ontimeupdate = () => { S.time = v.currentTime; moveHead(); }; v.onplay = v.onpause = () => { $("play").textContent = v.paused ? "▶" : "❚❚"; }; screen.replaceChildren(v); v.play().catch(() => {}); filmstrip(watching); }
    }
    const t = watching;
    cap.replaceChildren(el("b", { textContent: `${t.width}×${t.height}` }), ...[`種子 ${t.seed}`, `${t.steps} 步`, `出片花了 ${mins(t.spent)}`].map((x) => el("span", { textContent: x })), el("span", { className: "spacer" }), ...(t.still ? useStill(t) : enlargeBy(t)),
      el("button", { className: "quiet", textContent: "用這組設定", onclick: () => restore(t) }), ...(t.still ? [] : [el("button", { className: "quiet", textContent: "接著拍", title: "從這支的最後一格繼續，人物和聲音沿用", onclick: () => goOn(t).catch(() => {}) })]), ...(chain(t).length > 1 ? [el("a", { className: "quiet", textContent: `前後 ${chain(t).length} 支合併下載`, href: `merge?ids=${chain(t).map((x) => x.id)}` })] : []), Object.assign(el("a", { className: "quiet", textContent: "下載", href: `take/${t.file}?download=1` })),
      el("button", { className: "quiet", textContent: "刪除", onclick: () => remove([t.id]) }));
    return;
  }
  delete screen.dataset.take;
  if (job) {
    const film = st.film;
    if (film && screen.dataset.film !== String(film)) { screen.dataset.film = film; screen.replaceChildren(el("img", { src: `api/film?v=${film}`, alt: "顯影中的預覽" })); }
    else if (!film) { delete screen.dataset.film; blank(job.enlarge ? "正在把成片放大，格數也會加倍，聲音不變。" : job.stage === "顯影" ? "第一步顯影中，走完一步就會看到雛形。" : "正在準備。第一支片要先把模型讀進記憶體，會比後面的慢很多。", job.shape); }
    cap.replaceChildren();
    return;
  }
  delete screen.dataset.film;
  const bad = st?.errors?.[0];
  if (bad && st.now - bad.at < 600) { blank("這支沒有出成。", S.shape); cap.replaceChildren(el("span", { className: "bad", textContent: bad.text })); return; }
  const wary = st && !st.machine.tested && !st.takes.length;
  blank(`寫好提示詞按「出片」，這裡會一步一步看到畫面顯影出來。${wary ? "這張顯示卡還沒實測過，第一支請先用試片尺寸、5 秒。" : ""}`, S.shape); cap.replaceChildren();
}
function chain(t) { const all = S.server?.takes || [], out = [t]; for (let p = t; p.after && (p = all.find((x) => x.id === p.after)) && !out.includes(p);) out.unshift(p); return out; }
async function goOn(t) {
  const { first, voice } = await post(`api/take/${t.id}/continue`); for (const a of [first, voice]) if (a) assets.set(a.id, a);
  restore(t, true); S.slots = { first: first.id, last: null, sound: null }; S.after = t.id;
  if (voice) S.refs.push(newRef(voice, "音色", "說話的聲音和上一支一樣"));
  $("seed").value = ""; $("idea").value = ""; $("prompt").value = ""; drawTray(); $("idea").focus();
  toast(`從最後一格接著拍${voice ? "，上一支的說話聲也放進參考了" : t.assets.sound ? "。上一支用的是自備聲音，要繼續就再放一段" : ""}`, 6000);
}
async function remove(ids) {
  const { ids: gone } = await post("api/takes/delete", { ids }).catch(() => ({ ids: [] })); if (!gone.length) return;
  if (gone.includes(S.take?.id)) showTake(null); S.picks = S.picks && []; await tick();
  undoable(`刪了 ${gone.length} 支，檔案也會一起刪`, gone, tick);
}
function enlargeBy(t) {  // 不能放大時也留著按鈕並寫明原因，不然使用者找不到這個功能
  const why = t.no_enlarge;
  const b = el("button", { className: "quiet", textContent: `放大到 ${BIG[t.shape][t.quality]}`, disabled: !!why, title: "MAGI-2 自家的放大模型，格數也會加倍，聲音不變。實驗功能" });
  b.onclick = () => post(`api/take/${t.id}/enlarge`).then(() => { showTake(null); toast("排進去放大了"); tick(); }).catch(() => {});
  return why ? [b, el("span", { className: "why", textContent: why })] : [b];
}
const useStill = (t) => [["first", "當首圖"], ["last", "當尾圖"], ["ref", "當參考圖"], [null, "放進素材盒"]].map(([as, label]) => el("button", { className: "quiet", textContent: label, onclick: async () => {
  const a = await post(`api/take/${t.id}/asset`); assets.set(a.id, a);
  if (as) use(a, as); else { drawBox(); toast("放進素材盒了"); }
} }));
function blank(text, shape) { const s = $("screen"); if (s.dataset.blank === text + shape && s.querySelector(".frame")) return; s.dataset.blank = text + shape; s.replaceChildren(el("div", { className: "frame", textContent: text, style: `--ratio:${{ wide: "16/9", tall: "9/16", square: "1" }[shape || "wide"]}` })); }

async function filmstrip(take) {  // 把成片的影格鋪回畫面軌，像真的底片
  const c = el("canvas", { width: 1120, height: 48 }), v = el("video", { src: `take/${take.file}`, muted: true, preload: "auto" }), g = c.getContext("2d");
  S.frames = c; await new Promise((r) => { v.onloadeddata = r; v.onerror = r; });
  const w = 48 * (take.width / take.height), n = Math.min(24, Math.ceil(1120 / w));
  for (let i = 0; i < n && S.take?.id === take.id; i++) { v.currentTime = ((i + 0.5) / n) * (v.duration || 1); await new Promise((r) => { v.onseeked = r; setTimeout(r, 1500); }); g.drawImage(v, (i * 1120) / n, 0, 1120 / n + 1, 48); }
}
function showTake(t) { S.take = t; S.marks = []; S.frames = null; S.time = 0; takeChanged(); drawNow(); drawScreen(); drawShelf(); }
function takeChanged() { const film = S.take && !S.take.still; $("mark").hidden = !film; $("revise").hidden = !(film && S.marks.length); drawLanes(film ? parse(S.take.prompt) : undefined); }
function adopt(t) {  // 提示詞是照著這幾項寫的：素材和標記、形狀、長度。回傳已經刪掉的素材
  const lost = [], known = t.names || {}, have = (id, as) => (!id || assets.has(id) ? id || null : (lost.push(`${as}${known[id]?.name ? `「${known[id].name}」` : ""}`), null));
  S.slots = { first: have(t.assets.first, "首圖"), last: have(t.assets.last, "尾圖"), sound: have(t.assets.sound, "自備聲音") }; S.refs = withTags(t.refs.map((r) => ({ ...r, ...known[r.id] }))); S.after = S.slots.first && t.after || null;
  for (const r of S.refs) if (!assets.has(r.id)) lost.push(`${r.tag}${r.name ? `「${r.name}」` : ""}`);
  S.shape = t.shape; choose("shape", t.shape); sizes(); $("seconds").value = t.seconds;
  return lost;
}
function restore(t, quiet) {
  const lost = adopt(t);
  $("quality").value = t.quality; $("fps").value = t.fps; $("steps").value = t.steps; $("seed").value = t.seed; $("prompt").value = t.prompt; showTake(null); lengthChanged(); drawTray();
  if (!quiet) toast(lost.length ? `設定和種子放回來了，但 ${lost.join("、")} 已經刪掉，要重新放` : "設定和種子都放回來了", lost.length ? 8000 : 2600);
}
$("play").onclick = () => { const v = $("screen").querySelector("video"); if (!v) return toast("先選一支作品"); v.paused ? v.play() : v.pause(); };
$("mark").onclick = () => {
  const v = $("screen").querySelector("video"); v?.pause(); const t = S.time, chosen = new Set();
  $("faults").replaceChildren(...FAULTS.map((f) => { const b = el("button", { type: "button", textContent: f, ariaPressed: "false" }); b.onclick = () => { chosen.has(f) ? chosen.delete(f) : chosen.add(f); b.ariaPressed = String(chosen.has(f)); }; return b; }));
  $("fault-note").value = ""; $("mark-cancel").onclick = () => $("marker").close();
  $("mark-save").onclick = () => { const note = $("fault-note").value.trim(); if (!chosen.size && !note) return toast("選一個問題，或寫一句說明"); S.marks.push({ t, label: [...chosen].join("、") || "其他", note }); $("marker").close(); takeChanged(); };
  $("marker").showModal();
};

function drawShelf() {
  const st = S.server; if (!st) return;
  $("queue").replaceChildren(...st.queue.map((j) => el("span", {}, `排隊：${j.enlarge ? "放大 " : ""}${QUALITIES[j.quality]} ${j.still ? "一格" : j.seconds + " 秒"}`, el("button", { className: "quiet", textContent: "拿掉", onclick: () => post(`api/cancel/${j.id}`).then(tick) }))));
  const picks = S.picks, n = st.takes.length, films = (picks || []).filter((id) => !st.takes.find((t) => t.id === id)?.still).length;
  $("shelf-title").textContent = n ? `作品 ${n}` : "作品"; $("picked").textContent = picks ? (picks.length ? `選了 ${picks.length} 個，合併時照選的順序接` : "點作品來選") : "";
  $("pick").hidden = !n; $("pick").textContent = picks ? "完成" : "選取"; $("get-all").hidden = !n || !!picks; $("pick-all").hidden = !picks;
  $("pick-get").hidden = $("pick-del").hidden = !picks?.length; $("pick-merge").hidden = !(films > 1 && films === picks.length);
  $("pick-get").href = `download?ids=${picks || ""}`; $("pick-merge").href = `merge?ids=${picks || ""}`;
  const key = JSON.stringify([st.takes.map((t) => t.id), S.take?.id, picks]); if ($("takes").dataset.key === key) return; $("takes").dataset.key = key;
  $("takes").replaceChildren(...(n ? st.takes.map((t) => {
    const at = picks ? picks.indexOf(t.id) : -1, size = `${(t.duration || t.seconds).toFixed(1)}s`;
    const b = el("button", { type: "button", ariaPressed: String(picks ? at >= 0 : S.take?.id === t.id), title: t.prompt.slice(0, 200) }, el("img", { src: `take/${t.thumb}`, alt: "", loading: "lazy" }), el("span", { textContent: `${clockOf(t)} ${t.still ? "一格" : (t.enlarged ? "放大 " : t.after ? "接 " : "") + size} ${t.width}×${t.height}` }));
    b.onclick = () => { if (!picks) return showTake(S.take?.id === t.id ? null : t); at >= 0 ? picks.splice(at, 1) : picks.push(t.id); drawShelf(); };
    return el("div", { className: "take" }, b, ...(at >= 0 ? [el("em", { textContent: at + 1 })] : []), ...(picks ? [] : [el("button", { type: "button", className: "drop-x", textContent: "×", title: "刪掉，檔案也一起刪", ariaLabel: `刪掉 ${clockOf(t)} 的作品`, onclick: () => remove([t.id]) })]));
  }) : [el("p", { textContent: `出好的片會排在這裡，存在${st.saved_to}。` })]));
}
$("pick").onclick = () => { S.picks = S.picks ? null : []; drawShelf(); };
$("pick-all").onclick = () => { S.picks = S.server.takes.map((t) => t.id).reverse(); drawShelf(); };  // 從最早的開始，合併起來才是拍的順序
$("pick-del").onclick = () => remove([...S.picks]);

function drawAlert() {
  const st = S.server, e = st.engine || {}, gb = (x) => Math.round(x / 1e9), off = st.off_in != null && st.off_in < 600;
  const text = !e.up ? "影片引擎停掉了，正在自動重開。超過三分鐘還沒好，請回筆記本重跑 ④。"
    : e.state === "loading" ? `正在把模型讀進記憶體，${gb(e.loaded)}／${gb(e.total)} GB。現在也可以按出片，會排在後面。`
    : off ? `閒置很久了，再 ${Math.floor(st.off_in / 60)}:${String(Math.floor(st.off_in % 60)).padStart(2, "0")} 就自動關機。作品已經存在${st.saved_to}。` : "";
  $("alert").hidden = !text; $("alert-text").textContent = text; $("alert-stay").hidden = $("alert-all").hidden = !off || !e.up || e.state === "loading"; if (!st.takes.length) $("alert-all").hidden = true;
}
$("alert-stay").onclick = () => post("api/stay").then(() => { toast("好，重新計時"); tick(); }).catch(() => {});

// ---------- 輪詢與設定 ----------
let known = null, wanted = null;  // wanted：草稿裡的長度可能比滑桿的初始上限長，等機器回報上限再放回去
async function tick() {
  try {
    const st = await (await fetch("api/state")).json(), m = st.machine, l = st.load, fresh = known && st.takes.filter((t) => !known.has(t.id));
    S.server = st; drawNow(); drawAlert();
    if (st.max_seconds && +$("seconds").max !== st.max_seconds) { const v = wanted ?? seconds(); $("seconds").max = st.max_seconds; $("seconds").value = v; lengthChanged(); } known = new Set(st.takes.map((t) => t.id));
    $("machine").textContent = l.vram == null ? m.gpu : `${m.gpu}　顯存 ${l.vram}/${m.vram_gb}G　記憶體 ${l.ram}/${m.ram_gb}G　硬碟剩 ${l.disk_free}G　作品存在${st.saved_to}`;
    if (fresh?.length && !S.take) showTake(fresh.at(-1)); else { drawScreen(); drawShelf(); }
    if (fresh?.length) estimate();
  } catch { $("machine").textContent = "連不上執行階段，請回筆記本看 ④ 是否還在執行"; }
}
function choose(id, v) { $(id).querySelectorAll("button").forEach((b) => (b.ariaChecked = String(b.dataset.v === v))); }
for (const [id, key] of [["shape", "shape"], ["mode", "mode"], ["language", "language"]]) $(id).onclick = (e) => { const b = e.target.closest("button"); if (!b) return; S[key] = b.dataset.v; choose(id, b.dataset.v); if (key === "shape") { sizes(); drawScreen(); estimate(); } saveDraft(); };
function sizes() { const q = $("quality").value || "draft"; $("quality").replaceChildren(...Object.entries(QUALITIES).map(([k, n]) => el("option", { value: k, textContent: `${n} ${DIMS[S.shape][k]}` }))); $("quality").value = q; }
function lengthChanged() { $("seconds-out").textContent = `${seconds()} 秒`; if (!S.take) promptChanged(); estimate(); }
$("seconds").oninput = lengthChanged; for (const id of ["quality", "fps", "steps", "variants"]) $(id).onchange = () => { estimate(); saveDraft(); };
$("prompt").oninput = () => { S.review = null; if (S.take) showTake(null); promptChanged(); }; $("idea").oninput = saveDraft;
let toastTimer; function toast(text, ms = 2600, label, act) { const t = $("toast"); t.replaceChildren(text, ...(label ? [el("button", { type: "button", textContent: label, onclick: () => { t.classList.remove("show"); act().catch(() => {}); } })] : [])); t.classList.add("show"); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), ms); }
function saveDraft() { localStorage.draft = JSON.stringify({ slots: S.slots, refs: S.refs, after: S.after, shape: S.shape, mode: S.mode, language: S.language, prompt: $("prompt").value, idea: $("idea").value, form: Object.fromEntries(["quality", "seconds", "fps", "steps", "variants", "seed"].map((k) => [k, $(k).value])) }); }

sizes();
try { const d = JSON.parse(localStorage.draft); Object.assign(S, { slots: d.slots, refs: d.refs, after: d.after || null, shape: d.shape, mode: d.mode, language: d.language }); ["shape", "mode", "language"].forEach((k) => choose(k, S[k])); sizes(); for (const [k, v] of Object.entries(d.form)) $(k).value = v; $("prompt").value = d.prompt; $("idea").value = d.idea; wanted = +d.form.seconds; } catch { /* 第一次開，沒有草稿 */ }
try { for (const a of await (await fetch("api/assets")).json()) assets.set(a.id, a); } catch { /* 連不上時 tick 會說明 */ }
for (const k of Object.keys(S.slots)) if (!assets.has(S.slots[k])) S.slots[k] = null;  // 換了機器，舊素材就不在了
S.refs = withTags(S.refs).filter((r) => assets.has(r.id));
lengthChanged(); drawTray(); tick(); setInterval(tick, 1500); addEventListener("resize", moveHead);
