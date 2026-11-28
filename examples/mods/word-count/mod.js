// 範例 mod：示範 kiki.slash、kiki.panel、kiki.on("render")、kiki.on("context")。
// 打包：把這個資料夾壓成 .zip，在 Kiki「自訂 → 技能與 Mod → Mod → 安裝 .zip」。
(function () {
  "use strict";
  const count = text => (text || "").replace(/\s+/g, "").length;

  // 斜線指令：/字數
  kiki.slash({
    k: "/字數",
    d: "最後一則回答有幾個字（範例 mod）",
    run() {
      const c = kiki.cur();
      const last = c && [...c.messages].reverse().find(m => m.role === "assistant");
      kiki.toast(last ? `最後一則回答有 ${count(last.content)} 個字` : "還沒有回答");
    },
  });

  // 每則回答下面加字數
  kiki.on("render", ({ el, message }) => {
    const body = el.querySelector(".body");
    if (!body || !message.content) return;
    const tag = document.createElement("div");
    tag.className = "stats";
    tag.textContent = `${count(message.content)} 字`;
    body.appendChild(tag);
  });

  // 給 Kiki 的額外說明（只給本機的 Kiki）
  kiki.on("context", () => "回答盡量控制在 300 字以內，除非使用者要求更長。");

  // 右欄「便條」分頁：寫的東西只存在這台瀏覽器
  kiki.panel({
    id: "note",
    title: "便條",
    render(el) {
      if (el.firstChild) return;
      const ta = document.createElement("textarea");
      ta.style.cssText = "width:100%;min-height:240px";
      ta.placeholder = "隨手記（只存在這台瀏覽器）";
      try { ta.value = localStorage.getItem("mod.word-count.note") || ""; } catch (e) { /* 私密模式 */ }
      ta.addEventListener("input", () => { try { localStorage.setItem("mod.word-count.note", ta.value); } catch (e) { /* 私密模式 */ } });
      el.appendChild(ta);
    },
  });
})();
