"use strict";
// 「技能、知識庫、Mod」管理畫面（自訂 → 技能、知識庫、Mod，或 /技能），以及輸入框下面的「技能」選單。
// 知識庫分頁的內容在 kbui.js。接在 skills.js、mods.js 後面載入。

const EX = { tab: "skills", view: null };      // view：{ kind: "edit"|"read", scope, id, content, skill }
const SKILL_TEMPLATE = `---
name: 我的技能
description: 什麼時候該用這個技能。寫清楚情境，AI 靠這段決定要不要讀。
---

# 我的技能

## 做法
1. …
2. …

## 注意
- …
`;

function openExt(tab) {
  $("#settings-pop").hidden = true; $("#skill-pop").hidden = true;
  if (tab) EX.tab = tab;
  EX.view = null; $("#ext-modal").hidden = false;
  renderExt();
}
$("#ext-btn").addEventListener("click", () => openExt());
$("#ext-close").addEventListener("click", () => { $("#ext-modal").hidden = true; });

async function renderExt() {
  const box = $("#ext-body");
  if (EX.view) { box.innerHTML = EX.view.kind === "edit" ? skillEditor() : skillReader(); return; }
  const tab = (id, label) => `<button role="tab" data-ext-tab="${id}" class="${EX.tab === id ? "on" : ""}" aria-selected="${EX.tab === id}">${label}</button>`;
  const tabs = `<div class="seg ext-tabs" role="tablist">${tab("skills", "技能")}${tab("kb", "知識庫")}${tab("mods", "Mod")}</div>`;
  box.innerHTML = tabs + `<div class="muted small">載入中…</div>`;
  if (EX.tab === "skills") { await loadSkills(); box.innerHTML = tabs + skillsTab(); }
  else if (EX.tab === "kb") { await loadKb(); box.innerHTML = tabs + kbTab(); }      // 知識庫（kbui.js）
  else { await loadModList(); box.innerHTML = tabs + modsTab(); }
}

// ── 技能 ──
function skillsTab() {
  const rows = SK.list.map(s => {
    const mine = s.scope === "me", canEdit = mine || SK.admin;
    return `<div class="ext-row">
      <label class="switch" title="${s.on ? "開著：AI 可以用" : "關著：AI 看不到"}"><input type="checkbox" data-sk-on="${esc(s.id)}" ${s.on ? "checked" : ""} aria-label="使用 ${esc(s.name)}"><i></i></label>
      <div class="ext-main"><div class="ext-name"><b>${esc(s.name)}</b><span class="tag">${mine ? "我的" : "共用"}</span>${s.has_code ? `<span class="tag warn" title="附的程式只當參考資料，主機不會執行">附程式・不執行</span>` : ""}</div>
        <p>${esc(s.description)}</p></div>
      <div class="ext-btns"><button class="btn sm" data-sk-read="${esc(s.id)}">看</button>${canEdit ? `<button class="btn sm" data-sk-edit="${esc(s.id)}">編輯</button><button class="btn sm danger" data-sk-del="${esc(s.id)}">刪除</button>` : ""}</div>
    </div>`;
  }).join("");
  return `<p class="muted small ext-intro">技能是一包說明和參考資料，格式跟 Claude 的 SKILL.md 一樣，現成的技能壓縮檔可以直接匯入。會用工具的模型會自己判斷要不要讀；其他模型和你接的雲端 AI，用 <code>/技能名</code> 或輸入框下面的「技能」開在對話上。技能只有文字，附的程式不會在主機上執行。</p>
    <div class="ext-acts"><button class="btn sm primary" data-sk-new="me">寫一個新技能</button>${SK.admin ? `<button class="btn sm" data-sk-new="shared">新增共用技能</button>` : ""}
      <label class="btn sm">匯入 .zip<input type="file" accept=".zip,application/zip" data-sk-zip hidden></label>
      ${SK.admin ? `<select id="sk-zip-scope" aria-label="匯入到"><option value="me">匯入到：我的</option><option value="shared">匯入到：共用</option></select>` : ""}
      <label class="toggle"><input type="checkbox" id="sk-replace"><span>取代同名的</span></label></div>
    ${rows || `<div class="ext-empty"><b>還沒有技能</b><p class="muted small">寫一個，或匯入 Claude 格式的技能壓縮檔（裡面要有 SKILL.md）。</p></div>`}`;
}
function skillEditor() {
  const v = EX.view;
  return `<div class="ext-acts"><button class="btn sm" data-ext-back>← 回清單</button><span class="muted small">${v.scope === "shared" ? "共用技能（大家都看得到）" : "我的技能（只有你看得到）"}</span></div>
    <p class="muted small">開頭 <code>---</code> 之間的 <code>name</code> 是技能名稱（小寫英數、中文、- 和 _，不能有空白），<code>description</code> 寫什麼時候該用。下面寫做法。</p>
    <textarea class="ext-edit" id="sk-text" spellcheck="false" aria-label="SKILL.md 內容">${esc(v.content)}</textarea>
    <div class="ext-acts"><button class="btn sm primary" data-sk-save>存</button><span class="err" id="sk-err"></span></div>`;
}
function skillReader() {
  const s = EX.view.skill;
  return `<div class="ext-acts"><button class="btn sm" data-ext-back>← 回清單</button><b>${esc(s.name)}</b><span class="tag">${s.scope === "me" ? "我的" : "共用"}</span></div>
    <p class="muted small">${esc(s.description)}</p>
    <div class="ext-read">${md(s.body || "")}</div>
    ${s.files.length ? `<p class="muted small">參考檔：${s.files.map(esc).join("、")}</p>` : ""}`;
}

async function zipBase64(file) {
  const buf = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
  return btoa(bin);
}

$("#ext-body").addEventListener("change", async e => {
  const t = e.target;
  if (t.dataset.skOn) {
    try { await api("/api/skills/toggle", { body: { id: t.dataset.skOn, on: t.checked } }); await loadSkills(); toast(t.checked ? "開了" : "關了，AI 不會再用它"); }
    catch (err) { toast(err.message, true); t.checked = !t.checked; }
  } else if (t.dataset.modOn) {
    try { await api("/api/mods/toggle", { body: { name: t.dataset.modOn, on: t.checked } }); toast("重新整理頁面後生效"); await loadModList(); }
    catch (err) { toast(err.message, true); t.checked = !t.checked; }
  } else if (t.matches("[data-sk-zip], [data-mod-zip]") && t.files[0]) {
    const f = t.files[0], isMod = t.matches("[data-mod-zip]"), replace = $(isMod ? "#mod-replace" : "#sk-replace")?.checked;
    if (f.size > 4 * 1024 * 1024) { toast("壓縮檔太大（最多 4 MB）", true); t.value = ""; return; }
    try {
      const zip = await zipBase64(f);
      if (isMod) { const m = await api("/api/mods/install", { body: { zip, replace } }); toast(`裝好「${m.name}」了，重新整理頁面就會載入`); }
      else {
        const s = await api("/api/skills/import", { body: { zip, replace, scope: $("#sk-zip-scope")?.value || "me" } });
        toast(`匯入「${s.name}」了${s.skipped ? `（略過 ${s.skipped} 個不是文字的檔案）` : ""}`);
      }
      renderExt();
    } catch (err) { toast(err.message, true); }
    t.value = "";
  }
});
$("#ext-body").addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  const d = b.dataset;
  if (d.extTab) { EX.tab = d.extTab; renderExt(); }
  else if ("extBack" in d) { EX.view = null; renderExt(); }
  else if (d.skNew) { EX.view = { kind: "edit", scope: d.skNew, id: null, content: SKILL_TEMPLATE }; renderExt(); }
  else if (d.skRead || d.skEdit) {
    try {
      const s = await api("/api/skills/get?id=" + encodeURIComponent(d.skRead || d.skEdit));
      const content = `---\nname: ${s.name}\ndescription: ${s.description.replace(/\n/g, " ")}\n---\n\n${s.body}`;
      EX.view = d.skRead ? { kind: "read", skill: s } : { kind: "edit", scope: s.scope, id: s.id, content };
      renderExt();
    } catch (err) { toast(err.message, true); }
  } else if (d.skDel) {
    if (!confirm(`刪除技能「${d.skDel.split(":")[1]}」？刪掉就找不回來。`)) return;
    try { await api("/api/skills/delete", { body: { id: d.skDel } }); toast("刪掉了"); renderExt(); } catch (err) { toast(err.message, true); }
  } else if ("skSave" in d) {
    const v = EX.view;
    try {
      const s = await api("/api/skills/save", { body: { scope: v.scope, content: $("#sk-text").value, old: v.id } });
      toast(`存好「${s.name}」了`); EX.view = null; renderExt();
    } catch (err) { $("#sk-err").textContent = err.message; }
  } else if (d.modDel) {
    if (!confirm(`移除 mod「${d.modDel}」？所有人都不會再載入它（重新整理後）。`)) return;
    try { await api("/api/mods/delete", { body: { name: d.modDel } }); toast("移除了，重新整理頁面後生效"); renderExt(); } catch (err) { toast(err.message, true); }
  }
});

// ── Mod ──
async function loadModList() {
  try { const r = await api("/api/mods"); MODS.list = r.mods || []; MODS.admin = !!r.admin; } catch { MODS.list = []; }
}
function modsTab() {
  const rows = MODS.list.map(m => `<div class="ext-row">
      <label class="switch"><input type="checkbox" data-mod-on="${esc(m.name)}" ${m.on ? "checked" : ""} aria-label="使用 ${esc(m.name)}"><i></i></label>
      <div class="ext-main"><div class="ext-name"><b>${esc(m.name)}</b>${m.version ? `<span class="tag">v${esc(m.version)}</span>` : ""}${MODS.loaded.has(m.name) ? `<span class="tag ok">已載入</span>` : ""}</div>
        <p>${esc(m.description || "（沒有說明）")}${m.author ? ` · ${esc(m.author)}` : ""}</p></div>
      <div class="ext-btns">${MODS.admin ? `<button class="btn sm danger" data-mod-del="${esc(m.name)}">移除</button>` : ""}</div>
    </div>`).join("");
  return `<p class="muted small ext-intro">Mod 會改 Kiki 的介面或行為（主題、指令、側欄面板、送出前／回答後的處理），在你的瀏覽器裡執行。只有管理員能裝，每個人可以自己關掉；開關要重新整理頁面才生效。裝了之後頁面打不開的話，網址後面加 <code>?safe=1</code>。${MODS.safe ? "<b>現在是安全模式，沒有載入任何 mod。</b>" : ""}</p>
    ${MODS.admin ? `<div class="ext-acts"><label class="btn sm primary">安裝 .zip<input type="file" accept=".zip,application/zip" data-mod-zip hidden></label><label class="toggle"><input type="checkbox" id="mod-replace"><span>取代同名的</span></label><span class="muted small">壓縮檔裡要有 mod.json，加上 mod.js 或 mod.css</span></div>` : ""}
    ${rows || `<div class="ext-empty"><b>還沒有 mod</b><p class="muted small">${MODS.admin ? "裝一個 .zip（說明見 README 的「Mod」一節）。" : "請管理員安裝。"}</p></div>`}`;
}

// ── 輸入框下面的「技能」選單 ──
function renderSkillChip() {
  const n = convSkills(S.cur).length;
  $("#skill-chip span").textContent = n ? `技能 · ${n}` : "技能";
  $("#skill-chip").classList.toggle("on", n > 0);
}
$("#skill-chip").addEventListener("click", e => {
  e.stopPropagation();
  const pop = $("#skill-pop"), r = e.currentTarget.getBoundingClientRect(), on = new Set(S.cur?.skills || []), list = skillsOn();
  const p = typeof partner === "function" ? partner() : null;
  pop.innerHTML = `<div class="pop-head">技能 <span class="muted small">勾起來的每次都會照著做；沒勾的，會用工具的模型自己判斷</span></div>` +
    (p ? `<p class="hub-warn" style="margin:2px 8px 6px">勾起來的技能內容也會傳給 ${esc(p.name)}（雲端）。</p>` : "") +
    (list.length ? list.map(s => `<label class="toggle sk-item"><input type="checkbox" data-sk-conv="${esc(s.id)}" ${on.has(s.id) ? "checked" : ""}><span><b>${esc(s.name)}</b><small class="muted">${esc(s.description.slice(0, 70))}</small></span></label>`).join("")
      : `<div class="muted small" style="padding:8px">還沒有技能</div>`) +
    `<button class="btn sm" data-ext-open>管理技能、知識庫、Mod…</button>`;
  pop.hidden = !pop.hidden;
  pop.style.left = Math.max(8, Math.min(r.left, innerWidth - 370)) + "px"; pop.style.top = Math.max(8, r.top - 8) + "px"; pop.style.transform = "translateY(-100%)";
});
$("#skill-pop").addEventListener("change", e => { if (e.target.dataset.skConv) toggleConvSkill(e.target.dataset.skConv); });
$("#skill-pop").addEventListener("click", e => { if (e.target.closest("[data-ext-open]")) openExt("skills"); });
document.addEventListener("click", e => { if (!e.target.closest("#skill-pop, #skill-chip")) $("#skill-pop").hidden = true; });

// 切對話時更新「技能」的數字
const _renderCurSkills = renderCur;
renderCur = function () { _renderCurSkills(); renderSkillChip(); };
SLASH.push({ k: "/技能", d: "管理技能與 Mod", run: () => openExt("skills") });
SLASH.push({ k: "/知識庫", d: "管理知識庫文件（Kiki 回答時會自己查）", run: () => openExt("kb") });
