"""校验启动器专版、独立入口摘要以及实际交付的三服首装目标。"""

import hashlib
import io
import json
import struct
import tomllib
import unittest
from unittest.mock import patch
from urllib.request import Request
from urllib.response import addinfourl

from Github.arknights_endfield import launcher
from Github.arknights_endfield.publish import prefix_path
from Github.client_data import entry
from Github.sync import GAME_ROOT


STABLE_URL = "https://publisher.example/launcher?ta=endfield&channel=2&sub_channel=2"
FILENAME = "Vendor_v1.6.0.42_2_2_endfield.exe"
# 这些路径取自各自的官方向导，不能按渠道名或安装包名拼接。
PREFIX_ENTRIES = {
    "cn": "Program Files/Hypergryph Launcher/Launcher.exe",
    "bilibili": "Program Files/Arknights Endfield bilibili/Launcher.exe",
    "global": "Program Files/GRYPHLINK/Launcher.exe",
}


def windows_exe():
    # 只构造识别所需的 PE 头和节表，不嵌入或执行实际程序。
    data = bytearray(300)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    struct.pack_into("<4sHH12xHHH", data, 128, b"PE\0\0", 0x14c, 1, 96, 2, 0x10b)
    return bytes(data)


class LauncherPublishTests(unittest.TestCase):
    def prepare_download(self, data, length=None):
        opener = self.enterContext(patch.object(launcher, "build_opener")).return_value
        # 模拟跟随跳转后的 CDN 响应；签名只用于当次请求，不应出现在交付单。
        signed = f"https://cdn.example/files/{FILENAME}?auth_key=fixture"
        headers = {"Content-Length": str(len(data) if length is None else length)}
        opener.open.return_value = addinfourl(io.BytesIO(data), headers, signed, code=200)
        # 小块强制覆盖跨块 PE 头与截断边界。
        self.enterContext(patch.object(launcher, "CHUNK_SIZE", 32))
        return opener

    def test_separate_setup_and_runtime_proofs(self):
        exe = windows_exe()
        opener = self.prepare_download(exe)
        # 测试输入只含 PE 头；实际发布清单另行交叉核验。
        with patch.object(launcher, "installed_digest", return_value="f" * 64):
            media = launcher.launcher_release(STABLE_URL, "Launcher.exe")
        request, = opener.open.call_args.args
        self.assertEqual((request.get_method(), request.full_url), ("GET", STABLE_URL))
        self.assertEqual(media["asset"], {"path": FILENAME, "urls": [STABLE_URL], "size": len(exe),
                                         "hash": {"sha256": hashlib.sha256(exe).hexdigest()}})
        self.assertEqual((media["version"], media["entry"]), ("1.6.0.42", "Launcher.exe"))
        self.assertEqual(media["install"], {"kind": "installer", "setup": FILENAME, "entrySha256": "f" * 64})

    def test_invalid_media_is_rejected_before_extraction(self):
        exe = windows_exe()
        # 三种不同失败：响应被截断、超出下载上限、完整返回了一页 HTML。
        cases = [(exe, len(exe) + 1, len(exe)), (exe, len(exe), len(exe) - 1), (b"<html>", 6, len(exe))]
        for data, size, limit in cases:
            self.prepare_download(data, size)
            with patch.object(launcher, "MAX_EXE_SIZE", limit), self.assertRaises(ValueError):
                launcher.launcher_release(STABLE_URL, "Launcher.exe")

    def test_package_for_other_channel_or_game_is_rejected(self):
        # 通用版与其他渠道的文件即使也是完整安装包也不可发布。
        for wrong in (FILENAME.replace("_2_2_", "_1_1_"), FILENAME.replace("_endfield", "_official")):
            with self.subTest(filename=wrong), self.assertRaisesRegex(ValueError, "渠道"):
                launcher.installer_identity(STABLE_URL, f"https://cdn.example/{wrong}")

    def test_insecure_redirect_is_rejected(self):
        # urllib 的标准跳转处理器允许转向 HTTP 和 FTP，发布器在连接前拦截。
        handler = launcher.HttpsOnly()
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            handler.http_request(Request("http://cdn.example/Launcher.exe"))
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            handler.ftp_request(Request("ftp://cdn.example/Launcher.exe"))

    def test_prefix_entry_is_an_exact_relative_executable(self):
        path = PREFIX_ENTRIES["cn"]
        self.assertEqual(prefix_path(path), path)
        self.assertEqual(prefix_path("Program Files/Vendor/Launcher.EXE"), "Program Files/Vendor/Launcher.EXE")
        # 前缀入口始终从受管 C: 根解析，不能带相对路径别名或 Windows 盘符。
        for invalid in (None, "", f"./{path}", f"/{path}", f"C:/{path}", f"../{path}",
                        path.replace("/", "\\"), "Program Files/CON.exe", "Launcher.dll", ".exe"):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                prefix_path(invalid)

    def test_published_choices_only_download_their_own_launcher(self):
        root = GAME_ROOT / "Arknights Endfield"
        config = tomllib.loads((root / "sources.toml").read_text())
        files = json.loads((root / "manifests/package.json").read_bytes())["files"]
        self.assertIn(entry(root / "sources.toml", "sources.toml"), files)
        # 从交付单出发，未被索引引用的正确文件不能掩盖用户实际拿到的错误下载。
        index = config["entrypoints"]["catalog"]
        self.assertIn(entry(root / index, index), files)
        refs = json.loads((root / index).read_bytes())["releases"]
        self.assertCountEqual([r["selection"]["channel"] for r in refs], PREFIX_ENTRIES)
        for ref in refs:
            key = ref["selection"]["channel"]
            with self.subTest(channel=key):
                proof = entry(root / ref["path"], ref["path"])
                self.assertIn(proof, files)
                self.assertEqual(proof["sha256"], ref["sha256"])
                target = json.loads((root / ref["path"]).read_bytes())
                asset, = target["assets"]
                # 安装向导与日常执行程序必须分开，以免每次启动都重跑安装。
                setup = target["install"]
                self.assertEqual((target["entry"], setup["kind"], setup["setup"]),
                                 ("Launcher.exe", "installer", asset["path"]))
                self.assertEqual(setup["prefixEntry"], PREFIX_ENTRIES[key])
                self.assertEqual(config["channels"][key]["prefix_entry"], PREFIX_ENTRIES[key])
                self.assertNotIn("prefix_launcher", config["channels"][key])
                url = config["channels"][key]["launcher_installer_url"]
                self.assertEqual(asset["urls"], [url])
                self.assertEqual(launcher.installer_identity(url, "https://cdn.example/" + asset["path"]),
                                 (asset["path"], ref["selection"]["version"]))
                # 两个 SHA 分别绑定安装包和落盘入口，不能把同一校验值填两次。
                self.assertRegex(setup["entrySha256"], r"^[0-9a-f]{64}$")
                self.assertNotEqual(setup["entrySha256"], asset["hash"]["sha256"])
                # 安装入口的新增位置不能改变维护记录固定的媒体或版本身份。
                media = json.loads((root / "manifests" / key / "formal.json").read_bytes())
                self.assertEqual((asset, target["entry"], ref["selection"]["version"]),
                                 (media["asset"], media["entry"], media["version"]))
                # 两个候选位置必须沿用同一份落盘入口摘要。
                self.assertEqual({k: v for k, v in setup.items() if k != "prefixEntry"}, media["install"])
