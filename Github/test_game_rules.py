"""跨安装适配器验证桌面端使用的规则格式与发布入口。"""

import tempfile
import unittest
from pathlib import Path

from Github.catalog import InstallRelease, write_install_catalog
from Github.wuthering_waves.rules import risk_actions


CHOICE = {"channel": "cn", "quality": "HD", "version": "1"}
DOWNLOAD = {"action": "install", "path": "./Hello.exe", "size": 10,
            "url": "https://cdn.example/hello", "sha256": "a" * 64}


def select(*rules):
    return risk_actions({"risk_control": {"rules": list(rules)}}, CHOICE)


class GameRuleTests(unittest.TestCase):
    def test_order_and_scopes(self):
        # 正式配置暂不登记真实工具；此处只核对下载声明、修改规则和启动链的形状。
        launcher = {"action": "launcher", "path": "./Hello.exe", "channels": ["cn"], "versions": ["1"]}
        mod = {"action": "middleware", "required": False}
        setting = {"action": "set_field", "format": "toml", "path": "a.toml",
                   "key_path": ["video", "rates", 0], "from": 0, "to": 60}
        rows = select(DOWNLOAD, launcher, {**launcher, "qualities": ["SD"]}, mod, setting)
        # 安装和前置使用同一游戏根，筛掉不匹配的画质后保持原始顺序。
        kinds = [row["action"] for row in rows]
        self.assertEqual(kinds, ["install", "launcher", "middleware", "set_field"])
        self.assertEqual(rows[0]["path"], rows[1]["path"])
        self.assertEqual(rows[0]["path"], "Hello.exe")
        self.assertEqual(rows[2:], [mod, setting])
        # 漏填 required 的中间层默认阻断，不会被显示成应用成功。
        self.assertTrue(select({"action": "middleware"})[0]["required"])
        with self.assertRaisesRegex(ValueError, "一个启动前置"):
            select(launcher, launcher)

    def test_steam_deck_rejects_environment_parameters(self):
        # 即使变量名是规定的 SteamOS，资源包也不能自选变量值。
        with self.assertRaisesRegex(ValueError, "未知风控字段"):
            select({"action": "steam_deck", "env": {"SteamOS": "0"}})

    def test_invalid_download_even_for_other_versions(self):
        # 每个声明先验证再筛选，防止本轮没有命中时掩盖坏地址或摘要。
        for bad in ({"sha256": "a" * 63}, {"size": -1}, {"size": True}, {"path": "../out"},
                    {"chanels": ["cn"]}, {"url": "https://user@cdn.example/file"},
                    {"url": "http://192.0.2.1/file"}, {"url": "https://cdn.example/f#part"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                select({**DOWNLOAD, **bad, "versions": ["previous"]})
        local = "http://[::1]:8000/test"
        self.assertEqual(select({**DOWNLOAD, "url": local})[0]["url"], local)

    def test_publisher_rejects_incompatible_rule(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            files = [{"path": "Game.exe", "size": 10}]
            release = InstallRelease(**CHOICE, entry="Game.exe", assets=files, install={"kind": "files"})
            # 发布写入目标前就拒绝额外的宿主命令字段。
            config = {"id": "demo", "risk_control": {"rules": [{"action": "launcher", "path": "wrap.exe", "cmd": "unused"}]}}
            with self.assertRaisesRegex(ValueError, "未知风控字段"):
                write_install_catalog(stage, config, [release])
            self.assertFalse((stage / "index.json").exists())
