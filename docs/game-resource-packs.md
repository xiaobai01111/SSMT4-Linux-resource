# PC 游戏资源清单包

在独立资源仓库根目录运行 Python 3.11 或更新版本。以下命令从发行商读取正式发布信息和已开放的预下载目标，更新对应 `Game/` 目录中的清单。

```sh
python3 -B -m Github update --game genshin-impact
python3 -B -m Github update --game honkai-star-rail
python3 -B -m Github update --game honkai-impact-3rd
python3 -B -m Github update --game zenless-zone-zero
python3 -B -m Github update --game arknights-endfield
python3 -B -m Github update --game wuthering-waves
```

`python3 -B -m Github snapshot --game genshin-impact --output /tmp/ssmt4-genshin-snapshot` 生成独立候选。输出路径须尚不存在。`python3 -B -m unittest discover -s Github -t . -v` 运行离线测试。

## 游戏和渠道

| 游戏 | `Game/` 目录 | 渠道 |
| --- | --- | --- |
| 原神 | `Genshin Impact` | 国服官服、国际服 |
| 崩坏：星轨 | `Honkai Star Rail` | 国服官服、国际服 |
| 崩坏3 | `Honkai Impact 3rd` | 国服官服、欧美服、日服、韩服、东南亚服、繁中服 |
| 绝区零 | `Zenless Zone Zero` | 国服官服、国际服 |
| 明日方舟：终末地 | `Arknights Endfield` | 国服官服、B 服、国际服 |
| 鸣潮 | `Wuthering Waves` | 国服官服、B 服、国际服 |

## `Game/` 目录与配置

| 路径（相对于单个游戏包） | 字段与约束 |
| --- | --- |
| `sources.toml` | `type = "game"`，`id` 是 `[a-z0-9][a-z0-9_-]{0,95}` 的稳定标识，`game` 是非空显示名。顶层 `version` 是这款游戏的资源版号，发布时使用三段十进制字符串，如 `"1.0.0"`；读取时仍兼容旧的非负整数。 |
| `[entrypoints]` | `catalog` 固定写 `manifests/index.json`；`icon` 为相对图片路径，`background` 可省略。推荐根目录 `icon.webp` 和 `background.webp`。 |
| `manifests/package.json` | 交付单：`schema = 1`、`type = "game"`、`id` 和 `files`。每项记录包根相对 `path`、原始字节 `size`、小写十六进制 `sha256`。只交付配置、引用图像、安装索引、安装目标和被引用的 Sophon 压缩索引；每文件最多 32 MiB，整包最多 512 MiB。未登记图标时生成不供发现的 `package.pending.json`。 |
| `manifests/index.json` | 唯一的客户端安装索引。 |
| `manifests/releases/**/*.json` | 已固定的安装目标表。 |
| `manifests/sophon/<解压后 MD5>.zst` | 发布者的全量 Zstandard 索引；由同包交付单校验原压缩字节，再按安装目标核验解压长度和 MD5。 |
| `manifests/publisher.json` 及其引用 | 发行商索引和维护数据，不进客户端交付单，也不参与安装动作分派。 |

游戏包必须是 `Game/` 的直属目录，目录名与稳定 ID 分开。目录名以字母或数字开头，可含 Unicode 字母数字、空格、`.`、`_`、`-`，最多 180 字节；不接受绝对路径、多级路径、尾随空格/点、Windows 设备名、`Prefix` 或符号链接。不要通过改目录名来改显示名称。

`default_channel`、`default_quality` 指向默认选择键，省略等同于空值；非空默认渠道要在 `[channels.<键>]` 声明。`[channels.<键>].name` 和 `[quality_names]` 提供显示标签，[鸣潮配置](../Game/Wuthering%20Waves/sources.toml) 有完整示例。发行商入口字段可放在渠道表供发布端使用，客户端不会据此执行请求或推断可安装版本。

## 声明主程序

`[main_routine].src` 是含文件名的完整相对路径，由安装收据中的游戏目录解析。若 `src = "1/2/3/4/5/6.exe"`，默认位置为 `$HOME/.SSMT4-Linux/Game/<taskid>/<游戏目录>/1/2/3/4/5/6.exe`，主程序名为 `6.exe`。迁移数据目录后以新位置为准。旧资源未声明或默认值为空时沿用发行适配器的 `entry`。用户手动指定的主程序仍优先。

```toml
[main_routine]
src = "YuanShen.exe"

[[main_routine.overrides]]
channel = "global"
src = "GenshinImpact.exe"
```

每个覆盖项可填写 `channel`、`install_kind` 或两者。安装方式使用 `files`、`sophon`、`archive` 或 `installer`。同时命中时，双条件优先于单条件，最高优先级有多条命中就终止发布。生成目标时会核对直装文件表或 Sophon 全量索引中的精确路径与非零大小，归档和向导要求入口与适配器验收的路径一致。解析后的路径写入目标清单的 `entry`，供安装验收和启动共用。

## 手动风控处理

用户在 **游戏设置 → 安装 → 风控处理** 中预览、应用整套或还原整套。规则使用有序的 `[[risk_control.rules]]` 表数组。所有 `path` 都相对于收据中的游戏目录，即使主程序在深层目录，`./Hello.exe` 也位于游戏根。正式资源包即使没有规则，也要写出 `[risk_control]` 和 `rules = []`。每个 TOML 表前用一句中文说明用途，各类风控动作的参数以注释模板保留在同一文件中。新增第一条规则时，填写模板并删除 `rules = []`，再取消该规则的注释。旧包省略此表时仍按无规则读取。每条规则都可以用字符串数组 `channels`、`qualities`、`versions` 筛选，三项同时匹配才生效。版本与已安装版本精确比较，旧安装也可手动处理。

| `action` | 声明与效果 |
| --- | --- |
| `disable` | 指定 `path`，将原名改为同目录的 `<原名>.disable`。重名会报告冲突。 |
| `install` | 指定 `path`、`url`、字节数 `size`、64 位小写十六进制 `sha256`。资源作者须提供可核验来源的 HTTPS 地址，测试可用字面回环 HTTP。客户端校验通过后写入，已有文件会保留原件。 |
| `middleware` | 可写 `required = false` 仅提示 Mod 管理尚未支持。默认必需，只要命中就阻止整套应用。 |
| `launcher` | 指定 Windows 包装程序的 `path`，每套只允许一个。可来自游戏自身或同套 `install`。应用后，运行时向包装程序传入游戏路径和原参数，沿用游戏的 Wine/Proton 环境以及用户的外层包装。缺少前置时在设置中提示处理。 |
| `set_field` | 指定 UTF-8 文件的 `path`、`format`（`json` 或 `toml`）、`key_path`、`from` 和 `to`。键路径接受字段名和从 0 开始的数组下标。原值与类型均须匹配。 |
| `replace_text` | 指定 UTF-8 文件的 `path`、字符串 `from` 和 `to`。`match` 为 `whole_line`（默认）或 `literal`，`expected_matches` 默认为 1。命中次数与声明不符时整套报错。 |

例如，资源作者可以声明只在样例版本修改一个字段。其他键、空白和换行保留。

```toml
[[risk_control.rules]]
action = "set_field"
versions = ["1.2.3"]
path = "./settings.json"
format = "json"
key_path = ["ABC"]
from = "123"
to = "456"
```

预览显示命中顺序、文件、下载量和启动前置。安装游戏与普通启动均不会自动应用文件规则。应用后由本地回执固定启动前置和文件结果，游戏校验接受已登记的变更。还原可在资源下线后执行，已被玩家改动的文件会报告冲突并保留现场。测试包装器只用于验收调用顺序，登记正式前置需要核实相应游戏版本、工具来源和文件摘要。

## 通用安装清单

- **[索引示例](../Game/Wuthering%20Waves/manifests/index.json)**：顶层严格使用 `schema: 2`、`type: "game-install"`、`gameId` 和 `releases`。`gameId` 与配置和交付单一致。每条 `releases` 含 `selection`、`path`、`sha256`；同一渠道和画质只能登记一条，目标路径不可重复。`path` 从游戏包根计算，且必须在 `manifests/releases/` 中；摘要必须与 `package.json` 完全一致。`releases: []` 表示只有游戏资料。
- **选择**：`selection` 精确包含 `channel`、`quality`、`version`。渠道和画质键为空字符串时表示不区分，否则以 ASCII 字母或数字开头，允许后续 ASCII 字母数字、下划线、连字符，最多 96 字节。版本是原样展示和核对的非空、无控制字符的字符串，去除首尾空白后不得变化，最多 256 字节，不强制 SemVer。
- **[目标示例](../Game/Wuthering%20Waves/manifests/releases/cn/HD.json)**：顶层严格使用 `schema: 1`、`type: "game-install-target"`、`gameId`、`selection`、`entry`、`assets` 和 `install`。游戏 ID 和整个选择必须与索引一致。`entry` 是最终安装树中的相对入口。资产记录含 `path`、同内容镜像 `urls`、无符号 64 位字节数 `size`、`hash`。`hash` 必须是 `{"sha256":"…"}` 或 `{"md5":"…"}`，优先用 SHA-256；MD5 仅核验发布者给出的整文件，不能授权跨镜像保留部分下载。地址使用无登录凭据的 HTTPS（本机测试可用字面回环 HTTP）。
- **安装动作**：`{"kind":"files"}` 直接部署文件树，入口必须在资产表；`archive` 需要 `format`（`zip`、`7z`、`rar5` 或 `tar`）、按顺序覆盖所有资产的 `parts`、包装根 `root`（`"."` 表示无包装）和准确的总解包字节 `unpackedBytes`；`installer` 需要显式 `setup` 和最终入口的 `entrySha256`，归档也可以同时声明这两个字段。运行向导前须由用户确认。没有隐式执行、通用命令或游戏 ID 特判。
- **Sophon 首装**：`install.kind` 为 `"sophon"`，`assets` 为空；每个 `components` 成员登记 `manifest`（同包相对路径）、`unpackedBytes`、`unpackedMd5` 和不含查询串的 `chunkPrefix`。单个索引展开最多 32 MiB、每个目标合计 128 MiB。客户端冻结时展开校验通过的全量索引，下载独立块，逐文件重组并核对整文件 MD5；不执行上游脚本，不使用旧归档或差分。

正文路径以 `/` 分隔，保留原始拼写；拒绝父目录、链接、Windows 设备名、大小写/Unicode 折叠后冲突的文件树和不同内容争用同一路径。列表阶段检查索引与交付单，接单冻结时再验证所选目标的确切字节、身份、路径和安装动作。不要把发行商的字段、脚本或预下载记录直接填入安装清单。

## 当前发布范围

- 鸣潮发布三个区服、三档画质的通用直装目标。发布工具读取厂商原始索引并生成可验证的完整文件列表；客户端不解析厂商格式。
- 原神、星轨、崩坏3、绝区零发布官方正式服 Sophon 全量安装目标。默认选国服中文、其他已发布渠道英语语音（若有）；不重复安装 mini 语音。差分、预下载和旧归档只供维护。旧客户端不支持 `sophon`，先升级启动器，再同步新版资源。
- 终末地三个区服以官方正式版 `game_files` 为凭据发布完整直装目标；交付包含 `game_files` 自身。已用三服公开文件地址和同版 ZIP 目录核对 `1.6.4` 的入口与文件覆盖。卷和预下载差分留在维护快照，临时签名不入库。

发布方需先取得可验证、受支持的介质再生成规范目标。旧索引与此协议不兼容；更新客户端后同步新版资源包，无须重装已有游戏。
