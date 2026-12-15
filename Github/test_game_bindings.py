"""交付前核对游戏入口、运行索引和签名导入器之间的引用。"""

import json
import tomllib
import unittest

from Github import migoto
from Github.client_data import entry
from Github.sync import GAME_ROOT
from Github.test_runtime import read_module


class GameBindings(unittest.TestCase):
    def test_update_index_separates_runtime_from_single_file_sources(self):
        # Runtime 有独立版号和成组交付的模块，不能让旧客户端把它当成单文件清单。
        root = GAME_ROOT.parent
        index = tomllib.loads((root / "resource/sources.toml").read_text(encoding="utf-8"))
        ordinary = [file for file in root.glob("*/sources.toml")
                    if file.parent.name not in {"resource", "Runtime", "SSMT4-Linux"}]
        self.assertCountEqual(index["files"], [file.relative_to(root).as_posix() for file in ordinary])
        for file in ordinary:
            with self.subTest(file=file):
                header = "\n".join(file.read_text(encoding="utf-8").splitlines()[:3])
                self.assertIn("version", tomllib.loads(header))

    def test_mod_sources_reference_published_games_and_unique_providers(self):
        # 游戏映射和来源标识都随资源发布，防止移动或重命名后留下悬空引用。
        catalog = read_module(GAME_ROOT.parent / "Mods", "sources.toml")
        games = {read_module(file.parent, file.name)["id"] for file in GAME_ROOT.glob("*/sources.toml")}
        self.assertTrue(set(catalog["games"]) <= games)
        sources = [provider["id"] for provider in catalog["providers"]]
        self.assertTrue(sources)
        self.assertEqual(len(sources), len(set(sources)))
        for game, sites in catalog["games"].items():
            with self.subTest(game=game):
                self.assertTrue(set(sites.get("providers", {})) <= set(sources))
        # 不同来源不能以同一个文件键登记可写凭据。
        accounts = [provider["account"]["credential_key"] for provider in catalog["providers"] if "account" in provider]
        self.assertEqual(len(accounts), len(set(accounts)))

    def test_published_runtime_references(self):
        # 模块 ID 的文件位置由运行索引给出，游戏清单只能引用逻辑名。
        runtime = GAME_ROOT.parent / "Runtime"
        modules = read_module(runtime, "sources.toml")["modules"]
        loaders = read_module(runtime, modules["loaders"])
        environment = read_module(runtime, modules["environment"])
        sources = migoto.process(migoto.MANIFEST)["sources"]
        signed = {source["game_id"]: source for source in sources if "game_id" in source}
        seen = set()
        for file in sorted(GAME_ROOT.glob("*/sources.toml")):
            with self.subTest(game=file.parent.name):
                game = tomllib.loads(file.read_text(encoding="utf-8"))
                self.assertNotIn(game["id"], seen)
                seen.add(game["id"])
                binding = game["runtime"]
                self.assertEqual(set(binding), {"environment", "loaders"})
                self.assertEqual(binding["environment"], "environment")
                ids = binding["loaders"]
                self.assertIsInstance(ids, list)
                self.assertEqual(len(ids), len(set(ids)))
                self.assertTrue(set(ids) <= loaders.keys())
                # 未登记游戏可以发布空列表。游戏声明不能自行增加导入器支持范围。
                source = signed.get(game["id"])
                if source is None:
                    self.assertEqual(ids, [])
                else:
                    self.assertTrue(set(ids) <= set(source.get("loaders", loaders)))
                    for key in ids:
                        if "importers" in loaders[key]:
                            self.assertIn(source["id"], loaders[key]["importers"])
                descriptor = json.loads((file.parent / "manifests/package.json").read_bytes())
                self.assertEqual(descriptor["id"], game["id"])
                self.assertIn(entry(file, "sources.toml"), descriptor["files"])
        self.assertTrue(seen)
        # 变量组可只声明一个范围，两者都省略时继续使用共享规则。
        for group in environment["groups"]:
            for name, registered in (("games", seen), ("loaders", loaders.keys())):
                if name in group:
                    ids = group[name]
                    self.assertIsInstance(ids, list)
                    self.assertTrue(ids and len(set(ids)) == len(ids))
                    self.assertTrue(set(ids) <= registered, (name, ids))

    def test_table_purpose_precedes_each_header(self):
        for file in sorted(GAME_ROOT.glob("*/sources.toml")):
            lines = file.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                with self.subTest(file=file, line=index + 1):
                    # 注释中的示例也保持相同的表头说明，取消注释后可直接编辑。
                    if line.startswith(("[", "# [")):
                        self.assertGreater(index, 0)
                        self.assertRegex(lines[index - 1], r"^# .*[一-鿿]")
                    self.assertNotRegex(line, r"^.*=.*\s+# ")
