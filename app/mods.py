"""Mod：改 Kiki 介面或行為的擴充（主題、斜線指令、側欄面板、送出前／回答後的處理）。

    data_dir/mods/<名稱>/mod.json   {"name", "description", "version", "author"}
    data_dir/mods/<名稱>/mod.js     在 Kiki 頁面裡執行，用 window.kiki 提供的介面（見 web/studio/mods.js）
    data_dir/mods/<名稱>/mod.css    樣式（主題）
    data_dir/mods/_prefs/<帳號>.json 誰關掉了哪些 mod

mod 是在網頁裡跑的程式，壞的 mod 讀得到使用者的登入狀態：只有管理員能裝、刪；每個人可以自己關掉。
mod.js／mod.css 由 /mods/<名稱>/<檔名> 提供（<script> 帶不了登入標頭，而且這兩個檔不是機密），只會給這兩個檔。
網址加 ?safe=1 可以整個不載入 mod（裝到壞的 mod、頁面打不開時用）。
"""
import io
import json
import os
import re
import shutil
import threading
import zipfile

from users import safe_write

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,19}$")
FILES = {"mod.json": 16 * 1024, "mod.js": 512 * 1024, "mod.css": 256 * 1024, "README.md": 64 * 1024}
SERVE = {"mod.js": "text/javascript; charset=utf-8", "mod.css": "text/css; charset=utf-8"}
MAX_MODS = 50
WIN_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}


def name_ok(name):
    """小寫英數和 -，而且不是 Windows 的裝置名稱（nul、con…，當資料夾名稱會出錯）。"""
    return bool(NAME_RE.match(name or "")) and name not in WIN_RESERVED


class ModError(ValueError):
    pass


def check_manifest(text):
    try:
        m = json.loads(text)
    except ValueError:
        raise ModError("mod.json 不是正確的 JSON")
    if not isinstance(m, dict):
        raise ModError("mod.json 要是物件")
    name = str(m.get("name") or "").strip()
    if not name_ok(name):
        raise ModError("mod 名稱只能用小寫英數和 -，最多 40 字")
    return {"name": name, "description": str(m.get("description") or "")[:300], "version": str(m.get("version") or "")[:20],
            "author": str(m.get("author") or "")[:60]}


class ModStore:
    def __init__(self, data_dir):
        self.root = os.path.join(data_dir, "mods")
        self.lock = threading.Lock()

    def _prefs_path(self, user):
        if not USER_RE.match(user or ""):
            raise ModError("帳號名稱不對")
        return os.path.join(self.root, "_prefs", user + ".json")

    def _off(self, user):
        try:
            with open(self._prefs_path(user), encoding="utf-8") as f:
                return set(json.load(f).get("off") or [])
        except (OSError, ValueError, ModError):
            return set()

    def _read(self, name):
        d = os.path.join(self.root, name)
        try:
            with open(os.path.join(d, "mod.json"), encoding="utf-8") as f:
                m = check_manifest(f.read(FILES["mod.json"] + 1))
        except (OSError, ModError, UnicodeDecodeError):
            return None
        if m["name"] != name:
            return None
        m["js"] = os.path.isfile(os.path.join(d, "mod.js"))
        m["css"] = os.path.isfile(os.path.join(d, "mod.css"))
        return m

    def list(self, user):
        off, out = self._off(user), []
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            return out
        for name in names:
            if NAME_RE.match(name):
                m = self._read(name)
                if m:
                    out.append(dict(m, on=name not in off))
        return out

    def file(self, name, fname):
        """給 /mods/<名稱>/<檔名> 用：只給 mod.js、mod.css。回 (內容, Content-Type) 或 None。"""
        if not name_ok(name) or fname not in SERVE or not self._read(name):
            return None
        try:
            with open(os.path.join(self.root, name, fname), "rb") as f:
                return f.read(FILES[fname]), SERVE[fname]
        except OSError:
            return None

    def install_zip(self, data, replace=False):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError):
            raise ModError("不是 zip 壓縮檔")
        entries = {i.filename.replace("\\", "/"): i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")}
        tops = {k.split("/")[0] for k in entries}
        prefix = "" if "mod.json" in entries else (next(iter(tops)) + "/" if len(tops) == 1 else None)
        if prefix is None or prefix + "mod.json" not in entries:
            raise ModError("壓縮檔裡找不到 mod.json（要在最上層，或在唯一的資料夾裡）")
        files = {}
        for fname, limit in FILES.items():
            i = entries.get(prefix + fname)
            if not i:
                continue
            if i.file_size > limit:
                raise ModError("%s 太大" % fname)
            try:
                files[fname] = z.read(i).decode("utf-8")
            except UnicodeDecodeError:
                raise ModError("%s 要是 UTF-8 文字" % fname)
        m = check_manifest(files["mod.json"])
        if "mod.js" not in files and "mod.css" not in files:
            raise ModError("至少要有 mod.js 或 mod.css")
        return self._write(m["name"], files, replace)

    def _write(self, name, files, replace):
        dst = os.path.join(self.root, name)
        with self.lock:
            if os.path.isdir(dst) and not replace:
                raise ModError("已經有叫「%s」的 mod 了；要覆蓋請勾「取代同名的」" % name)
            if not os.path.isdir(dst) and len(self.list("_")) >= MAX_MODS:
                raise ModError("mod 數量到上限了")
            tmp = dst + ".installing"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                os.makedirs(tmp)
                for fname, text in files.items():
                    with open(os.path.join(tmp, fname), "w", encoding="utf-8", newline="\n") as f:
                        f.write(text)
            except OSError as e:
                shutil.rmtree(tmp, ignore_errors=True)
                raise ModError("寫不進去：%s" % (e.strerror or e))
            shutil.rmtree(dst, ignore_errors=True)
            os.replace(tmp, dst)
        return self._read(name)

    def delete(self, name):
        if not name_ok(name) or not os.path.isdir(os.path.join(self.root, name)):
            raise ModError("沒有這個 mod")
        with self.lock:
            shutil.rmtree(os.path.join(self.root, name))
        return True

    def set_on(self, user, name, on):
        known = {m["name"] for m in self.list(user)}
        if name not in known:
            raise ModError("沒有這個 mod")
        with self.lock:
            off = self._off(user) & known      # 已經移除的 mod 順便清掉
            (off.discard if on else off.add)(name)
            p = self._prefs_path(user)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            safe_write(p, json.dumps({"off": sorted(off)}, ensure_ascii=False))
        return on
