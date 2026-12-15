"""核对随包运行声明之间的引用。仅使用本地资源，不访问用户游戏目录。"""

import math
import re
import tempfile
import tomllib
import unicodedata
import unittest
from pathlib import Path

from . import migoto
from .game_version import version_parts

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 1024 * 1024
IDENTIFIER = re.compile(r"[a-z0-9_-]{1,96}\Z")
RESERVED = {"constructor", "prototype", "__proto__"}


def check_value(value):
    # 表键也可能藏在内联表、点分键或数组中。普通字符串值不参与对象索引检查。
    if isinstance(value, dict):
        if RESERVED.intersection(value):
            raise ValueError("运行声明包含保留键")
        for child in value.values():
            check_value(child)
    elif isinstance(value, list):
        for child in value:
            check_value(child)
    elif isinstance(value, float) and math.isfinite(value):
        return
    elif isinstance(value, int) and -(2**63) <= value < 2**63:
        return
    elif not isinstance(value, str):
        raise ValueError("运行声明的标量无法映射到启动快照")


def declaration(raw):
    # 由 TOML 解析器在生成字典前拒绝重复键和表名。
    result = tomllib.loads(raw.decode("utf-8"))
    check_value(result)
    return result


def leaf(name):
    # 与 Linux 和 Windows 共同可见的目录分量一致，不折叠点段、驱动器或设备别名。
    if not name or len(name.encode()) > 255 or name.endswith((" ", ".")):
        raise ValueError(f"无效文件名 {name!r}")
    if re.search(r'[/\\:<>"|?*\x00-\x1f\x7f-\x9f]', name):
        raise ValueError(f"非法文件名字符 {name!r}")
    stem = name.partition(".")[0].rstrip(" ").upper()
    if re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem):
        raise ValueError(f"保留的设备名 {name!r}")
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", name).casefold())


def distinct(names):
    if len(names) != len({leaf(name) for name in names}):
        raise ValueError(f"文件名存在冲突 {names!r}")


def read_module(root, relative):
    path = root / relative
    if root.is_symlink() or any(parent.is_symlink() for parent in path.parents if root in parent.parents):
        raise ValueError(f"运行目录禁止链接 {relative}")
    if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > LIMIT):
        raise ValueError(f"无效的运行声明 {relative}")
    raw = path.read_bytes()
    data = declaration(raw)
    if not data:
        raise ValueError(f"运行声明为空 {relative}")
    return data


class RuntimeDeclarations(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = ROOT / "Runtime"
        index = read_module(cls.root, "sources.toml")
        if set(index) != {"modules", "version", "distribution", "abi"} or not isinstance(index["modules"], dict):
            raise ValueError("Runtime/sources.toml 缺少运行模块、版本或随包信任声明")
        if type(index["abi"]) is not int or index["abi"] != 1:
            raise ValueError("Runtime 索引声明了不支持的格式")
        # 版本用于兼容性和显示，同版本变更以 Git 中的文件内容为准。
        header = b"".join((cls.root / "sources.toml").read_bytes().splitlines(keepends=True)[:3])
        if len(header) > 4096 or not isinstance(index["version"], str) or declaration(header).get("version") != index["version"]:
            raise ValueError("Runtime/sources.toml 前三行必须包含点分版本")
        version_parts(index["version"])
        cls.paths = index["modules"]
        cls.distribution_path = index["distribution"]
        cls.distribution = read_module(cls.root, cls.distribution_path)
        cls.data = {}
        names, paths = set(), {cls.distribution_path.lower()}
        for key, path in cls.paths.items():
            if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", key) or not isinstance(path, str)
                    or not re.fullmatch(r"(?:[a-zA-Z0-9_-]{1,96}/){1,8}[a-zA-Z0-9_-]{1,96}\.toml", path)
                    or key.lower() in names or path.lower() in paths):
                raise ValueError(f"运行模块名称或路径无效、重复 {key}")
            names.add(key.lower())
            paths.add(path.lower())
            cls.data[key] = read_module(cls.root, path)
        # 发行选择及历史版本先通过已有签名检查，再与运行声明比对。
        cls.catalog = migoto.process(migoto.MANIFEST)

    def test_all_declarations_are_indexed_and_headers_describe_their_purpose(self):
        expected = {"sources.toml", self.distribution_path, *self.paths.values()}
        self.assertEqual(expected, {path.relative_to(self.root).as_posix() for path in self.root.rglob("*.toml")})
        for relative in sorted(expected):
            lines = (self.root / relative).read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                with self.subTest(file=relative, line=index + 1):
                    if line.startswith("["):
                        self.assertGreater(index, 0)
                        self.assertRegex(lines[index - 1], r"^# .*[一-鿿]")
                    if line.lstrip().startswith("#"):
                        self.assertTrue(lines[index + 1].startswith("["))

    def test_runtime_index_is_the_only_module_list(self):
        self.assertLessEqual(len(self.paths), 127)
        members = ["sources.toml", *self.paths.values()]
        self.assertLessEqual(sum((self.root / path).stat().st_size for path in members), 8 * LIMIT)
        self.assertEqual(set(self.distribution["manifest_types"]), {
            path.as_posix() for path in map(Path, read_module(ROOT, "resource/sources.toml")["files"])
        })

    def test_runtime_modules_require_independent_regular_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "module.toml"
            file.write_text("enabled = true\n")
            self.assertTrue(read_module(root, file.name)["enabled"])
            # 链接不得借用其他文件的身份，目录和叶节点都要检查。
            (root / "alias").symlink_to(file)
            (root / "nested").symlink_to(root)
            for path in ("alias", "nested/module.toml"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    read_module(root, path)

    def test_rejects_duplicate_keys_reserved_names_and_nonportable_scalars(self):
        for raw in (b"x=1\nx=2", b"[a]\n[a]", b"a.constructor=1", b"[a.prototype]",
                    b"fields=[{__proto__=1}]", b"x=[inf]", b"x=nan", b"x=2026-01-01", b"x=9223372036854775808"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                declaration(raw)
        # 数组顺序和每项的类型都必须保留，即使值可以被宽松比较判为相等。
        values = declaration(b'x=[0, 0.0, false, "constructor"]')["x"]
        self.assertEqual(list(map(type, values)), [int, float, bool, str])

    def test_unsafe_names_and_collisions(self):
        for name in ("", ".", "..", "a/b", "a\\b", "a:b", "ab.", "a ", "nul.cfg", "lpt²", "x\n", "目" * 86):
            with self.subTest(name=name), self.assertRaises(ValueError):
                leaf(name)
        for aliases in (["File.ini", "file.ini"], ["É", "E\u0301"]):
            with self.subTest(aliases=aliases), self.assertRaises(ValueError):
                distinct(aliases)

    def test_loader_coverage(self):
        loaders = self.data["loaders"]
        policy = self.data["loaderPolicy"]
        catalog = self.catalog
        sources = {source["id"]: source for source in catalog["sources"]}
        self.assertEqual(len(sources), len(catalog["sources"]))
        imports = {key for key, source in sources.items() if "game_id" in source}
        workspaces = self.data["modWorkspaces"]
        graphics = self.data["environment"]["graphics"]
        renderers = {row["graphicsApi"] for row in graphics["renderers"]}
        self.assertEqual(len(renderers), len(graphics["renderers"]))
        components = {row["id"] for row in graphics["components"]}
        self.assertIn(self.data["gameProfileDefaults"]["launch"]["migotoMode"], loaders)
        self.assertFalse(loaders.keys() & policy["statuses"].keys())
        self.assertEqual(len(loaders), len({item["sequence"] for item in loaders.values()}))
        artifacts = self.data["artifactPolicy"]
        protocols = {}
        for key, item in loaders.items():
            with self.subTest(loader=key):
                self.assertRegex(key, IDENTIFIER)
                self.assertIn(item["workspace"], workspaces)
                self.assertIn(item["graphicsApi"], renderers)
                self.assertIsInstance(item["required"], list)
                self.assertTrue(item["required"])
                self.assertEqual(len(item["required"]), len(set(item["required"])))
                self.assertTrue(set(item["required"]) <= components)
                protocol, source = item["protocol"], item["source"]
                self.assertEqual(protocols.setdefault(source, protocol), protocol)
                self.assertIn(protocol, {"native", "proxy", "importer", "adapter", "addon"})
                if protocol == "native":
                    self.assertEqual(source, artifacts["native"]["id"])
                    self.check_native_root(item, workspaces[item["workspace"]], artifacts["library"])
                else:
                    self.assertEqual(sources[source]["provider"], "github_releases")
                    self.assertNotIn(source, imports)
                    self.assertEqual(item["library"], "common")
                    self.assertEqual(item["libraryRoot"], "")
                self.assertTrue(set(item.get("importers", [])) <= imports)
                distinct(item["slots"])
                if item["config"]:
                    leaf(item["config"])
        if "legacyProxy" in policy:
            self.assertEqual(protocols[policy["legacyProxy"]], "proxy")
        for item in catalog["sources"]:
            self.assertTrue(set(item.get("loaders", [])) <= loaders.keys())
            if "dx12_package" in item:
                self.assertEqual(protocols[item["dx12_package"]], "proxy")
            if "adapter" in item.get("dx12", {}):
                self.assertEqual(protocols[item["dx12"]["adapter"]["id"]], "adapter")
            if "wwmi_dx12" in item:
                dependency = item["wwmi_dx12"]
                self.assertEqual(protocols[dependency["package"]], "addon")
                self.assertEqual(dependency["reshade"], artifacts["installer"]["id"])

    def check_native_root(self, item, workspace, library):
        self.assertEqual(item["library"], "native")
        base, owner, folder = item["libraryRoot"].rsplit("/", 2)
        self.assertEqual(base, workspace["mods"].rsplit("/", 1)[0])
        self.assertFalse(owner.startswith(".") or folder.startswith("."))
        distinct([owner, workspace["mods"].split("/")[-1], workspace["shaders"].split("/")[-1]])
        distinct([folder, library["removed"]])

    def test_workspace_boundaries(self):
        groups = []
        for key, workspace in self.data["modWorkspaces"].items():
            with self.subTest(workspace=key):
                self.assertRegex(key, IDENTIFIER)
                root, group, mods = workspace["mods"].split("/")
                self.assertEqual(root, "Mod")
                groups.append(group)
                base, shaders = workspace["shaders"].rsplit("/", 1)
                self.assertEqual(base, f"{root}/{group}")
                self.assertFalse(any(part.startswith(".") for part in (group, mods, shaders)))
                distinct([mods, shaders])
                active, disabled = workspace["disabled"].rsplit("/", 1)
                self.assertEqual(active, workspace["mods"])
                self.assertTrue(leaf(disabled).startswith("."))
        distinct(groups)

    def test_artifact_sources_and_files(self):
        policy = self.data["artifactPolicy"]
        native, compiler, installer = (policy[key] for key in ("native", "compiler", "installer"))
        ids = [role["id"] for role in (native, compiler, installer)]
        distinct(ids)
        for key in ids:
            self.assertRegex(key, IDENTIFIER)
        # 原生包和编译器从签名发行历史合成，不能让普通仓库条目占用这两个身份。
        sources = {row["id"]: row for row in self.catalog["sources"]}
        self.assertNotIn(native["id"], sources)
        self.assertNotIn(compiler["id"], sources)
        direct = sources[installer["id"]]
        self.assertEqual(direct["provider"], "direct")
        self.assertIn(direct["pinned"], self.catalog["reshade_releases"])
        self.assertEqual(len(native["files"]), 3)
        self.assertEqual(len(policy["addon"]), 3)
        distinct(policy["addon"])
        libraries = [*native["files"], compiler["library"], installer["library"]]
        distinct(libraries)
        for name in libraries:
            self.assertTrue(name.casefold().endswith(".dll"))
        member = compiler["member"].split("\\")
        for name in member:
            leaf(name)
        self.assertEqual(member[-1], compiler["library"])

    def test_library_paths(self):
        library = self.data["artifactPolicy"]["library"]
        recovery = library["recovery"]
        self.assertTrue(1 <= len(recovery) <= 8)
        self.assertLessEqual(len(library["covers"]), 32)
        self.assertLessEqual(len(library["empty"].encode()), 65536)
        self.assertTrue(recovery[0].startswith("."))
        self.assertTrue(library["backup"].startswith("."))
        self.assertFalse(library["removed"].startswith("."))
        distinct(recovery)
        distinct([library[key] for key in ("manifest", "profile", "backup", "removed")]
                 + [recovery[0], *library["covers"]])
        tomllib.loads(library["empty"])

    def test_session_destinations_match_loader_slots(self):
        policy = self.data["artifactPolicy"]
        session = policy["session"]
        self.assertEqual(set(session), {"config", "log", "cache", "disabled"})
        leaf(session["cache"])
        self.assertTrue(session["disabled"])
        distinct(session["disabled"])
        # 压缩包内的配置种子独立保存。部署只占用插件、正文目录和会话配置及日志。
        plugin, seed, folder = policy["addon"]
        slots = [plugin, folder, session["config"], session["log"]]
        distinct([*slots, seed])
        for key, loader in self.data["loaders"].items():
            with self.subTest(loader=key):
                if loader["protocol"] == "addon":
                    self.assertTrue(set(slots) <= set(loader["slots"]))
                if loader["protocol"] == "native":
                    self.assertIn(policy["compiler"]["library"], loader["slots"])

    def test_tool_projection(self):
        assigned = set()
        self.assertEqual(set(self.data["toolSettings"]), {"tools"})
        for form in self.data["toolSettings"]["tools"]:
            fields = {field["key"] for field in form["fields"]}
            self.assertEqual(len(fields), len(form["fields"]))
            self.assertEqual(len(set(form["protocols"])), len(form["protocols"]))
            self.assertFalse(assigned.intersection(form["protocols"]))
            assigned.update(form["protocols"])
            for line in form["preview"]:
                if "field" in line:
                    self.assertIn(line["field"], fields)
                if "copy" in line:
                    leaf(line["copy"])
        for item in self.data["loaders"].values():
            if item["tool"]:
                self.assertIn(item["protocol"], assigned)

    def test_runtime_form(self):
        form = self.data["gameRuntimeForm"]
        defaults = self.data["gameRuntimeDefaults"]
        modes = self.data["gameEnvironments"]["modes"]
        runtime_components = {mode["component"] for mode in modes.values() if mode["protocol"] == "windows"}
        library_sources = {library["storage"] for library in self.data["componentLibraries"]["libraries"]}
        for panel in form["panels"]:
            for section in panel["sections"]:
                for field in section.get("fields", []):
                    current = defaults
                    for key in field["path"].split("."):
                        self.assertIn(key, current, field["path"])
                        current = current[key]
                    if field["control"] == "version":
                        if field.get("runtimeComponent"):
                            self.assertNotIn("source", field)
                            self.assertTrue(runtime_components)
                            self.assertLessEqual(runtime_components, form["versions"].keys())
                            self.assertLessEqual(runtime_components, library_sources)
                        else:
                            self.assertIn(field["source"], form["versions"])
                            self.assertIn(field["source"], library_sources)
        self.assertTrue(set(self.data["environment"]["nativeFields"]) <= defaults.keys())
        self.assertIn("method", self.data["loaderDefaults"])
