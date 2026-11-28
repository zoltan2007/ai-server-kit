"use strict";
// 技能（app/skills.py）：一包說明＋參考資料，AI 需要時才讀。格式跟 Claude 的 SKILL.md 相容。
//   自動：會用工具的本機模型（capabilities 有 tools）拿到技能清單和 read_skill／read_skill_file 兩個工具，自己決定要不要讀。
//   手動：/技能名 或輸入框下的「技能」把技能開在這個對話（conv.skills），每次都附完整說明；不會用工具的模型和雲端夥伴靠這個。
// 技能只有文字：附的程式檔只是參考資料，主機不執行任何東西。接在 partner.js 後面載入。

const SK = { list: [], admin: false, body: {}, loaded: false };
const SKILL_ROUNDS = 4;          // 一則回答裡最多讀幾輪技能
const SKILL_TEXT_MAX = 24000;    // 一次給模型的技能內容上限（字），太長就截掉

async function loadSkills() {
  try { const r = await api("/api/skills"); SK.list = r.skills || []; SK.admin = !!r.admin; }
  catch { SK.list = []; }
  SK.loaded = true; SK.body = {};
  registerSkillSlash();
  if (typeof renderSkillChip === "function") renderSkillChip();
}
const skillsOn = () => SK.list.filter(s => s.on);
const skillById = id => SK.list.find(s => s.id === id);
// 這個對話開著、而且使用者沒關掉的技能
function convSkills(conv) { return (conv?.skills || []).map(skillById).filter(s => s && s.on); }
function canUseTools(model) { return !String(model || "").startsWith("ext:") && (S.caps[model]?.capabilities || []).includes("tools"); }

// 開著的技能先把內文抓下來（contextFor 是同步的，要先備好）
async function ensureSkillBodies(conv) {
  for (const s of convSkills(conv)) {
    if (SK.body[s.id] != null) continue;
    try { SK.body[s.id] = (await api("/api/skills/get?id=" + encodeURIComponent(s.id))).body || ""; } catch { SK.body[s.id] = ""; }
  }
}
function clip(t) { return t.length > SKILL_TEXT_MAX ? t.slice(0, SKILL_TEXT_MAX) + "\n…（技能內容太長，後面省略）" : t; }

// 給本機 Kiki 的 system 文字
function skillSystem(conv, model) {
  const out = [], active = convSkills(conv);
  if (active.length) out.push("使用者在這個對話開啟了下面的技能，回答時照著做：\n\n" +
    active.map(s => `## 技能：${s.name}\n${clip(SK.body[s.id] || s.description)}`).join("\n\n"));
  const rest = skillsOn().filter(s => !active.includes(s));
  if (rest.length && canUseTools(model)) out.push("你還有這些技能可以用。使用者的問題跟某個技能相關時，先呼叫 read_skill 讀完整說明再照著做；不相關就不要讀：\n" +
    rest.map(s => `- ${s.name}：${s.description}`).join("\n"));
  return out.join("\n\n");
}
// 給雲端夥伴：只拿得到開在對話上的技能，放在第一則使用者訊息前面（它們的 system 會被伺服器拿掉）
function skillPrefixForPartner(conv) {
  const active = convSkills(conv);
  return active.length ? "（使用者在這個對話開啟的技能，回答時照著做）\n\n" + active.map(s => `## 技能：${s.name}\n${clip(SK.body[s.id] || s.description)}`).join("\n\n") + "\n\n---\n\n" : "";
}

// ── 工具：會用工具的模型自己讀技能 ──
const SKILL_TOOLS = [
  { type: "function", function: { name: "read_skill", description: "讀一個技能的完整說明（SKILL.md）。使用者的問題跟技能清單裡某個技能相關時，先讀它再照著做。",
    parameters: { type: "object", properties: { name: { type: "string", description: "技能名稱（清單上的名字）" } }, required: ["name"] } } },
  { type: "function", function: { name: "read_skill_file", description: "讀技能附的參考檔（SKILL.md 裡提到的檔案路徑）。",
    parameters: { type: "object", properties: { name: { type: "string", description: "技能名稱" }, path: { type: "string", description: "檔案路徑，例如 reference/api.md" } }, required: ["name", "path"] } } },
];
function toolArgs(a) { if (typeof a === "string") { try { return JSON.parse(a) || {}; } catch { return {}; } } return a || {}; }
async function runSkillTool(call) {
  const fn = call?.function || {}, a = toolArgs(fn.arguments);
  try {
    const s = await api("/api/skills/find?name=" + encodeURIComponent(String(a.name || "")));
    if (fn.name === "read_skill") {
      return { label: `讀了技能 ${s.name}`, text: clip(`# 技能：${s.name}\n\n${s.body}`) + (s.files.length ? `\n\n（附的參考檔，用 read_skill_file 讀：${s.files.join("、")}）` : "") };
    }
    if (fn.name === "read_skill_file") {
      const r = await api(`/api/skills/file?id=${encodeURIComponent(s.id)}&path=${encodeURIComponent(String(a.path || ""))}`);
      return { label: `讀了 ${s.name}／${a.path}`, text: clip(r.text) };
    }
    return { label: "", text: `沒有這個工具：${fn.name}` };
  } catch (err) { return { label: "", text: "讀不到：" + err.message }; }
}

// ── /技能名：開或關在這個對話 ──
function toggleConvSkill(id) {
  const c = S.cur, s = skillById(id);
  if (!c || !s) return;
  const on = !(c.skills || []).includes(id);
  c.skills = on ? [...(c.skills || []), id] : (c.skills || []).filter(x => x !== id);
  queueSave(0);
  if (typeof renderSkillChip === "function") renderSkillChip();
  toast(on ? `「${s.name}」開在這個對話了，之後每次回答都會照著做` : `「${s.name}」從這個對話關掉了`);
}
const SKILL_SLASH_MARK = "skill:";
function registerSkillSlash() {
  for (let i = SLASH.length - 1; i >= 0; i--) if (SLASH[i].src === SKILL_SLASH_MARK) SLASH.splice(i, 1);
  const taken = new Set(SLASH.map(x => x.k));
  for (const s of skillsOn()) {
    const k = "/" + s.name;
    if (taken.has(k)) continue;
    taken.add(k);
    SLASH.push({ k, d: "技能：" + s.description.slice(0, 60), src: SKILL_SLASH_MARK, run: () => toggleConvSkill(s.id) });
  }
}
