"""签发或校验 3DMigoto 清单。私钥由发布者保管，CI 仅使用公钥。"""

import argparse
import os
import re
import stat
import subprocess
import tempfile
import tomllib
from pathlib import Path

if __package__:
    from .game_version import version_parts
else:
    from game_version import version_parts

ROOT = Path(__file__).resolve().parents[1]
KEY = Path.home() / ".local/share/ssmt4-signing/3dmigoto-v1.pem"


ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")
PATH = re.compile(r"(?:[a-zA-Z0-9_-]{1,96}/){1,8}[a-zA-Z0-9_-]{1,96}\.toml")
LIMIT = 1 << 20


def read(root, path):
    # 维护工具只读取独立普通文件，确保记录的字节和构建输入一致。
    file = root / path
    if path != "sources.toml" and not PATH.fullmatch(path):
        raise ValueError(f"运行模块路径无效 {path}")
    if file.resolve() != file or not stat.S_ISREG(file.lstat().st_mode) or file.stat().st_nlink != 1:
        raise ValueError(f"交付文件必须为独立普通文件 {path}")
    with file.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if not raw or len(raw) > LIMIT:
        raise ValueError(f"交付文件大小无效 {path}")
    return raw


def release_version(value):
    if not isinstance(value["version"], str):
        raise ValueError("资源版本应为规范的 major.minor.patch")
    return version_parts(value["version"])


def manifest_path(types):
    paths = [path for path, kind in types.items() if kind == "signed-packages"]
    if len(paths) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}/sources\.toml", paths[0]):
        raise ValueError("随包声明必须唯一登记有效的签名包清单路径")
    if paths[0].split("/")[0].lower() in {"resource", "ssmt4-linux", "runtime"}:
        raise ValueError("签名包清单路径指向保留资源目录")
    return ROOT / paths[0]


def signed_parameters(settings):
    # 保留旧清单的原始首行和域。DER 只增加 OpenSSL 需要的 Ed25519 算法标识。
    key = settings["public_key"]
    if not re.fullmatch(r"[0-9A-Fa-f]{64}", key) or int(key, 16) == 0:
        raise ValueError("签名包公钥必须是有效的 Ed25519 原始公钥")
    header = settings["signature_header"].encode("ascii")
    domain = settings["signature_domain"].encode("ascii")
    if not re.fullmatch(rb"# [A-Za-z0-9_-]{1,64} ", header) or not re.fullmatch(rb"[!-~]{1,128}\x00", domain):
        raise ValueError("签名包的签名头或域分隔符无效")
    prefix = settings["native_release_tag_prefix"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", prefix):
        raise ValueError("签名包的原生运行库发行标签前缀无效")
    first = release_version({"version": settings["first_signed_version"]})
    return ED25519_SPKI + bytes.fromhex(key), header, domain, first, prefix


def bundled_trust():
    runtime = ROOT / "Runtime"
    index = tomllib.loads(read(runtime, "sources.toml").decode("utf-8"))
    # 只读资源仓自带的索引和信任声明，待校验的清单不能指定签发者。
    trust = tomllib.loads(read(runtime, index["distribution"]).decode("utf-8"))
    return manifest_path(trust["manifest_types"]), signed_parameters(trust["signed_packages"])


MANIFEST, (PUBLIC, HEADER, DOMAIN, FIRST, NATIVE_TAG_PREFIX) = bundled_trust()


def check_catalog(body):
    """签发前拒绝歧义版本。历史表与旧客户端的活动字段分别维护。"""
    data = tomllib.loads(body.decode())
    if release_version(data) < FIRST:
        minimum = ".".join(map(str, FIRST))
        raise ValueError(f"签名清单的最低版本是 {minimum}")
    selected = data["release_selection"]
    for field, table in (("overtone", "overtone_releases"), ("compiler", "overtone_compilers"), ("reshade", "reshade_releases")):
        versions = [row["version"] for row in data[table]]
        if len(set(versions)) != len(versions) or selected[field] not in versions:
            raise ValueError(f"{table} 版本重复或没有选中的发行记录")
    for row in data["overtone_releases"]:
        if not row["release_url"].endswith(f"/releases/tag/{NATIVE_TAG_PREFIX}{row['version']}"):
            raise ValueError("原生运行库发行地址与已登记的标签不符")
    if b"\r" in body or not body.endswith(b"\n"):
        raise ValueError("签名清单须使用 LF 换行")
    return data


def preserve_history(previous, current):
    """禁止同一版本改包或遗失回执所需的记录。选回旧版本只需更改选择。"""
    for name in ("overtone_releases", "overtone_compilers", "reshade_releases", "release_routes"):
        original = previous.get(name, [])
        if current.get(name, [])[:len(original)] != original:
            raise ValueError(f"{name} 必须保留原有顺序和内容，请追加新记录")
    if previous["github_releases"] != current["github_releases"]:
        raise ValueError("早期队列仍使用原有地址，请追加 release_routes")
    baseline = {row["id"]: row for row in previous["sources"]}
    updated = {row["id"]: row for row in current["sources"]}
    for name, row in baseline.items():
        if name == "reshade-addon" and row != updated.get(name):
            raise ValueError("请通过 reshade_releases 更新 ReShade")
        for field in ("overtone", "overtone_compiler"):
            if field in row and row[field] != updated.get(name, {}).get(field):
                raise ValueError(f"请保留 {name} 的旧版 {field} 映射")
        if name in ("projectbunny", "wwmi-dx12", "zzmidx12"):
            if any(row[field] != updated.get(name, {}).get(field) for field in ("repo", "assets")):
                raise ValueError(f"请通过 release_routes 更新 {name} 的来源")


def signature(body, existing=None, key=None):
    """OpenSSL 的 Ed25519 单次签名需要可定位的输入文件。签发后也用固定公钥复核。"""
    with tempfile.TemporaryDirectory() as tmp:
        message, public, proof = (Path(tmp) / name for name in ("message", "public.der", "signature"))
        message.write_bytes(DOMAIN + body)
        public.write_bytes(PUBLIC)
        command = ["openssl", "pkeyutl", "-rawin", "-in", message]
        if key is not None:
            workspace = ROOT.parent if (ROOT.parent / "Cargo.toml").is_file() else ROOT
            if key.resolve().is_relative_to(workspace) or key.stat().st_mode & 0o077:
                raise ValueError("请在仓库外使用仅本人可读的私钥")
            subprocess.run([*command, "-sign", "-inkey", key, "-out", proof], check=True)
        elif existing is not None:
            proof.write_bytes(bytes.fromhex(existing.decode("ascii")))
        else:
            raise ValueError("缺少清单签名")
        subprocess.run([*command, "-verify", "-pubin", "-keyform", "DER", "-inkey", public,
                        "-sigfile", proof], stdout=subprocess.DEVNULL, check=True)
        return HEADER + proof.read_bytes().hex().encode() + b"\n" + body


def process(path, key=None):
    raw = path.read_bytes()
    first, _, rest = raw.partition(b"\n")
    signed = first.startswith(HEADER)
    body = rest if signed else raw
    data = check_catalog(body)
    if key is not None:
        previous = subprocess.check_output(["git", "show", f"HEAD:{MANIFEST.relative_to(ROOT).as_posix()}"], cwd=ROOT)
        old = tomllib.loads(previous.decode())
        preserve_history(old, data)
        if old != data:
            index = tomllib.loads((ROOT / "resource/sources.toml").read_text())
            previous_index = subprocess.check_output(["git", "show", "HEAD:resource/sources.toml"], cwd=ROOT)
            if release_version(data) <= release_version(old) or release_version(index) <= release_version(tomllib.loads(previous_index.decode())):
                raise ValueError("发布前请同时提高 3DMigoto 清单和总索引的版本")
    result = signature(body, first[len(HEADER):] if signed else None, key)
    if key is None:
        if result != raw:
            raise ValueError("签名头格式不规范")
    elif result != raw:
        # 签名失败时保留原件。只在同目录内用已复核的完整文件替换。
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stage:
            stage.write(result)
        try:
            os.chmod(stage.name, 0o644)
            os.replace(stage.name, path)
        finally:
            Path(stage.name).unlink(missing_ok=True)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("sign", "verify"))
    parser.add_argument("--key", type=Path, default=KEY)
    args = parser.parse_args()
    data = process(MANIFEST, args.key if args.action == "sign" else None)
    print("3DMigoto", data["version"], data["release_selection"])


if __name__ == "__main__":
    main()
