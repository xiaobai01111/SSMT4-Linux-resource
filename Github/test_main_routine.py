"""从已交付的索引和游戏文件记录核对声明，覆盖所有正式安装目标。"""

import json
import tomllib
import unittest

from Github.catalog import InstallRelease
from Github.main_routine import resolve, verified_entry
from Github.sync import GAME_ROOT


def target(root, reference):
    # 通过索引引用载入目标，使未被交付的旧文件无法通过计数。
    row = json.loads((root / reference["path"]).read_bytes())
    return InstallRelease(**row["selection"], entry=row["entry"], assets=row["assets"], install=row["install"])


class MainRoutineTests(unittest.TestCase):
    def test_published_entries(self):
        counts = {}
        for source in sorted(GAME_ROOT.glob("*/sources.toml")):
            root = source.parent
            config = tomllib.loads(source.read_text())
            counts[config["id"]] = self.check_entries(root, config["main_routine"])
        self.assertEqual(counts, {"genshin-impact": 2, "honkai-star-rail": 2, "honkai-impact-3rd": 6,
                                  "zenless-zone-zero": 2, "arknights-endfield": 3, "wuthering-waves": 9})

    def check_entries(self, root, section):
        releases = json.loads((root / "manifests/index.json").read_bytes())["releases"]
        # 首版六款正式资源均须显式声明默认入口。
        self.assertTrue(section["src"])
        # 直接核对原始游戏文件表或已核对摘要的 Sophon 索引，不以入口的自我声明充当凭据。
        for reference in releases:
            release = target(root, reference)
            with self.subTest(game=root.name, choice=reference["selection"]):
                self.assertEqual(verified_entry(root / "manifests", section, release), release.entry)
        return len(releases)

    def test_legacy_and_overrides(self):
        release = InstallRelease("cn", "", "test", "Old.exe", [{"path": "a/b/Game.exe", "size": 2}], {"kind": "files"})
        self.assertEqual(resolve({}, release), "Old.exe")
        self.assertEqual(resolve({"src": ""}, release), "Old.exe")
        # 同一套适配器即使换了游戏目录，也只解析相对分量。
        channel = {"channel": "cn", "src": "Cn.exe"}
        kind = {"install_kind": "files", "src": "Default.exe"}
        both = {**channel, **kind, "src": "./a/b/Game.exe"}
        self.assertEqual(verified_entry(None, {"overrides": [channel, kind, both]}, release), "a/b/Game.exe")
        # 声明等价的两个最高优先级也算歧义，不能依赖作者写入顺序。
        for overrides in ([channel, kind], [both, both]):
            with self.assertRaisesRegex(ValueError, "歧义"):
                resolve({"overrides": overrides}, release)
        for path in ("/outside", "bin/../Game.exe", "NUL.exe", "a/b/Missing.exe"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                verified_entry(None, {"src": path}, release)
