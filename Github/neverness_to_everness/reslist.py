"""保留国服正式清单的整文件、块与 PatcherPak 落盘成员。"""

import unicodedata
import xml.etree.ElementTree as ET
from itertools import chain

from ..main_routine import game_path
from ..publisher import byte_count, md5, name

# 此入口来自国服正式清单，不从资源包目录名或 EXE 后缀猜测。
ENTRY = "Client/WindowsNoEditor/HT/Binaries/Win64/HTGame.exe"


def read_xml(data, tag):
    # 只接收发布方的 UTF-8 清单，不展开 DTD 或实体。
    xml = data.decode("utf-8")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError(f"异环 {tag} 不允许 XML 实体声明")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as error:
        raise ValueError(f"异环 {tag} XML 无效") from error
    if root.tag != tag:
        raise ValueError(f"异环 {tag} 根元素无效")
    return root


def children(node, *tags):
    # 遇到新的记录类型必须停下，不能无声发布一个缺文件的候选。
    if any(child.tag not in tags for child in node):
        raise ValueError(f"异环 {node.tag} 含未知的资源记录")


def object_record(node):
    # 独立文件和整包对象都用外层 MD5 和字节数定位，不用包内成员的摘要。
    digest, size = md5(node.get("md5")), byte_count(node.get("filesize"))
    return {"md5": digest, "size": size, "object": f"Res/{digest[0]}/{digest}.{size}"}


def block_record(node):
    attrs = node.attrib
    size = byte_count(attrs["size"])
    if not size:
        raise ValueError("异环清单含零长度下载分块")
    span = {"start": byte_count(attrs["start"]), "size": size, "md5": md5(attrs["md5"])}
    return byte_count(attrs["index"]), span


def file_record(node):
    children(node, "Block")
    record = {**object_record(node), "path": game_path(node.attrib["filename"])}
    blocks, cursor = [], 0
    for index, child in enumerate(node):
        block_index, block = block_record(child)
        if (block_index, block["start"]) != (index, cursor):
            raise ValueError(f"异环分块顺序或范围无效：{record['path']}")
        blocks.append(block)
        cursor += block["size"]
    # 分块用于下载同一个 CDN 对象，不能代替整文件校验。
    if blocks:
        if cursor != record["size"]:
            raise ValueError(f"异环分块未覆盖整文件：{record['path']}")
        record["blocks"] = blocks
    return record


def pack_entry(node):
    attrs = node.attrib
    # 保留成员自身的校验范围；它不包含 PatcherPak 的成员头。
    return {"path": game_path(attrs["name"]), "md5": md5(attrs["md5"]), "size": byte_count(attrs["size"]),
            "start": byte_count(attrs["start"]), "offset": byte_count(attrs["offset"])}


def pack_record(node):
    children(node, "Entry")
    record = object_record(node)
    entries = sorted(map(pack_entry, node), key=lambda item: item["start"])
    if not entries:
        raise ValueError("异环 PatcherPak 没有落盘成员")
    end = 0
    for item in entries:
        start, offset = item["start"], item["offset"]
        # start 是成员头，offset 才是正文；XML 不保证偏移顺序。
        if not end <= start <= offset <= record["size"] - item["size"]:
            raise ValueError(f"异环 PatcherPak 成员越界或重叠：{item['path']}")
        end = offset + item["size"]
    return {**record, "entries": entries}


def package_records(node):
    children(node, "Pak")
    return list(map(pack_record, node))


def installed_size(files, packs):
    seen, total = set(), 0
    # 同一资源组不能让独立文件与分包成员争用一个 Windows 路径。
    # 不在组之间去重，避免合并分别带版本的资源记录。
    for item in chain(files, *(pack["entries"] for pack in packs)):
        key = unicodedata.normalize("NFC", item["path"]).casefold()
        if key in seen:
            raise ValueError(f"异环清单含重复落盘路径：{item['path']}")
        seen.add(key)
        total += item["size"]
    return total


def group(node, expected):
    files = [file_record(row) for row in node.findall("Res")]
    packs = [pack for package in node.findall("Package") for pack in package_records(package)]
    # ResSize 表示最终文件总长，不含 PatcherPak 容器头和填充。
    if not expected or installed_size(files, packs) != expected:
        raise ValueError("异环清单文件总量与正式配置不符")
    return {"installedBytes": expected, "downloadBytes": sum(row["size"] for row in chain(files, packs)),
            "files": files, "packs": packs}


def optional_body(node, size):
    # 可选包有独立版本和大小，不能并入基础包后只比较总字节数。
    if len(node) != 1 or node[0].tag != "ResList":
        raise ValueError("异环可选资源包须有唯一的 ResList")
    body, = node
    children(body, "Res", "Package")
    return group(body, size)


def optional_groups(nodes, declared):
    optional = {}
    for node in nodes:
        tag, version = name(node.get("tag")), node.attrib["version"]
        expected = declared.pop(tag, None)
        if expected is None or version != expected[0]:
            raise ValueError(f"异环可选资源包与正式配置不符：{tag}")
        optional[tag] = {"version": version, **optional_body(node, expected[1])}
    if declared:
        raise ValueError("异环清单缺少正式配置声明的可选资源包")
    return optional


def inventory(config, xml, version):
    if (xml.get("version"), xml.get("tag")) != (version, "baseTag"):
        raise ValueError("异环 ResList 不是同版本的正式基础包")
    children(xml, "Res", "Package", "BaseVersion")
    # BaseVerson 是官网字段的原始拼写；用配置验证全部分组，不只验证基础包。
    # 分组的匹配键是标签而不是 XML 中的顺序。
    rows = config.findall("BaseVerson/Res")
    declared = {name(r.get("Tag")): (r.attrib["version"], byte_count(r.get("ResSize"))) for r in rows}
    size = byte_count(config.findtext("ResSize"))
    if len(declared) != len(rows) or declared.pop("baseTag", None) != (version, size):
        raise ValueError("异环正式配置的分包声明无效")
    base = group(xml, size)
    if not any(row["path"] == ENTRY and row["size"] for row in base["files"]):
        raise ValueError("异环国服正式清单缺少游戏主程序")
    return {"entry": ENTRY, "base": base, "optional": optional_groups(xml.findall("BaseVersion"), declared)}
