# 3DMigoto 组件发布

从资源清单 `1.0.6` 开始，支持签名清单的启动器会按 [sources.toml](sources.toml) 中的 `[release_selection]` 选择 Overtone、微软 DXC 和 ReShade。更新这些组件无需重新构建启动器。新增文件类型、调整 DLL 文件名或变更启动协议仍需要主程序支持。

## 更新 Overtone

1. 从上游核对运行库的版本、发布时间、发行页及三个独立 DLL 的字节数和 SHA-256。按原格式追加一个 `[[overtone_releases]]`。版本号不带 `runtime-v` 前缀。保留所有已有记录，暂停的下载和离线缓存会用到它们。
2. 将 `[release_selection].overtone` 指向新版本。保留 `[sources.overtone]` 和 `[sources.overtone_compiler]` 中的兼容版本，旧启动器仍读取这两组字段。
3. 提高本清单及 [总索引](../resource/sources.toml) 的顶层版本。已有子清单仅在总索引升级时检查更新。回退时也要提高这两项版本，只将活动选择改回上一个已批准的发行版本。
4. 在资源仓根目录运行下列命令。核对差异后，按仓库流程提交并发布同一快照。

```sh
python3 -B -m Github.migoto sign
python3 -B -m Github.migoto verify
python3 -B -m unittest discover -s Github -t . -v
git diff --check
```

签名命令用 OpenSSL 读取仓库外的 `~/.local/share/ssmt4-signing/3dmigoto-v1.pem`，可通过 `--key` 指定同一密钥的其他存放位置。私钥须仅本人可读，请离线备份，禁止提交。公钥已随启动器固定，更换密钥需要先更新启动器。验证和测试只需要公钥。

签名头是首行注释，签名覆盖域标识及其余所有原始字节。请保持 UTF-8 和 LF 换行，调整任何字段、注释或空白后都要重新签名。只发布清单和签名，不将运行库或私钥放进资源仓。桌面更新资源后按需下载组件，已部署的旧版本需要退出游戏、取消旧部署，再部署新版本。

## 其他组件与仓库地址

- DXC 追加到 `[[overtone_compilers]]`，调整 `[release_selection].compiler`。分别核对微软 ZIP 的 SHA-256 与其中 x64 `dxcompiler.dll` 的 `runtime_sha256`。
- ReShade 追加到 `[[reshade_releases]]`，调整 `[release_selection].reshade`。分别核对完整附加组件安装器与解包出的 `ReShade64.dll`。保留旧客户端使用的 `reshade-addon` 条目。
- ProjectBunny、WWMI-DX12 和 ZZMIDX12 的版本与适配参数沿用现有 `[[sources]]` 规则。只改版本时无需添加仓库路由。
- 如果发行仓库或 GitHub 地址模板改变，保留原始 `[github_releases]` 和仓库映射，追加完整的 `[[release_routes]]`。在 `[release_routes.github_releases]` 中填写三种地址模板，并分别为上述三个仓库提供 `[[release_routes.sources]]`，包含 `id`、`name`、`repo` 及 `[release_routes.sources.assets].x86_64`。新任务使用最后一组，历史任务继续匹配原来的来源。

首次交付时需让新版启动器随包携带已签名的资源快照。旧客户端可继续使用兼容版本，需要升级一次主程序才能使用之后的签名发行选择。
