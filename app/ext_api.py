"""技能與 mod 的 API（skills.py、mods.py）。

技能：每個帳號都能看、開關、寫自己的；共用的只有管理員能新增／改／刪（在這裡檢查）。
mod：每個帳號都能看清單、開關；安裝、刪除只有管理員（/api/mods/install、/api/mods/delete 不在 USER_OK）。
壓縮檔用 JSON 帶 base64（{"zip": "..."}），大小上限在 guard.BODY_MAX。
"""
import base64
import binascii

from mods import ModError
from skills import SkillError

MAX_ZIP = 4 * 1024 * 1024


def _admin(h):
    return h.user.get("role") == "admin"


def _zip(b):
    try:
        data = base64.b64decode(str(b.get("zip") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise SkillError("壓縮檔內容不對")
    if not data or len(data) > MAX_ZIP:
        raise SkillError("壓縮檔是空的或太大（最多 4 MB）")
    return data


def _run(h, fn):
    try:
        return h.json(fn())
    except (SkillError, ModError) as e:
        return h.err(str(e))
    except OSError as e:          # 磁碟滿、檔名在這個系統上不能用…：回清楚的錯誤，不回 500
        return h.err("存檔失敗：%s" % (e.strerror or e))


# ── 技能 ──
def skills_list(h, q):
    _run(h, lambda: {"skills": h.app.skills.list(h.user["name"]), "admin": _admin(h)})


def skills_get(h, q):
    _run(h, lambda: h.app.skills.get(h.user["name"], q.get("id")))


def skills_find(h, q):
    """AI 用名稱叫技能（read_skill 工具）。"""
    _run(h, lambda: h.app.skills.find(h.user["name"], q.get("name")))


def skills_file(h, q):
    _run(h, lambda: {"text": h.app.skills.read_file(h.user["name"], q.get("id"), q.get("path"))})


def skills_save(h, b):
    _run(h, lambda: h.app.skills.save(h.user["name"], str(b.get("scope") or "me"), b.get("content"), _admin(h), b.get("old")))


def skills_import(h, b):
    _run(h, lambda: h.app.skills.import_zip(h.user["name"], str(b.get("scope") or "me"), _zip(b), _admin(h), bool(b.get("replace"))))


def skills_delete(h, b):
    _run(h, lambda: {"ok": h.app.skills.delete(h.user["name"], b.get("id"), _admin(h))})


def skills_toggle(h, b):
    _run(h, lambda: {"on": h.app.skills.set_on(h.user["name"], str(b.get("id") or ""), bool(b.get("on")))})


# ── mod ──
def mods_list(h, q):
    _run(h, lambda: {"mods": h.app.mods.list(h.user["name"]), "admin": _admin(h)})


def mods_toggle(h, b):
    _run(h, lambda: {"on": h.app.mods.set_on(h.user["name"], str(b.get("name") or ""), bool(b.get("on")))})


def mods_install(h, b):
    _run(h, lambda: h.app.mods.install_zip(_zip(b), bool(b.get("replace"))))


def mods_delete(h, b):
    _run(h, lambda: {"ok": h.app.mods.delete(str(b.get("name") or ""))})


def serve_mod_file(h, path):
    """GET /mods/<名稱>/mod.js|mod.css，不用登入（<script> 帶不了登入標頭；這兩個檔不是機密）。"""
    parts = path.strip("/").split("/")
    got = h.app.mods.file(parts[1], parts[2]) if len(parts) == 3 else None
    if not got:
        return h.err("找不到", 404)
    data, ctype = got
    h._headers(200, ctype, len(data))
    h.wfile.write(data)


GET = {"/api/skills": skills_list, "/api/skills/get": skills_get, "/api/skills/find": skills_find,
       "/api/skills/file": skills_file, "/api/mods": mods_list}
POST = {"/api/skills/save": skills_save, "/api/skills/import": skills_import, "/api/skills/delete": skills_delete,
        "/api/skills/toggle": skills_toggle, "/api/mods/toggle": mods_toggle,
        "/api/mods/install": mods_install, "/api/mods/delete": mods_delete}
USER_OK = {"/api/skills", "/api/skills/get", "/api/skills/find", "/api/skills/file", "/api/skills/save", "/api/skills/import",
           "/api/skills/delete", "/api/skills/toggle", "/api/mods", "/api/mods/toggle"}
