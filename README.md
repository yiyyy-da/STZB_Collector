# 率土之滨战情网站

Windows 本机运行的 FastAPI 后端，使用 Python 3.12、SQLAlchemy 2、MySQL 8.0.39、Alembic 和 openpyxl。已实现赛季管理与清理、战报和来源查询、资料映射、攻城观察/出勤查询、Excel 导出、TShark 启停与包计数、SSE 通知。

已接入 TCP 重组、候选长度帧/zlib/JSON 解码、文档中已核对的战报字段解析，以及来源/快照事务入库。本机真实抓包回放已验证战报配置入库；私有抓包不等于仓库已具备可提交的真实协议回归夹具。已提供 Vue 最简功能校验前端；详情新布局、持续实时采集和攻城真实字段仍待样本核对，排行返回 `unavailable`，出勤不推定缺勤或计算出勤率。

## 快速启动（PowerShell）

在项目根目录执行，需要 Python 3.12 和 uv：

```powershell
uv sync --locked
# 仅在尚无 .env 时复制，随后填写本机数据库连接。
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv run --locked stzb-server
```

无需激活虚拟环境；uv 在项目 `.venv/` 中安装锁定依赖。也可使用 `uv run --locked python -m stzb` 启动。数据库业务接口需要先完成下一节的连接配置及迁移。

默认仅监听 `127.0.0.1:8000`；按 `Ctrl+C` 停止。端口可通过 `.env` 的 `STZB_PORT` 修改。没有数据库连接或 TShark 仍可启动框架，依赖状态会明确显示为未配置/不可用。

- [进程存活](http://127.0.0.1:8000/health)：进程可响应即返回 `200`，不代表采集或数据库可用。
- [运行状态](http://127.0.0.1:8000/api/status)：实时检查 MySQL 连接与 TShark 版本；依赖不齐时 `service.status=degraded`。
- [交互式 API 文档](http://127.0.0.1:8000/docs) 和 [OpenAPI](http://127.0.0.1:8000/openapi.json)。

`/api/status` 标记 `phase=backend_api`，返回当前赛季、清理进度、采集状态和数据库/迁移/TShark 依赖状态。数据库未配置时业务接口返回 `503 database_unavailable`。尚未收到完整应用帧时为 `capture.pipeline_status=packet_count_only`；收到后为 `protocol_decoding`，不代表业务解析成功。解析器分别返回成功、部分、错误及未知帧计数；`last_message_at` 仅在业务解析并提交成功时更新，`last_pipeline_error` 给出最近诊断码。TShark 版本可用不表示网卡抓包权限已验证。

## 最简前端与功能校验

生产页面与 API 同源，由 FastAPI 托管。先使用 **Node.js 22.12+** 在项目根目录构建一次：

```powershell
cd web
npm ci
npm run build
cd ..
uv run --locked stzb-server
```

打开 [功能校验页面](http://127.0.0.1:8000/)。本次工作区已生成 `web/dist/`，可直接启动后端访问；重新获取源码后需自行构建。修改前端并重新构建后重启后端。未构建时首页返回 `503 frontend_not_built`，不影响 `/api`、`/docs` 和 `/health`。独立部署 Python wheel 时，通过 `STZB_WEB_DIST_DIR` 指向已构建前端目录；wheel 本身不包含前端产物。

页面只请求真实后端，测试夹具不会进入产品页面：

1. **概览与采集**：查看 MySQL/迁移/TShark 依赖、包计数、解析计数、未知丢包数和最近成功消息；列举网卡，启停实时采集，或输入受控目录中的相对文件路径进行离线回放。`starting` 单独显示为“启动中”。
2. **赛季管理**：无赛季时先创建；结束前查看删除数量和导出入口，输入赛季内部 ID 后提交。受理不代表完成，失败保留诊断并允许再次预览和重试。
3. **队伍组成**：原战报入口以简洁卡片直接展示用户名、武将、等级、三槽战法、宝物和兵种；筛选默认收起，支持按编号、武将/战法 ID、完整性、身份状态、采集时间筛选及分页。详情提供截图补全，战斗统计与采集来源默认收起。每条记录是该场战报的历史快照；未知名称保留原始 ID，未采集值和真实 0 分别展示。
4. **Excel**：导出使用已应用的查询条件，包含全部分页；失败在页面显示统一错误和请求 ID。
5. **资料映射**：查询、新增和编辑名称、状态、来源版本；支持按行或 JSON 批量导入武将/战法字典；外部 ID 始终为字符串。
6. **攻城与排行**：查询观察记录、详情、出勤及导出；界面明确显示待真实样本核对、覆盖未知和排行不可用原因，不展示伪造排行。

SSE 通知后重新请求 REST；建立连接、重连和 `resync.required` 均补查当前页面，状态每 5 秒补查。采集停止或断线时提示历史/可能过期，查询失败保留旧数据并显示错误。

### MuMu 连接与采集过滤

先正常打开 MuMu 中的率土之滨，在「概览与采集」中列举并选择网卡，点击「查找 MuMu 连接」。选择核对过的服务端后，页面生成双向 BPF 采集过滤；也可手动填写已核对的规则。页面要求实时采集先填写过滤条件。启动后再自行正常重连游戏、打开战报，核对解析计数、入库战报及游戏画面。运行概览显示本次会话实际使用的过滤条件；编辑表单后须停止并重新启动才生效。

`capture_filter` 通过 TShark `-f` 在采集阶段缩小范围；已有 `display_filter` 通过 `-Y` 筛选输出。生成规则限定服务端 IP 和端口，保留双向握手和重连后的新客户端端口。它不持续按 PID 隔离，共享服务端端点的其他流量仍可能匹配，不能保证每个包都属于率土之滨。MuMu 自身登录、更新和其他应用也可能出现在候选中；只有经战报消息与画面核对后才能确认游戏来源。请勿使用仅载荷筛选，否则会漏掉握手。

连接查询仅在本机 Windows 读取 MuMu/Nemu 候选进程的名称、PID 和 TCP 端点，不读取内存、命令行或游戏凭据，不启动抓包。候选数量有上限，查询结果附时间与截断状态。没有连接或查询失败时不会自动填入宽泛过滤条件；虚拟机转发可能无法映射到宿主进程，此时可手动核对端点。服务器变化后应重新查询、核对并启动。离线回放只支持显示筛选，提交非空采集过滤会明确拒绝。

### 截图识别昵称和队伍

- “队伍组成”列表按攻守方直接展示用户名和完整的已采集配置。点「查看 / 补全配置」，在详情中查看该场战斗的站位、武将、战法、宝物及兵种。点「从截图补录昵称与配置」，选择攻守方及对应武将，把同一场战报截图上能核对的字段补入。缺失的继续标为未知或未采集。
- 要记录当前阵容，打开游戏内队伍详情，再进入网站的「队伍截图」。按截图核对玩家、武将、等级和战法，未知字段可留空。每次只保存画面所见的一支队伍。
- 可直接粘贴 PNG/JPEG、选择截图文件，或用 Chrome / Edge 的「截取 MuMu 窗口」选择 MuMu。截图上的小字可以框选后放大重读。识别依赖 Windows 的简体中文 OCR 语言功能。
- 也可在项目根目录运行 `powershell.exe -NoProfile -STA -File scripts/mumu_screenshot.ps1`。MuMu 在前台且窗口完整显示时按 **Ctrl+Shift+F8** 复制截图，回网站按 **Ctrl+V**，按 **Ctrl+Shift+F9** 退出助手。

截图只在本机处理。保存时记录确认字段、截图摘要和 OCR 版本，原图随预览释放。战报的武将和战法名称继续按编号查资料映射。

开发模式在另一个 PowerShell 窗口运行（后端仍需启动）：

```powershell
cd web
npm run dev
```

打开 [前端开发页面](http://127.0.0.1:5173/)。开发服务器只监听 `127.0.0.1`，通过代理访问后端，无需开放 CORS。后端非 8000 端口时，将 `web/.env.example` 复制为 `web/.env.local` 并修改 `STZB_API_PROXY`，只接受本机 HTTP 地址。

前端质量命令（在 `web/` 目录执行）：

```powershell
npm run typecheck
npm run lint
npm run format:check
npm run build
npx playwright install chromium
npm run test:e2e
# 后端接口改动后，重新从实际 OpenAPI 生成类型：
npm run api:types
```

Playwright 默认启动无数据库配置的独立后端（`127.0.0.1:8765`），校验依赖异常；其余交互测试使用明确标识的合成接口夹具。隔离 MySQL + 真实 HTTP + 浏览器完整流程在根目录运行：

```powershell
$env:STZB_TEST_BROWSER = '1'
uv run --locked python scripts/test_mysql.py -- tests/test_mysql_api.py::test_frontend_browser_with_mysql -q
Remove-Item Env:STZB_TEST_BROWSER
```

该测试在临时 MySQL 实例和随机测试库中创建夹具、编辑资料、下载真实 Excel，并结束测试赛季；不会操作现有业务库。前提是已构建前端、安装 npm 依赖和 Chromium。`STZB_E2E_BASE_URL` 仅供该隔离测试设置，不要自行指向已有业务服务。界面测试不替代真实游戏协议、持续采集及截图核对。

## 配置与数据库

配置来自根目录 `.env` 和 `STZB_` 前缀环境变量，环境变量优先。参见 [.env.example](.env.example)。配置中的密码使用 `SecretStr`，错误与日志不回显连接串或验证输入。

- 数据访问选择同步 SQLAlchemy 2 + PyMySQL。同步数据库路由使用普通 `def`，由 FastAPI 放到线程池；不要在异步路由中直接调用阻塞数据库操作。
- 连接池启用健康检查、有限连接数和超时；连接设置 UTC、严格模式与 `utf8mb4`。每次业务写入使用短事务，异常自动回滚。
- 应用连接使用单独的 DML 账号；迁移使用独立 DDL 账号。驱动附带 RSA 支持以兼容 MySQL 8 身份验证；不要把 root 密码放入仓库。
- 普通查询使用短事务；跨请求赛季状态与写入使用数据库范围的 MySQL 命名锁，保护并发创建及清理边界。使用单个后端进程运行：采集子进程管理和 SSE 订阅均在该进程内，不使用多 Uvicorn worker。
- 导入或启动不会建库、建表、自动迁移或启动抓包。迁移完成后重启服务会恢复未完成的清理任务，将旧的运行中会话标记为重启异常，并清理已登记的过期导出文件。

### Alembic

```powershell
# 先在 MySQL 8.0.39 准备独立的空数据库和应用/迁移账号，填写 .env 的两种连接。
uv run --locked alembic upgrade head
uv run --locked alembic current
```

`0001_initial` 创建首版 16 张业务表，`0002_team_observation` 增加队伍截图记录表，`0003_defend_display_position` 与 `0004_defend_camp_first_order` 先后修正存量防守方武将展示位置号（最终规则：列表原序即大营→前锋，大营优先展示），`0005_defend_skill_mirror` 把守方战法行按镜像方向重新挂载（组4→前锋、组6→大营，自带战法确证）。初始化 SQL 对应最新结构。新增迁移时同步更新 `stzb/storage/database.py` 的 `schema_ready` 期望版本。迁移需要独立 DDL 账号，`STZB_DATABASE_URL` 使用只有应用读写权限的账号。数据库密码的特殊字符需要 URL 编码。

后续结构变更：

```powershell
uv run --locked alembic revision --autogenerate -m "describe schema change"
# 审核迁移后再执行。
uv run --locked alembic upgrade head
```

如果现有库已经手工执行过初始化 SQL，先核对全部表、字段、约束和索引，再决定如何接入迁移；不要直接执行首版建表迁移或盲目 `stamp`。此次开发只使用隔离测试实例，未修改已安装 MySQL 服务中的业务数据。

## 接口使用

| 方法 | 路径 | 能力 |
| --- | --- | --- |
| GET | `/api/status` | 依赖、当前赛季、清理与采集状态 |
| GET / POST | `/api/seasons/current` / `/api/seasons` | 当前赛季和创建赛季 |
| POST | `/api/seasons/{id}/close` | 确认后停止采集、清理业务数据及受管文件 |
| GET | `/api/seasons/{id}/cleanup-preview` | 只读查询删除范围与估计数量，不改变赛季状态 |
| GET | `/api/battles`、`/api/battles/{id}`、`/api/battles/{id}/sources` | 战报分页筛选、详情和脱敏来源摘要 |
| GET / POST / PATCH | `/api/references`、`/api/references/{id}` | 资料查询、新增、更新和版本保留 |
| POST | `/api/references/import` | 资料批量导入（单事务、去重与冲突跳过） |
| GET | `/api/sieges`、`/api/sieges/{id}`、`/api/sieges/{id}/attendance` | 已观察记录与带来源的出勤查询 |
| GET | `/api/rankings` | 当前返回不可用及字段待验证原因 |
| GET / POST | `/api/capture/interfaces`、`/api/capture/start`、`/api/capture/stop` | 网卡列表、实时/离线 TShark 启停与包计数 |
| GET | `/api/capture/mumu-connections` | 只读查询 MuMu 候选进程及 TCP 服务端，生成待核对的采集过滤 |
| GET | `/api/exports/{kind}` | 战报、攻城观察、出勤的 XLSX 导出；排行未验证时返回 422 |
| GET | `/api/events` | SSE 心跳及提交后的采集/赛季变化通知 |

完整请求、响应和限制见 [接口文档](docs/率土之滨战情网站接口文档.md) 及运行时 `/docs`。内部 ID 与外部 ID 均为字符串，时间为 UTC。未知值保留 `null`，不换成零。

创建赛季示例：

```powershell
$seasonBody = @{ display_name = '当前赛季'; server_key = 'server-a'; season_key = 'season-1' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/seasons -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($seasonBody))
Invoke-RestMethod 'http://127.0.0.1:8000/api/battles?page=1&page_size=20'
```

离线文件放在 `STZB_DATA_DIR`（默认 `.local/data/`）中，`input_ref` 指定相对路径。不能把任意本机文件交给采集或清理。实时采集需要从接口返回的网卡名称中选择；未获得包前仍不代表已有业务消息。

解析要求捕获到 TCP 握手以确认方向和字节起点。先启动采集，再由用户正常重连游戏；中途接入的已有连接记录 `midstream_connection` 并跳过，不扫描压缩特征强行同步。`display_filter` 必须保留候选连接的 SYN、SYN-ACK 及全部 TCP 段，不能只筛选带载荷的包。

协议 profile 可通过 `STZB_PROTOCOL_LENGTH_INCLUDES_PREFIX` 与 `STZB_PROTOCOL_COMPRESSED_OFFSET` 配置。默认长度不含四字节前缀、zlib 从完整帧起点偏移 17 字节开始；这两个参数仍是候选，须用真实样本核对。错误长度失步后等待新连接；缓存、解压大小、JSON 深度/节点、处理时间及空闲连接均有限制。

上下文未知时按采集会话隔离战报；仅凭同一战报编号不跨会话合并。配置/详情可乱序补全，冲突保留来源并维持旧快照；战法归属不唯一时统计保持待关联。未确认位置、空数组和 `0,0` 保持未知。原始载荷只为已识别战报按请求保留期限保存（`raw_retention_minutes=0` 可禁用）；启动时及运行期间每分钟清除到期载荷，不延长重复消息的保留期限。

解析器 `battle-parser-0.2` 支持直接战报对象，以及实时观察到的三项数组封装：第二项为配置对象数组或单个详情对象。只抽取已观察的位置，每批最多 1000 条；同一帧的来源、战报与关联整体提交或回滚，重放覆盖全部关联。本机真实抓包回放已验证 17 条战报配置入库及列表/详情查询；详情 `report` 的新布局、持续实时增量采集和本次截图对应关系仍待验证。

赛季清理要求 `confirm=true`，不支持保留旧赛季载荷或受管文件；失败后保留 `cleanup_failed` 和失败文件 ID，修复原因后再次调用结束接口即可重试。当前赛季未清理完成时禁止创建下一赛季。字典可保留；用户另存的文件、系统备份及共享实例的 binlog 不由本接口删除。

Excel 导出复用筛选、忽略列表分页，默认上限 50,000 条，可配置 `STZB_EXPORT_LIMIT`。出勤导出需 `siege_id`，可选 `roster_snapshot_id` 与 `alliance_ref`。所有工作簿包含统计说明；外部文本不作为公式执行，下载后清理临时文件。

SSE 不是可持久重放的消息队列：连接建立或重连后需重新查询 REST。慢客户端队列溢出收到 `resync.required` 后断开，应重新连接并补查。可配置订阅数与队列大小。

## 检查与测试

```powershell
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy
uv run --locked pytest
```

默认单元测试不读取本机 `.env`、不需要游戏和抓包权限。真实 MySQL 测试需要显式测试环境，推荐使用自动隔离脚本：

```powershell
uv run --locked python scripts/test_mysql.py
# 可以显式指定 MySQL 8.0.39 mysqld.exe 路径。
# uv run --locked python scripts/test_mysql.py --mysqld 'C:/path/to/mysqld.exe'
# 在同一个隔离实例中执行全部测试：
uv run --locked python scripts/test_mysql.py -- -q
```

脚本在 `.local/` 建立临时数据目录，启动仅回环监听、随机端口的 MySQL 8.0.39，完成测试后停止并删除临时目录。它不接管已安装的 MySQL 服务。测试夹具会创建/销毁随机命名的专用测试库；直接设置 `STZB_TEST_DATABASE_URL` 时，账号必须拥有创建/删除这些测试库的权限，只应指向独立测试实例。未配置测试环境时 MySQL 测试跳过。

### 当前验证记录（2026-11-18）

最简前端交付验证：临时 Node.js **22.23.5**、Vite **7.3.8** 下类型检查、ESLint、Prettier 和生产构建通过；Python Ruff、格式检查、mypy 通过。隔离 MySQL **8.0.39** 下启用浏览器集成后 **90 项 pytest 全部通过**，包含只读清理预览数量与实际数据一致、预览不改变赛季、静态托管/API 边界，以及真实 HTTP 页面中的战报详情、资料映射、真实 Excel 下载、测试赛季清理与新建。Playwright 默认集 **6 项通过**（另 1 项 MySQL 流程由 pytest 单独启动）：覆盖错误请求 ID、未知与 0、前导零/大 ID、筛选分页导出、采集启动中、资料编辑、真实 SSE 通知/队列断流/重连补查。已检查桌面详情与窄屏页面截图。所有业务写入/清理均针对合成测试夹具及隔离数据库，未操作现有业务库或启动真实网卡采集。

新增依赖用途：Vue/Router 用于页面与导航；Vite/TypeScript/vue-tsc 用于构建及类型检查；ESLint/Prettier 用于质量检查；openapi-typescript 从实际契约生成响应类型；Playwright 用于浏览器验证。版本在 `web/package.json` 与 `web/package-lock.json` 固定。运行依赖 `npm audit --omit=dev` 为 0 告警；完整审计仍有 12 项开发工具链传递告警（集中于 picomatch，目前 npm 所列最新版仍在受影响范围），未通过强制降级 Vite 或关闭审计掩盖。

隔离 MySQL 8.0.39 下全套 **82 项测试通过**；Ruff、格式检查及 mypy 通过。新增回归覆盖 TCP 乱序/重传/重叠/回绕/缺口/重连、中途接入拒绝、坏帧和解压/JSON 限制、样本字段与未知值、配置详情乱序、快照冲突、来源隔离、并发幂等、载荷过期及提交后通知。实际 TShark 读取合成 pcap 后，接口返回战法 `200269` 的 61 次/9490 杀伤/3066 救援。未执行真实网卡采集或游戏协议验收，未修改现有 MySQL 服务。

### 此前验证记录（2026-11-17）

Python 3.12.5、MySQL 8.0.39 和 TShark 4.6.9 下全套 **52 项测试全部通过**，Ruff、格式检查、mypy、源码包及 wheel 构建通过。验证覆盖迁移升级/回滚、元数据一致性、并发创建、事务约束、分页筛选、来源隐私、字典版本、未知出勤、Excel、清理失败重试、重启恢复、路径边界和离线包计数。真实 HTTP 服务验证了 SSE 提交后通知与正常退出。测试中的业务记录/pcap 是合成夹具，不代表已验证游戏协议。实际应用数据库仍需填写本机连接并迁移。

## 目录

```text
backend/
  stzb/
    main.py              # FastAPI 应用工厂
    __main__.py          # 仅本机监听的启动入口
    core/                # 配置、日志、错误、请求上下文
    api/                 # 路由、响应模型、数据库依赖
    storage/             # 连接池、事务与业务表定义
    capture/             # TShark 诊断、进程管理、握手与 TCP 字段适配
    transport/           # TCP 分段、乱序、重传和缺口重组
    protocol/            # 长度分帧、zlib/JSON 解码及组合管线
    parser/              # 已核对战报字段解析
    domain/              # 事务入库/快照、查询、赛季清理、出勤及导出
  migrations/            # Alembic 环境、模板与首版迁移
scripts/test_mysql.py    # 隔离 MySQL 集成测试启动器
web/                     # Vue 3 / TypeScript / Vite 最简功能校验页面及 Playwright
tests/                   # 单元、数据库与真实 HTTP/SSE 测试
docs/                    # 产品和技术设计
sql/                     # 原有初始化 SQL
```

开发前阅读 [AGENTS.md](AGENTS.md)。真实配置、原始抓包、数据库备份、导出及运行目录均由 `.gitignore` 排除。
