"""从同一份官方 NSIS 安装包取得下载介质和安装后启动器的独立凭据。"""

import hashlib
import re
import struct
import subprocess
import tempfile
from http.client import HTTPException
from urllib.parse import parse_qs
from urllib.request import BaseHandler, Request, build_opener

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
    sha256 = hashlib.sha256()
    size, minimum = read_pe_header(response, sha256)
    # 多读一个字节区分恰好达限的 EXE 和超限响应。
    for chunk in response_chunks(response, MAX_EXE_SIZE - size + 1):
        sha256.update(chunk)
        size += len(chunk)
    if not minimum <= size <= MAX_EXE_SIZE:
        raise ValueError("官方启动器响应长度不完整或超过大小限制")
    return size, sha256.hexdigest()


def installer_identity(url, effective):
    # 终态文件名中的游戏、渠道和子渠道必须与所请求版本相同；签名 URL 不进快照。
    filename = url_name(effective)
    match = re.fullmatch(r"[\w-]+_v(\d+\.\d+\.\d+\.\d+)_(\d+)_(\d+)_(\w+)\.exe", filename, re.ASCII)
    if match is None:
        raise ValueError("无法识别渠道启动器的文件名和构建号")
    params = parse_qs(https(url).query)
    for key, value in zip(("channel", "sub_channel", "ta"), match.groups()[1:]):
        if params.get(key) != [value]:
            raise ValueError("启动器安装包名称与所选游戏或渠道不符")
    return filename, match[1]


def save_body(response, file):
    if response.status != 200:
        raise ValueError("官方启动器未返回完整下载响应")
    # 带上限流式落盘，确保分块传输也不会绕过大小限制。
    file.writelines(response_chunks(response, MAX_EXE_SIZE + 1))
    size = file.tell()
    if size > MAX_EXE_SIZE or size != byte_count(response.headers.get("Content-Length", size)):
        raise ValueError("官方启动器响应长度不完整或超过大小限制")


def download_installer(url, file):
    initial = https(url)
    request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "SSMT4-Linux"})
    try:
        with build_opener(HttpsOnly).open(request, timeout=30) as response:
            identity = installer_identity(url, response.geturl())
            save_body(response, file)
            return identity
    except (OSError, HTTPException) as error:
        # 服务端跳转可能携带短期授权，只在错误中显示初始地址的主机与路径。
        raise OSError(f"{initial.hostname}{initial.path} 下载失败（{type(error).__name__}）") from None


def installed_digest(path, version, entry):
    # 向导从版本目录部署根入口。只读取该精确成员，不执行下载的 Windows 代码。
    member = f"$0/{version.rsplit('.', 1)[0]}/{entry}"
    with subprocess.Popen(["7z", "x", "-tNsis", "-so", "-spd", path, member],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            _, digest = exe_digest(proc.stdout)
        except BaseException:
            # 输入不是可执行程序或超限时不再读管道，先停解包器再等待退出。
            proc.kill()
            raise
    if proc.returncode:
        raise ValueError("无法从完整安装包读取启动器入口")
    return digest


def launcher_release(url, entry):
    # 临时文件只供本次发布取证，不将安装介质收入资源仓库。
    with tempfile.NamedTemporaryFile() as file:
        filename, version = download_installer(url, file)
        file.seek(0)
        size, digest = exe_digest(file)
        return {"version": version, "entry": entry,
                "asset": {"path": filename, "urls": [url], "size": size, "hash": {"sha256": digest}},
                "install": {"kind": "installer", "setup": filename,
                            "entrySha256": installed_digest(file.name, version, entry)}}
