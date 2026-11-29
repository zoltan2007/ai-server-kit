"""群組 API：建群、邀人、發言、輪詢新訊息；訊息裡 @Kiki 就在背景叫模型回。函式都收 (handler, body_or_query)。"""
import threading
import time

import ai_api
import room_ext
import rooms as R
from ollama_api import NAME_RE

PATHS = {"/api/rooms", "/api/rooms/get", "/api/rooms/people", "/api/rooms/create", "/api/rooms/invite",
         "/api/rooms/remove", "/api/rooms/rename", "/api/rooms/post"}


def room_list(h, q):
    h.json({"rooms": h.app.rooms.list_for(h.user["name"])})


def room_get(h, q):
    try:
        since = int(q.get("since", 0) or 0)
    except ValueError:
        since = 0
    rid = q.get("id", "")
    if not R.ID_RE.match(rid):
        return h.err("群組編號不對")
    room = h.app.rooms.get(rid, h.user["name"], since)
    return h.json(room) if room else h.err("沒有這個群組", 404)


def people(h, q):
    """可以邀請的人：所有可用的帳號名稱（不含自己）。"""
    names = [u["name"] for u in h.app.users.list() if u["status"] == "active" and u["name"] != h.user["name"]]
    h.json({"people": names})


def create(h, b):
    model = str(b.get("model", ""))
    if not model:
        try:
            installed = [m["name"] for m in h.app.ollama.get("/api/tags").get("models", [])]
            model = installed[0] if installed else ""
        except Exception:
            model = ""
    if model and not ai_api.ext_model(model) and not NAME_RE.match(model):
        return h.err("模型名稱不對")
    _call(h, h.app.rooms.create, h.user["name"], b.get("title", ""), model)


def _call(h, fn, *args):
    try:
        h.json(fn(*args) or {"ok": True})
    except ValueError as e:
        h.err(str(e))


def invite(h, b):
    name = str(b.get("user", "")).strip().lower()
    u = h.app.users.public(name)
    if not u or u["status"] != "active":
        return h.err("沒有這個帳號，或帳號還不能用")
    _call(h, h.app.rooms.invite, str(b.get("id", "")), h.user["name"], name)


def remove(h, b):
    _call(h, h.app.rooms.remove, str(b.get("id", "")), h.user["name"], str(b.get("user", "")).strip().lower() or h.user["name"])


def rename(h, b):
    _call(h, h.app.rooms.rename, str(b.get("id", "")), h.user["name"], str(b.get("title", "")).strip())


def post(h, b):
    rid = str(b.get("id", ""))
    try:
        msg = h.app.rooms.post(rid, h.user["name"], b.get("content", ""))
    except ValueError as e:
        return h.err(str(e))
    over = None if h.user.get("master") else h.app.usage.over_quota(h.user["name"], (h.app.users.public(h.user["name"]) or {}).get("quota"))
    if over:
        msg["quota_note"] = over      # 發言照樣送出，但 AI 不回
    if R.mentioned(msg["content"]) and not over:
        threading.Thread(target=reply, args=(h.app, rid, h.user["name"]), daemon=True).start()
    room = h.app.rooms.get(rid, h.user["name"], 10 ** 9) or {}
    for handle in (R.handles(msg["content"]) & set(room.get("bots", {})) if not over else set()):
        bot = room["bots"][handle]
        # 4. 外部 AI 花的是接它進來那個人的錢：只有本人 @ 它，或本人允許全群用，才回
        if bot.get("owner") != h.user["name"] and not bot.get("shared"):
            continue
        threading.Thread(target=reply_bot, args=(h.app, rid, handle, bot, h.user["name"]), daemon=True).start()
    h.json(msg)


def set_bot(h, b):
    """群主把自己在「我的 AI」設好的服務接進群組，別人 @ 它的代號就會回。"""
    prov = str(b.get("provider", ""))
    if prov not in ai_api.P.PROVIDERS:
        return h.err("不支援的服務")
    key, model = ai_api.key_for(h.app, h.user["name"], prov)
    if not key:
        return h.err("你還沒設定這家的金鑰")
    handle = ai_api.P.PROVIDERS[prov]["handle"]
    _call(h, h.app.rooms.set_bot, str(b.get("id", "")), h.user["name"], handle,
          {"provider": prov, "model": model, "owner": h.user["name"], "name": ai_api.P.PROVIDERS[prov]["name"], "shared": bool(b.get("shared"))})


def remove_bot(h, b):
    _call(h, h.app.rooms.set_bot, str(b.get("id", "")), h.user["name"], str(b.get("handle", "")), None)


def reply_bot(app, rid, handle, bot, by):
    """外部 AI 回話：只給它群組的對話文字（providers 會擋掉其他東西），用接它進來那個人的金鑰。"""
    owner = app.users.public(bot["owner"])
    if not owner or owner["status"] != "active" or app.usage.over_quota(bot["owner"], owner.get("quota")) or not app.guard.chat_start(by):
        return   # 停用、或金鑰主人超過用量上限，就不花他的錢
    try:
        _reply_bot(app, rid, handle, bot)
    finally:
        app.guard.chat_end(by)


def _reply_bot(app, rid, handle, bot):
    room, lines = app.rooms.context(rid)
    if not room:
        return
    seq = app.rooms.start_reply(rid, handle)
    if not seq:
        return
    key, model = ai_api.key_for(app, bot["owner"], bot["provider"])
    system = R.SYSTEM.replace("你是 Kiki", "你是 %s（代號 @%s）" % (bot.get("name", handle), handle)).replace("你自己的發言標為「Kiki」", "你自己的發言標為「%s」" % handle)
    text, last_write = "", 0.0
    ho = room.get("handoff") if isinstance(room.get("handoff"), dict) else None
    if ho and ho.get("text"):     # 群組的交接檔（room_ext.py）也給雲端 AI，才知道前情
        lines = ["（前面的對話整理：）\n" + ho["text"], "（之後的對話：）"] + lines
    try:
        for chunk in ai_api.P.stream(bot["provider"], key, model, [{"role": "user", "content": "\n".join(lines) + "\n%s：" % handle}], system):
            if isinstance(chunk, tuple):
                app.usage.add(bot["owner"], "ext:%s:%s" % (bot["provider"], model), chunk[1]["prompt"], chunk[1]["completion"], kind="room", provider=bot["provider"])
            else:
                text += chunk
                if time.time() - last_write > 0.5:      # 每半秒寫一次檔就夠了，不要每個字都重寫整個群組
                    app.rooms.update_reply(rid, seq, text)
                    last_write = time.time()
        app.rooms.update_reply(rid, seq, text.strip(), done=True)
    except Exception as e:
        app.rooms.update_reply(rid, seq, text.strip(), done=True, error=str(e))


def reply(app, rid, by):
    """背景叫模型回一則，邊生成邊寫回群組檔，大家輪詢就看得到字慢慢出來。token 算在 @ 的那個人頭上。"""
    if not app.guard.chat_start(by):
        return
    try:
        _reply(app, rid, by)
    finally:
        app.guard.chat_end(by)


def _reply(app, rid, by="kiki"):
    room = app.rooms.raw(rid)
    if not room:
        return
    seq = app.rooms.start_reply(rid)
    if not seq:
        return
    model = room.get("model") or ""
    if not model:
        app.rooms.update_reply(rid, seq, "", done=True, error="這個群組還沒設定模型")
        return
    text, last_write, used = "", 0.0, []
    try:
        # 太長先整理成交接檔（room_ext.py）；會用工具的模型可以自己讀共用技能
        room, lines, ho = room_ext.context(app, rid, model, notice=lambda: app.rooms.update_reply(rid, seq, "（對話比較長，先整理前面的內容…）"))
        system, tools = room_ext.system_text(app, model, ho)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines) + "\nKiki："}]
        prompt_n = eval_n = 0
        for rnd in range(room_ext.ROUNDS + 1):
            payload = {"model": model, "stream": True, "messages": messages}
            if tools and rnd < room_ext.ROUNDS:
                payload["tools"] = tools
            start, calls = len(text), []
            resp, gen = app.ollama.stream("/api/chat", payload, timeout=900)
            try:
                for obj in gen:
                    if obj.get("error"):
                        raise RuntimeError(obj["error"])
                    msg = obj.get("message") or {}
                    text += msg.get("content", "")
                    calls += msg.get("tool_calls") or []
                    if obj.get("done"):
                        prompt_n += obj.get("prompt_eval_count") or 0
                        eval_n += obj.get("eval_count") or 0
                    if time.time() - last_write > 0.5:
                        app.rooms.update_reply(rid, seq, text, used=used)
                        last_write = time.time()
            finally:
                resp.close()
            if not calls or "tools" not in payload:
                break
            messages = messages + [{"role": "assistant", "content": text[start:], "tool_calls": calls}]
            for c in calls:
                label, result = room_ext.run_tool(app, c)
                if label:
                    used.append(label)
                messages.append({"role": "tool", "tool_name": (c.get("function") or {}).get("name", ""), "content": result})
        app.rooms.update_reply(rid, seq, text.strip(), done=True, used=used)
        app.usage.add(by, model, prompt_n, eval_n, kind="room")
    except Exception as e:  # 模型掛了也要把訊息收尾，不然前端會一直等
        app.rooms.update_reply(rid, seq, text.strip(), done=True, error=str(e), used=used)


GET = {"/api/rooms": room_list, "/api/rooms/get": room_get, "/api/rooms/people": people}
POST = {"/api/rooms/create": create, "/api/rooms/invite": invite, "/api/rooms/remove": remove,
        "/api/rooms/rename": rename, "/api/rooms/post": post, "/api/rooms/bot": set_bot, "/api/rooms/bot_remove": remove_bot}
