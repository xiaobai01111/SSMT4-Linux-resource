"""在已验收的 Sophon protobuf 文件记录中核对最终入口。"""

import hashlib
import subprocess


LIMIT = 32 << 20


def manifest_bytes(path, length, digest):
    # 原始索引被后续解析重复使用，缓存再命中也要重新核对摘要。
    if not 0 < length <= LIMIT:
        raise ValueError("Sophon 索引展开大小无效")
    data = unpack(path, length)
    if hashlib.md5(data, usedforsecurity=False).hexdigest() != digest:
        raise ValueError("Sophon 索引摘要不符")
    return memoryview(data)


def unpack(path, length):
    # 解压长度和窗口分别限额，读到额外一个字节就终止子进程。
    command = ("zstd", "-qdc", "--memory=32MB", "--", str(path))
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        data = proc.stdout.read(length + 1)
        if len(data) > length:
            proc.kill()
        status = proc.wait()
        if status or len(data) != length:
            raise ValueError(f"Sophon 解压退出码 {status}，期望 {length} 字节，实际读取 {len(data)}")
    return data


def varint(data, offset):
    value = 0
    # 协议使用最多十字节的 uint64，长度或标签截断必须拒绝整份索引。
    for shift in range(0, 70, 7):
        if offset == len(data):
            raise ValueError("Sophon 整数被截断")
        byte = data[offset]
        value |= (byte & 127) << shift
        offset += 1
        if byte < 128:
            return value, offset
    raise ValueError("Sophon 整数过长")


def field(data, offset, wire):
    if wire == 0:
        return varint(data, offset)
    # 未使用的定长字段也按 wire 类型跳过，不把字段正文误作下一条标签。
    if wire == 2:
        length, offset = varint(data, offset)
    elif wire in (1, 5):
        length = 8 if wire == 1 else 4
    else:
        raise ValueError("Sophon 字段编码无效")
    end = offset + length
    if end > len(data):
        raise ValueError("Sophon 字段被截断")
    return data[offset:end], end


def fields(data):
    # 切片均为视图，大型语音索引不复制每个资源块。
    offset = 0
    while offset < len(data):
        tag, offset = varint(data, offset)
        value, offset = field(data, offset, tag % 8)
        yield tag, value


def file_matches(record, expected):
    # 文件记录的字段 1、3、4 分别为名称、类型和长度。跳过块记录的正文。
    values = {tag: value for tag, value in fields(record) if tag in (10, 24, 32)}
    return values.get(10) == expected and values.get(24, 0) == 0 and values.get(32, 0) > 0


def contains_entry(stage, component, entry):
    digest = component["unpackedMd5"]
    # 使用同包内的固定文件名，清单中的字符串不能重定向到其他目录。
    if len(digest) != 32 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("Sophon 索引标识无效")
    if component["manifest"] != f"manifests/sophon/{digest}.zst":
        raise ValueError("Sophon 索引位置无效")
    data = manifest_bytes(stage / "sophon" / f"{digest}.zst", component["unpackedBytes"], digest)
    expected = entry.encode()
    return any(file_matches(record, expected) for tag, record in fields(data) if tag == 10)
