"""群組聊天室的交接檔和技能：跟個人對話的 studio/handoff.js、skills.js 同一套做法，只是群組的內容在伺服器上組。

交接檔：群組對話變長時，把比較舊的訊息整理成一份交接檔（room["handoff"] = {text, upto, at}，upto 是整理到第幾號訊息），
之後給模型的是「交接檔＋之後的原文」，不是只剩最近 40 則、前面的直接丟掉。用同一個模型整理，太長就分段滾進去。
技能：會用工具的本機模型拿到「共用技能」清單和 read_skill／read_skill_file 工具，自己決定要不要讀。
群組裡有很多人，所以只給共用技能，不給某個人自己的技能（不然會被群組裡其他人看到）。
"""
import json
import time

import rooms as R

TRIGGER_CHARS = 9000      # 要給模型的對話超過這麼多字（中文大約 1 字 1 token）就整理
KEEP_CHARS = 3500         # 最近的對話保留原文的份量
MIN_OLD = 6               # 舊的部分至少這麼多則才整理
CHUNK_CHARS = 14000       # 一次拿多少字的舊對話去整理
OUT_TOKENS = 3000
SKILL_TEXT_MAX = 24000
ROUNDS = 4                # 一則回答最多讀幾輪技能
HO_SYS = "你負責寫「交接檔」：把一段群組對話整理成重點，讓接手的 AI 不看原始對話也能無縫接著做。只輸出交接檔本身，不要開場白、不要解釋。用繁體中文（台灣用語）。"
TOOLS = [
    {"type": "function", "function": {"name": "read_skill", "description": "讀一個技能的完整說明（SKILL.md）。問題跟技能清單裡某個技能相關時，先讀它再照著做。",
                                      "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "技能名稱"}}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "read_skill_file", "description": "讀技能附的參考檔（SKILL.md 裡提到的檔案路徑）。",
                                      "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "path": {"type": "string"}}, "required": ["name", "path"]}}},
]


def _line(m):
    who = ("Kiki" if m["user"] == "kiki" else m["user"]) if m["role"] == "assistant" else m["user"]
    return "%s：%s" % (who, m.get("content") or "")


def _prompt(prev, transcript):
    head = ("【目前的交接檔（更早的對話整理）】\n%s\n\n【接下來的對話】\n" % prev) if prev else "【要整理的對話】\n"
    return head + transcript + """

請寫一份%s交接檔，照下面的格式（沒有內容的段落寫「無」）：
## 目標
大家在討論、想完成什麼。
## 已確定的事
做過的決定、結論、誰答應了什麼。
## 重要細節
名字、數字、日期、檔名、網址、指令，照原樣保留。
## 成員的偏好與要求
## 還沒解決／待辦
## 最後在聊什麼
%s要具體、不寫空話，總長控制在 1500 字以內。""" % ("整合後的新" if prev else "", "舊交接檔裡仍然有效的內容要保留；被推翻或更新的改成最新的。" if prev else "")


def _ask(app, model, prev, transcript):
    payload = {"model": model, "stream": True, "think": False, "options": {"temperature": 0.3, "num_predict": OUT_TOKENS},
               "messages": [{"role": "system", "content": HO_SYS}, {"role": "user", "content": _prompt(prev, transcript)}]}
    out, reason = "", ""
    resp, gen = app.ollama.stream("/api/chat", payload, timeout=900)
    try:
        for obj in gen:
            if obj.get("error"):
                raise RuntimeError(obj["error"])
            out += (obj.get("message") or {}).get("content", "")
            if obj.get("done"):
                reason = obj.get("done_reason") or ""
    finally:
        resp.close()
    if "</think>" in out:
        out = out.split("</think>", 1)[1]
    out = out.strip()
    if reason == "length" or len(out) < 40:
        raise RuntimeError("交接檔沒寫完")
    return out[:12000]


def context(app, rid, model, notice=None):
    """回傳 (room, 給模型的對話行, 交接檔文字)。太長就先整理（notice() 讓群組先看到「整理中」）。整理失敗就照舊只給最近的。"""
    room = app.rooms.raw(rid)
    if not room:
        return None, [], ""
    msgs = [m for m in room["messages"] if m["role"] != "system" and not (m["role"] == "assistant" and not m.get("done"))]
    ho = room.get("handoff") if isinstance(room.get("handoff"), dict) else None
    upto = ho["upto"] if ho else 0
    rest = [m for m in msgs if m["seq"] > upto]
    if sum(len(_line(m)) for m in rest) > TRIGGER_CHARS:
        keep, size = [], 0
        for m in reversed(rest):
            if size + len(_line(m)) > KEEP_CHARS and keep:
                break
            keep.insert(0, m)
            size += len(_line(m))
        old = rest[:len(rest) - len(keep)]
        if len(old) >= MIN_OLD:
            if notice:
                notice()
            try:
                text, i = (ho or {}).get("text", ""), 0
                while i < len(old):
                    part, n = [], 0
                    while i < len(old) and (not part or n + len(_line(old[i])) <= CHUNK_CHARS):
                        part.append(_line(old[i])[:CHUNK_CHARS])
                        n += len(part[-1])
                        i += 1
                    text = _ask(app, model, text, "\n".join(part))
                ho = {"text": text, "upto": old[-1]["seq"], "at": int(time.time())}
                app.rooms.set_handoff(rid, ho)
                rest = keep
            except Exception:       # 整理不成功：這次照舊只給最近的對話
                rest = rest[-R.CONTEXT_MSGS:]
    return room, [_line(m) for m in rest[-R.CONTEXT_MSGS * 3:]], (ho or {}).get("text", "")


def system_text(app, model, handoff_text):
    sys = R.SYSTEM
    if handoff_text:
        sys += "\n\n這個群組聊比較久了，前面的對話已經整理成下面這份交接檔（原始訊息你看不到了），把它當成你記得的前情：\n\n" + handoff_text
    tools = None
    if can_use_tools(app, model):
        listed = app.skills.list(None)
        if listed:
            sys += "\n\n你有這些技能可以用。問題跟某個技能相關時，先呼叫 read_skill 讀完整說明再照著做；不相關就不要讀：\n" + \
                "\n".join("- %s：%s" % (s["name"], s["description"]) for s in listed)
            tools = TOOLS
    return sys, tools


_caps = {}


def can_use_tools(app, model):
    if model not in _caps:
        try:
            _caps[model] = "tools" in (app.ollama.show(model).get("capabilities") or [])
        except Exception:
            return False
    return _caps[model]


def run_tool(app, call):
    """回傳 (標籤, 給模型的文字)。只讀共用技能。"""
    fn = (call or {}).get("function") or {}
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    try:
        s = app.skills.find(None, args.get("name"))
        if fn.get("name") == "read_skill":
            extra = ("\n\n（附的參考檔，用 read_skill_file 讀：%s）" % "、".join(s["files"])) if s["files"] else ""
            return "讀了技能 %s" % s["name"], ("# 技能：%s\n\n%s" % (s["name"], s["body"]))[:SKILL_TEXT_MAX] + extra
        if fn.get("name") == "read_skill_file":
            text = app.skills.read_file(None, s["id"], args.get("path"))
            return "讀了 %s／%s" % (s["name"], args.get("path")), text[:SKILL_TEXT_MAX]
        return "", "沒有這個工具：%s" % fn.get("name")
    except Exception as e:
        return "", "讀不到：%s" % e
