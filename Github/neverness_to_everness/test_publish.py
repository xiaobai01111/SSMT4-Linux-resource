"""用独立的国服协议样本验证正式分支、分包和旧快照保留。"""

import base64
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from Github import sync
from Github.client_data import entry
from Github.neverness_to_everness import publish as nte


GAME = "neverness-to-everness"
PRIMARY = "https://cdn.example/clientRes"
MIRROR = "https://mirror.example/clientRes"
BRANCH = "/PC_150/Version/Windows"
BOOT = "/publish_PC/Version/Windows/config.xml"
CONFIG = PRIMARY + BRANCH + "/config.xml"
LIST = PRIMARY + BRANCH + "/version/1.5.13/ResList.bin.zip"
# 夹具故意不用真实主程序名，避免路径仍来自生产常量时测试也通过。
GAME_ENTRY = "Fixture/Win64/Configured Client.exe"
MAIN_ROUTINE = f'[main_routine]\nsrc = "{GAME_ENTRY}"\n'
DIGEST = "0123456789abcdef" * 2

# 包成员没有独立对象；安装体积不能直接累加 CDN 传输字节数。
RES_LIST = f'''<ResList version="1.5.13" tag="baseTag">
  <Res filename="{GAME_ENTRY}" filesize="10" md5="{DIGEST}">
    <Block index="0" start="0" size="4" md5="{DIGEST}"/>
    <Block index="1" start="4" size="6" md5="{DIGEST}"/>
  </Res>
  <Package><Pak filesize="55" md5="{'a' * 32}">
    <Entry name="Client/b.utoc" start="35" offset="39" size="10" md5="{'b' * 32}"/>
    <Entry name="Client/a.utoc" start="12" offset="17" size="6" md5="{'c' * 32}"/>
  </Pak></Package>
  <BaseVersion tag="pakchunk101" version="0.101.12">
    <ResList><Res filename="Client/voice.pak" filesize="12" md5="{DIGEST}"/></ResList>
  </BaseVersion>
</ResList>'''


def archive(xml):
    # 固定发行方样本的公开头字段，真实走解密和 ZIP 校验，不替换生产解码函数。
    encrypted = subprocess.run(["openssl", "enc", "-e", "-aes-128-cbc",
                                "-K", b"1289@Patcher0000".hex(), "-iv", b"PatcherSDK000000".hex()],
                               input=zlib.compress(xml), capture_output=True, check=True, timeout=5).stdout
    output = io.BytesIO()
    # 解包不应把同一套上游 ZIP 中的增量索引误当成当前完整列表。
    with zipfile.ZipFile(output, "w") as bundle:
        bundle.writestr("ResList.bin", b"PatcherXML0\0" + len(xml).to_bytes(4, "little") + encrypted)
        bundle.writestr("lastdiff.bin", b"delta, not for initial installation")
    return output.getvalue()


def res_config(branch, domains):
    handoff = {"appId": 1289, "branchName": branch, "gameResUrl": domains}
    data = base64.b64encode(json.dumps(handoff).encode()).decode()
    return f"<ResConfig>{data}</ResConfig>"


def branch_config(xml):
    digest = hashlib.md5(xml, usedforsecurity=False).hexdigest()
    # 预下载分支有 ResConfig 也不能替代当前已正式发布的目录。
    return (f"<config><ResVersion>1.5.13</ResVersion><ResSize>26</ResSize>{res_config('PC_160', (PRIMARY, MIRROR))}"
            f"<Extra><listHash>{digest}</listHash></Extra><PreReleaseBranch>PC_160</PreReleaseBranch>"
            '<PreReleaseStatus>start</PreReleaseStatus><BaseVerson>'
            '<Res Tag="baseTag" version="1.5.13" ResSize="26"/>'
            '<Res Tag="pakchunk101" version="0.101.12" ResSize="12"/></BaseVerson></config>').encode()


class NevernessPublishTests(unittest.TestCase):
    def fixture(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()), "Game")
        # 所有断言走真正的单游戏同步入口，使用独立目录避免触碰发布中的文件。
        self.source = sync.config_path(GAME, self.root)
        self.source.parent.mkdir(parents=True)
        self.source.write_text(f'type = "game"\nid = "{GAME}"\nversion = "1.0.0"\ngame = "异环"\n'
                               f'default_channel = "cn"\n{MAIN_ROUTINE}[entrypoints]\ncatalog = "manifests/index.json"\n'
                               'icon = "index.webp"\nbackground = "background.webp"\n[channels.cn]\nname = "国服官服"\n'
                               f'app_id = "1289"\ncdn_roots = ["{PRIMARY}", "{MIRROR}"]\n', encoding="utf-8")
        # 两张图用不同的内容，能发现交付文件路径与摘要串用。
        for name, content in (("index.webp", b"icon"), ("background.webp", b"background")):
            self.source.with_name(name).write_bytes(content)
        # 首节点的引导请求失败时，只允许备用节点提供同一路径。
        self.xml = RES_LIST.encode()
        boot = f"<config>{res_config('PC_150', (PRIMARY, MIRROR))}</config>".encode()
        self.responses = {MIRROR + BOOT: boot, CONFIG: branch_config(self.xml), LIST: archive(self.xml)}
        self.enterContext(patch.object(nte, "request_bytes", side_effect=self.respond))
        self.manifests = self.source.with_name("manifests")

    def respond(self, request):
        if request.full_url == PRIMARY + BOOT:
            raise OSError("主节点连接失败")
        # 未知请求直接让测试失败；例如取还未正式发布的 PC_160。
        return self.responses[request.full_url]

    def test_release_uses_whole_official_objects_and_explicit_members(self):
        self.fixture()
        sync.sync_game(GAME, self.root)
        formal = self.manifests / "cn/formal.json"
        data = json.loads(formal.read_bytes())
        self.assertEqual((data["branch"], data["version"], data["resListUrl"]), ("PC_150", "1.5.13", LIST))
        self.check_inventory(data)
        self.check_delivery(formal)
        # 同一套官网字节重复同步不应重写快照或抬高资源版号。
        self.assertFalse(sync.sync_game(GAME, self.root))

    def check_inventory(self, data):
        base = data["base"]
        self.assertEqual((data["entry"], base["installedBytes"], base["downloadBytes"]), (GAME_ENTRY, 26, 65))
        # 文件块共享对象；包内正文则用该整包的偏移定位，两者都不能当作独立链接。
        file, = base["files"]
        self.assertEqual(file["object"], f"Res/0/{DIGEST}.10")
        self.assertEqual(file["blocks"][1], {"start": 4, "size": 6, "md5": DIGEST})
        pack, = base["packs"]
        self.assertEqual(pack["entries"][0], {"path": "Client/a.utoc", "start": 12, "offset": 17, "size": 6, "md5": "c" * 32})
        self.assertEqual(data["optional"]["pakchunk101"]["files"][0]["path"], "Client/voice.pak")

    def check_delivery(self, formal):
        # 客户端交付项只覆盖实际安装协议、配置和图像；维护索引独立固定正式清单的摘要。
        index = self.manifests / "index.json"
        publisher = json.loads((self.manifests / "publisher.json").read_bytes())
        ref = publisher["channels"]["cn"]["formal"]
        self.assertEqual(ref, {**entry(formal, "cn/formal.json"), "version": "1.5.13"})
        # 发布目标引用独立文件与整包；额外资源包和差分不混入客户端本体的总量。
        selected, = json.loads(index.read_bytes())["releases"]
        release = self.source.parent / selected["path"]
        self.assertEqual(selected["sha256"], entry(release, selected["path"])["sha256"])
        self.check_release(json.loads(release.read_bytes()))
        package = json.loads((self.manifests / "package.json").read_bytes())
        paths = ("sources.toml", "index.webp", "background.webp", "manifests/index.json", selected["path"])
        self.assertCountEqual(package["files"], [entry(self.source.parent / path, path) for path in paths])

    def check_release(self, target):
        self.assertEqual(target["entry"], GAME_ENTRY)
        self.assertEqual(target["selection"], {"channel": "cn", "quality": "", "version": "1.5.13"})
        loose, media = target["assets"]
        self.assertEqual((loose["path"], loose["size"], media["size"]), (GAME_ENTRY, 10, 55))
        self.assertEqual(media["urls"], [f"{root}/PC_150/Res/a/{'a' * 32}.55" for root in (PRIMARY, MIRROR)])
        action = target["install"]
        pack, = action["packs"]
        self.assertEqual((action["kind"], action["unpackedBytes"], pack["asset"]), ("patcherpak", 16, 1))
        # 传输摘要覆盖整包；每个成品另保留自己的范围和摘要。
        self.assertEqual(pack["members"][0], {"path": "Client/a.utoc", "offset": 17, "size": 6, "hash": {"md5": "c" * 32}})

    def test_invalid_main_routine_preserves_published_release(self):
        self.fixture()
        sync.sync_game(GAME, self.root)
        config = self.source.read_text(encoding="utf-8")
        snapshot = {path: path.read_bytes() for path in self.manifests.rglob("*.json")}
        # 缺少声明或路径在基础包之外都不得改用另一个文件，也不得覆盖旧快照。
        for declaration, error in (("", r"\[main_routine\]\.src"),
                                   ('[main_routine]\nsrc = "Client/Missing.exe"\n', "Client/Missing.exe")):
            invalid = config.replace(MAIN_ROUTINE, declaration)
            self.source.write_text(invalid, encoding="utf-8")
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                sync.sync_game(GAME, self.root)
            self.assertEqual({path: path.read_bytes() for path in self.manifests.rglob("*.json")}, snapshot)
            self.assertEqual(self.source.read_text(encoding="utf-8"), invalid)

    def test_bad_checksum_or_pack_boundary_does_not_replace_release(self):
        self.fixture()
        sync.sync_game(GAME, self.root)
        paths = [self.source, self.manifests / "package.json", self.manifests / "cn/formal.json"]
        old = [path.read_bytes() for path in paths]
        # 二次候选分别破坏摘要和成员范围；都不得替换已登记的版本。
        invalid = self.xml.replace(b'offset="39"', b'offset="46"')
        self.responses[LIST] = archive(invalid)
        for xml, error in ((self.xml, "MD5"), (invalid, "越界")):
            self.responses[CONFIG] = branch_config(xml)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                sync.sync_game(GAME, self.root)
            self.assertEqual([path.read_bytes() for path in paths], old)

    def test_branch_cannot_leave_configured_official_cdns(self):
        self.fixture()
        # 即使游戏身份正确，也拒绝上游配置替换 CDN 或引导到其他站点。
        other = res_config("PC_150", ("https://elsewhere.example/clientRes",))
        self.responses[MIRROR + BOOT] = f"<config>{other}</config>".encode()
        with self.assertRaisesRegex(ValueError, "非国服 CDN"):
            sync.sync_game(GAME, self.root)
        self.assertFalse(self.manifests.exists())
