"""从同一份渠道和安装方式选择主程序，入口最终随目标清单交付。"""

import re

from .hoyoplay.manifest_entry import contains_entry
from .wuthering_waves.records import relative_path


KINDS = {"files", "sophon", "archive", "installer", "patcherpak"}
DEVICE = re.compile(r"(?i:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])")


# 控制字符和 Windows 无法寻址的分量在发布时即报错。
INVALID_PART = re.compile(r'[<>"|?*\x7f-\x9f]|[ .]$')


def check_part(part):
    length = len(part.encode())
    if INVALID_PART.search(part) or length > 255:
        raise ValueError(f"无效游戏文件名 {part}（{length} 字节）")
    # Windows 对首个点前的名称忽略大小写和尾随空格。
    if DEVICE.fullmatch(part.split(".")[0].rstrip(" ")):
        raise ValueError(f"不能使用 Windows 设备名 {part}")


def game_path(raw):
    # ./ 只表示受管游戏根。后续每个分量必须能在 Windows 和 Linux 上原样寻址。
    path = relative_path(raw.removeprefix("./") if isinstance(raw, str) else raw)
    for part in path.split("/"):
        check_part(part)
    return path


def override(row):
    # 只接受精确选择的覆盖项，缺失 src 也属于格式错误。
    if not isinstance(row, dict) or "src" not in row:
        raise ValueError("主程序覆盖含未知字段")
    filters = {k: v for k, v in row.items() if k != "src"}
    if not filters or not all(isinstance(v, str) for v in filters.values()):
        raise ValueError("主程序覆盖需要渠道或安装方式")
    if filters.keys() - {"channel", "install_kind"}:
        raise ValueError("主程序覆盖含未知字段")
    kind = filters.get("install_kind", "files")
    if kind not in KINDS:
        raise ValueError(f"未知的主程序安装方式 {kind}")
    return filters, game_path(row["src"])


def resolve(section, release):
    if not isinstance(section, dict) or section.keys() - {"src", "overrides"}:
        raise ValueError("主程序配置含未知字段")
    default = section.get("src", "")
    entry = game_path(release.entry if default == "" else default)
    selection = {"channel": release.channel, "install_kind": release.install["kind"]}
    return choose(section.get("overrides", []), selection, entry)


def choose(rows, selection, entry):
    if not isinstance(rows, list):
        raise ValueError("主程序覆盖应为数组")
    matching = {}
    # 每条配置都解析，包括只供其他渠道使用的行。
    for filters, path in map(override, rows):
        if filters.items() <= selection.items():
            matching.setdefault(len(filters), []).append(path)
    # 双条件覆盖优先于单条件。同一级的冲突不能靠调整 TOML 行序碰运气。
    winners = matching.get(max(matching, default=0), [entry])
    if len(winners) != 1:
        raise ValueError(f"主程序覆盖有歧义 {selection}")
    return winners[0]


def verified_entry(stage, section, release):
    path = resolve(section, release)
    kind = release.install["kind"]
    if kind == "files":
        found = any(item["path"] == path and item["size"] > 0 for item in release.assets)
    elif kind == "sophon":
        found = any(contains_entry(stage, component, path) for component in release.install["components"])
    else:
        # 分包、归档和向导的入口由适配器证明，客户端发布前还须验收实际产物。
        found = kind in KINDS and path == release.entry
    if not found:
        raise ValueError(f"安装产物缺少声明的主程序 {path}（{release.channel}/{kind}）")
    return path
