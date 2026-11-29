"""技能與 mod：SKILL.md 解析、存／匯入／刪、個人開關、權限、mod 安裝與不用登入的 js/css、/api/chat 帶 tools。

    python -m unittest discover -s ai-server-kit/tests -p "test_ext.py" -v
"""
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
sys.path.insert(0, HERE)

import fake_ollama  # noqa: E402
import server  # noqa: E402
import skills  # noqa: E402
from mods import ModError, ModStore  # noqa: E402

TOKEN = "test-token-ext-0123456789"
MD = "---\nname: 報價助手\ndescription: |\n  使用者要寫報價單時用。\n  先問清楚需求。\nlicense: MIT\n---\n# 報價助手\n1. 先問預算\n"


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class SkillStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aisk-skill-")
        self.st = skills.SkillStore(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_and_check(self):
        meta, body = skills.parse(MD)
        self.assertEqual(skills.check_meta(meta), ("報價助手", "使用者要寫報價單時用。 先問清楚需求。"))
        self.assertTrue(body.startswith("# 報價助手"))
        for bad in ("沒有開頭", "---\nname: x\n", "---\nname: a b\ndescription: d\n---\n", "---\nname: ok\n---\n"):
            with self.assertRaises(skills.SkillError):
                skills.check_meta(skills.parse(bad)[0])

    def test_save_list_toggle_find(self):
        s = self.st.save("amy", "me", MD)
        self.assertEqual((s["id"], s["scope"]), ("me:報價助手", "me"))
        with self.assertRaises(skills.SkillError):
            self.st.save("amy", "shared", MD, is_admin=False)        # 共用的只有管理員能寫
        self.st.save("boss", "shared", MD.replace("報價助手", "共用技能"), is_admin=True)
        ids = {x["id"]: x["on"] for x in self.st.list("amy")}
        self.assertEqual(ids, {"shared:共用技能": True, "me:報價助手": True})
        self.st.set_on("amy", "shared:共用技能", False)
        self.assertFalse({x["id"]: x["on"] for x in self.st.list("amy")}["shared:共用技能"])
        self.assertTrue({x["id"]: x["on"] for x in self.st.list("bob")}["shared:共用技能"])     # 只影響 amy
        with self.assertRaises(skills.SkillError):
            self.st.find("amy", "共用技能")                         # 關掉的 AI 讀不到
        self.assertEqual(self.st.find("amy", "報價助手")["scope"], "me")
        self.assertNotIn("報價助手", [x["name"] for x in self.st.list("bob")])   # 別人看不到 amy 的
        # 改名：存新的、刪舊的
        self.st.save("amy", "me", MD.replace("name: 報價助手", "name: quote-helper"), old="me:報價助手")
        self.assertEqual([x["id"] for x in self.st.list("amy") if x["scope"] == "me"], ["me:quote-helper"])

    def test_import_zip_and_files(self):
        z = make_zip({"pdf/SKILL.md": MD, "pdf/reference/api.md": "# API", "pdf/scripts/run.py": "print(1)",
                      "pdf/logo.png": b"\x89PNG", "pdf/../evil.md": "x"})
        s = self.st.import_zip("amy", "me", z)
        self.assertEqual(s["files"], ["reference/api.md", "scripts/run.py"])
        self.assertTrue(s["has_code"])
        self.assertEqual(s["skipped"], 2)                           # 圖片、跳出資料夾的都不收
        self.assertEqual(self.st.read_file("amy", s["id"], "reference/api.md"), "# API")
        for bad in ("../../users.json", "/etc/passwd", "reference/../../x", ""):
            with self.assertRaises(skills.SkillError):
                self.st.read_file("amy", s["id"], bad)
        with self.assertRaises(skills.SkillError):
            self.st.import_zip("amy", "me", z)                     # 同名要勾取代
        self.assertEqual(self.st.import_zip("amy", "me", z, replace=True)["name"], "報價助手")
        for bad in (b"not a zip", make_zip({"README.md": "x"}), make_zip({"a/SKILL.md": MD, "b/SKILL.md": MD})):
            with self.assertRaises(skills.SkillError):
                self.st.import_zip("amy", "me", bad)

    def test_windows_names_quota_and_unknown_toggle(self):
        """資安檢查補的：Windows 裝置名稱、檔名衝突回清楚的錯、個人總量上限、開關只收存在的技能。"""
        with self.assertRaises(skills.SkillError):
            self.st.save("amy", "me", MD.replace("報價助手", "nul"))
        s = self.st.import_zip("amy", "me", make_zip({"SKILL.md": MD, "x.md": "a", "nul.txt": "b", "con.md": "c"}))
        self.assertEqual(s["files"], ["x.md"])
        with self.assertRaises(skills.SkillError):        # 同一個名字既是檔案又是資料夾：不是 500
            self.st.import_zip("amy", "me", make_zip({"SKILL.md": MD.replace("報價助手", "clash"), "a.md": "x", "a.md/b.md": "y"}))
        self.assertFalse([d for d in os.listdir(os.path.join(self.tmp, "skills", "users", "amy")) if d.endswith(".importing")])
        with self.assertRaises(skills.SkillError):
            self.st.set_on("amy", "shared:不存在", False)
        old = skills.MAX_USER_BYTES
        skills.MAX_USER_BYTES = 100
        try:
            with self.assertRaises(skills.SkillError):
                self.st.save("amy", "me", MD.replace("報價助手", "big") + "x" * 200)
        finally:
            skills.MAX_USER_BYTES = old

    def test_bad_ids(self):
        for sid in ("me:../x", "other:a", "shared:", "x"):
            with self.assertRaises(skills.SkillError):
                self.st.get("amy", sid)


class ModStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aisk-mod-")
        self.st = ModStore(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_install_serve_toggle(self):
        z = make_zip({"theme/mod.json": json.dumps({"name": "warm-theme", "version": "1.0"}), "theme/mod.css": ":root{--accent:#f60}",
                      "theme/evil.sh": "rm -rf /"})
        m = self.st.install_zip(z)
        self.assertEqual((m["name"], m["css"], m["js"]), ("warm-theme", True, False))
        self.assertEqual(self.st.file("warm-theme", "mod.css")[1], "text/css; charset=utf-8")
        self.assertIsNone(self.st.file("warm-theme", "evil.sh"))
        self.assertIsNone(self.st.file("../x", "mod.css"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "mods", "warm-theme", "evil.sh")))
        self.st.set_on("amy", "warm-theme", False)
        self.assertFalse(self.st.list("amy")[0]["on"])
        self.assertTrue(self.st.list("bob")[0]["on"])
        for bad in (make_zip({"mod.json": "{}", "mod.js": "1"}), make_zip({"mod.json": json.dumps({"name": "ok"})}),
                    make_zip({"mod.json": json.dumps({"name": "Bad Name"}), "mod.js": "1"})):
            with self.assertRaises(ModError):
                self.st.install_zip(bad)
        with self.assertRaises(ModError):
            self.st.set_on("amy", "not-installed", False)          # 開關只收裝了的
        with self.assertRaises(ModError):
            self.st.install_zip(make_zip({"mod.json": json.dumps({"name": "con"}), "mod.js": "1"}))   # Windows 裝置名稱
        self.assertTrue(self.st.delete("warm-theme"))
        self.assertEqual(self.st.list("amy"), [])


class ExtApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ol = fake_ollama.serve()
        cls.tmp = tempfile.mkdtemp(prefix="aisk-ext-")
        cfg = {"host": "127.0.0.1", "port": 0, "token": TOKEN, "terminal": False, "data_dir": cls.tmp,
               "ollama": "http://127.0.0.1:%d" % cls.ol.server_address[1]}
        cls.srv = server.make_server(cfg)
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        app = server.Handler.app
        app.users.create("amy", "amy-password-1", role="user", status="active", verified=True)
        cls.amy = app.users.issue("amy")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.ol.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        server.Handler.app.guard.hits.clear()

    def req(self, path, body=None, token=TOKEN):
        h = {"Authorization": "Bearer " + token} if token else {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_skills_permissions(self):
        code, r = self.req("/api/skills/save", {"scope": "me", "content": MD}, token=self.amy)
        self.assertEqual(code, 200, r)
        self.assertEqual(self.req("/api/skills/save", {"scope": "shared", "content": MD}, token=self.amy)[0], 400)   # 一般帳號不能寫共用
        self.assertEqual(self.req("/api/skills/save", {"scope": "shared", "content": MD.replace("報價助手", "共用")})[0], 200)
        code, r = self.req("/api/skills", token=self.amy)
        ids = {s["id"] for s in r["skills"]}
        self.assertTrue({"me:報價助手", "shared:共用"} <= ids, ids)          # 其他測試可能也建了共用技能
        self.assertFalse(any(i.startswith("me:") and i != "me:報價助手" for i in ids), ids)
        self.assertNotIn("body", r["skills"][0])
        code, r = self.req("/api/skills/find?name=" + urllib.request.quote("報價助手"), token=self.amy)
        self.assertTrue(r["body"].startswith("# 報價助手"))
        z = base64.b64encode(make_zip({"SKILL.md": MD.replace("報價助手", "zip技能")})).decode()
        self.assertEqual(self.req("/api/skills/import", {"zip": z, "scope": "me"}, token=self.amy)[0], 200)
        self.assertEqual(self.req("/api/skills/import", {"zip": "不是base64"}, token=self.amy)[0], 400)
        self.assertEqual(self.req("/api/skills/delete", {"id": "shared:共用"}, token=self.amy)[0], 400)
        self.assertEqual(self.req("/api/skills/toggle", {"id": "shared:共用", "on": False}, token=self.amy)[1]["on"], False)

    def test_mods_install_and_public_files(self):
        z = base64.b64encode(make_zip({"mod.json": json.dumps({"name": "hello", "description": "打招呼"}),
                                       "mod.js": "kiki.on('render', () => {});"})).decode()
        self.assertEqual(self.req("/api/mods/install", {"zip": z}, token=self.amy)[0], 403)    # 只有管理員能裝
        code, r = self.req("/api/mods/install", {"zip": z})
        self.assertEqual((code, r["name"]), (200, "hello"), r)
        self.assertEqual([m["name"] for m in self.req("/api/mods", token=self.amy)[1]["mods"]], ["hello"])
        code, body = self.req("/mods/hello/mod.js", token="")                                  # <script> 不帶登入也拿得到
        self.assertEqual((code, body), (200, b"kiki.on('render', () => {});"))
        for bad in ("/mods/hello/mod.json", "/mods/../users.json", "/mods/nope/mod.js", "/mods/hello"):
            self.assertEqual(self.req(bad, token="")[0], 404, bad)
        self.assertEqual(self.req("/api/mods/toggle", {"name": "hello", "on": False}, token=self.amy)[1]["on"], False)
        self.assertEqual(self.req("/api/mods/delete", {"name": "hello"}, token=self.amy)[0], 403)
        self.assertEqual(self.req("/api/mods/delete", {"name": "hello"})[1]["ok"], True)

    def wait_reply(self, rid, timeout=20):
        import time as _t
        end = _t.time() + timeout
        while _t.time() < end:
            msgs = self.req("/api/rooms/get?id=" + rid)[1]["messages"]
            last = msgs[-1]
            if last["role"] == "assistant" and last.get("done"):
                return last
            _t.sleep(0.2)
        self.fail("群組回答沒有完成")

    def test_room_handoff_and_skills(self):
        """群組：會用工具的模型自己讀共用技能；對話變長時前面整理成交接檔，之後只給交接檔＋最近的。"""
        import room_ext
        self.req("/api/skills/save", {"scope": "shared", "content": MD.replace("報價助手", "room-skill")})
        code, r = self.req("/api/rooms/create", {"title": "家族群", "model": "qwen3.5:4b"})
        self.assertEqual(code, 200, r)
        rid = r["id"]
        self.req("/api/rooms/post", {"id": rid, "content": "@kiki 用技能幫我寫報價"})
        last = self.wait_reply(rid)
        self.assertEqual(last.get("used"), ["讀了技能 room-skill"], last)
        self.assertIn("照技能做", last["content"])
        sent = fake_ollama.S.last_chat
        self.assertEqual(sent["messages"][-1]["role"], "tool")                  # 第二輪帶著技能內容
        # 交接檔：門檻調小，灌一些訊息
        old = room_ext.TRIGGER_CHARS, room_ext.KEEP_CHARS, room_ext.MIN_OLD
        room_ext.TRIGGER_CHARS, room_ext.KEEP_CHARS, room_ext.MIN_OLD = 300, 120, 3
        try:
            for i in range(8):
                server.Handler.app.rooms.post(rid, "admin", "第 %d 則：%s" % (i, "很長的討論內容" * 8))
            self.req("/api/rooms/post", {"id": rid, "content": "@kiki 總結一下"})
            last = self.wait_reply(rid)
            room = server.Handler.app.rooms.raw(rid)
            self.assertTrue(room["handoff"]["text"].startswith("## 目標"), room.get("handoff"))
            self.assertGreater(room["handoff"]["upto"], 0)
            sys_text = fake_ollama.S.last_chat["messages"][0]["content"]
            self.assertIn("交接檔", sys_text)
            self.assertNotIn("第 0 則", fake_ollama.S.last_chat["messages"][1]["content"])    # 舊的不再給原文
        finally:
            room_ext.TRIGGER_CHARS, room_ext.KEEP_CHARS, room_ext.MIN_OLD = old

    def test_chat_passes_tools(self):
        tools = [{"type": "function", "function": {"name": "read_skill", "parameters": {"type": "object"}}}]
        for sent, expect in ((tools, tools), ("不是清單", None), ([{"x": "y"}] * 9, None)):
            r = urllib.request.Request(self.base + "/api/chat", data=json.dumps({"model": "qwen3.5:4b", "messages": [{"role": "user", "content": "hi"}], "tools": sent}).encode(),
                                       headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=30) as resp:
                resp.read()
            self.assertEqual(fake_ollama.S.last_chat.get("tools"), expect)


if __name__ == "__main__":
    unittest.main()
