# 资源目录

本目录用于存放 SSMT4-Linux 项目所需的资源文件。

各清单的 `sources.toml` 顶层 `version` 使用不带 `v` 的三段版本字符串，例如 `"1.0.0"`，与上游版本及交付清单的 `schema` 分开。

 'DXVK' 该目录存放DXVK家族URL的配置信息


## 程序发布

[`SSMT4-Linux/sources.toml`](SSMT4-Linux/sources.toml) 的顶层 `version` 是不带 `v` 的 SemVer 字符串，例如 `"1.0.0"`。`[Release.Notes].body` 填写本版面向用户的 Markdown 正文，可使用 TOML 多行字符串。它不是普通资源清单，不需要为此修改资源总索引。

先提交并推送这份清单，再在主仓库的 `release-resource.rev` 中记录该提交的完整 SHA。主仓库以 `v<version>` 标签发布，说明取自同一提交；未提交的清单编辑不会进入构建。

## 3DMigoto 资源来源

[`3DMigoto/sources.toml`](3DMigoto/sources.toml) 登记 XXMI 公共运行库，以及 GIMI、SRMI、WWMI、ZZMI、HIMI、EFMI 导入器。各包按自己的 GitHub Release 标签匹配 Windows x86_64 ZIP 附件；不在本仓库镜像归档，也不包含 SSMT4 的 Bridge。

每个导入器的 `game_id` 引用 `Game/<游戏目录>/sources.toml` 的顶层 `id`，表示该包对应的游戏，不使用目录名或发行商的渠道标识。未登记的游戏不声明导入器支持；`xxmi-libs` 是公共依赖，不填 `game_id`。

资源检测会自动发现这份一级目录清单，无须在总索引逐条登记；更新已有清单时需同时提高子清单和总索引版本。包下载、安装和游戏启动由客户端处理。

## Mod 网站来源

[`Mods/sources.toml`](Mods/sources.toml) 登记 GameBanana 和 Nexus Mods 的 API、网页地址、附件下载主机和各游戏在站点内的标识。`games` 的键是游戏资源的稳定 `id`；站点未登记的游戏只显示已有来源。`websites` 可登记只供浏览器打开的其他网站。

首次发布或修改 Mod 清单时，同时提高总索引版本；后续修改还要提高 Mod 清单版本。Nexus API 密钥、网页签发的下载许可只由各客户端处理，不放入资源仓库。

## 游戏清单更新

`Game/<游戏目录>/` 使用统一的 [目录、字段和安装清单协议](https://github.com/xiaobai01111/SSMT4-Linux-resource/blob/9007127d8d082c2a426fe61efc7868fe196eadb5/docs/game-resource-packs.md)。客户端按固定 Git 提交和 `manifests/package.json` 校验数据，只解析规范安装清单；`Github/` 中的发布工具负责转换各发行商的原始数据，不在客户端执行。

游戏图标和背景分别使用 `icon.webp`、`background.webp`，保留原始尺寸，图标无损编码，背景有损压缩。替换素材时在 `sources.toml` 的 `entrypoints` 登记路径。修改配置、图像或安装清单时，同一提交内更新 `manifests/package.json` 中对应的字节数与 SHA-256；离线检查会在发布前核对交付单。

《异环》发布游戏资料及[官网国服 PC](https://yh.wanmei.com/download/index.html)正式数据清单。`python3 -B -m Github update --game neverness-to-everness` 追踪正式分支，核对官网 `ResList` 的 MD5，写入 `Game/Neverness to Everness/manifests/publisher.json` 及 `cn/formal.json`。维护清单包含独立文件、`PatcherPak` 内成员的偏移和摘要、可选资源包，不包含游戏二进制或预下载补丁。现有客户端不能读取 `PatcherPak`，因此该清单不是内置下载选项；已有国服游戏目录可以手动选择根目录内的 `Client/WindowsNoEditor/HT/Binaries/Win64/HTGame.exe` 导入，导入不代表启动已验证。

需要由官方启动器拉起游戏的渠道，可在 `[channels.<渠道>.prefix_launcher]` 声明显示名 `name`、相对于 Wine `C:` 根目录的可执行文件 `path`（用 `/` 分隔），以及可选的安装器描述符 `installer`（包根相对 JSON 路径）。客户端按**已安装渠道**读取，通过同包 `manifests/package.json` 校验描述符；有描述符时可以在应用内手动下载官方安装器，不会自动执行，运行游戏仍使用已安装的启动器。没有描述符时不会打开浏览器，未声明前置启动器的渠道保持原启动方式，完整游戏安装清单及其入口不变。

终末地国服官服、B 服和国际服均把各自的官方启动器安装包作为唯一首装下载。用户确认后，在官方向导中可保留默认的 `C:` 安装位置，也可把**启动器**装到确认页显示的 `G:\Arknights Endfield`。SSMT4 校验并记录实际安装位置的 `Launcher.exe`；游戏下载、更新和启动由它负责。已有任务继续使用接单时的清单。

终末地发布器把 `[channels.<渠道>].prefix_entry` 写入安装器目标的 `install.prefixEntry`，不是旧的 `prefix_launcher`。这里填写相对于受管 Wine `C:` 根目录（`drive_c`）的精确 `.exe` 路径，使用 `/` 分隔，不带盘符或 `./`。`[main_routine].src` 仍是 `G:` 游戏目录内的备用入口；两处使用同一个 `entrySha256` 验收。

鸣潮各渠道、各版本可在 **游戏设置 → 安装 → 风控处理** 中预览、应用或还原整套。需要支持省略 `set_field` 原值和 `steam_deck` 的 SSMT4-Linux 客户端。应用时将已有 SDK 配置中的 `KR_ChannelId` 设为字符串 `"205"`，并为该游戏启用 `STEAMDECK=1` 和 `SteamOS=1` 启动默认值。缺少配置文件或字段时不会创建它们，整套应用会失败；普通安装和启动不会自行应用。

在本仓库根目录使用 Python 3.11 或更新版本。在线发布时 HoYoPlay 使用 `zstd`，终末地使用支持 NSIS 的 `7z` 读取安装包中启动器的 SHA-256，《异环》使用 OpenSSL 读取官网 `ResList` 元数据；不执行厂商程序。

```sh
python3 -B -m Github update
python3 -B -m Github update --game wuthering-waves
python3 -B -m Github snapshot --game wuthering-waves --output /tmp/wuwa-snapshot
python3 -B -m unittest discover -s Github -t . -v
```

`update` 默认生成全部已登记游戏的候选。各适配器拉取上游并校验候选，然后与 `Game/<游戏目录>/manifests/` 逐文件比对。仅写入新增或内容改变的文件，移除候选中不再包含的条目，未变文件不重写。某款游戏拉取或校验失败时保留旧清单、继续处理其他游戏，最后报告失败。`snapshot` 只生成供对比的候选，不修改本地清单。

游戏交付内容有变化时，`update` 将该游戏 `sources.toml` 的补丁版号加一，如 `"1.0.0" → "1.0.1"`，并同步更新交付单中的配置摘要和字节数。相同内容重复运行时保留已有版号。总索引和其他资源各自独立。

统一的 [GitHub Actions 工作流](.github/workflows/game-resources.yml) 每天 00:17 UTC（北京时间 08:17）定时运行一次，也可手动触发。仅默认分支可发布，工作流将有变化的游戏清单与对应配置放在同一提交中。拉取请求只运行离线测试。

需自动更新的游戏在 [UPDATERS](Github/sync.py) 登记稳定 ID、资源目录名和生成函数。生成函数先生成完整候选，再写交付单；只有安装目标符合客户端协议时才加入安装索引。
