"""冻结官方启动器的公开入口和从实际 EXE 计算的校验数据。"""

import hashlib
import struct
from http.client import HTTPException
from urllib.request import BaseHandler, Request, build_opener

from ..catalog import CHOICE, RESERVED_PATH
from ..client_data import entry, json_bytes
from ..publisher import byte_count, https, url_name

CHUNK_SIZE = 1 << 20
# 给官方安装器留有增长空间，同时限制错误端点能下载的总量。
MAX_EXE_SIZE = 512 << 20
INVALID_EXE = "官方启动器响应不是完整的 Windows EXE"


class HttpsOnly(BaseHandler):
    def require_https(self, request):
        https(request.full_url)
        return request

    # 请求处理器在连接之前运行，HTTP/FTP 跳转不会发出请求。
    http_request = ftp_request = https_request = require_https


def response_chunks(response, limit):
    while limit > 0:
        chunk = response.read(min(CHUNK_SIZE, limit))
        if not chunk:
            break
        limit -= len(chunk)
        yield chunk


def read_pe_header(response, sha256):
    dos = response.read(64)
    offset = int.from_bytes(dos[60:64], "little")
    if not all((len(dos) == 64, dos.startswith(b"MZ"), 64 <= offset <= MAX_EXE_SIZE - 26)):
        raise ValueError(INVALID_EXE)

    # DOS stub 可变长；按块计入摘要，不按远端声明的偏移分配缓冲区。
    sha256.update(dos)
    size = len(dos)
    for chunk in response_chunks(response, offset - size):
        sha256.update(chunk)
        size += len(chunk)
    pe = response.read(26)
    if (size, len(pe)) != (offset, 26):
        raise ValueError(INVALID_EXE)

    # 要求 Windows PE32/PE32+ 可执行映像，排除 DLL 和仅冒充 DOS 头的响应。
    signature, sections, optional_size, flags, magic = struct.unpack("<4s2xH12xHHH", pe)
    checks = (signature == b"PE\0\0", sections, optional_size >= 2,
              flags & 0x2002 == 0x0002, magic in (0x10b, 0x20b))
    if not all(checks):
        raise ValueError(INVALID_EXE)
    sha256.update(pe)
    # 最少含完整的 COFF/可选头和所有节表项。
    return offset + len(pe), offset + 24 + optional_size + 40 * sections


def exe_digest(response):
    if response.status != 200:
        raise ValueError("官方启动器未返回完整下载响应")
    sha256 = hashlib.sha256()
    size, minimum = read_pe_header(response, sha256)
    # 多读一个字节区分恰好达限的 EXE 和超限响应。
    for chunk in response_chunks(response, MAX_EXE_SIZE - size + 1):
        sha256.update(chunk)
        size += len(chunk)
    # 定长 HTTP 响应提前断流时，分块 read 可能只返回 EOF。
    advertised = byte_count(response.headers.get("Content-Length", size))
    if not all((minimum <= size <= MAX_EXE_SIZE, size == advertised)):
        raise ValueError("官方启动器响应长度不完整或超过大小限制")
    return size, sha256.hexdigest()


def exe_filename(url):
    filename = url_name(url)
    stem = filename.split(".", 1)[0].rstrip()
    if not all((filename.lower().endswith(".exe"), len(filename) <= 255, not RESERVED_PATH.fullmatch(stem))):
        raise ValueError("官方启动器响应没有安全的 EXE 文件名")
    return filename


def download_descriptor(url):
    initial = https(url)
    request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "SSMT4-Linux"})
    try:
        with build_opener(HttpsOnly).open(request, timeout=20) as response:
            filename = exe_filename(response.geturl())
            size, sha256 = exe_digest(response)
    except (OSError, HTTPException) as error:
        # CDN 跳转的查询串只用于请求，不写清单或诊断。
        raise OSError(f"{initial.hostname}{initial.path} 下载失败（{type(error).__name__}）") from None
    return {"url": url, "filename": filename, "size": size, "sha256": sha256}


def launcher_sources(sources):
    for channel, source in sources.items():
        url = source.get("launcher_installer_url")
        relative = source.get("prefix_launcher", {}).get("installer")
        if (url, relative) == (None, None):
            continue
        # 发布器必须生成配置所引用的正文，不能交付悬空指针。
        checks = (url, CHOICE.fullmatch(channel), not RESERVED_PATH.fullmatch(channel),
                  relative == f"manifests/launchers/{channel}.json")
        if not all(checks):
            raise ValueError("渠道启动器需同时配置公开下载入口和同名 launchers JSON 路径")
        yield relative, url


def launcher_installers(stage, sources):
    for relative, url in launcher_sources(sources):
        data = download_descriptor(url)
        # 暂存目录对应 manifests/；交付单仍按包根记录路径。
        manifest = stage / relative.removeprefix("manifests/")
        manifest.parent.mkdir(exist_ok=True)
        manifest.write_bytes(json_bytes(data))
        yield entry(manifest, relative)
