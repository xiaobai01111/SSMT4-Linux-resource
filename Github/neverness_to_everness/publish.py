"""从官网 CDN 固定《异环》国服正式版本，发布供维护使用的完整清单。"""

import base64
import hashlib
import io
import json
import re
import subprocess
import tomllib
import zipfile
import zlib
from functools import partial
from urllib.request import Request

from .. import catalog
from ..game_version import version_parts
from ..main_routine import game_path
from ..publisher import md5, name, public_url, request_bytes
from .reslist import inventory, read_xml

WINDOWS = "/Version/Windows"
# 官网固定的入口可能仍返回旧版本，须跟随其中的正式分支声明。
BOOTSTRAP = "publish_PC"
MAGIC = b"PatcherXML0\0"
MAX_XML = 32 << 20
# shortcut: 分支链最多追踪 16 级；官网改为更长的链时应更新正式入口。
MAX_BRANCH_HOPS = 16


def request_metadata(roots, path):
    primary, mirror = roots
    # 备用节点读取同一路径；校验失败不回退旧版本或预下载。
    try:
        return request_bytes(Request(primary + path))
    except OSError:
        return request_bytes(Request(mirror + path))


def transfer_branch(encoded, app_id, cdns):
    # ResConfig 是 Base64 包装的公开路由对象，不能接受由它扩展的 CDN 域名。
    meta = json.loads(base64.b64decode(encoded.strip(), validate=True))
    if not isinstance(meta, dict) or str(meta.get("appId")) != app_id:
        raise ValueError("异环 ResConfig 的渠道身份不符")
    branch = name(meta.get("branchName"))
    if not re.fullmatch(r"PC_[0-9]+", branch):
        raise ValueError("异环 ResConfig 分支名无效")
    roots = meta.get("gameResUrl")
    if not isinstance(roots, list) or not roots or any(root not in cdns for root in roots):
        raise ValueError("异环 ResConfig 指向非国服 CDN")
    return branch


def handoff(config, app_id, cdns):
    encoded = config.findtext("ResConfig")
    if encoded is None:
        return None
    branch = transfer_branch(encoded, app_id, cdns)
    # 旧分支可以提前宣布下一个版本，但预下载未结束时仍取当前正式清单。
    if config.findtext("PreReleaseBranch") == branch and config.findtext("PreReleaseStatus") != "end":
        return None
    return branch


def formal_branch(app_id, cdns):
    branch = BOOTSTRAP
    seen = set()
    for _ in range(MAX_BRANCH_HOPS):
        seen.add(branch)
        path = f"/{branch}{WINDOWS}/config.xml"
        config = read_xml(request_metadata(cdns, path), "config")
        next_branch = handoff(config, app_id, cdns)
        if next_branch is None or next_branch == branch:
            return branch, config
        if next_branch in seen:
            raise ValueError("异环正式分支链循环")
        branch = next_branch
    raise ValueError("异环正式分支链超过允许长度")


def reslist_member(archive):
    # lastdiff 不是首装清单。先检查唯一的正文和解压上限，再读进内存。
    member = "ResList.bin"
    if archive.namelist().count(member) != 1:
        raise ValueError("异环清单包须含唯一的 ResList.bin")
    info = archive.getinfo(member)
    if not 0 < info.file_size <= MAX_XML:
        raise ValueError("异环清单包的 ResList.bin 大小无效")
    return archive.read(info)


def packed_xml(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return reslist_member(archive)
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as error:
        raise ValueError("异环 ResList 压缩包无效") from error


def inflate(body, size):
    # 文件头中的声明尺寸来自网络，解压过程本身就必须受此限制。
    stream = zlib.decompressobj()
    try:
        xml = stream.decompress(body, size + 1)
    except zlib.error as error:
        raise ValueError("异环 ResList 的压缩数据无效") from error
    # 不能把合法前缀与尾随垃圾当成发行方的固定正文。
    if len(xml) != size or not stream.eof or stream.unused_data:
        raise ValueError("异环 ResList 解压长度不符或含多余数据")
    return xml


def unpack(data, app_id):
    body = packed_xml(data)
    size = int.from_bytes(body[12:16], "little")
    if not body.startswith(MAGIC) or not 0 < size <= MAX_XML or len(body) < 32 or len(body) % 16:
        raise ValueError("异环 PatcherXML0 文件头或长度无效")
    # 应用标识仅用于读取公开的官网元数据，不加载或执行游戏程序。
    key = f"{app_id}@Patcher".encode("ascii").ljust(16, b"0").hex()
    iv = b"PatcherSDK000000".hex()
    try:
        result = subprocess.run(["openssl", "enc", "-d", "-aes-128-cbc", "-K", key, "-iv", iv],
                                input=body[16:], capture_output=True, check=True, timeout=15)
    except (subprocess.SubprocessError, FileNotFoundError) as error:
        raise ValueError("OpenSSL 无法读取异环 ResList") from error
    return inflate(result.stdout, size)


def collect(source, entry):
    app_id = source["app_id"]
    if not re.fullmatch(r"[0-9]{1,8}", app_id):
        raise ValueError("异环渠道的 app_id 无效")
    # 只从配置登记的官方节点读取，同一个 ResList 在分支与版本路径下固定。
    cdns = tuple(public_url(url.rstrip("/")) for url in source["cdn_roots"])
    formal = release(app_id, cdns, formal_branch(app_id, cdns))
    # ResList 只验证已配置的入口是正式基础包中的独立文件，不替资源包选择主程序。
    files = formal["base"]["files"]
    if not any(row["path"] == entry and row["size"] for row in files):
        raise ValueError(f"异环国服正式清单缺少游戏主程序：{entry}")
    formal["entry"] = entry
    return catalog.Channel({"name": source["name"]}, formal)


def release(app_id, cdns, identity):
    branch, config = identity
    version = config.findtext("ResVersion")
    # 版本原文进入 CDN 路径，不能用不受约束的上游字符串。
    version_parts(version)
    roots = tuple(root + "/" + branch for root in cdns)
    path = f"{WINDOWS}/version/{version}/ResList.bin.zip"
    want = md5(config.findtext("Extra/listHash"))
    xml = unpack(request_metadata(roots, path), app_id)
    # 校验解压后的原始 XML，而不是只验证 ZIP 可解开。
    if hashlib.md5(xml, usedforsecurity=False).hexdigest() != want:
        raise ValueError(f"异环 {version} ResList 的 MD5 与正式分支不符")
    lists = inventory(config, read_xml(xml, "ResList"), version)
    return {"protocol": "perfect-world-patcher", "version": version, "branch": branch, "cdnRoots": roots,
            "configUrl": roots[0] + WINDOWS + "/config.xml", "resListUrl": roots[0] + path, "listMd5": want, **lists}


def asset(path, row, roots):
    # 每个 URL 都是同一个整对象的镜像；包内成员不假装有独立 URL。
    return {"path": path, "urls": [f"{root}/{row['object']}" for root in roots],
            "size": row["size"], "hash": {"md5": row["md5"]}}


def pack_member(row):
    # 排除容器成员头偏移和上游分块提示；冻结协议只要正文范围与摘要。
    return {"path": row["path"], "offset": row["offset"], "size": row["size"], "hash": {"md5": row["md5"]}}


def install_release(channel, formal):
    base, roots = formal["base"], formal["cdnRoots"]
    assets = [asset(row["path"], row, roots) for row in base["files"]]
    packs = []
    # 独立文件保留实际落盘路径，追加的整包则只作为部署介质。
    for row in base["packs"]:
        members = [pack_member(item) for item in row["entries"]]
        packs.append({"asset": len(assets), "members": members})
        assets.append(asset(f"PatcherPak/{row['md5']}.{row['size']}", row, roots))
    install = {"kind": "patcherpak", "packs": packs,
               "unpackedBytes": base["installedBytes"] - sum(row["size"] for row in base["files"])}
    return catalog.InstallRelease(channel, "", formal["version"], formal["entry"], assets, install)


def install_targets(_stage, _sources, channels):
    # 只交付 config 的 baseTag；可选标签和差分记录不属于本体首装目标。
    return (install_release(key, channel.formal) for key, channel in channels.items()), ()


def publish(config_path, destination, _cache):
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    # 与其他资源包一样从配置取精确路径，不在索引缺失时猜测 EXE。
    try:
        entry = game_path(config["main_routine"]["src"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"异环 [main_routine].src 无效：{error}") from error
    return catalog.publish(config_path, destination, (partial(collect, entry=entry), install_targets))
