"""用已发布快照验证从安装回执到本机差额计划的正常入口。"""

import argparse
import hashlib
import tomllib
import unittest
from itertools import product

from Github.sync import GAME_ID, config_path
from Github.wuthering_waves.inventory import load_inventory
from Github.wuthering_waves.planner import build_plan
from Github.wuthering_waves.rules import risk_actions


DEFAULT_CONFIG = config_path(GAME_ID)
CONFIG = tomllib.loads(DEFAULT_CONFIG.read_text())
BITMAP_PATH = "Client/Binaries/Win64/ThirdParty/KrPcSdk_Mainland/KRSDKRes/KRSDKWebViewOSR/usebitmap.flag"
BITMAP_VERSION = "3.8.0"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def plan(operation, state, **target):
    request = argparse.Namespace(operation=operation, config=DEFAULT_CONFIG, catalog=None, stage="formal",
                                 channel=target.get("channel"), quality=target.get("quality", "HD"))
    return build_plan(request, CONFIG, load_inventory(state))


def installed(channel):
    # 由真实目标清单生成回执，当作核心已成功执行且全部文件验证通过的事实。
    receipt = plan("install", {}, channel=channel)["receipt"]
    return {"installed": receipt, "files": receipt["files"]}


class PlanningTests(unittest.TestCase):
    def test_install_and_repair(self):
        local = installed("cn")
        current = plan("update", local)
        self.assertEqual(current["downloads"], [])
        self.assertEqual(current["reused_files"], len(local["files"]))
        # 只损坏一项且大小不变，待下载量应等于该文件自身的大小。
        first, *others = local["files"]
        local["files"] = [{**first, "md5": "0" * 32}, *others]
        repair = plan("update", local)
        self.assertEqual([f["path"] for f in repair["downloads"]], [first["path"]])
        self.assertEqual(repair["download_bytes"], first["size"])

    def test_switch_with_verified_cache(self):
        local = installed("cn")
        cold = plan("switch", local, channel="bilibili")
        # 按冷缓存请求填满目标服缓存；相互切服时匹配项应全部从本机恢复。
        local["cache"] = {"bilibili": {"version": cold["version"], "files": cold["downloads"]}}
        warm = plan("switch", local, channel="bilibili")
        self.assertEqual(warm["download_bytes"], 0)
        # 缓存命中数由两服当天的文件表决定，不绑定某个发行版本的固定数量。
        restored = [a for a in warm["actions"] if a["action"] == "restore_cached"]
        self.assertEqual(len(restored), len(cold["downloads"]))
        self.assertEqual(warm["finalize"][-2]["value"]["appId"], CONFIG["channels"]["bilibili"]["app_id"])
        local["cache"]["bilibili"]["version"] = "0.0.test"
        expired = plan("switch", local, channel="bilibili")
        self.assertEqual(expired["downloads"], cold["downloads"])
        # 国际服使用自己整套清单比对，不使用官/B 服的差异缓存。
        self.assertEqual(plan("switch", local, channel="global")["prepare"], [])

    def test_uninstall_preserves_modified_files(self):
        # 未列入回执的存档和用户改写的原文件都不能作为删除目标。
        local = installed("global")
        first = local["files"][0]
        local["files"] = [{**first, "md5": "0" * 32}, {"path": "save.dat", "size": 0, "md5": "a" * 32}]
        result = plan("uninstall", local)
        self.assertEqual(result["actions"], [])
        self.assertEqual(result["preserved"], [first["path"]])
        self.assertEqual(result["finalize"][-1]["action"], "remove_receipt")

    def test_requires_own_receipt(self):
        with self.assertRaises(ValueError):
            plan("switch", {}, channel="global")
        local = installed("cn")
        with self.assertRaises(ValueError):
            plan("update", local, channel="bilibili")


class ProductionRuleTests(unittest.TestCase):
    def assert_rule_scope(self, actions, bitmap):
        self.assertIn({"action": "steam_deck"}, actions)
        fields = (rule["key_path"] for rule in actions if rule["action"] == "set_field")
        self.assertNotIn(["KR_ChannelId"], fields)
        # 下载镜像可换；目标路径和空文件的交付凭据不能变。
        markers = [(rule["size"], rule["sha256"]) for rule in actions
                   if rule["action"] == "install" and rule["path"] == BITMAP_PATH]
        self.assertEqual(markers, [(0, EMPTY_SHA256)] if bitmap else [])

    def test_bitmap_rule_requires_cn_and_exact_version(self):
        # 当前发布索引会继续升版，固定输入才能始终覆盖命中与未命中。
        cases = (("cn", BITMAP_VERSION, True), ("cn", "3.8.1", False),
                 ("bilibili", BITMAP_VERSION, False), ("global", BITMAP_VERSION, False))
        for channel, version, bitmap in cases:
            with self.subTest(channel=channel, version=version):
                target = {"channel": channel, "quality": "HD", "version": version}
                self.assert_rule_scope(risk_actions(CONFIG, target), bitmap)

    def test_install_rules_follow_the_published_target(self):
        for channel, quality in product(CONFIG["channels"], CONFIG["quality_names"]):
            with self.subTest(channel=channel, quality=quality):
                result = plan("install", {}, channel=channel, quality=quality)
                bitmap = channel == "cn" and result["version"] == BITMAP_VERSION
                self.assert_rule_scope(result["risk_control"], bitmap)

    def test_switch_leaves_source_channel_rule_behind(self):
        # 转服计划应采用目标快照的规则，不能沿用已安装回执里的动作。
        result = plan("switch", installed("cn"), channel="bilibili")
        self.assert_rule_scope(result["risk_control"], False)


class RiskRuleTests(unittest.TestCase):
    def test_declarative_file_rules(self):
        target = {"channel": "cn", "quality": "HD", "version": "test"}
        field = {"action": "set_field", "format": "json", "key_path": ["ABC"], "from": "102", "to": "205"}
        text = {"action": "replace_text", "from": "ABC=102", "to": "ABC=205"}
        rules = [{"action": "disable", "path": "example.txt"}, {**field, "path": "example.json"},
                 {**text, "path": "example.cfg"}, {**text, "path": "b.txt", "channels": ["bilibili"]}]
        actions = risk_actions({"risk_control": {"rules": rules}}, target)
        self.assertEqual(actions[0]["target"], "example.txt.disable")
        self.assertEqual(actions[1]["to"], "205")
        self.assertEqual(actions[2]["expected_matches"], 1)
        for action, rule in zip(actions, rules[:3], strict=True):
            self.assertEqual(action["path"], rule["path"])
        # 源路径不能通过上级目录访问游戏根目录以外的文件。
        rules[0]["path"] = "../external"
        with self.assertRaises(ValueError):
            risk_actions({"risk_control": {"rules": rules}}, target)
