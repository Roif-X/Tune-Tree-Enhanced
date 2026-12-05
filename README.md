# TuneTree Enhanced

自托管音乐库整理工具，基于 [me1dinger/tune-tree](https://github.com/me1dinger/tune-tree) 的增强分支。只做一件事：把已经下载好的曲库整理干净——标签、封面、歌词一眼看清，缺的补上，超标的压下去。

新版界面在 `/`，六个板块：元数据概况、曲库预览、音乐库、刮削中心、刷洗元数据、任务与日志。原作者界面完整保留在 `/classic`，含歌词打轴、上传下载等全部原有功能。

## 相比原作改了什么

原版只有一套单页界面，所有操作按艺术家/专辑逐个进行。这次改动的核心是把「整理曲库」变成一屏可看、可批量执行的流程：

- **新增六板块界面**。元数据概况、曲库预览、音乐库、刮削中心、刷洗元数据、任务与日志，从"发现问题"到"批量修"在一条线上；原版界面完整保留在 `/classic`，功能一个没少。
- **曲库体检**。原版要自己翻专辑才知道缺什么；现在封面覆盖率与质量（平均边长、低清、超大、缺失）、歌词覆盖率、异常歌曲（缺标题/艺术家/专辑、刮削失败、文件丢失）直接给数字，点数字进明细。
- **封面规范收在一处**。首选边长同时就是压缩目标，选 1000 就按 1000 写库，选「最高」则不压缩、体积上限与 JPEG 质量一并失效；另有「覆盖已有更清晰的封面」开关，默认关闭只补缺失，开启后无条件覆盖现有封面。
- **手动刷洗**。原版只能逐首刮削，这里可以按范围（全部/筛选结果/已选专辑/异常/库外单文件）批量补封面、升级低清、压缩超大、规范标签、补歌词，执行前先预览影响条数与可释放空间；刷洗参数与刮削参数完全独立。
- **库外单文件**。原版只能处理已入库的文件；现在可以直接挑一个库外文件处理标签与封面，不入库也不移动。浏览器拿不到本地路径，因此走服务端目录浏览（点「浏览…」），Docker 部署同样可用。
- **Apple Music 音源**。原版是网易云、QQ、酷狗三源；新增 Apple Music 并默认排第一，歌名与艺术家都高置信才采纳，否则顺延；它不提供歌词，缺歌词继续用后面三个音源补。
- **目录监视**。原版只有定时扫描/整理；新增监视目录，新文件入库后自动扫描并刮削。写标签这类操作不参与自动流程，刷洗始终手动触发。

上游的 TTML 逐字歌词（需自建 [lain-ttml-api](https://github.com/me1dlinger/lain-ttml-api)）与多音乐库管理均为原版已有功能，完整保留。

## 界面预览

**元数据概况** —— 封面覆盖率、歌词覆盖率、异常歌曲一眼看到，点击数字直接跳明细。

![元数据概况](screenshots/studio-overview.jpg)

**曲库预览** —— 按专辑浏览，左侧按「缺失封面 / 低清 / 超大 / 缺失歌词 / 异常」筛选，卡片上直接标出封面边长。

![曲库预览](screenshots/studio-library.jpg)

**刮削中心** —— 封面规范、音源顺序、自动监视集中在一页，右侧实时显示本次刮削的生效参数。

![刮削中心](screenshots/studio-scrape.jpg)

**刷洗元数据** —— 先选范围再选动作，预览会给出影响条目数，刷洗参数与刮削完全独立。

![刷洗元数据](screenshots/studio-wash.jpg)

## 功能

- **扫描与浏览**：递归扫描、增量更新，按艺术家/专辑/曲目浏览，自动关联元数据
- **曲库体检**：封面覆盖率与质量（平均边长、低清、超大、缺失）、歌词覆盖率、异常歌曲（缺标题/艺术家/专辑、刮削失败、文件丢失）
- **刮削**：Apple Music → QQ音乐 → 网易云音乐 → 酷狗音乐 顺序匹配，补齐标签、封面、歌词；Apple Music 高置信才采纳
- **刷洗**：补全缺失封面、升级低清、压缩超大、规范标签、补全歌词；可先预览影响面与可释放空间
- **库外单文件**：服务端目录浏览挑选，检查并处理单个文件，不入库
- **多音乐库**：新建、改名、改路径、切换当前库，移除索引不删磁盘文件
- **任务与日志**：后台任务实时进度、逐条日志、随时停止，历史记录可回看
- **歌词**：行级歌词在线编辑与打轴（支持边听边打、快捷键、进度缓存）；TTML 逐字歌词搜索、编辑、保存为 `.ttml` 边车
- **其他**：在线播放（Range）、单曲/专辑/ZIP 下载、上传冲突处理、批量格式化重命名、重复文件检测、相似艺术家检测、艺术家头像刮削、夜间模式

## 部署

### Docker（推荐）

镜像发布在 GHCR：`ghcr.io/roif-x/tune-tree-enhanced`，支持 `linux/amd64` 与 `linux/arm64`。

```bash
# 1. 拉取镜像
docker pull ghcr.io/roif-x/tune-tree-enhanced:latest

# 2. 准备目录：音乐库挂载点与数据库目录
mkdir -p ./music ./db

# 3. 修改 docker-compose.yml 中的路径与密钥后启动
docker compose up -d
```

访问 `http://localhost:15000`，用 compose 里配置的 `ACCESS_KEY` 登录。

仓库自带的 `docker-compose.yml` 关键部分：

```yaml
image: ghcr.io/roif-x/tune-tree-enhanced:latest
ports:
  - "15000:5000"
environment:
  - ACCESS_KEY=请改成你的随机密钥
  - DB_ROOT=/app/db
volumes:
  - ./music:/app/music
  - ./db:/app/db
```

四条容易踩的坑：

- **必须改密钥**。示例值 `tunetree-2026` 是公开的，直接上公网等于没有鉴权。
- **数据库必须挂载**。`DB_ROOT` 指向的 `/app/db` 不挂出来，重建容器后曲库配置、任务历史、设置全丢。
- **目录浏览看的是容器内路径**。「库外单文件 → 浏览…」列的是容器文件系统，例如 `/app/music`；想选别的目录，得先在 `volumes` 里挂进去。
- **私有包要先登录**。GHCR 的包如果是私有的，拉取前需 `docker login ghcr.io`，用带 `read:packages` 的 PAT。

### 本地运行

```bash
cd python
pip install -r requirements.txt
python app.py
```

浏览器打开 `http://localhost:5000`。首次启动后到「音乐库」页面添加曲库路径，不需要设置 `MUSIC_ROOT`。

生产环境建议单进程多线程，调度器与任务锁都是进程内的：

```bash
gunicorn wsgi:application -w 1 --threads 8 -b 0.0.0.0:5000
```

### 配置

在 `python/config.py` 中修改，或通过环境变量覆盖：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ACCESS_KEY` | `tunetree-2026`（示例值，必须替换） | WebUI 与全部 API 的唯一凭据 |
| `SECRET_KEY` | 未设置时每次启动随机生成 | Flask 会话密钥，多实例部署需显式指定 |
| `DB_ROOT` | `instance/` | 数据库目录 |
| `DB_PATH` | `{DB_ROOT}/library.db` | 数据库路径 |

TTML 逐字歌词为可选功能，未配置时相关按钮不可用，不影响其他功能：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `TTML_API_BASE` | 空 | lain-ttml-api 地址；容器部署填宿主 IP 或服务名 |
| `TTML_API_TOKEN` | 空 | 服务端开启鉴权时直接指定 token |
| `TTML_API_USERNAME` / `TTML_API_PASSWORD` | 空 | 不给 token 时按 `sha256(user+pass+base)` 现场计算 |
| `TTML_API_TIMEOUT` | `8` | 搜索与健康检查超时（秒） |
| `TTML_FETCH_TIMEOUT` | `30` | 取词超时（秒），太小在慢网络下会 502 |

服务地址也可以填在「设置 → TTML 歌词服务」里，数据库中的值优先于环境变量。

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
