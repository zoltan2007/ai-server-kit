"use strict";
// Mod（app/mods.py）：管理員裝、每個人可以自己關。每個 mod 的 mod.js 在這個頁面裡跑，用 window.kiki 這組介面：
//   kiki.on(事件, fn)        都是同步呼叫：
//     beforeSend({text, conv})   回字串＝把要送的話換成這段；回 false＝不送
//     context({who, conv})       回字串＝加進給本機 Kiki 的說明（雲端夥伴收不到）
//     afterReply({message, conv}) 回字串＝把這則回答換成這段
//     render({el, message})      回答畫好之後，可以在 el 上加東西
//     open({conv})               切到某個對話（或開新對話）之後
//   kiki.slash({k: "/名稱", d: "說明", run})   加一個斜線指令
//   kiki.panel({id, title, render(el)})       右欄加一個分頁，打開時呼叫 render
//   kiki.toast(訊息)、kiki.cur()（目前對話的副本）、kiki.insert(文字)、kiki.send(文字)、kiki.api(路徑, 選項)
//   mod.css 直接套用（例如改 :root 的顏色變數就是一個主題）。
// 網址加 ?safe=1 整個不載入 mod（裝到壞的 mod、頁面打不開時用）。某個 mod 的處理出錯只會略過它，不會讓頁面壞掉。

const KH = {};
const MODS = { list: [], admin: false, safe: new URLSearchParams(location.search).has("safe"), loaded: new Set(), panels: {} };

function kikiHook(name, arg) {
  const out = [];
  for (const h of KH[name] || []) {
    try { const r = h.fn(arg); if (r !== undefined) out.push(r); }
    catch (err) { console.error(`mod「${h.mod}」的 ${name} 出錯，已略過`, err); }
  }
  return out;
}
const modName = () => document.currentScript?.dataset.mod || "?";

window.kiki = Object.freeze({
  version: 1,
  on(name, fn) {
    if (!["beforeSend", "context", "afterReply", "render", "open"].includes(name) || typeof fn !== "function") throw new Error("kiki.on：不認得的事件 " + name);
    (KH[name] = KH[name] || []).push({ fn, mod: modName() });
  },
  slash({ k, d, run }) {
    if (!/^\/\S{1,30}$/.test(k || "") || typeof run !== "function") throw new Error("kiki.slash：k 要是 /名稱，run 要是函式");
    if (SLASH.some(x => x.k === k)) return false;
    SLASH.push({ k, d: String(d || "（mod）").slice(0, 80), src: "mod", run: () => { try { run(); } catch (err) { toast("mod 指令出錯：" + err.message, true); } } });
    return true;
  },
  panel({ id, title, render }) {
    if (!/^[a-z0-9-]{1,30}$/.test(id || "") || typeof render !== "function") throw new Error("kiki.panel：id 只能用小寫英數和 -");
    const rt = "mod-" + id;
    if (MODS.panels[rt]) return false;
    const b = document.createElement("button");
    b.dataset.rt = rt; b.textContent = String(title || id).slice(0, 8);
    $(".rtabs").appendChild(b);
    const pane = document.createElement("div");
    pane.className = "right-body rpane"; pane.dataset.rt = rt; pane.hidden = true;
    $(".rtabs").parentElement.appendChild(pane);
    MODS.panels[rt] = { render, el: pane, mod: modName() };
    return true;
  },
  toast: (msg, bad) => toast(String(msg).slice(0, 200), !!bad),
  cur: () => (S.cur ? JSON.parse(JSON.stringify({ id: S.cur.id, title: S.cur.title, model: S.cur.model, messages: S.cur.messages })) : null),
  insert(text) { const ta = $("#input"); ta.setRangeText(String(text), ta.selectionStart, ta.selectionEnd, "end"); autosize(ta); ta.focus(); },
  send(text) { const ta = $("#input"); ta.value = String(text); autosize(ta); $("#composer").requestSubmit(); },
  api: (path, opt) => api(path, opt),
});

// 右欄：mod 的分頁打開時才畫
const _showRTabMods = showRTab;
showRTab = function (name) {
  _showRTabMods(name);
  const p = MODS.panels[name];
  if (p) { try { p.render(p.el); } catch (err) { p.el.textContent = `mod「${p.mod}」的面板出錯：${err.message}`; } }
};
// 切換對話之後
const _renderCurMods = renderCur;
renderCur = function () { _renderCurMods(); kikiHook("open", { conv: S.cur }); };

async function loadMods() {
  try { const r = await api("/api/mods"); MODS.list = r.mods || []; MODS.admin = !!r.admin; }
  catch { MODS.list = []; }
  if (MODS.safe) { if (MODS.list.some(m => m.on)) toast("安全模式：這次沒有載入任何 mod（網址拿掉 ?safe=1 就會恢復）"); return; }
  for (const m of MODS.list) {
    if (!m.on || MODS.loaded.has(m.name)) continue;
    MODS.loaded.add(m.name);
    const v = encodeURIComponent(m.version || "0");
    if (m.css) { const l = document.createElement("link"); l.rel = "stylesheet"; l.href = `/mods/${m.name}/mod.css?v=${v}`; l.dataset.mod = m.name; document.head.appendChild(l); }
    if (m.js) {
      const s = document.createElement("script"); s.src = `/mods/${m.name}/mod.js?v=${v}`; s.dataset.mod = m.name;
      s.onerror = () => toast(`mod「${m.name}」載入失敗`, true);
      document.body.appendChild(s);
    }
  }
}
