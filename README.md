<p align="center">
  <img src="python/static/favicon.svg" alt="Tune Tree" width="80" height="80">
</p>

<h1 align="center">Tune Tree</h1>

<p align="center">
  <strong>自托管音乐库整理工具</strong>
</p>

<p align="center">
  扫描、浏览、重组本地音乐收藏，提供简洁的 Web 界面。<br>
  自动读取元数据、检测重复文件、批量整理、批量刮削、封面刷洗、歌词编辑与打轴、定时任务。
</p>

<p align="center">
  <a href="#功能特性">功能特性</a> &middot;
  <a href="#快速开始">快速开始</a> &middot;
  <a href="#配置">配置</a> &middot;
  <a href="#api-一览">API 一览</a> &middot;
  <a href="#命名规则">命名规则</a>
</p>

***

## 功能特性

- **目录扫描** -- 递归扫描音乐根目录，增量更新（仅处理变更文件），自动关联艺术家和专辑信息
- **多音乐库管理** -- 支持创建多个音乐库，切换当前库，设置默认库
- **Web 浏览** -- 按艺术家、专辑、曲目浏览，单页前端界面
- **待定文件** -- 列出缺少完整元数据的文件，支持在线编辑元数据
- **元数据读取** -- 通过 mutagen 提取 ID3v2 / Vorbis Comment 标签、内嵌封面和歌词
- **元数据刮削** -- 按音源优先级（Apple Music → QQ音乐 → 网易云音乐 → 酷狗音乐）补齐缺失的标签、歌词和封面，支持多源并行搜索与智能匹配评分；Apple Music 仅在歌名与艺术家均高置信时采纳，且需在剩余音源中补歌词
- **封面规范** -- 统一设置封面首选边长（同时作为压缩目标）、体积上限、JPEG 质量与正方形校验；可选"覆盖已有更清晰的封面"（默认关闭，开启后无条件覆盖，画质可能变差）
- **封面刷洗** -- 手动入口，可补全缺失封面、升级低清封面、压缩超大封面、规范标签、补全歌词，先预览影响面与可释放空间再执行；参数与刮削中心完全独立
- **库外单文件** -- 通过服务端目录浏览挑选曲库之外的单曲，检查并处理其封面与标签，文件不入库也不移动，适配 Docker 部署（浏览的是容器内路径）
- **专辑封面** -- 支持专辑封面自动提取和整理
- **定时任务** -- 支持定时自动扫描和整理音乐库，可配置执行间隔（最小5分钟），支持手动触发
- **歌词编辑** -- 支持在线编辑歌词，包括时间轴同步，支持网页加载音乐边听歌边快速编辑时间轴，支持快捷键和自动跳转，支持编辑进度缓存
- **TTML 逐字歌词** -- 与行级歌词完全独立的一套：自动识别歌词格式并路由到对应编辑器（LRC → 行时间轴，TTML → 逐字工作台），两套搜索互不影响；「歌词搜索」走原有 LRC 源，「TTML」走 [lain-ttml-api](https://github.com/me1dlinger/lain-ttml-api) 搜索 AMLL 逐字库；支持 f/g/h 打轴、整行拖动、翻译与罗马音、AMLL 式逐字预览，保存为歌曲同目录 `.ttml` 边车
  - 歌词预览按「当前生效的那份」渲染：有 `.ttml` 边车时显示 TTML 正文并标注来源，否则回退到音频内嵌歌词
  - 结构时间轴随主题自适应，点歌词块会自动滚动列表定位到对应行；播放时高亮当前行并跟随滚动
- **在线播放** -- 支持在浏览器中直接播放音乐，支持 Range 请求断点续传
- **文件下载** -- 支持单曲、专辑、艺术家、批量、目录等多种下载方式（单曲直传，多曲自动打包 ZIP）
- **文件上传** -- 支持音频文件上传，自动处理文件名冲突（跳过、替换、重命名）
- **文件格式化** -- 预览并执行批量重命名与移动，整理为 `{艺术家}/{专辑}/` 目录结构，支持多艺术家批量操作
- **艺术家封面** -- 支持上传、刮削、删除艺术家封面图片，自动转换为 JPEG 格式；支持自定义关键词搜索艺术家头像（网易云+QQ音乐双平台，最多各5条结果），双击应用
- **重复检测** -- 识别音乐库中的重复文件
- **统计分析** -- 艺术家/专辑统计页面，包含相似艺术家检测、歌曲时间轴树展示
- **访问控制** -- 基于 Token 的简单认证

## 音乐库元数据管理（Studio）

访问根路径 `/` 即为新的音乐库元数据管理界面（页面品牌为 **TuneTree Enhanced 音乐库元数据管理**），旧版界面保留在 `/classic`（含艺术家视图、歌词打轴、上传下载等全部原有功能）。新版围绕"把曲库整理干净"这一条主线组织，共六个板块：

1. **元数据概况** -- 歌曲总量、封面覆盖率（同时给出实际首数与专辑封面比例）、歌词覆盖率、无法识别的异常歌曲数量；异常数量可点击查看明细（缺标题 / 缺艺术家 / 缺专辑 / 刮削失败 / 文件丢失）。下方补充封面质量（平均边长、低清、缺失、超大）、存储与格式分布、最近任务。
2. **曲库预览** -- 以子目录为单位展示全部专辑，左侧可按"缺失封面 / 已有封面 / 低清封面 / 超大封面 / 缺失歌词 / 异常歌曲"筛选，支持搜索、排序、分页与多选；点开专辑可查看曲目清单与逐曲标签状况。
3. **音乐库** -- 多库统一管理：列出全部音乐库（名称、目录、专辑与曲目数量、目录是否可访问），可新增、改名、修改路径、切换当前库、移除索引（不删除磁盘文件）。切换后概况、预览、刮削、刷洗都按新库统计。库外单文件处理已移到「刷洗元数据」的刷洗范围内。
4. **刮削中心** -- 服务自动监视与自动处理所用的封面规范（封面首选边长、体积上限、正方形校验、覆盖已有更清晰的封面、JPEG 质量）、歌词与标签规则、音源优先级排序。封面首选边长同时就是压缩目标：写库前统一压缩到所选分辨率（选"最高"即不压缩，体积上限与 JPEG 质量随之不生效），不再单独设置压缩档，避免与首选边长重复。封面首选边长表示优先按该分辨率取图，音源没有对应档位时自动向下顺延，不会因缺档拿不到封面。"覆盖已有更清晰的封面"默认关闭：关闭时只补缺失封面，自动监视不会改动已有封面；开启后抓到的封面直接覆盖现有封面，即使现有封面更清晰也被替换，画质可能变差。音源默认顺序为 **Apple Music → QQ音乐 → 网易云音乐 → 酷狗音乐**：Apple Music（iTunes 搜索接口）为首选匹配源，只有歌名与艺术家均达到高置信度才采纳，否则自动顺延下一音源；Apple Music 不提供歌词，命中后缺歌词会按剩余音源顺序补齐。自动监视可独立开关、逐目录启用，并设置检查间隔与新文件入库后是否自动刮削；刷洗一律手动触发，不参与自动监视。
5. **刷洗元数据** -- 手动整理入口：选择范围（全部曲库 / 当前筛选结果 / 已选专辑 / 异常歌曲 / 库外单文件）与动作（补全缺失封面、升级低清封面、压缩超大封面、规范标签、补全歌词、强制替换、重写内嵌封面），先预览影响面与可释放空间，再一键执行。选择"库外单文件"时，通过「浏览…」在服务端目录中逐级挑选文件（本机部署看到本机路径，Docker 部署看到容器内路径，如 `/music`），也可直接粘贴绝对路径；检查现有标签与封面后单独处理，文件不入库也不移动。目录浏览走只读接口 `/api/studio/fs/list`，仅列目录与受支持的音频文件，不做任何写操作。浏览器无法把本地文件路径交给网页，因此不提供拖拽上传，避免误以为改的是原文件。本页有**完全独立的刷洗参数**（封面目标分辨率、体积上限、JPEG 质量、目录封面与内嵌封面开关、标签规范化开关、歌词覆盖、音源顺序），与刮削中心互不联动，保存后只作用于手动刷洗与库外单文件；自动监视仍沿用刮削中心的设置（"覆盖已有更清晰的封面"也只属于刮削中心）。封面目标分辨率同时也是压缩目标，选"最高"时不压缩、按音源原图保存；想让 1000 像素以上的封面也重取最高画质，把目标分辨率设为"最高"后直接刷洗即可，无需再借助"强制替换"。
6. **任务进度与日志** -- 后台任务实时进度、逐条处理日志、随时停止；历史任务持久化在 `job_runs` 表，操作日志可筛选与清空。

设置保存在数据库 `app_settings` 表（键名 `studio`），修改后立即生效；封面压缩、标签规范化等本地操作不依赖网络，抓取封面与歌词时按音源顺序依次尝试。Apple Music 走官方 iTunes 搜索接口，结果会统一转为简体中文，并对请求做限流（约 20 次/分钟）与冷却，触发限流时自动顺延后续音源。若采用多进程部署，自动监视与任务进度以单进程为准。

## 平台预览

### 艺术家列表及详情

![艺术家列表及详情](https://files.seeusercontent.com/2026/06/03/ak1H/image1.png)

### 搜索艺术家头像

![搜索艺术家头像](https://files.seeusercontent.com/2026/06/22/lmG5/image_97.png)

### 编辑元数据

![编辑元数据](https://files.seeusercontent.com/2026/06/12/2bRx/image_52.png)

### 搜索元数据标签

![搜索元数据标签](https://files.seeusercontent.com/2026/06/12/Iyo6/image_53.png)

### 搜索歌词、编辑歌词和时间轴

![搜索歌词、编辑歌词和时间轴](https://files.seeusercontent.com/2026/06/03/E4un/image13.png)

### TTML 逐字歌词工作台

行/字两级结构、结构时间轴（点块定位到行）、AMLL 式逐字预览、f/g/h 打轴与整行拖动。

![TTML 逐字歌词工作台](screenshots/ttml-editor.png)

### TTML 歌词搜索

按当前曲目自动搜索 AMLL 逐字库，多个音源可选、右侧可直接预览再应用。

![TTML 歌词搜索](screenshots/ttml-search.png)

### 歌词预览：TTML 优先

详情面板的歌词框会标注来源：有 `.ttml` 边车时展示 TTML 正文（逐行 + 译文），否则回退到音频内嵌歌词。

![歌词预览：TTML 优先](screenshots/ttml-detail-lyrics.png)

### 单艺术家格式化预览

![单艺术家格式化预览](https://files.seeusercontent.com/2026/06/03/5Ira/image14.png)

### 艺术家多选格式化预览

![艺术家多选格式化预览](https://files.seeusercontent.com/2026/06/03/Jeq9/image15.png)

### 目录浏览

![目录浏览](https://files.seeusercontent.com/2026/06/03/yK5w/image2.png)

### 上传文件冲突检测

![上传文件冲突检测](https://files.seeusercontent.com/2026/06/12/Kt7l/image_57.png)

### 批量获取标签

![批量获取标签](https://files.seeusercontent.com/2026/06/03/Ycf6/image21.png)

### 艺术家多选格式化

![艺术家多选格式化](https://files.seeusercontent.com/2026/06/03/Bnl8/image3.png)

### 专辑多选格式化

![专辑多选格式化](https://files.seeusercontent.com/2026/06/03/6xNn/image4.png)

### 统计概览

![统计概览](https://files.seeusercontent.com/2026/06/03/oi2B/image5.png)

### 艺术家统计面板 统计概览

![艺术家统计面板 统计概览](https://files.seeusercontent.com/2026/06/12/Lcz6/image_54.png)

### 艺术家统计面板 相似度检测

![艺术家统计面板 相似度检测](https://files.seeusercontent.com/2026/06/12/7uMt/image_55.png)


### 专辑统计面板 统计概览

![专辑统计面板 统计概览](https://files.seeusercontent.com/2026/06/13/maQ8/image_58.png)

### 专辑统计面板 时间轴

![专辑统计面板 时间轴](https://files.seeusercontent.com/2026/06/13/Eon2/image_59.png)

### 重复文件详情

![重复文件详情](https://files.seeusercontent.com/2026/06/03/Ud9d/image6.png)

### 设置面板

![定时任务](https://files.seeusercontent.com/2026/06/12/R4bo/image_56.png)

### 夜间模式

![夜间模式](https://files.seeusercontent.com/2026/06/03/J9me/image7.png)

## 技术栈

| 分类       | 技术                  | 版本    |
| -------- | ------------------- | ----- |
| 语言       | Python              | 3.13  |
| Web 框架   | Flask               | 3.0+  |
| 模板引擎     | Jinja2              | --    |
| 数据库      | SQLite3 (WAL mode)  | --    |
| 音频元数据    | mutagen             | 1.47+ |
| 图像处理     | Pillow              | 10.0+ |
| HTTP 客户端 | requests            | 2.31+ |
| 加密库      | cryptography        | --    |
| WSGI 服务器 | Gunicorn / Waitress | --    |
| 进程管理     | Supervisor          | --    |

## 快速开始

### 本地运行

```bash
# 1. 进入后端目录
cd python

# 2. 安装依赖
pip install -r requirements.txt

# 3. 启动（开发模式）
python app.py
```

首次启动后进入「音乐库」页面添加曲库路径（支持多库切换），不需要再设置 `MUSIC_ROOT` 环境变量。

浏览器打开 <http://localhost:5000>。未设置 `ACCESS_KEY` 时使用示例值 `tunetree-2026`，本地调试可以，对外提供服务前必须先替换。

### 生产部署

```bash
# Linux / macOS —— 建议单 worker
gunicorn wsgi:application -w 1 --threads 8 -b 0.0.0.0:5000

# Windows
pip install waitress
waitress-serve --host=0.0.0.0 --port=5000 wsgi:application
```

> ⚠️ **请使用 `-w 1`（单进程 + 多线程）**
> 扫描单例锁、任务锁与 APScheduler 调度器都是**进程内**的，多 worker 下会出现：
> 多个扫描并发写库、取消请求落到错误的 worker、定时任务在每个进程各跑一份（重复刮削/整理）。
> 若确有原因必须多 worker，请只让一个进程运行调度器：其余进程设置环境变量
> `TUNE_TREE_DISABLE_SCHEDULER=1`；启动时若检测到多 worker 也会打印对应警告。

### Docker 部署

镜像发布在 GitHub Container Registry（`ghcr.io`），支持 `linux/amd64` 与 `linux/arm64`，由 GitHub Actions 在推送 `v*` 标签或手动触发时自动构建推送。仓库 fork 自上游 `me1dinger/tune-tree`，镜像名对应本仓库，全小写。

```bash
# 1. 拉取镜像
docker pull ghcr.io/roif-x/tune-tree-enhanced:latest

# 2. 修改 docker-compose.yml 中的卷挂载路径与 ACCESS_KEY 后启动
docker compose up -d
```

本地构建（未使用 CI 时）：

```bash
docker build -t ghcr.io/roif-x/tune-tree-enhanced:latest .
```

访问 <http://localhost:15000>，首次登录使用 compose 里配置的 `ACCESS_KEY`。

> **包默认是私有的**：首次推送后，GHCR 里的 package 默认继承仓库可见性（公开仓库的包通常也是公开的，私有仓库的包为私有）。私有包拉取前需要先 `echo <PAT> | docker login ghcr.io -u 你的用户名 --password-stdin`，PAT 至少要有 `read:packages` 权限。

> **必须改密钥**：`ACCESS_KEY` 的示例值 `tunetree-2026` 是公开的，直接部署到公网等于没有鉴权。compose 里已留成待替换的占位值，启动前务必改成随机串。
>
> **目录浏览跟随容器路径**：Docker 部署下「刷洗 → 库外单文件 → 浏览…」看到的是容器内文件系统，例如 `/app/music`，不是宿主机路径。要让某个目录可选，需要先通过 `volumes` 挂载进容器。
>
> **数据库必须持久化**：`DB_ROOT` 要指向挂载卷（默认示例为 `/app/db`），否则重建容器后音乐库配置、任务历史与设置全部丢失。

## 配置

在 `python/config.py` 中修改，或通过环境变量覆盖：

| 变量           | 环境变量         | 默认值                              | 说明         |
| ------------ | ------------ | -------------------------------- | ---------- |
| `ACCESS_KEY` | `ACCESS_KEY` | `tunetree-2026`（示例值，部署前必须替换） | 登录密钥 |
| `SECRET_KEY` | `SECRET_KEY` | 未设置时每次启动随机生成 | Flask 会话密钥，多实例部署需显式指定 |
| `DB_ROOT`    | `DB_ROOT`    | `instance/`                      | 数据库目录    |
| `DB_PATH`    | --           | `{DB_ROOT}/library.db`           | 数据库路径    |

TTML 逐字歌词为可选功能，未配置时相关按钮不可用，不影响其他功能：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `TTML_API_BASE` | 空（未配置） | lain-ttml-api 地址；容器部署时填宿主 IP 或服务名 |
| `TTML_API_TOKEN` | 空 | 直接指定 token（服务端开启鉴权时使用） |
| `TTML_API_USERNAME` / `TTML_API_PASSWORD` | 空 | 不直接给 token 时，按 `sha256(user+pass+base_url)` 现场计算 |
| `TTML_API_TIMEOUT` | `8` | 搜索 / 健康检查的请求超时（秒） |
| `TTML_FETCH_TIMEOUT` | `30` | 取词（`/api/lyric/…`）超时（秒）；上游首次下载常需十几秒，太小会 502 |

> 服务地址也可以在「设置 → TTML 歌词服务」里填写，数据库中的值优先于环境变量。

> **安全提醒**：`ACCESS_KEY` 的默认值是公开示例，生产环境必须覆盖；它同时是 WebUI 与全部 API 的唯一凭据，泄露即可浏览并改写曲库文件。
>
> **音乐目录不在环境变量里**：曲库路径改为在「音乐库」页面按库配置（支持多库），不再读取 `MUSIC_ROOT`。

## 项目结构

```
tune-tree/
├── python/                    # 后端主目录
│   ├── api/                   # API 路由层
│   │   ├── routes.py          # 旧版 API 端点定义
│   │   ├── studio_routes.py   # 新版 Studio API（概况/曲库/刮削/刷洗/任务/文件浏览）
│   │   └── ttml_routes.py     # TTML 逐字歌词接口（搜索/取词/保存/健康检查）
│   ├── services/              # 业务逻辑层
│   │   ├── scan_service.py       # 目录扫描服务（多线程并行）
│   │   ├── format_service.py     # 文件格式化服务
│   │   ├── metadata_scraper.py   # 元数据刮削服务（多源并行+评分）
│   │   ├── similarity_service.py # 相似艺术家检测服务（自适应相似度）
│   │   ├── task_service.py       # 定时任务服务
│   │   ├── cover_service.py      # 封面拉取、压缩与写库
│   │   ├── wash_service.py       # 封面刷洗与库外单文件处理
│   │   ├── watch_service.py      # 目录监视与新文件自动刮削
│   │   ├── studio_queries.py     # Studio 概况与专辑聚合查询
│   │   ├── job_service.py        # 后台任务与进度日志
│   │   ├── ttml_service.py       # TTML 逐字歌词服务客户端（lain-ttml-api）
│   │   ├── apple_music_api.py    # Apple Music（iTunes）API 客户端
│   │   ├── netease_api.py        # 网易云音乐 API 客户端
│   │   ├── kugou_api.py          # 酷狗音乐 API 客户端
│   │   └── qqmusic_api.py        # QQ音乐 API 客户端
│   ├── repository/            # 数据访问层
│   │   ├── artist_repository.py  # 艺术家数据操作
│   │   ├── album_repository.py   # 专辑数据操作
│   │   ├── track_repository.py   # 曲目数据操作
│   │   ├── library_repository.py # 音乐库数据操作
│   │   ├── settings_repository.py # Studio 设置持久化与迁移
│   │   └── task_repository.py    # 定时任务数据操作
│   ├── models/                # 数据模型层
│   │   └── db.py              # 数据库连接与初始化（WAL 模式）
│   ├── utils/                 # 工具层
│   │   ├── metadata.py        # 元数据读写工具（含 Unicode 规范化）
│   │   ├── formatting.py      # 跨平台文件名安全处理
│   │   └── qrc_decrypt.py     # QRC 歌词解密工具（3DES + zlib）
│   ├── static/                # 静态资源
│   │   ├── css/main.css
│   │   ├── js/app.js          # 旧版前端入口
│   │   ├── js/modules/        # 旧版前端模块
│   │       ├── api.js            # API 请求封装
│   │       ├── auth.js           # 认证模块
│   │       ├── artist.js         # 艺术家视图
│   │       ├── artist-stats.js   # 艺术家统计面板
│   │       ├── album-stats.js    # 专辑统计面板
│   │       ├── batch-scrape.js         # 批量刮削
│   │       ├── detail.js         # 曲目详情
│   │       ├── files.js          # 目录浏览
│   │       ├── format.js         # 格式化操作
│   │       ├── image-viewer.js   # 图片查看器
│   │       ├── logs.js           # 操作日志
│   │       ├── lrc-parser.js     # LRC 歌词解析
│   │       ├── lyrics-editor.js  # 歌词编辑器（含打轴）
│   │       ├── metadata-edit.js  # 元数据编辑
│   │       ├── pending.js        # 待定文件
│   │       ├── settings.js       # 设置页面
│   │       ├── state.js          # 全局状态管理
│   │       ├── stats.js          # 统计概览
│   │       ├── ui.js             # UI 组件
│   │       └── utils.js          # 工具函数
│   │   └── studio/            # 新版界面（TuneTree Enhanced）
│   │       ├── index.html        # 单页入口
│   │       ├── studio.css        # 新版样式
│   │       └── js/
│   │           ├── app.js        # 路由与导航
│   │           ├── core.js       # 请求封装、认证、通用组件
│   │           ├── overview.js   # 元数据概况
│   │           ├── library.js    # 曲库预览
│   │           ├── libraries.js  # 多音乐库管理
│   │           ├── scrape.js     # 刮削中心
│   │           ├── wash.js       # 刷洗元数据（含库外单文件与服务端目录浏览）
│   │           └── tasks.js      # 任务进度与日志
│   │   ├── css/ttml.css          # TTML 逐字歌词工作台样式（旧版界面）
│   │   └── js/modules/ttml-*.js  # TTML 核心/编辑器/搜索/时间轴（旧版界面）
│   ├── templates/
│   │   └── index.html         # 旧版单页前端
│   ├── instance/              # 应用数据（默认 DB_ROOT，已在 .gitignore/.dockerignore 中排除）
│   │   ├── library.db         # SQLite 数据库
│   │   └── tunetree.log       # 操作日志（按日轮转，保留30天）
│   ├── app.py                 # Flask 应用入口
│   ├── config.py              # 配置文件
│   ├── requirements.txt
│   └── wsgi.py                # Gunicorn / Waitress 入口
├── conf/                      # 配置文件
│   └── supervisord.conf       # Supervisor 进程管理配置
├── screenshots/               # 平台预览截图（TTML 工作台等）
├── Dockerfile                 # Docker 构建文件
├── docker-compose.yml         # Docker Compose 配置
└── LICENSE                    # GPLv3
```

## API 一览

所有接口需要 `X-Token` 请求头（值为 ACCESS\_KEY），部分接口也支持 `?token=` 查询参数。

### 认证

| 方法   | 路径                 | 说明       |
| ---- | ------------------ | -------- |
| POST | `/api/auth/verify` | 验证 token |

### 扫描

| 方法   | 路径                 | 说明     |
| ---- | ------------------ | ------ |
| POST | `/api/scan`        | 扫描音乐目录 |
| GET  | `/api/scan/status` | 查询扫描状态 |

### 艺术家与专辑

| 方法  | 路径                                    | 说明                   |
| --- | ------------------------------------- | -------------------- |
| GET | `/api/artists`                        | 获取艺术家列表（支持 `?q=` 搜索） |
| GET | `/api/artists/<int:artist_id>/albums` | 获取专辑列表               |
| GET | `/api/albums/<int:album_id>/tracks`   | 获取曲目列表               |
| GET | `/api/artists/<int:artist_id>/full`   | 获取艺术家完整信息（含所有专辑及曲目）  |

### 艺术家封面

| 方法     | 路径                                          | 说明                          |
| ------ | ------------------------------------------- | --------------------------- |
| GET    | `/api/artists/<int:artist_id>/cover`        | 获取艺术家封面                     |
| POST   | `/api/artists/<int:artist_id>/cover`        | 上传艺术家封面                     |
| DELETE | `/api/artists/<int:artist_id>/cover`        | 删除艺术家封面                     |
| GET    | `/api/artists/<int:artist_id>/cover/exists` | 检查艺术家封面是否存在                  |
| POST   | `/api/artists/<int:artist_id>/scrape-cover` | 从网易云刮削艺术家头像                  |
| POST   | `/api/artists/search-avatars`               | 搜索艺术家头像（`{ keyword }`，返回网易云和QQ音乐各最多5条结果） |
| POST   | `/api/artists/<int:artist_id>/apply-avatar` | 应用头像URL为艺术家封面（`{ picUrl }`）              |

### 专辑封面

| 方法   | 路径                                        | 说明         |
| ---- | ----------------------------------------- | ---------- |
| GET  | `/api/albums/<int:album_id>/cover`        | 获取专辑封面     |
| POST | `/api/albums/<int:album_id>/cover`        | 上传专辑封面     |
| GET  | `/api/albums/<int:album_id>/cover/exists` | 检查专辑封面是否存在 |

### 曲目

| 方法     | 路径                                      | 说明                                                                          |
| ------ | --------------------------------------- | --------------------------------------------------------------------------- |
| GET    | `/api/tracks/<int:track_id>`            | 获取单曲详情（含歌词）                                                                 |
| DELETE | `/api/tracks/<int:track_id>`            | 删除单曲（同时删除本地文件）                                                              |
| PUT    | `/api/tracks/<int:track_id>/metadata`   | 更新曲目元数据标签                                                                   |
| PUT    | `/api/tracks/<int:track_id>/cover`      | 上传曲目封面                                                                      |
| PUT    | `/api/tracks/<int:track_id>/lyrics`     | 更新曲目歌词                                                                      |
| POST   | `/api/tracks/<int:track_id>/export-lrc` | 导出歌词为 .lrc 文件                                                               |
| GET    | `/api/tracks/<int:track_id>/audio`      | 在线播放（支持 Range）                                                              |
| GET    | `/api/tracks/<int:track_id>/download`   | 下载单曲                                                                        |
| GET    | `/api/tracks/by-path?path=`             | 按路径查找曲目                                                                     |
| POST   | `/api/tracks/batch-delete`              | 批量删除曲目（`{ track_ids: [] }`）                                                 |
| POST   | `/api/tracks/download-batch`            | 批量下载曲目（`{ track_ids: [] }`）                                                 |
| POST   | `/api/tracks/batch-scrape`              | 批量刮削元数据（`{ track_ids: [], user_inputs: { id: { title, artist, album } } }`） |

### 元数据刮削

| 方法   | 路径                                        | 说明                                                       |
| ---- | ----------------------------------------- | -------------------------------------------------------- |
| POST | `/api/tracks/<int:track_id>/scrape`       | 刮削元数据（支持指定 API）                                          |
| POST | `/api/tracks/<int:track_id>/apply-scrape` | 应用刮削结果                                                   |
| POST | `/api/tracks/<int:track_id>/scrape-all`   | 批量搜索所有 API（支持 `exclude_ids`、`title`、`artist`、`album` 参数） |

### 歌词搜索

| 方法   | 路径                      | 说明        |
| ---- | ----------------------- | --------- |
| POST | `/api/lyrics/search`    | 搜索歌词      |
| GET  | `/api/lyrics/{song_id}` | 获取歌词（含翻译） |

### 封面

| 方法  | 路径                          | 说明     |
| --- | --------------------------- | ------ |
| GET | `/api/cover/<int:track_id>` | 获取专辑封面 |

### 下载

| 方法  | 路径                                      | 说明             |
| --- | --------------------------------------- | -------------- |
| GET | `/api/artists/<int:artist_id>/download` | 下载艺术家所有曲目（ZIP） |
| GET | `/api/albums/<int:album_id>/download`   | 下载专辑所有曲目（ZIP）  |
| GET | `/api/files/download?path=`             | 下载文件或目录（ZIP）   |

### 文件浏览

| 方法   | 路径                         | 说明                                                           |
| ---- | -------------------------- | ------------------------------------------------------------ |
| GET  | `/api/files?path=`         | 目录浏览（支持 `limit`、`offset`、`sort`、`search`、`folders_first` 参数） |
| GET  | `/api/files/audio-count`   | 获取音频文件统计                                                     |
| POST | `/api/files/upload-check`  | 检查上传文件冲突                                                     |
| POST | `/api/files/upload-commit` | 提交上传文件（含冲突处理：跳过/替换/重命名）                                      |
| POST | `/api/files/upload-cancel` | 取消上传，清理临时文件                                                  |

### 格式化

| 方法   | 路径                          | 说明      |
| ---- | --------------------------- | ------- |
| POST | `/api/format/preview`       | 格式化预览   |
| POST | `/api/format/execute`       | 执行格式化   |
| POST | `/api/format/batch-preview` | 批量格式化预览 |
| POST | `/api/format/batch-execute` | 批量执行格式化 |

### 统计与日志

| 方法     | 路径                                                               | 说明        |
| ------ | ---------------------------------------------------------------- | --------- |
| GET    | `/api/stats`                                                     | 统计数据      |
| GET    | `/api/stats/artists`                                             | 艺术家统计数据   |
| GET    | `/api/stats/albums`                                              | 专辑统计数据    |
| GET    | `/api/stats/similar-artists`                                     | 相似艺术家检测结果 |
| GET    | `/api/stats/similar-artists/<int:artist_a_id>/<int:artist_b_id>` | 相似艺术家详情对比 |
| POST   | `/api/artists/batch-scrape-covers`                               | 批量刮削艺术家封面 |
| GET    | `/api/pending`                                                   | 待定文件      |
| GET    | `/api/duplicates`                                                | 重复文件      |
| GET    | `/api/logs`                                                      | 操作日志      |
| DELETE | `/api/logs`                                                      | 清空日志      |

### 定时任务

| 方法   | 路径                  | 说明                                                               |
| ---- | ------------------- | ---------------------------------------------------------------- |
| GET  | `/api/task/config`  | 获取任务配置                                                           |
| POST | `/api/task/config`  | 设置任务配置（`{ scrape_enabled, organize_enabled, interval_minutes }`） |
| GET  | `/api/task/status`  | 获取任务状态（刮削、整理、定时任务）                                               |
| POST | `/api/task/execute` | 手动执行任务（`{ task_type: "scrape" \| "organize" \| "both" }`）        |
| GET  | `/api/task/running` | 检查是否有任务正在运行                                                      |

### 音乐库管理

| 方法     | 路径                                       | 说明                                   |
| ------ | ---------------------------------------- | ------------------------------------ |
| GET    | `/api/libraries`                         | 获取所有音乐库列表                            |
| GET    | `/api/libraries/current`                 | 获取当前音乐库信息                            |
| POST   | `/api/libraries`                         | 创建新音乐库（`{ name, path, is_default }`） |
| PUT    | `/api/libraries/<int:library_id>`        | 更新音乐库信息                              |
| DELETE | `/api/libraries/<int:library_id>`        | 删除音乐库（含关联数据）                         |
| POST   | `/api/libraries/<int:library_id>/switch` | 切换到指定音乐库                             |

### 元数据管理（Studio）

新版界面（`/`）使用的接口，全部需要 `X-Token`。

| 方法     | 路径                                        | 说明                                              |
| ------ | ----------------------------------------- | ----------------------------------------------- |
| GET    | `/api/studio/overview`                    | 概况统计（总量、封面/歌词覆盖率、异常数量、存储分布）                     |
| GET    | `/api/studio/albums`                      | 专辑列表（`filter`、`q`、`sort`、`page` 参数）              |
| GET    | `/api/studio/albums/<int:album_id>/tracks` | 单专辑曲目与逐曲标签状况                                    |
| GET    | `/api/studio/abnormal`                    | 异常歌曲明细（缺标题/艺术家/专辑、刮削失败、文件丢失）                    |
| GET    | `/api/studio/settings`                    | 读取刮削、刷洗、监视设置                                    |
| POST   | `/api/studio/settings`                    | 保存设置（支持 `cover`、`wash`、`sources`、`auto` 子树，服务端会做归一化） |
| POST   | `/api/studio/settings/reset`              | 恢复默认设置                                          |
| POST   | `/api/studio/wash/preview`                | 刷洗预览（`scope` + `actions`，返回影响面与可释放空间）           |
| POST   | `/api/studio/wash/run`                    | 执行刷洗                                            |
| POST   | `/api/studio/scrape/run`                  | 执行刮削（按专辑或范围）                                    |
| GET    | `/api/studio/jobs`                        | 任务列表（`limit`）                                   |
| GET    | `/api/studio/jobs/<job_id>`               | 任务详情与逐条日志                                       |
| POST   | `/api/studio/jobs/<job_id>/cancel`        | 停止任务                                            |
| GET    | `/api/studio/logs`                        | 操作日志（可筛选）                                       |
| DELETE | `/api/studio/logs`                        | 清空操作日志                                          |
| GET    | `/api/studio/status`                      | 运行状态轮询（当前库、活动任务）                                |
| POST   | `/api/studio/watch/check`                 | 立即检查监视目录                                        |
| GET    | `/api/studio/libraries`                   | 音乐库列表（含可访问性检测）                                  |
| POST   | `/api/studio/libraries`                   | 新增音乐库                                           |
| PATCH  | `/api/studio/libraries/<int:library_id>`  | 改名或修改路径                                         |
| POST   | `/api/studio/libraries/<int:library_id>/switch` | 切换当前库                                     |
| DELETE | `/api/studio/libraries/<int:library_id>`  | 移除索引（不删除磁盘文件）                                   |
| GET/POST | `/api/studio/fs/list`                   | 只读目录浏览（`{ path }`，返回 `{ path, parent, dirs[], files[] }`） |
| POST   | `/api/studio/external/inspect`            | 检查库外单文件的标签与封面                                   |
| POST   | `/api/studio/external/run`                | 处理库外单文件（不入库、不移动）                                |

`fs/list` 用于「浏览…」挑选库外文件：不带 `path` 时列出可用盘符（Windows）或根目录，逐级展开子目录与受支持的音频文件，单目录最多返回 500 条，跳过隐藏项；接口只读，不提供写入、上传或删除。Docker 部署下返回的是容器内路径，需要访问的目录必须已挂载进容器。

### TTML 逐字歌词

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/PUT | `/api/ttml/config` | 读取 / 保存服务地址与 token |
| POST | `/api/ttml/test` | 测试服务连通性（可临时传 `base` / `token`） |
| GET | `/api/ttml/status` | 服务状态与缓存概况 |
| POST | `/api/ttml/refresh` | 刷新服务状态 |
| GET | `/api/ttml/search` | 按曲目搜索 AMLL 逐字歌词 |
| GET | `/api/ttml/fetch` | 取回指定逐字歌词内容 |
| GET | `/api/tracks/<int:track_id>/lyrics-state` | 当前曲目歌词格式与来源（内嵌 / `.lrc` / `.ttml`） |
| GET/PUT/DELETE | `/api/tracks/<int:track_id>/ttml` | 读取 / 保存 / 删除 `.ttml` 边车 |
| POST | `/api/ttml/detect` | 判断文本是 LRC 还是 TTML |

## 命名规则

格式化后文件名：`曲序号. 曲目名[ - feat. 客串].扩展名`

示例：

```
{MUSIC_ROOT}
├── Michael Jackson
│   └── HIStory_ Past, Present and Future, Book I
│       └── 05. Earth Song.flac
└── Babyface_Kenny G
    └── Love Ballads
        └── 04. Every Time I Close My Eyes.flac
```

目录结构：`{MUSIC_ROOT}/{艺术家}/{专辑}/`

## 歌词编辑器

### 功能概述

歌词编辑器提供完整的 LRC 歌词编辑和时间轴打轴功能，支持在线播放音乐并同步编辑歌词时间戳。

### 核心特性

| 功能         | 说明                                      |
| ---------- | --------------------------------------- |
| LRC 解析展示   | 解析标准 LRC 格式，支持多行歌词、时间轴、元数据标签          |
| 行编辑       | 支持主行/附行编辑，可添加、删除、修改歌词行                 |
| 音乐播放      | 内置音频播放器，支持播放/暂停、快进/快退、进度条定位           |
| 打轴功能      | 边听歌边打轴，一键设置时间戳，自动跳转下一行                 |
| 缓存持久化     | 编辑进度自动保存到 localStorage，刷新页面不丢失              |
| 歌词搜索导入    | 从网易云音乐搜索并导入歌词                            |
| 文件导入导出    | 支持从本地文件导入（拖拽上传），导出为 LRC 文件到浏览器或歌曲目录     |

### 操作说明

#### 1. 打开编辑器

从曲目详情页点击「编辑歌词」按钮打开编辑器。

#### 2. 歌词编辑

| 操作         | 说明                                      |
| ---------- | --------------------------------------- |
| 选择行       | 点击任意歌词行选中，被选中的行会高亮显示                   |
| 修改时间戳     | 点击时间戳输入框直接编辑，格式为 `[mm:ss.xx]`              |
| 修改歌词内容    | 点击歌词文本输入框编辑内容                         |
| 添加附行      | 点击行右侧的 `+` 按钮，为当前时间轴添加第二行歌词（翻译/和声等）     |
| 在下方添加行    | 点击 `↓` 按钮在当前行下方插入新行，时间戳自动递增 0.1 秒         |
| 删除行        | 点击 `×` 按钮删除整行；点击行内 `×` 按钮删除主行或附行          |

#### 3. 音频播放控制

| 控件         | 功能                                      |
| ---------- | --------------------------------------- |
| 播放/暂停     | 点击播放按钮或使用快捷键切换                      |
| 快进/快退     | 点击左右箭头按钮，每次跳转 5 秒                     |
| 进度条        | 点击进度条任意位置跳转播放                         |
| 音量调节      | 通过滑块调整播放音量                            |

#### 4. 打轴操作

打轴是歌词编辑的核心功能，用于为每句歌词设置准确的时间戳：

1. 点击选中要设置时间戳的歌词行
2. 播放音乐，当歌词开始演唱时点击「打轴」按钮或按快捷键
3. 系统自动设置当前播放时间为该行的时间戳，并自动跳转到下一行
4. 继续为下一行打轴

#### 5. 歌词搜索

点击「搜索歌词」按钮打开搜索面板：
- 自动根据当前歌曲名和艺术家搜索
- 显示搜索结果列表，双击应用歌词
- 搜索结果缓存到本地，重复搜索无需重新请求

#### 6. 歌词导入

点击「导入歌词」按钮打开导入面板，支持两种方式：

| 方式       | 说明                                      |
| -------- | --------------------------------------- |
| 文本导入     | 直接粘贴歌词文本到输入框，支持 LRC 格式和纯文本            |
| 文件导入     | 点击或拖拽 `.lrc` 或 `.txt` 文件到上传区域               |

#### 7. 导出歌词

点击「导出」按钮提供两种导出方式：

| 方式       | 说明                                      |
| -------- | --------------------------------------- |
| 浏览器下载    | 将歌词保存为 `.lrc` 文件下载到本地                   |
| 保存到歌曲目录  | 将歌词文件保存到服务器端歌曲所在目录                   |

#### 8. 其他操作

| 按钮       | 功能                                      |
| -------- | --------------------------------------- |
| 重置        | 放弃所有修改，恢复到打开编辑器时的状态                  |
| 复制        | 将当前歌词复制到剪贴板                          |
| 确认保存      | 保存修改并关闭编辑器（触发 `onLyricsConfirmed` 回调）        |

### 快捷键

| 快捷键组合      | 功能                                      |
| ----------- | --------------------------------------- |
| `Shift + Enter` | **打轴**：为当前选中行设置时间戳，并自动选中下一行           |
| `Shift + Space`  | 播放/暂停音频                               |
| `Shift + →`      | 快进 5 秒                                  |
| `Shift + ←`      | 快退 5 秒                                  |
| `↑` / `↓`        | 在歌词行间上下切换选中状态（光标在输入框首尾时也可触发）        |

### 数据结构

歌词数据采用分组结构，每个分组包含：

```javascript
{
  timestamp: 123.45,      // 时间戳（秒）
  timestampStr: "[02:03.45]", // 格式化时间戳字符串
  primary: { text: "歌词内容", role: "primary" }, // 主行
  secondary: null | { text: "翻译", role: "secondary" } // 附行
}
```

### 缓存机制

编辑过程中每一次修改都会自动保存到 `localStorage`，缓存键格式为 `tt-lyrics-edit-{trackId}`，包含：

- 歌词分组数据 (`groups`)
- 元数据信息 (`metadata`)
- 是否包含时间戳 (`hasTimestamp`)
- 保存时间戳 (`timestamp`)

关闭编辑器并确认保存后，缓存会被清除；若取消编辑，下次打开时会恢复缓存内容。

## 支持格式

| 格式      | 标签标准           | 封面   | 歌词   |
| ------- | -------------- | ---- | ---- |
| `.mp3`  | ID3v2          | APIC | USLT |
| `.flac` | Vorbis Comment | 内嵌   | 歌词字段 |

## 数据模型与关联逻辑

### 数据表结构

系统使用三张核心表存储音乐数据：

- **artists**：艺术家表（id, name, dir\_name）
- **albums**：专辑表（id, title, dir\_name, artist\_id, cover\_path, year）
- **tracks**：曲目表（id, title, artist, album, artist\_id, album\_id, path, ...）

### 元数据更新关联逻辑

当更新曲目元数据（艺术家、专辑）时，系统自动处理关联关系：

```
更新元数据
├─ 仅专辑名变化
│  ├─ 新专辑存在？→ 直接更新 album_id
│  └─ 新专辑不存在 → 创建专辑 → 更新 album_id
│     └─ 旧专辑无曲目 → 删除专辑记录
│
├─ 仅艺术家变化
│  ├─ 新艺术家存在？
│  │  ├─ 新艺术家有同名专辑？→ 直接更新 artist_id, album_id
│  │  └─ 新艺术家无同名专辑 → 创建专辑 → 更新 artist_id, album_id
│  └─ 新艺术家不存在 → 创建艺术家 → 创建专辑 → 更新 artist_id, album_id
│     └─ 清理旧数据
│        ├─ 旧艺术家+旧专辑无曲目 → 删除专辑记录
│        └─ 旧艺术家无专辑 → 删除艺术家记录
│
└─ 艺术家和专辑都变化
   ├─ 新艺术家存在？
   │  ├─ 新艺术家有新专辑？→ 直接更新 artist_id, album_id
   │  └─ 新艺术家无新专辑 → 创建专辑 → 更新 artist_id, album_id
   └─ 新艺术家不存在 → 创建艺术家 → 创建专辑 → 更新 artist_id, album_id
      └─ 清理旧数据
         ├─ 旧艺术家+旧专辑无曲目 → 删除专辑记录
         └─ 旧艺术家无专辑 → 删除艺术家记录
```

**清理规则**：

- 专辑无曲目时自动删除
- 艺术家无专辑时自动删除

## Windows / Linux 特殊字符处理

支持跨平台处理特殊字符限制。

### 不允许的字符

以下字符会被自动替换为下划线 `_`：

| 字符  | Windows | Linux | 说明         | <br /> |
| --- | ------- | ----- | ---------- | :----- |
| `\` | ❌       | ✅     | 反斜杠（目录分隔符） | <br /> |
| `/` | ❌       | ❌     | 正斜杠（目录分隔符） | <br /> |
| `:` | ❌       | ✅     | 冒号         | <br /> |
| `*` | ❌       | ✅     | 星号（通配符）    | <br /> |
| `?` | ❌       | ✅     | 问号（通配符）    | <br /> |
| `"` | ❌       | ✅     | 双引号        | <br /> |
| `<` | ❌       | ✅     | 小于号        | <br /> |
| `>` | ❌       | ✅     | 大于号        | <br /> |
| \`  | \`      | ❌     | ✅          | 竖线     |

### 其他处理规则

1. **控制字符**：ASCII `\x00-\x1f` 和 `\x7f` 会被移除
2. **不可见 Unicode 字符**：零宽空格、BOM、全角空格等不可见字符会被移除
3. **Unicode 规范化**：使用 NFKC 规范化处理日文假名等字符的不同表示形式
4. **首字符处理**：
   - 以 `-` 开头会被替换为 `_`（避免被误认为命令行选项）
5. **尾字符处理**：
   - 以 `.` 结尾会被替换为 `_`（Windows 不允许目录名以点号结尾）
6. **保留名称**：
   - Windows 保留名称（`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`）会自动添加下划线后缀
7. **空名称处理**：
   - 如果处理后名称为空或只有特殊字符，会使用 `Unknown` 作为默认名称

### 示例

```
原始名称                    → 处理后名称
------------------------   → ------------------------
Michael: Jackson           → Michael_Jackson
Album / Best Of            → Album _ Best Of
"Classic" Hits             → _Classic_ Hits
-rock ballads              → _rock ballads
README.                    → README_
CON                        → CON_
aux                        → aux_
```

### 代码实现

特殊字符处理逻辑位于 `python/utils/formatting.py`：

```python
def safe_dirname(name: str) -> str:
    # 1. 替换跨平台非法字符（Windows: \/:*?"<>|，Linux: /）
    result = re.sub(r'[\\/:*?"<>|]', "_", name)
    
    # 2. 移除控制字符（ASCII 0-31 和 127）
    result = re.sub(r"[\x00-\x1f\x7f]", "", result)
    
    # 3. 去除首尾空格
    result = result.strip()
    
    # 4. 处理 Linux 特殊开头字符（以 - 开头）
    if result.startswith("-"):
        result = "_" + result[1:]
    
    # 5. 将结尾的点号替换为下划线
    result = re.sub(r"\.+$", "_", result)
    
    # 6. 检查 Windows 保留名称
    windows_reserved = {
        "con", "prn", "aux", "nul",
        "com1-9", "lpt1-9"
    }
    if result.lower() in windows_reserved:
        result = result + "_"
    
    # 7. 如果处理后为空或只有特殊字符，返回 Unknown
    return result or "Unknown"
```

## 许可证

[GPLv3](LICENSE)
