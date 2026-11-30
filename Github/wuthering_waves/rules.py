"""把本资源包的风控要求转换成核心能执行的声明式动作。"""

import ipaddress
import re
from urllib.parse import urlsplit

from ..main_routine import game_path


# 资源包声明和维护端输出相互独立，例如 disable 的 target 只在输出中生成。
FIELDS = {
    "disable": {"path"}, "launcher": {"path"}, "middleware": {"required"},
    "install": {"path", "url", "size", "sha256"},
    "set_field": {"path", "format", "key_path", "from", "to"},
    "replace_text": {"path", "match", "from", "to", "expected_matches"},
    "steam_deck": set(),
}


def disable_rule(rule):
    # 核心检查两个名字是否冲突，回执只登记本次真正完成的改名。
    path = game_path(rule["path"])
    if path.casefold().endswith(".disable"):
        raise ValueError(f"已含 .disable 后缀的风控源路径 {path}")
    return {"action": "disable", "path": path, "target": path + ".disable"}


def valid_key(key):
    # 数组下标必须是非负整数。布尔值在 Python 中也是 int 的子类，需要区分。
    return isinstance(key, str) or (type(key) is int and key >= 0)


def field_key_path(keys, encoding):
    if not isinstance(keys, list) or not keys or not all(map(valid_key, keys)):
        raise ValueError("set_field 的 key_path 必须是非空键路径")
    if encoding == "toml" and not isinstance(keys[0], str):
        raise ValueError("TOML 根字段须为字符串")
    return keys


def field_rule(rule):
    encoding = rule["format"]
    if encoding not in ("json", "toml"):
        raise ValueError("set_field 需要 json 或 toml 格式")
    action = {"action": "set_field", "path": game_path(rule["path"]), "format": encoding,
              "key_path": field_key_path(rule["key_path"], encoding), "to": rule["to"]}
    # 省略原值只解除值比较；是否存在且类型匹配仍由核心判断。
    if "from" in rule:
        action["from"] = rule["from"]
    return action


def text_rule(rule):
    old, new = rule["from"], rule["to"]
    if not isinstance(old, str) or not old or not isinstance(new, str):
        raise ValueError("replace_text 需要非空来源文本和字符串目标")
    mode, count = rule.get("match", "whole_line"), rule.get("expected_matches", 1)
    if mode not in ("whole_line", "literal") or type(count) is not int or count < 1:
        raise ValueError("replace_text 的匹配方式或次数无效")
    # 允许不同后缀的文本文件，保留原编码、未命中的行和换行方式。
    return {"action": "replace_text", "path": game_path(rule["path"]), "match": mode,
            "from": old, "to": new, "expected_matches": count}


def download_source(raw):
    # 先验原文，urlsplit 会清除某些控制字符，不能只检查解析后的路径。
    if not isinstance(raw, str) or re.search(r"[\\\\#\x00-\x1f\x7f-\x9f]", raw):
        raise ValueError("下载地址无效")
    url = urlsplit(raw)
    if not url.hostname or "@" in url.netloc or url.port == 0:
        raise ValueError("下载地址必须包含主机且无凭据")
    return url


def download_url(raw):
    # 不解析 DNS。回环 HTTP 仅按字面 IP 识别，避免把普通来源当成本机服务。
    url = download_source(raw)
    if url.scheme == "https":
        return raw
    if url.scheme == "http" and ipaddress.ip_address(url.hostname).is_loopback:
        return raw
    raise ValueError("下载地址必须是 HTTPS 或字面回环 HTTP")


def install_rule(rule):
    size, digest = rule["size"], rule["sha256"]
    if type(size) is not int or not 0 <= size < 2**63:
        raise ValueError("install 需要非负文件大小")
    # 与下载服务的校验字段相同，固定长度和编码可在发布前拒绝误填的摘要。
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("install 需要小写 SHA-256 摘要")
    return {"action": "install", "path": game_path(rule["path"]), "size": size,
            "sha256": digest, "url": download_url(rule["url"])}


def middleware_rule(rule):
    # 缺省值与宿主一致，必需但尚未实现的中间层会阻止整套应用。
    required = rule.get("required", True)
    if type(required) is not bool:
        raise ValueError("middleware 的 required 应为布尔值")
    return {"action": "middleware", "required": required}


def launcher_rule(rule):
    # Windows 包装程序的参数与运行环境由客户端沿用当前游戏的设置。
    return {"action": "launcher", "path": game_path(rule["path"])}


def steam_deck_rule(_rule):
    # 启动变量由客户端固定，资源包只声明启用。
    return {"action": "steam_deck"}


def checked_action(rule):
    handlers = {"disable": disable_rule, "set_field": field_rule, "replace_text": text_rule,
                "install": install_rule, "launcher": launcher_rule, "middleware": middleware_rule,
                "steam_deck": steam_deck_rule}
    try:
        kind = rule["action"]
        unknown = rule.keys() - {"action", "channels", "qualities", "versions"} - FIELDS[kind]
        if unknown:
            raise ValueError(f"未知风控字段 {sorted(unknown)}")
        return handlers[kind](rule)
    except (KeyError, TypeError) as error:
        raise ValueError(f"风控类型无效或缺少必需字段 {error}") from error


def declared_rules(config):
    section = config.get("risk_control", {})
    if not isinstance(section, dict) or section.keys() - {"rules"}:
        raise ValueError("风控配置含未知字段")
    rules = section.get("rules", [])
    if not isinstance(rules, list):
        raise ValueError("风控规则应为数组")
    return rules


def risk_actions(config, target):
    scopes = {"channels": target["channel"], "qualities": target["quality"], "versions": target["version"]}
    actions = []
    for rule in declared_rules(config):
        action = checked_action(rule)
        if applies_to(rule, scopes):
            actions.append(action)
    if sum(action["action"] == "launcher" for action in actions) > 1:
        raise ValueError("同一套规则只能声明一个启动前置")
    return actions


def applies_to(rule, scopes):
    # 先验证全部条件，某个渠道不匹配也不会掩盖下一项格式错误。
    selections = [scope_match(key, value, rule) for key, value in scopes.items()]
    return all(selections)


def scope_match(key, value, rule):
    options = rule.get(key, [value])
    if not isinstance(options, list) or not all(isinstance(option, str) for option in options):
        raise ValueError(f"风控范围 {key} 应为字符串列表")
    return value in options
