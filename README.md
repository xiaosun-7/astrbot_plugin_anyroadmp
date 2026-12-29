<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner.png">
  <img src="docs/assets/banner.png" alt="AnyRoadMP 驾驶助手 · AstrBot 插件：官方字标、欧洲实时路况地图、司机定位与本周里程榜，并展示服务器状态、司机档案、榜单中心、活动公告、赏金任务、主播与机构、游戏时间，以及可选开放 API 的更多搜索。">
</picture>

<p>
  <img alt="Version 1.3.2" src="https://img.shields.io/badge/version-1.3.2-2bb673?style=flat-square">
  <a href="https://github.com/xiaosun-7/astrbot_plugin_anyroadmp/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/xiaosun-7/astrbot_plugin_anyroadmp/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="AstrBot 4.x" src="https://img.shields.io/badge/AstrBot-4.x-4B8BBE?style=flat-square">
  <img alt="MIT License" src="https://img.shields.io/badge/license-MIT-ff9b54?style=flat-square">
</p>

**让 AnyRoadMP 的服务器状态、实时路况、司机档案、排行榜和社区动态，都能在 AstrBot 聊天窗口里直接查到。**

由 **小孙** 维护。查询功能、业务分层与聊天体验围绕 AnyRoadMP 的公开数据实现。

> **特别致谢｜BGYdook 的 tmp-bot 机器人**  
> 感谢 **BGYdook**（GitHub：[@BGYdook](https://github.com/BGYdook)）开源分享 [AstrBot-plugin-tmp-bot](https://github.com/BGYdook/AstrBot-plugin-tmp-bot)。这个 tmp-bot 机器人为本项目提供了 AstrBot 插件的实现思路与交互参考，是 AnyRoadMP 机器人立项与设计的重要灵感来源。BGYdook 的创意、分享与开源精神值得被认真记住；AnyRoadMP 的查询、排版与卡片均为独立实现，未获得 BGYdook 对本项目的背书。

这是一个面向 [AnyRoadMP](https://anyroadmp.com/) 的 AstrBot 社区插件。无需登录、无需填写 API Key：安装后直接发送 `帮助` 就能开始使用。查询结果经过重新排版，为手机聊天界面优化；不会把大段原始 JSON 丢进群里。

> 非官方项目。公开数据来自 AnyRoadMP 网站的公开 JSON 接口；「更多搜索」通过其官方开放 API 提供。项目与 AnyRoadMP 官方、AstrBot 官方均无从属或背书关系。

## 图片预览

`服务器`、`路况`、`位置` 默认回复带有 AnyRoadMP 官方品牌标识与配色的 PNG 卡片，手机上不用眯眼读坐标和列表。下面是在本机用当天真实公开数据渲染的示例；在线车辆列表本身不包含昵称，因此位置卡直接显示公开司机编号。

<p align="center">
  <img src="docs/assets/card-servers.png" width="31%" alt="服务器图片卡：炭黑渐变背景、AnyRoadMP 官方品牌字标、公开节点在线司机与节点列表。">
  <img src="docs/assets/card-traffic.png" width="31%" alt="路况图片卡：228 辆在线车辆的欧洲分布图、按车辆密度着色的热区、热门城市估算排行。">
  <img src="docs/assets/card-location.png" width="31%" alt="位置图片卡：司机实时位置、X/Z 坐标、朝向示意、北京时间与数据新鲜度。">
</p>

---

## 功能亮点

- **开箱即用，零配置查询。** 默认直连 `https://anyroadmp.com`，安装后即可查询公开资料；不开启「更多搜索」也能使用绝大多数功能。
- **群聊免 `@` 直接查。** 直接发送 `查询 7021` 或 `帮助` 即可，不用先 `@` 机器人或加前缀；只接管开头命中指令的群消息，普通聊天不受影响。
- **为高频查询提速。** 热点结果内存直出，过期后先回旧结果、后台刷新；启动时后台预热常用页面和最近绑定司机，重载后还能恢复尚未过期的公开缓存。详见[查询加速](#查询加速)。
- **关键结果直接出图，也可按需切回文字。** `服务器`、`路况`、`位置` 各自默认生成 1080 像素宽的官方品牌 PNG 卡片：页眉只留官方字标，状态胶囊与标签文字按实际字形光学居中；路况卡把公开车辆坐标叠加到欧洲示意底图，用四档颜色显示相对密度。也可在配置面板逐条切换为「文字展示」。某条选文字后不会为它启动 Pillow 绘制，另外两条保持原设置。图片渲染失败、缺少 Pillow 或中文字体时自动保留原来的文字回复。
- **真正属于“你”的绑定。** 绑定按「平台适配器 + 发送者」保存。同一个人在同一个机器人下切换群聊或私聊仍能直接发送「查询」；群友之间互相看不到、也改不了对方的绑定。
- **不只是把接口搬进聊天室。** 服务器在线人数、热门城市、游戏时间、司机档案、驾照与信誉、各类榜单、活动详情、公告、任务、主播和机构都有专门的中文排版。
- **只做只读查询。** 所有命令都是 GET 查询，不包含注册、下单、付款或修改账号资料。本地持久化的是你自己的司机号绑定，以及可关闭的公开查询缓存。
- **「更多搜索」按需启用。** 在聊天里叫「更多搜索」，底层通过 AnyRoadMP 开放 API 提供。需要昵称找司机、按名称找车队或按标签查看车队时，可配置 Ed25519 Key ID 与私钥路径；关闭开关时不会读取凭据。
- **为长期维护而组织。** 网络层、签名、缓存、绑定、命令解析、输出格式与 AstrBot 入口彼此解耦；核心逻辑可以脱离 AstrBot 测试，也可以被其他机器人框架复用。

## 命令一览

在群聊或私聊直接发送即可，不需要机器人名前缀，也不需要先 `@` 机器人或加唤醒词。例如查询司机直接发 `查询 7021`。中英文常用别名均可用；旧版 `armp ...` 写法保留兼容，日常使用下面的直接写法即可。

### 个人资料与绑定

| 发送内容 | 作用 |
| --- | --- |
| `绑定 <司机号>` | 验证公开账号存在后，把当前账号绑定到该司机；再次绑定会更新 |
| `我的绑定` | 查看当前账号绑定的司机与绑定时间 |
| `解绑` | 解除当前账号的绑定；未绑定时发送也不会报错 |
| `查询 [司机号]` | 查看档案、驾照、信誉与最近行程；不填司机号时使用已绑定账号 |
| `位置 [司机号]` | 在实时在线车辆中查找司机；不填司机号时使用已绑定账号 |

司机号是 AnyRoadMP 个人主页上的短编号，例如 `8393`，不是 Steam ID，也不需要带 `#`。绑定只是保存「你在聊天平台的身份 → 公开司机号」的本地映射。

### 排行与在线状态

| 发送内容 | 作用 |
| --- | --- |
| `排行 [周\|月\|总] [里程\|趟数\|积分] [页码]` | 司机排行榜，默认本周、里程、第 1 页 |
| `车队榜 [周\|月\|总] [里程\|趟数\|积分] [页码]` | 车队排行榜，默认规则同上 |
| `救援榜 [周\|月] [页码]` | 道路救援热心榜，默认本周、第 1 页 |
| `服务器` | 查看各服务器在线司机数与运行状态 |
| `路况` | 根据实时在线车辆查看热门城市分布 |
| `时间` | 根据服务器实时数据估算当前游戏内时间 |

参数顺序可以灵活调整。例如以下三条等价：`排行 周 里程 2`、`排行 里程 周 2`、`排行 2 周 里程`。

### 社区、活动与任务

| 发送内容 | 作用 |
| --- | --- |
| `活动 [序号或 ID]` | 不带参数查看活动列表；带序号或活动 ID 查看详情 |
| `公告 [序号或 slug]` | 不带参数查看公告与动态；带序号或 slug 查看正文 |
| `任务 [服务器 ID]` | 查看赏金任务与共享任务；不填服务器时使用默认服务器或服务端选择 |
| `主播` | 查看官方推荐主播列表 |
| `机构` | 查看官方机构、招募状态与在任人数 |

### 更多搜索：找司机、找车队

以下三条命令归在帮助菜单的「更多搜索」里，需要管理员在插件配置中启用对应开关并登记公钥；普通公开查询不受开关影响。

| 发送内容 | 作用 |
| --- | --- |
| `找司机 <昵称关键词>` | 按昵称关键词搜索公开司机 |
| `找车队 <名称关键词>` | 按名称关键词搜索车队 |
| `车队 <标签>` | 按标签查看车队详情，例如 `车队 CITG` |

> `服务器`、`路况`、`位置` 默认回复图片，可在插件配置中分别改为文字展示；图片不可用时自动回退为同内容的文字。其余命令继续使用适合纯文本聊天的排版，不同客户端上的换行与 Emoji 宽度可能略有差异。

## 安装

### 环境要求

- AstrBot `4.13` 及以上、`5` 以下（`metadata.yaml` 中已声明）。
- Python `3.10` 或更新版本。
- 运行依赖：`aiohttp>=3.9,<4`、`cryptography>=42`、`Pillow>=10.4,<14`，见 [`requirements.txt`](requirements.txt)。
- 图片卡片需要中文字体：Windows 通常自带微软雅黑，无需额外步骤；Debian/Ubuntu 可执行 `sudo apt-get install fonts-noto-cjk`。也可用 `ANYROADMP_CARD_FONT_BOLD`、`ANYROADMP_CARD_FONT_REGULAR` 指向自定义的粗体、常规字体文件；找不到字体时仍可查询，只是回复文字卡片。

### 方式一：放入插件目录（推荐先这样本地运行）

将本仓库文件夹放到 AstrBot 的插件目录，或者下载仓库 ZIP 后解压，并确认文件夹名为 `astrbot_plugin_anyroadmp`：

```text
AstrBot/
└── data/
    └── plugins/
        └── astrbot_plugin_anyroadmp/
            ├── main.py
            ├── metadata.yaml
            ├── _conf_schema.json
            ├── requirements.txt
            └── armp_bot/
```

随后重启 AstrBot，或在 WebUI 的插件管理中重载插件。首次加载时 AstrBot 会按 [`requirements.txt`](requirements.txt) 处理依赖；也可以在当前 AstrBot 所使用的 Python 环境中手动执行：

```bash
python -m pip install -r requirements.txt
```

### 方式二：从 GitHub 安装

在 AstrBot 插件管理中通过仓库地址 `https://github.com/xiaosun-7/astrbot_plugin_anyroadmp` 安装；也可以直接下载仓库 ZIP 解压后按方式一放入 `data/plugins/astrbot_plugin_anyroadmp`，或用 Git 克隆：

```bash
git clone https://github.com/xiaosun-7/astrbot_plugin_anyroadmp.git
```

[`metadata.yaml`](metadata.yaml) 已填写仓库地址与作者署名，方便插件管理器检查更新和跳转。

### 验证是否装好

在私聊或群里（无需 `@`）直接发送：

```text
帮助
```

能看到「AnyRoadMP 驾驶助手」帮助卡片，就说明入口注册成功。再试一条不需要任何配置的实时查询：

```text
服务器
```

## 插件配置

在 AstrBot WebUI 的插件配置页中修改即可。**只做公开查询时不用改任何选项。**

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `api_base` | `https://anyroadmp.com` | 公开查询使用的站点根地址，通常无需修改 |
| `default_server` | 空 | 「任务」未指定服务器时优先使用的默认服务器；留空则由服务端选择或使用当前默认节点 |
| `display_servers` | `图片展示` | 「服务器」的回复样式，可选 `图片展示` 或 `文字展示`；选文字后不为该命令启动图片绘制 |
| `display_traffic` | `图片展示` | 「路况」的回复样式，可选 `图片展示` 或 `文字展示`，与另外两条命令独立生效 |
| `display_location` | `图片展示` | 「位置」的回复样式，可选 `图片展示` 或 `文字展示`，与另外两条命令独立生效 |
| `api_timeout_seconds` | `10.0` | 单次请求超时秒数，限定在 2–30 秒 |
| `cache_ttl_seconds` | `30` | 公开结果保持新鲜的秒数，0–600；设为 `0` 关闭全部缓存、持久缓存与预热 |
| `cache_stale_seconds` | `90` | 刚过期时先回旧结果并在后台刷新的宽限窗口，0–600；实际宽限还受短时效上限约束，详见下文 |
| `cache_persistence_enabled` | `true` | 正常重载或停止时将仍有效的公开结果保存到插件数据目录，下次启动恢复；只保存公开响应 |
| `startup_warmup` | `true` | 加载后在后台预热常用公开页面和最近绑定司机；不阻塞启动，失败不影响查询 |
| `leaderboard_page_size` | `10` | 排行榜每页条数，限定在 3–20 |
| `event_limit` | `5` | 「活动」列表默认展示条数，限定在 1–10 |
| `task_limit` | `5` | 「任务」列表默认展示条数，限定在 1–20 |
| `use_system_proxy` | `false` | 是否让 HTTP 客户端读取 `HTTP_PROXY`、`HTTPS_PROXY` 等系统代理环境变量 |
| `open_api_enabled` | `false` | 是否启用「更多搜索」命令；面板里的开关标题为“启用「更多搜索」” |
| `armp_key_id` | 空 | 「更多搜索」的 Key ID；不是私钥正文 |
| `armp_private_key_path` | 空 | Ed25519 私钥 PEM 的路径；可写绝对路径，相对路径以插件数据目录为基准 |
| `open_api_base` | `https://anyroadmp.com/open/v1` | 仅「更多搜索」使用的接口根地址，通常无需修改 |

补充说明：

- 公开查询默认缓存 30 秒；路况、游戏时间等实时数据的新鲜期最多 5 秒，服务器列表最多 10 秒，用于定位的城市目录至少保留 300 秒（配置更大的缓存时间时按配置值），以免频繁请求变化较慢的大目录。`cache_ttl_seconds = 0` 时不做缓存、不读写磁盘快照，也不启动预热。
- 超时、条数等数值即使手工写入越界值，也会被收敛到安全范围；非 HTTP(S) 的基址会在初始化时直接报配置错误。
- 布尔开关兼容 `true/false`、`on/off`、`1/0` 等手工配置写法。
- 回复样式在面板中直接选择「图片展示」或「文字展示」，修改后保存并重载插件生效。手工编辑配置时，`image` / `text`、对应中文选项以及 `true/false`、`1/0`、`on/off` 等写法也可识别；无法识别的值按默认的图片展示处理。图片渲染失败或运行环境缺少 Pillow、中文字体时仍会自动回退为文字，无需手工切换。

### 查询加速

默认配置已经启用以下优化，不需要申请任何额外服务：

1. **热查询内存直出。** 同一实例内，结果还在新鲜期时直接排版返回，不等待外站；相同页面同时到达时共用一次请求。
2. **过期无感刷新。** 新鲜期结束后，在宽限期内的旧结果先立即返回，同时只启动一次后台刷新。宽限最多为「新鲜期 × 3」且不超过 `cache_stale_seconds`；路况与游戏时间最多宽限 10 秒，避免把过时位置当成实时信息。后台失败时保留宽限期内的旧快照并短暂冷却，宽限期结束或配置 `0` 后恢复为等待新结果。
3. **启动后台预热。** 插件加载完成后预取服务器、路况、时间、活动、公告、任务、榜单等常用页面；已绑定司机只预取其 `driver_id` 对应的档案三段资料，不额外查询或猜测任何人的司机号。预热并发受限，失败不影响正常使用；插件停止或重载时取消未完成的后台任务。
4. **绑定后更快取档案。** 绑定成功就记住账号对应的 `driver_id`，之后查档案时四段公开资料同时发出请求，不再串行等待司机号解析，加入日期等字段仍照常显示。绑定成功会在后台预热该司机的档案。
5. **复用连接与缓存。** 使用原生异步 HTTP 连接器，启用连接池、DNS 缓存和 Keep-Alive；正常停止时把未过期的公开响应原子写入插件私有目录的 `public_cache.json`，重开后直接恢复。

在本机 2026-12-28 的只读实测中，外站冷查询约 4–6 秒；同一进程内已绑定档案的缓存热查询中位数约 **0.07 毫秒**，热定位约 **0.13 毫秒**，过期宽限内的档案查询约 **1.1 毫秒**，关闭重开后读磁盘快照查询服务器约 **0.08 毫秒**且未新建 HTTP 连接。这些是业务层耗时，不含 QQ、SnowLuma 与 AstrBot 的传输开销，也会随机器负载与命中状态变化；首次访问一个没有预热的页面仍取决于外站响应速度。

## 启用「更多搜索」

「更多搜索」是面向聊天用户的功能名，在 AnyRoadMP 官方文档里对应“开放 API”。按以下步骤配置：

1. 按 [AnyRoadMP 开发者文档](https://anyroadmp.com/developers/api) 申请或创建开放 API 凭据，登记你的 Ed25519 公钥，并确认对应应用已获得公开读取权限。
2. 把 **Ed25519 私钥 PEM 文件**放到仓库之外的安全位置。推荐放在插件私有数据目录，例如 `data/plugin_data/astrbot_plugin_anyroadmp/secrets/open_api.pem`，并限制为仅运行 AstrBot 的系统账号可读。
3. 在插件配置中填写 `armp_key_id` 和 `armp_private_key_path`。使用上面的推荐位置时，路径写相对值 `secrets/open_api.pem`。
4. 打开 `open_api_enabled` 并重载插件，再试 `找司机 <关键词>`。若鉴权提示不通过，检查 Key ID、登记的哪一把公钥与本地私钥是否为同一密钥对。

私钥只在本地参与请求签名，不会写入插件配置值，也不会通过聊天消息返回。**不要把私钥、绑定文件或任何真实凭据提交到 Git、贴进 Issue 或发到群里。** 一旦怀疑泄露，应立即在服务方侧撤销对应公钥并更换密钥对。

## 绑定、隐私与数据边界

| 数据 | 保存位置 | 说明 |
| --- | --- | --- |
| 司机号绑定 | `data/plugin_data/astrbot_plugin_anyroadmp/bindings.json` | 由 AstrBot 管理的插件私有数据目录；原子写入，按绑定键隔离 |
| 公开查询缓存 | 进程内存；可选落盘到同一私有目录的 `public_cache.json` | 仅公开 GET 响应及其时间信息；不保存私钥、签名请求、聊天内容或绑定；TTL 设为 0 时关闭；可单独关闭持久化 |
| 「更多搜索」私钥 | 管理员指定的位置 | 插件只保存路径，读取用于本地签名；不会进入仓库或绑定文件 |

**绑定键是怎样形成的？** 对正常提供发送者 ID 的平台，键为 `<平台适配器 ID>:<发送者 ID>`。因此：

- 同一个人在同一个机器人下，无论在群 A、群 B 还是私聊，都共享同一份绑定，可以直接发送「查询」或「位置」。
- 同一个群里的另一位成员拥有不同的键，看不到、也不能解绑别人的绑定。
- 同一个聊天平台接入两个不同的机器人适配器时，两份绑定也彼此独立。
- 若极少数适配器不提供发送者 ID，则退回使用 AstrBot 的会话标识 `unified_msg_origin` 按会话隔离，避免把所有人混在同一份绑定里。

解绑只会删除你当前账号的那一条本地映射，不会修改 AnyRoadMP 网站上的司机资料。公开查询不需要提供你的聊天平台账号、密码或 Cookie。

## 项目结构

```text
astrbot_plugin_anyroadmp/
├── main.py                     # AstrBot 入口：直接命令注册、生命周期、用户隔离键
├── metadata.yaml               # AstrBot 插件元数据
├── _conf_schema.json           # WebUI 配置面板定义
├── requirements.txt            # 运行依赖
├── pyproject.toml              # Ruff 静态检查与格式化配置
├── README.md / CHANGELOG.md    # 使用文档与版本记录
├── LICENSE                     # MIT 许可证
├── armp_bot/
│   ├── __init__.py             # 稳定公共导出与版本号
│   ├── config.py               # 配置解析、范围校验、不可变 Settings
│   ├── errors.py               # 面向用户的领域异常
│   ├── commands.py             # 直接指令、别名及旧版前缀兼容解析
│   ├── client.py               # 异步 HTTP 连接池、公开缓存与快照、有限重试、签名请求
│   ├── signer.py               # Ed25519 规范请求与签名
│   ├── cache.py                # TTL、过期无感刷新、single-flight、快照与失败冷却
│   ├── bindings.py             # 按用户隔离的原子 JSON 绑定存储
│   ├── formatters.py           # 聊天友好的中文卡片与排版
│   ├── cards.py                # 服务器、欧洲车辆热区路况与位置 PNG 卡片（懒加载 Pillow）
│   ├── assets/                 # 随包分发的官方品牌标识与欧洲静态底图
│   └── service.py              # 命令分发、并发编排、绑定后预热与生命周期
├── scripts/smoke.py            # 只读联网冒烟与离线检查
├── scripts/build_map_asset.py  # 由 Natural Earth 公版边界重建欧洲底图（仅开发时）
├── tests/                      # 标准库 unittest，无需 pytest
├── docs/                       # 矢量横幅、PNG 卡片预览、验收记录
└── .github/workflows/tests.yml # Python 3.10 / 3.12 / 3.13 CI
```

调用链很短：`main.py` 把 AstrBot 事件转换为 `(指令文本, 绑定键)`，交给 `AnyRoadMPService`；业务层通过 `AnyRoadMPClient` 取数据，再由 `formatters` 生成文字、由 `cards` 生成 PNG，封装为 `CommandReply(text, image_png)`。适配层优先发送图片，构造失败则发送随附文字；`handle_text()` 保留无图片依赖的纯文字入口。需要接入其他机器人框架时，复用 `armp_bot` 即可，不必依赖 AstrBot 的事件对象。

## 本地开发与测试

运行测试需要 Python 3.10+、[`requirements.txt`](requirements.txt) 中的依赖与任一中文字体（CI 安装 `fonts-noto-cjk`）。测试运行器是标准库 `unittest`，无需 pytest；签名测试只用运行时临时生成的密钥验证 Ed25519，不会读取你的真实私钥。图片测试用 Pillow 真正绘制并校验 PNG 尺寸、城市估算与失败降级；适配层测试使用轻量 AstrBot 接口替身，不会启动完整 AstrBot、数据库或真实聊天账号。

```bash
# 先安装运行依赖，再运行全部单元测试与适配层契约测试
python -m pip install -r requirements.txt
python -m unittest discover -s tests -p "test_*.py" -v

# 只依赖标准库的离线解析冒烟检查
python scripts/smoke.py --offline

# 对真实 AnyRoadMP 站点执行只读查询
python scripts/smoke.py

# 可选：验证“绑定 → 使用绑定查询 → 解绑”，8393 仅为公开测试号
python scripts/smoke.py --account 8393

# 可选：安装 Ruff 后，按项目配置做静态检查与格式检查
ruff check . && ruff format --check .
```

联网冒烟只在系统临时目录写入测试绑定，退出即清理，不上传任何内容到 AnyRoadMP。CI 只跑离线测试，避免外站短暂波动导致构建失败；维护者可在发布前手动跑一遍联网冒烟。

当前版本的实测结果、覆盖范围和已知边界见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md)，版本变更见 [`CHANGELOG.md`](CHANGELOG.md)。

## 参与贡献与发布

仓库按 AstrBot 插件规范组织，并通过 GitHub Actions 在 Python 3.10 / 3.12 / 3.13 上运行离线测试。欢迎通过 Issue 反馈站点字段变更、排版建议或安装问题，也欢迎提交 Pull Request。

1. Fork 仓库并从 `main` 创建分支，完成修改后补充对应测试。
2. 本地运行 `python -m unittest discover -s tests -p "test_*.py" -v` 与 `python scripts/smoke.py --offline`。
3. 确认变更中没有 `bindings.json`、`public_cache.json`、`*.pem`、虚拟环境或缓存；[`.gitignore`](.gitignore) 已为这些内容设置忽略规则。
4. 提交 Pull Request，等待 **Tests** 工作流通过后合并。

仓库没有绑定任何真实密钥、账号或私人服务器，也不依赖本机路径。直接命令已主动避开 AstrBot 内置的 `help`（使用 `帮助`）；如果与其他插件的指令同名，可在 AstrBot 中调整插件加载顺序或关闭冲突插件。AstrBot 插件市场的收录与审核由 AstrBot 维护方处理。

## 设计取舍与已知边界

- **公开数据不等于稳定 SDK。** 零配置查询依赖网站当前公开 JSON；若上游改字段或下线路径，插件会给出可读错误而不是崩溃，并需要在后续版本适配。开放 API 则按签名协议单独调用。
- **只读是刻意设计。** 当前版本不包含写入型开放 API；签名通道也显式拒绝非 GET 请求，减少把高风险操作误暴露给群聊的可能。
- **图片仅覆盖三条最适合读图的结果，且每条都可切回文字。** `服务器`、`路况`、`位置` 默认由 Pillow 使用随插件打包的官方品牌素材、欧洲静态底图与系统中文字体本地绘制，不依赖浏览器或外部图片服务；在配置中可逐条选择「文字展示」，其余命令保留可复制、可转发的纯文本。位置卡只是坐标与朝向示意，不是实景地图；路况卡的圆点来自公开在线车辆的坐标换算，按相对密度分为「密集 / 较多 / 一般 / 其他」，标签只点名图内前三热区，下方榜单仍按最近城市估算。它展示的是玩家分布，不代表道路拥堵、事故或完整的欧洲车队数据。
- **绑定不跨平台。** 从 QQ 换到另一个平台会被视为另一位用户，需要在那边单独绑定一次。这是为了避免仅凭公开司机号冒充他人或让群友共享绑定。
- **开放 API 能力取决于账号权限。** 插件按官方文档实现签名、只读调用与鉴权错误提示，并用临时密钥验证了签名可离线验签；当前版本没有使用真实开放 API 凭据做线上验收，能否使用「找司机」「找车队」等命令取决于你的 Key 是否获批以及上游开放范围。
- **许可证是 MIT。** 你可以修改、再分发或用于自己的机器人，请保留版权与许可声明；请同时遵守 AnyRoadMP 的服务条款和 AstrBot 的插件规范。

## 致谢

- **特别致谢｜BGYdook 的 tmp-bot 机器人**：最想感谢的是 **BGYdook**（GitHub：[@BGYdook](https://github.com/BGYdook)）和他开源的 **[AstrBot-plugin-tmp-bot](https://github.com/BGYdook/AstrBot-plugin-tmp-bot)**。没有这个 tmp-bot 机器人提供的思路、交互与工程参考，就没有现在这版 AnyRoadMP 机器人。原项目的创意与开源分享值得被明确看见和记住。
- **作者**：小孙（GitHub：[xiaosun-7](https://github.com/xiaosun-7)）：AnyRoadMP 查询、业务分层、排版、工程实现与维护。
- [AnyRoadMP](https://anyroadmp.com/)：驾驶社区与公开数据服务。
- [Natural Earth](https://www.naturalearthdata.com/)：路况卡随包分发的欧洲国界底图来源，数据属于公版；地图只用于位置示意，不代表 AnyRoadMP 官方地图产品。
- **品牌素材说明**：图片卡片中的 AnyRoadMP 字标、箭头标识与配色来自官方公开品牌素材，用于清楚标识查询结果的数据来源；相关商标与品牌资产权利归 AnyRoadMP 官方所有，不包含在项目 MIT 许可的授权范围内。
- [AstrBot](https://github.com/AstrBotDevs/AstrBot)：开放、易扩展的聊天机器人框架。
- 所有愿意把查询体验做得更清楚、更克制的贡献者。

---

<p align="center"><sub>Built with care for drivers who just want a quick answer in chat.</sub></p>
