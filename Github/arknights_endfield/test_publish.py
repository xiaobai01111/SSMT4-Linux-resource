"""终末地卷号和官方启动器的离线发布检查。"""

import hashlib
import io
import json
import struct
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request
from urllib.response import addinfourl

from Github import catalog
from Github.arknights_endfield import launcher, publish
from Github.arknights_endfield.volumes import ordered_parts
from Github.client_data import entry
from Github.sync import GAME_ROOT


STABLE_URL = "https://publisher.example/launcher?appcode=public&channel=1"
INSTALLER_PATH = "manifests/launchers/official.json"


def launcher_response(data, length=None):
    # 模拟 urllib 跟随跳转后的终态；签名仅出现在这个响应 URL。
    signed = "https://cdn.example/files/Launcher.exe?auth_key=fixture"
    headers = {"Content-Length": str(len(data) if length is None else length)}
    return addinfourl(io.BytesIO(data), headers, signed, code=200)


def windows_exe():
    # 只构造识别所需的 PE 头和节表，不嵌入或执行实际程序。
    data = bytearray(300)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 128)
    struct.pack_into("<4sHH12xHHH", data, 128, b"PE\0\0", 0x14c, 1, 96, 2, 0x10b)
    return bytes(data)


def install_target(channel, release):
    # 用最小的正式版文件树覆盖安装索引与启动器描述符共存的路径。
    assets = [{"path": "Game.exe", "size": 1}]
    return catalog.InstallRelease(channel, "", release.formal["version"], "Game.exe", assets, {"kind": "files"})


def volume(number, query=""):
    # 测试卷名与生产格式相同，查询参数使用不对应实际地址的样例。
    return {"url": f"https://publisher.example/windows/archive.zip.{number:03}{query}",
            "md5": "a" * 32, "package_size": "1"}


class PublishTests(unittest.TestCase):
    def test_volumes_are_sorted_and_signatures_do_not_enter_package(self):
        parts = ordered_parts([volume(2), volume(1, "?auth_key=fixture")])
        self.assertEqual([part["path"] for part in parts], ["archive.zip.001", "archive.zip.002"])
        first, second = parts
        # 有时效的地址只能交付稳定定位信息，普通资源仍可直接下载。
        self.assertEqual(first["locator"], "https://publisher.example/windows/archive.zip.001")
        self.assertTrue(first["urlRequiresRefresh"])
        self.assertNotIn("url", first)
        self.assertEqual(second["url"], "https://publisher.example/windows/archive.zip.002")

    def test_missing_volume_rejects_release(self):
        with self.assertRaisesRegex(ValueError, "缺卷"):
            ordered_parts([volume(1), volume(3)])


class LauncherPublishTests(unittest.TestCase):
    def prepare_snapshot(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # 同一候选包含已配置和未配置渠道，捕获意外的额外下载。
        self.config = root / "sources.toml"
        self.config.write_text(f'''
type = "game"
id = "fixture"
version = "1.0.0"
game = "Fixture"
default_channel = "official"
[entrypoints]
catalog = "manifests/index.json"
icon = "icon.webp"
[channels.official]
launcher_installer_url = "{STABLE_URL}"
[channels.official.prefix_launcher]
name = "Launcher"
path = "Launcher.exe"
installer = "{INSTALLER_PATH}"
[channels.other]
''', encoding="utf-8")
        (root / "icon.webp").write_bytes(b"fixture icon")
        self.snapshot = root / "manifests"
        # 官方 EXE 之外的发行商数据全部离线替换。
        self.opener = self.enterContext(patch.object(launcher, "build_opener")).return_value
        # 小夹具也必须走多次分块读取（含 DOS stub）。
        self.enterContext(patch.object(launcher, "CHUNK_SIZE", 32))
        self.enterContext(patch.object(publish, "load_channel", return_value=catalog.Channel(
            {"entry": "Game.exe"}, {"version": "1.0", "protocol": "fixture"})))
        self.enterContext(patch.object(publish, "target", side_effect=install_target))

    def test_verified_exe_only_adds_configured_launcher_to_delivery(self):
        self.prepare_snapshot()
        exe = windows_exe()
        self.opener.open.return_value = launcher_response(exe)
        publish.publish(self.config, self.snapshot, None)

        # 发布器必须 GET 稳定入口；终态 CDN 地址只用于这次下载。
        self.opener.open.assert_called_once()
        request, = self.opener.open.call_args.args
        self.assertEqual((request.get_method(), request.full_url), ("GET", STABLE_URL))
        # 未配置的并行渠道不应获得描述符，仍在游戏安装索引中发布。
        manifest = self.snapshot / "launchers/official.json"
        self.assertEqual(list(manifest.parent.iterdir()), [manifest])
        content = manifest.read_bytes()
        self.assertNotIn(b"auth_key", content)
        self.assertEqual(json.loads(content), {"filename": "Launcher.exe", "url": STABLE_URL,
                                               "sha256": hashlib.sha256(exe).hexdigest(), "size": len(exe)})
        files = json.loads((self.snapshot / "package.json").read_bytes())["files"]
        self.assertIn(entry(manifest, INSTALLER_PATH), files)
        releases = json.loads((self.snapshot / "index.json").read_bytes())["releases"]
        self.assertEqual({row["selection"]["channel"] for row in releases}, {"official", "other"})

    def assert_unpublished(self, response, error):
        self.opener.open.return_value = response
        with self.assertRaisesRegex(ValueError, error):
            publish.publish(self.config, self.snapshot, None)
        # 正式目录只有完整候选通过后才出现。
        self.assertFalse(self.snapshot.exists())

    def test_html_does_not_publish_snapshot(self):
        self.prepare_snapshot()
        self.assert_unpublished(launcher_response(b"<html>upstream error</html>" * 5), "不是完整的 Windows EXE")

    def test_truncated_exe_does_not_publish_snapshot(self):
        self.prepare_snapshot()
        exe = windows_exe()
        self.assert_unpublished(launcher_response(exe, len(exe) + 1), "长度")

    def test_oversized_exe_does_not_publish_snapshot(self):
        self.prepare_snapshot()
        exe = windows_exe()
        self.enterContext(patch.object(launcher, "MAX_EXE_SIZE", len(exe) - 1))
        self.assert_unpublished(launcher_response(exe), "大小限制")

    def test_insecure_redirect_is_rejected(self):
        # urllib 的标准跳转处理器允许转向 HTTP 和 FTP，发布器在连接前拦截。
        handler = launcher.HttpsOnly()
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            handler.http_request(Request("http://cdn.example/Launcher.exe"))
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            handler.ftp_request(Request("ftp://cdn.example/Launcher.exe"))

    def test_resource_points_to_delivered_launcher(self):
        # 核对实际交付包中有配置指针引用的文件，避免仅测试声明过的摘要。
        root = GAME_ROOT / "Arknights Endfield"
        channels = tomllib.loads((root / "sources.toml").read_text(encoding="utf-8"))["channels"]
        relative = channels["cn"]["prefix_launcher"]["installer"]
        files = json.loads((root / "manifests/package.json").read_bytes())["files"]
        self.assertIn(entry(root / relative, relative), files)
        self.assertEqual(json.loads((root / relative).read_bytes())["url"], channels["cn"]["launcher_installer_url"])
