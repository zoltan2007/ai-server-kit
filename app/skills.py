"""技能（skill）：一包說明＋參考資料，AI 需要時才讀。格式跟 Claude 的 Agent Skills 相容：
資料夾裡一個 SKILL.md（開頭 --- 之間寫 name、description），其他檔案是參考資料。

    data_dir/skills/shared/<名稱>/SKILL.md      管理員裝的，大家都能用（每個人可以自己關掉）
    data_dir/skills/users/<帳號>/<名稱>/SKILL.md  每個帳號自己寫的
    data_dir/skills/_prefs/<帳號>.json            誰關掉了哪些共用技能

技能只有文字：附的程式檔只當參考資料讓 AI 讀，主機上不會執行任何東西。
"""
import io
import json
import os
import re
import shutil
import threading
import zipfile

from users import safe_write

NAME_RE = re.compile(r"^[a-z0-9一-鿿][a-z0-9一-鿿_-]{0,63}$")
USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,19}$")
PART_RE = re.compile(r"^[A-Za-z0-9一-鿿][A-Za-z0-9一-鿿 ._()-]{0,100}$")
TEXT_EXT = {".md", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml", ".toml", ".ini", ".xml", ".html", ".css",
            ".py", ".js", ".ts", ".sh", ".ps1", ".sql", ".r", ".tex", ".rst", ".log"}
MAX_SKILL_MD = 64 * 1024          # SKILL.md 本身
MAX_FILE = 256 * 1024             # 每個參考檔
MAX_TOTAL = 2 * 1024 * 1024       # 一個技能全部加起來
MAX_FILES = 60
MAX_DEPTH = 5
MAX_PER_USER = 50
MAX_SHARED = 200
MAX_DESC = 1024
MAX_USER_BYTES = 20 * 1024 * 1024  # 一個帳號自己的技能全部加起來
MAX_OFF = 500                      # 個人開關清單最多記幾筆
WIN_RESERVED = {"con", "prn", "aux", "nul"} | {"com%d" % i for i in range(1, 10)} | {"lpt%d" % i for i in range(1, 10)}


def win_ok(part):
    """Windows 不能當檔名的：裝置名稱（nul、con… 有沒有副檔名都一樣）、結尾是點或空白。"""
    return part.split(".")[0].strip().lower() not in WIN_RESERVED and not part.endswith((".", " "))


class SkillError(ValueError):
    pass


def parse(text):
    """SKILL.md → (meta, 內文)。只認開頭的 --- 區塊裡的 `key: 值`（也支援 description: | 或 > 的多行寫法）。"""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    if not text.startswith("---\n"):
        raise SkillError("SKILL.md 開頭要有 --- 區塊，寫 name 和 description")
    end = text.find("\n---", 4)
    if end < 0:
        raise SkillError("SKILL.md 的 --- 區塊沒有結束")
    meta, key, block = {}, None, []
    for line in text[4:end].split("\n"):
        if key and (line.startswith((" ", "\t")) or not line.strip()):
            block.append(line.strip())
            continue
        if key:
            meta[key] = " ".join(x for x in block if x).strip()
            key, block = None, []
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if not m:
            continue
        k, v = m.group(1).lower(), m.group(2).strip()
        if v in ("|", ">", "|-", ">-"):
            key, block = k, []
        else:
            meta[k] = v.strip("'\"")
    if key:
        meta[key] = " ".join(x for x in block if x).strip()
    body = text[end + 4:].lstrip("-").lstrip("\n")
    return meta, body


def check_meta(meta):
    name = str(meta.get("name") or "").strip().lower()
    desc = str(meta.get("description") or "").strip()
    if not NAME_RE.match(name) or not win_ok(name):
        raise SkillError("技能名稱只能用小寫英數、中文、- 和 _，最多 64 字，不能有空白（%r）" % name[:40])
    if not desc:
        raise SkillError("要寫 description：什麼時候該用這個技能（AI 靠這段決定要不要讀）")
    if len(desc) > MAX_DESC:
        raise SkillError("description 太長（最多 %d 字）" % MAX_DESC)
    return name, desc


class SkillStore:
    def __init__(self, data_dir):
        self.root = os.path.join(data_dir, "skills")
        self.lock = threading.Lock()

    # ── 路徑 ──
    def _scope_dir(self, user, scope):
        if scope == "shared":
            return os.path.join(self.root, "shared")
        if scope == "me" and USER_RE.match(user or ""):
            return os.path.join(self.root, "users", user)
        raise SkillError("技能範圍不對")

    def _dir(self, user, sid):
        scope, _, name = str(sid or "").partition(":")
        if not NAME_RE.match(name) or not win_ok(name):
            raise SkillError("技能名稱不對")
        return scope, name, os.path.join(self._scope_dir(user, scope), name)

    def _prefs_path(self, user):
        if not USER_RE.match(user or ""):
            raise SkillError("帳號名稱不對")
        return os.path.join(self.root, "_prefs", user + ".json")

    def _off(self, user):
        try:
            with open(self._prefs_path(user), encoding="utf-8") as f:
                return set(json.load(f).get("off") or [])
        except (OSError, ValueError, SkillError):
            return set()

    # ── 讀 ──
    def _read_one(self, scope, name, path):
        try:
            with open(os.path.join(path, "SKILL.md"), encoding="utf-8") as f:
                meta, body = parse(f.read(MAX_SKILL_MD + 1))
            _, desc = check_meta(dict(meta, name=name))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        files = []
        for base, dirs, names in os.walk(path):
            dirs.sort()
            for n in sorted(names):
                rel = os.path.relpath(os.path.join(base, n), path).replace(os.sep, "/")
                if rel != "SKILL.md":
                    files.append(rel)
        return {"id": "%s:%s" % (scope, name), "name": name, "scope": scope, "description": desc, "body": body,
                "files": files[:MAX_FILES], "has_code": any(os.path.splitext(x)[1] in (".py", ".js", ".ts", ".sh", ".ps1") for x in files)}

    def _scan(self, scope_dir, scope):
        out = []
        try:
            names = sorted(os.listdir(scope_dir))
        except OSError:
            return out
        for name in names:
            if NAME_RE.match(name):
                s = self._read_one(scope, name, os.path.join(scope_dir, name))
                if s:
                    out.append(s)
        return out

    def list(self, user):
        """這個帳號看得到的技能（不含內文）；共用的照個人設定標 on/off，自己寫的永遠 on。"""
        off = self._off(user)
        rows = [dict(s, on=s["id"] not in off) for s in self._scan(self._scope_dir(user, "shared"), "shared")]
        if USER_RE.match(user or ""):
            rows += [dict(s, on=s["id"] not in off) for s in self._scan(self._scope_dir(user, "me"), "me")]
        for r in rows:
            r.pop("body", None)
        return rows

    def get(self, user, sid):
        scope, name, path = self._dir(user, sid)
        s = self._read_one(scope, name, path)
        if not s:
            raise SkillError("沒有這個技能")
        return s

    def find(self, user, name):
        """AI 用名稱叫技能：自己的優先，再找共用的；關掉的不算。"""
        off = self._off(user)
        for scope in ("me", "shared"):
            try:
                s = self.get(user, "%s:%s" % (scope, str(name or "").strip().lower()))
            except SkillError:
                continue
            if s["id"] not in off:
                return s
        raise SkillError("沒有叫「%s」的技能（或已經關掉）" % str(name)[:40])

    def read_file(self, user, sid, rel):
        scope, name, path = self._dir(user, sid)
        rel = str(rel or "").replace("\\", "/").strip("/")
        parts = rel.split("/")
        if not rel or len(parts) > MAX_DEPTH or not all(PART_RE.match(p) and p not in (".", "..") and win_ok(p) for p in parts):
            raise SkillError("檔案路徑不對")
        full = os.path.join(path, *parts)
        if not os.path.isfile(full) or os.path.splitext(full)[1].lower() not in TEXT_EXT | {""}:
            raise SkillError("沒有這個檔案")
        with open(full, encoding="utf-8", errors="replace") as f:
            return f.read(MAX_FILE)

    # ── 寫 ──
    def _need(self, scope, is_admin):
        if scope == "shared" and not is_admin:
            raise SkillError("共用技能只有管理員能改")

    def save(self, user, scope, content, is_admin=False, old=None):
        """寫一份 SKILL.md（新建或覆蓋同名的）。old＝改名前的 id，存好之後把舊的刪掉。"""
        self._need(scope, is_admin)
        content = str(content or "")
        if len(content.encode("utf-8")) > MAX_SKILL_MD:
            raise SkillError("SKILL.md 太長（最多 64 KB）")
        meta, _ = parse(content)
        name, _ = check_meta(meta)
        base = self._scope_dir(user, scope)
        path = os.path.join(base, name)
        with self.lock:
            if not os.path.isdir(path):
                self._room(base, scope)
            self._quota(base, scope, len(content.encode("utf-8")))
            os.makedirs(path, exist_ok=True)
            safe_write(os.path.join(path, "SKILL.md"), content.replace("\r\n", "\n"))
        sid = "%s:%s" % (scope, name)
        if old and old != sid:
            try:
                self.delete(user, old, is_admin)
            except SkillError:
                pass
        return self.get(user, sid)

    def _quota(self, base, scope, adding):
        if scope != "me":
            return
        used = 0
        for root, _, names in os.walk(base):
            for n in names:
                try:
                    used += os.path.getsize(os.path.join(root, n))
                except OSError:
                    pass
        if used + adding > MAX_USER_BYTES:
            raise SkillError("你的技能加起來超過 20 MB 了，先刪掉一些")

    def _room(self, base, scope):
        try:
            n = sum(1 for x in os.listdir(base) if NAME_RE.match(x))
        except OSError:
            n = 0
        if n >= (MAX_SHARED if scope == "shared" else MAX_PER_USER):
            raise SkillError("技能數量到上限了，先刪掉一些")

    def import_zip(self, user, scope, data, is_admin=False, replace=False):
        """匯入 Claude 格式的技能壓縮檔：SKILL.md 在最上層或唯一的資料夾裡。只收文字檔，其他略過。"""
        self._need(scope, is_admin)
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except (zipfile.BadZipFile, ValueError):
            raise SkillError("不是 zip 壓縮檔")
        entries = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
        tops = {i.filename.replace("\\", "/").split("/")[0] for i in entries}
        prefix = ""
        if not any(i.filename.replace("\\", "/") == "SKILL.md" for i in entries):
            if len(tops) == 1 and any(i.filename.replace("\\", "/") == next(iter(tops)) + "/SKILL.md" for i in entries):
                prefix = next(iter(tops)) + "/"
            else:
                raise SkillError("壓縮檔裡找不到 SKILL.md（要在最上層，或在唯一的資料夾裡）")
        files, skipped, total = {}, 0, 0
        for i in entries:
            rel = i.filename.replace("\\", "/")[len(prefix):]
            parts = rel.split("/")
            ok = (rel and len(parts) <= MAX_DEPTH and all(PART_RE.match(p) and p not in (".", "..") and win_ok(p) for p in parts)
                  and (rel == "SKILL.md" or os.path.splitext(rel)[1].lower() in TEXT_EXT) and i.file_size <= MAX_FILE)
            if not ok or len(files) >= MAX_FILES:
                skipped += 1
                continue
            raw = z.read(i)
            total += len(raw)
            if total > MAX_TOTAL:
                raise SkillError("技能太大（最多 2 MB）")
            try:
                files[rel] = raw.decode("utf-8")
            except UnicodeDecodeError:
                skipped += 1
        if "SKILL.md" not in files:
            raise SkillError("SKILL.md 讀不出來（要是 UTF-8 文字）")
        meta, _ = parse(files["SKILL.md"])
        name, _ = check_meta(meta)
        base = self._scope_dir(user, scope)
        dst = os.path.join(base, name)
        with self.lock:
            if os.path.isdir(dst) and not replace:
                raise SkillError("已經有叫「%s」的技能了；要覆蓋請勾「取代同名的」" % name)
            if not os.path.isdir(dst):
                self._room(base, scope)
            self._quota(base, scope, total)
            tmp = dst + ".importing"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                for rel, text in files.items():
                    p = os.path.join(tmp, *rel.split("/"))
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    with open(p, "w", encoding="utf-8", newline="\n") as f:
                        f.write(text)
            except OSError as e:          # 例如壓縮檔裡同一個名字既是檔案又是資料夾
                shutil.rmtree(tmp, ignore_errors=True)
                raise SkillError("壓縮檔裡的檔案寫不進去：%s" % (e.strerror or e))
            shutil.rmtree(dst, ignore_errors=True)
            os.replace(tmp, dst)
        s = self.get(user, "%s:%s" % (scope, name))
        s["skipped"] = skipped
        return s

    def delete(self, user, sid, is_admin=False):
        scope, name, path = self._dir(user, sid)
        self._need(scope, is_admin)
        if not os.path.isdir(path):
            raise SkillError("沒有這個技能")
        with self.lock:
            shutil.rmtree(path)
        return True

    def set_on(self, user, sid, on):
        self._dir(user, sid)        # 檢查格式
        known = {s["id"] for s in self.list(user)}
        if sid not in known:
            raise SkillError("沒有這個技能")
        with self.lock:
            off = self._off(user) & known      # 已經刪掉的技能順便清掉
            (off.discard if on else off.add)(sid)
            if len(off) > MAX_OFF:
                raise SkillError("關掉的技能太多了")
            p = self._prefs_path(user)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            safe_write(p, json.dumps({"off": sorted(off)}, ensure_ascii=False))
        return on
