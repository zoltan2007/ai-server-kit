"use strict";
// 「技能、知識庫、Mod」裡的「知識庫」分頁（後端 app/kb.py）：列出文件、上傳（可一次選好幾個）、刪除。
// 文字在瀏覽器裡抽（txt／md／csv／json／html／PDF，用 files.js、pdftext.js 的函式），主機只收文字，再切段、算向量。
// 共用文件只有管理員能放、能刪。接在 extui.js 後面載入。

const KB = { docs: [], admin: false, model: "", used: 0, limits: {}, busy: false, err: "" };
const KB_PDF_RAW = 40 * 1024 * 1024;       // PDF 原檔最多多大（只在瀏覽器裡讀，不會上傳）
const KB_ACCEPT = ".txt,.md,.markdown,.csv,.tsv,.json,.jsonl,.html,.htm,.xml,.yaml,.yml,.log,.ini,.toml,.rst,.tex,.pdf,text/*,application/pdf,application/json";
const fmtMB = b => (b < 102400 ? Math.ceil(b / 1024) + " KB" : (b / 1048576 >= 10 ? Math.round(b / 1048576) : (b / 1048576).toFixed(1)) + " MB");

async function loadKb() {
  try {
    const r = await api("/api/kb");
    Object.assign(KB, { docs: r.docs || [], admin: !!r.admin, model: r.model || "", used: +r.used || 0, limits: r.limits || {}, err: "" });
  } catch (err) { KB.docs = []; KB.err = err.message; }
}

function kbTab() {
  const lim = KB.limits, cur = S.cur?.model, noTools = cur && !canUseTools(cur);
  const rows = KB.docs.map(d => {
    const canDel = d.scope === "me" || KB.admin, when = d.at ? new Date(d.at * 1000).toLocaleDateString() : "";
    return `<div class="ext-row">
      <span class="kb-ico" aria-hidden="true">${FILE_ICON}</span>
      <div class="ext-main"><div class="ext-name"><b>${esc(d.name)}</b><span class="tag">${d.scope === "me" ? "我的" : "共用"}</span>${d.stale ? `<span class="tag warn" title="是用別的嵌入模型做的，現在查不到">要重新上傳</span>` : ""}</div>
        <p>${fmtChars(+d.chars || 0)} · ${Math.trunc(+d.chunks) || 0} 段${when ? " · " + esc(when) : ""}</p></div>
      <div class="ext-btns">${canDel ? `<button class="btn sm danger" data-kb-del="${esc(d.id)}" aria-label="刪除 ${esc(d.name)}">刪除</button>` : ""}</div>
    </div>`;
  }).join("");
  return `<p class="muted small ext-intro">把你的文件放進知識庫，Kiki 回答時會自己查，並註明用到哪份文件（要用會用工具的模型，模型資訊裡有「工具」）。文字在你的瀏覽器裡抽出來，主機只存文字和搜尋用的向量，PDF 原檔不會上傳。你的文件只有你自己查得到；共用文件是管理員放的，大家都查得到。</p>
    ${noTools ? `<p class="hub-warn">目前的模型（${esc(cur)}）不會用工具，不會自己查知識庫；換一個會用工具的模型（例如 Qwen）。</p>` : ""}
    ${KB.err ? `<p class="err">${esc(KB.err)}</p>` : ""}
    <div class="ext-acts"><label class="btn sm primary${KB.busy ? " disabled" : ""}">上傳文件<input type="file" multiple accept="${KB_ACCEPT}" data-kb-files hidden ${KB.busy ? "disabled" : ""}></label>
      ${KB.admin ? `<select id="kb-scope" aria-label="放到"><option value="me">放到：我的</option><option value="shared">放到：共用</option></select>` : ""}
      <span class="muted small" title="文字加上搜尋用的向量">你的用量 ${fmtMB(KB.used)} / ${fmtMB(lim.user_bytes || 0)} · 每份最多 ${fmtMB(lim.text || 0)} 文字</span></div>
    <div class="kb-prog" id="kb-prog" role="status" aria-live="polite" ${KB.busy ? "" : "hidden"}><span id="kb-prog-text"></span><i><b id="kb-prog-bar"></b></i></div>
    ${rows || `<div class="ext-empty"><b>還沒有文件</b><p class="muted small">可以放 txt、md、csv、json、html、PDF（要有文字，掃描檔抽不出字）。同一個名字再放一次會取代舊的。</p></div>`}
    <p class="muted small">搜尋用的嵌入模型：<code>${esc(KB.model)}</code>（要先下載；換模型之後，舊文件要重新上傳）</p>`;
}

// ── 抽文字 ──
function kbHtmlText(src) {
  // DOMParser 做出來的文件不會執行 script、也不會載入圖片等外部資源
  const doc = new DOMParser().parseFromString(src, "text/html");
  doc.querySelectorAll("script,style,noscript,template,svg,iframe,object,embed,canvas,select,nav,aside").forEach(e => e.remove());   // 選單、側欄是雜訊
  doc.querySelectorAll("br").forEach(e => e.replaceWith("\n"));
  doc.querySelectorAll("p,div,li,tr,h1,h2,h3,h4,h5,h6,section,article,main,header,footer,blockquote,pre,table,ul,ol,dd,dt,hr,figcaption").forEach(e => e.append("\n"));
  const title = (doc.title || "").trim(), body = (doc.body?.textContent || "").replace(/[ \t 　]+/g, " ").replace(/ *\n */g, "\n").replace(/\n{3,}/g, "\n\n").trim();
  return title && !body.startsWith(title) ? title + "\n\n" + body : body;
}
async function kbReadFile(f, note) {
  const isPdf = f.type === "application/pdf" || /\.pdf$/i.test(f.name);
  if (isPdf) {
    if (f.size > KB_PDF_RAW) throw new Error(`太大（PDF 最多 ${fmtMB(KB_PDF_RAW)}）`);
    note("抽文字中…");
    // 多讀一個字：超過上限的話，下面的大小檢查會擋下來（不會默默只放前半）
    const r = await pdfText(await f.arrayBuffer(), (KB.limits.text || 2097152) + 1);
    if (r.text.length < 12) throw new Error(r.lost ? "這個 PDF 的字型沒有附文字對照表，抽不出文字" : "抽不出文字（可能是掃描的圖片檔）");
    return r.text;
  }
  const text = await readText(f);      // files.js：UTF-8／UTF-16／Big5，二進位檔會被擋
  return /\.html?$/i.test(f.name) || f.type === "text/html" ? kbHtmlText(text) : text;
}

function kbProgress(text, frac) {
  const box = $("#kb-prog");
  if (!box) return;
  box.hidden = false; $("#kb-prog-text").textContent = text;
  $("#kb-prog-bar").style.transform = `scaleX(${Math.max(0, Math.min(1, frac || 0))})`;
}
async function kbUploadOne(f, scope) {
  const note = msg => kbProgress(`${f.name}：${msg}`, 0);
  note("讀檔中…");
  const text = (await kbReadFile(f, note)).replace(/\r\n?/g, "\n").replace(/\u0000/g, "");
  if (!text.trim()) throw new Error("檔案是空的");
  const max = KB.limits.text || 2097152;
  if (new TextEncoder().encode(text).length > max) throw new Error(`文字太多（抽出來超過 ${fmtMB(max)}），請把檔案拆小一點`);
  note("上傳中…");
  const r = await api("/api/kb/upload", { body: { scope, name: f.name, text }, raw: true });
  let doc = null;
  for await (const ev of lines(r)) {
    if (ev.t === "p") kbProgress(`${f.name}：算向量 ${ev.done} / ${ev.total} 段`, ev.total ? ev.done / ev.total : 0);
    else if (ev.t === "end") doc = ev.doc;
    else if (ev.t === "error") throw new Error(ev.error);
  }
  if (!doc) throw new Error("連線中斷，沒有存好");
  return doc;
}
async function kbUpload(files) {
  if (KB.busy || !files.length) return;
  const scope = $("#kb-scope")?.value || "me", ok = [], bad = [];
  KB.busy = true; await renderExt();
  try {
    for (const f of files) {
      try { const d = await kbUploadOne(f, scope); ok.push(d.replaced ? `${d.name}（取代舊的）` : d.name); }
      catch (err) { bad.push(`${f.name}：${err.message}`); }
    }
  } finally {
    KB.busy = false;
    if (typeof loadToolInfo === "function") await loadToolInfo();     // 讓 Kiki 知道現在有知識庫可以查
    if (!$("#ext-modal").hidden && EX.tab === "kb" && !EX.view) await renderExt();
  }
  if (bad.length) toast((ok.length ? `放好 ${ok.length} 份；` : "") + bad.join("；"), true);
  else toast(`放好了：${ok.join("、")}`);
}

$("#ext-body").addEventListener("change", e => {
  const t = e.target;
  if (!t.matches("[data-kb-files]")) return;
  const files = [...t.files]; t.value = "";
  kbUpload(files);
});
$("#ext-body").addEventListener("click", async e => {
  const b = e.target.closest("[data-kb-del]");
  if (!b || KB.busy) return;
  const d = KB.docs.find(x => x.id === b.dataset.kbDel);
  if (!confirm(`從知識庫刪除「${d ? d.name : "這份文件"}」？${d?.scope === "shared" ? "這是共用文件，大家都會查不到。" : ""}刪掉就找不回來。`)) return;
  try {
    await api("/api/kb/delete", { body: { id: b.dataset.kbDel } });
    toast("刪掉了");
    if (typeof loadToolInfo === "function") await loadToolInfo();
    renderExt();
  } catch (err) { toast(err.message, true); }
});
