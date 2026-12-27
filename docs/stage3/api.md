# 第三阶段接口与架构

前端沿用 Vue 3；Python 标准库 HTTP 服务负责本机边界与 JSON 校验；SQLite 保存课程、不可变字幕、摘要版本、生成任务和学习任务。调用层在服务器进程内通过统一 `summarize(replay)` 接口请求已配置的模型。未配置模型时不能开始整理。确认仍在网页端完成。

```mermaid
sequenceDiagram
  participant U as 学生
  participant V as Vue 回放页
  participant A as API 调用层
  participant Q as 有界后台执行器
  participant S as 摘录或模型适配器
  participant D as SQLite
  U->>V: 选择字幕并核对预览
  V->>A: POST /api/replays
  A->>D: 保存不可变字幕和来源
  U->>V: 点击生成摘要
  V->>A: POST /api/replays/:id/jobs
  A->>D: 创建 queued 任务
  A-->>V: 202 + jobId
  A->>Q: 提交处理
  Q->>S: summarize(replay)
  S-->>Q: chapters + cueIds
  Q->>D: 校验来源并保存新版本
  V->>A: GET 回放或任务状态
  A-->>V: 状态、版本、可定位引用
  U->>V: 核对并确认知识点
  V->>A: POST /api/replays/:id/tasks
  A->>D: 幂等保存任务及版本快照
```

## 接口

健康检查、注册和登录无需会话。未登录读取课程返回 401。本机模式校验本机 Host 和 Origin，命令行可省略 Origin；扩展导入使用临时连接码。AI 配置从本机设置页面提交，前端不直接请求模型服务。

[服务器模式](../../README.md#部署) 精确核对外部 Host，所有写请求必须带对应 Origin。来源不匹配或请求本机专属接口返回 403。GET `/api/health` 返回 status、mode（server）与 build，不返回进程号。GET `/api/auth/me` 在 user 中附加 shared=true。GET `/api/settings/ai` 仅提供服务状态，禁用模型设置写入、探测、教学网账号配置、连接码、扩展导入、本机资料目录及原生客户端配对。课程文件通过已登录的 POST `/api/imports` 导入。

|方法|路径|请求与结果|
|---|---|---|
|GET|`/api/capabilities`|可用摘要方式、字幕格式、大小限制；不返回密钥|
|GET|`/api/settings/ai`|启用状态、来源、地址、模型、超时、JSON 模式、`hasApiKey`、`revision`；不返回密钥|
|POST|`/api/settings/ai`|保存配置或 `action: "disable" / "environment"`；必须带最新 `revision`，过期返回 409|
|POST|`/api/settings/ai/test`|测试表单配置，用合成字幕验证模型生成与引用；不保存；最多 20 秒|
|POST|`/api/settings/ai/models`|请求配置地址下的 `/models`；可不填模型；不保存|
|POST|`/api/courses`|`{id,name}`；同名同 ID 幂等；已有 ID 不允许在此改名|
|POST|`/api/replays/preview`|校验字幕或采样画面，返回来源条数、时长和前五条预览|
|POST|`/api/replays`|同一对象；返回 `{id,duplicate,cueCount}`；新建 201，重复 200|
|GET|`/api/replays`|简要回放清单，不包含字幕正文|
|GET|`/api/replays/:id`|字幕、最新摘要、版本元数据、最后任务与已确认任务 ID|
|POST|`/api/replays/merge`|`{replayIds,courseId,title?}` 将至少两条记录联合保存。相同课程和同一组原始记录返回同一个 ID|
|GET|`/api/replays/:id/frames/:frameId`|返回引用的原始 JPEG。合并记录也支持使用合并后分配的画面 ID|
|POST|`/api/replays/:id/jobs`|`{provider,modalities?,materialFile?}`。来源为 `frame`、`subtitle` 的非空子集，省略时使用全部。`materialFile` 为 `{recordId,fileId}`，指向本课程已保存的课件。相同请求复用运行中的任务，改变来源、课件或方式返回 409|
|GET|`/api/jobs/:id`|`queued/running/succeeded/failed`、错误码、结果版本、账号 ID `userId`（调用者自己的）|
|GET|`/api/replays/:id/versions/:version`|历史摘要及当时的引用|
|PATCH|`/api/replays/:id/summary`|`{baseVersion,chapters}`；新建人工编辑版本，旧版本冲突返回 409|
|POST|`/api/replays/:id/tasks`|`{confirmed:true,version,chapterIds:["p1"]}`；每讲最多一条，重复返回同一任务|
|PATCH|`/api/tasks/:id`|`{done:true或false}`；保存独立完成状态|
|POST|`/api/agent`|课程助手的连接、提问和状态。可选 `product` 见[学习记录](#作业与备考学习记录)|
|GET|`/api/study`|当前学生的学习记录索引 `{items}`，按生成时间倒序|
|GET|`/api/study/:id`|本人的草稿、缺口、大纲或模拟卷详情，含可见的引用和历史答卷|
|PATCH|`/api/study/:id`|编辑或确认草稿、提交模拟答案，返回记录编号|
|GET|`/api/catalog`|原课程资料、课表、截止，加 `replays` 与 `tasks`|

导入对象：`courseId`、`title`、`filename`、`content` 必填；`sourceUrl`、`durationSeconds` 可选。必须先有课程。字幕限 UTF-8、5 MiB、10000 段、单段 10000 字、时间递增且在 24 小时内；给出媒体总时长时，所有字幕必须位于该时长内。不填总时长时显示“字幕覆盖到”，不冒称真实视频时长。

视频导入使用 `sourceKind: "video"`、实际时长 `durationSeconds` 以及 `frames: [{time,jpeg}]`。每条视频允许 1 至 24 张 JPEG。可带 `sampling: {mode,start,end,limit,interval?}`，时间单位为秒，范围左闭右开。`uniform` 为均匀取样，`interval` 为固定间隔。附带字幕时填写 `captionFilename` 与 `content`，只收入与所选时段重叠的原始字幕。

模型返回 `chapters:[{title,summary,cueIds,pageIds?,pointKey?}]`，目标 4 至 7 个知识点，服务端接受 1 至 8 个。同一框架下的角色、工件和活动应合并，不按名词各切一条。`cueIds` 与 `pageIds` 都必须来自这次输入。合计超过 20 个且全部真实存在时，服务端按时间保留两端并抽稀到 20 个，不因此让整次整理失败；出现未知编号、空引用或未选来源时，本次任务失败。`pointKey` 表示语义相同的具体结论。服务端合并等价点的互补描述与引用，并从本次所选字幕或画面解析原文、图片和时间。`pageIds` 只能是该课件已记录页数对应的 `p1`、`p2` 这类编号。PDF 或 PPTX 能抽出每页文字时，服务端按知识点正文和该页文字的重合重新选择页码，丢掉对不上的页；抽不出文字时才保留模型给出的编号。服务端据此填写页码和文件名，不把模型写的句子当作课件原文。未附课件时不能返回 `pageIds`。附带了有页数的课件时，至少要有一个知识点引用课件页，否则这次整理失败。联合回放的每条字幕引用另含 `sourceReplayId` 与 `sourceCueId`，实际图片由原记录保存。新版本记录 `modalities`，人工编辑沿用原版本选材。

指定 `materialFile` 时，整份文件交给模型，不抽取页文本。阿里云兼容地址（`*.maas.aliyuncs.com`、DashScope）上的 `qwen-long`、`qwen-doc` 先 `POST /files`（`purpose=file-extract`），等解析完成后在消息里引用 `fileid://`，用完删除该文件。字幕较短时写在系统消息里；超过约 6000 字时另存为文本文件再引用文件编号，避免和课件挤在同一轮正文里。用户消息只保留简短指令。其他地址和模型仍把全部字节放进 `file.file_data`。单文件不超过 32MB，更大则这次整理失败，文件仍留在资料目录。整理知识点必须先配置模型，未配置时不能附带课件开始整理。页数来自保存文件时记下的页数；PDF 只有页数、没有页文本，仍然可以按页编号引用。这类文档模型用文件编号阅读课件，同一次请求不能再附带画面。

新的页面导入只提交视频，由页面转成字幕后再按现有字幕对象保存。不再从新导入接收手写字幕或画面取样。已保存的画面回放和字幕记录仍可读取；画面整理仍使用 `frameIds`。

### 语音转字幕与补充来源

- 从[课堂实录目录](../stage2/interface-contract.md#课堂实录目录)选讲时，`POST /api/replays` 的字幕对象增加 `recordingId`，不传播放链接或画面。服务端核对当前账号、课程和目录编号，按该课次保存标题及 `recordingTime`。重复提交复用该课次已有的回放。目录本身不创建字幕记录，生成摘要仍需单独提交任务。
- `GET /api/speech` 返回 `ready`、引擎名 `sensevoice` 和内部窗口秒数 `windowSeconds`。`GET /api/capabilities` 中 `audioTranscription` 随本地语音组件的可用性变化。
- `POST /api/speech/transcribe?language=zh` 接收 `Content-Type: audio/wav` 的单声道 16 kHz、16 位 PCM，单次最多 60 秒。可选语言为 `zh/en/ja/ko/auto`，省略时自动检测。返回 `{"cues":[{"start":0.0,"end":1.2,"text":"…"}]}`，时间相对本次片段，静音返回空数组。音频临时文件在请求结束后清理，结果经用户确认后才写入回放。引擎不可用或正在处理另一段语音时返回 503。
- 页面把视频交给 `POST /api/speech/media`（`application/octet-stream`，最大 2GB）。服务用随语音组件准备的 ffmpeg 抽出 16 kHz 单声道音轨，返回 `{id,duration}`。随后一次 `POST /api/speech/media/{id}/transcribe?language=zh&start=0&end=` 识别所选时段：服务按 30 秒窗口调用本机 SenseVoice，每批最多 8 个等长窗口，末尾不足 30 秒的片段单独处理，返回音轨上的绝对时间。`end` 省略时识别到音轨结束。`DELETE /api/speech/media/{id}` 删除临时文件。未准备 ffmpeg 或语音引擎时返回 503。Windows x64 运行 `python tools/prepare_speech.py`，macOS arm64 和 x86_64 先安装 FFmpeg 再运行 `python3 tools/prepare_speech.py`。其他系统可设置 `KEJI_SENSEVOICE_CLI`、`KEJI_SENSEVOICE_MODEL`、`KEJI_SENSEVOICE_TOKENS` 和 `KEJI_FFMPEG`。
- `POST /api/replays/{id}/captions` 接收 `{filename,content}`，为原始画面回放补充带时间的 SRT/VTT。按原选段筛选字幕，在同一事务中保存字幕记录并建立联合回放。首次返回 201，同内容重试返回已有联合回放和 200。

### 作业与备考学习记录

作业与备考页面直接调用 `POST /api/agent`。页面只在学生点击生成时提交任务，状态查询不会调用模型。

| action | 参数与结果 |
| --- | --- |
| `study-status` | 无需指定课程。返回当前登录会话的 `{selected,ready,task?}`，分别表示当前服务、是否配置和最近一次生成任务 |
| `generate` | 传 `courseId`、与当前选择一致的 `provider`、`skill`、`product`、`question` 以及可选的 `recordId`。返回同样的状态对象。每个登录会话同时限一个独立生成任务，重复提交进行中的任务返回 409 |
| `study-cancel` | 传 `turn` 对应该任务的 `id`。编号过期返回 409。取消后拒收迟到结果，不撤销已完成的写入 |

`task` 含 `id, courseId, recordId, provider, product, state, log`。状态为 `queued`、`working`、`done`、`failed` 或 `cancelled`。成功保存后提供 `studyId`，失败提供 `error`。备考资料不足时返回 `message`，不保存空卷。状态查询不提供答案、连接密钥或其他会话内容。

课程助手面板保留手动流程。在已连接的课程会话中提问传 `action="ask"`、`courseId`、`skill`、`question`，可选 `recordId` 和 `product`。省略 `product` 或传空串只保留会话回答。保存成功后 `action="status"` 返回的对应轮次包含 `studyId`，清空会话不删除学习记录。

| product | skill | 保存条件 |
| --- | --- | --- |
| `draft` | `homework-assistant` | 必须指定本课程截止项或作业要求的 `recordId`。查阅所选作业后生成，每个空行分隔的段落都要引用本轮来源。以「材料不足」或「缺少材料」开头的回答保存为 `gap`，只能查看 |
| `outline` | `exam-preparation` | 按本课资料生成带来源的大纲 |
| `quiz` | `exam-preparation` | 模型交回 `{title,questions:[{prompt,options,answer,explanation}]}`。1 至 20 道单选题，每题四个不同选项，正确答案为 A 至 D，每题解析必须附本轮引用 |

助手的 `publish_answer` 只接收本轮已检索的 `[S1]` 等编号。服务端按编号保存资料摘录、页码或字幕时间。备考资料不足时只显示说明。模拟卷在会话中仅显示已保存提示。学生首次交卷前，详情只提供题干、选项和空的来源集合，交卷后显示答案、解析、来源与历次答卷。

索引项含 `id, courseId, kind, recordId, title, version, createdAt, confirmedAt, attempts`，其中 `attempts` 是答卷次数。详情含正文 `content`、来源映射 `sources`，草稿另有要求是否有效的 `current`，模拟卷的 `attempts` 为最新在前的答卷数组。以下为 `PATCH /api/study/:id` 的请求体。

| 请求体 | 行为 |
| --- | --- |
| `{"action":"edit","content":"修订内容 [S1]"}` | 逐段核对该草稿的来源编号，正文最长 16000 字。返回新版本的 `{id}`，保留旧版及其确认时间 |
| `{"action":"confirm"}` | 只记录本版首次确认时间，返回原 `{id}`。不改变作业完成标记，不发送到教学网 |
| `{"action":"submit","attemptId":"36a26395-3a48-4447-802c-5417e0141461","answers":["B","D"]}` | 每次新练习使用独立编号，按题目顺序交齐选项。服务端计算 `correct`，返回 `{id,attemptId}`。同编号同答案重复提交只记一次 |

只有最新草稿可以编辑、确认。草稿已更新、原作业或关联要求版本已变化、提交编号相同而答案不同时返回 409。格式或操作无效返回 400。其他学生的记录和不存在的记录均返回 404。管理端清除学生数据时一并清除学习记录和答卷。

### 长字幕整理

当来源 JSON 超过 60000 字符且未选画面时，单讲先用字幕编号到原文的映射减少重复字段。联合回放保留原记录编号和各自的时间轴。仍超限时按完整字幕分批请求同一模型，再汇总为一份笔记。若选择课件，仅在最终汇总时附上整份文件。每轮只接受当前输入中的来源编号，时间和原文始终由后端解析。

整个过程沿用一个整理任务，可能产生多次模型调用。中间笔记不入库，任一步失败都保留历史版本，手动重试从已保存的字幕重新开始。含画面的输入仍需满足单次限制。

### AI 配置对象与生效规则

保存/测试请求：`{revision, baseUrl, model, apiKey, timeout:90, jsonMode:true}`。`revision` 来自设置 GET；保存操作默认 `action:"save"`。同一规范化 Base URL 的空密钥保留旧值，更换地址时必须重新输入，免认证的本机地址可为空。URL 不能含凭证、查询参数或片段；远程必须 HTTPS，本机允许 HTTP。模型 ID 不得含空白；超时必须为 5–300 秒整数。

本机配置以原子替换方式写入数据库同目录的 `ai-config.json`；写入失败保留旧配置。页面优先于 `KEJI_AI_*` 环境变量；停用写入不含密钥的停用标记，以免环境变量意外重新启用。`action:"environment"` 删除本机覆盖，读取当前后端进程中的环境变量。无效配置下不能开始知识点整理。

运行时切换受锁保护，每个生成任务在提交时捕获摘要适配器；排队中任务继续使用原配置，新任务使用新配置。测试与模型查询共用最多两个并行名额，不自动重试；模型 HTTP/网络错误返回脱敏 502，结构错误返回 400，测试名额用尽返回 429。测试使用真实适配器与来源校验器，但输入仅为内置合成字幕。

### 账号与登录

学生用邮箱和密码注册、登录。密码只保存 scrypt 哈希（`scrypt$16384$8$1$<盐>$<哈希>`），接口响应、页面和日志都不出现密码或哈希。会话是随机令牌，数据库只保存其 SHA-256；浏览器收到 `keji_session` Cookie（`HttpOnly; SameSite=Lax; Path=/; Max-Age=604800`），不设 `Secure`，因为当前只在本机 HTTP 上运行。注册不自动登录。

|方法|路径|请求与结果|
|---|---|---|
|POST|`/api/auth/register`|邮箱和密码注册。成功返回 201 `{user:{id,email}}`；邮箱格式或密码长度（8–128 位）不对返回 400；邮箱已注册返回 409|
|POST|`/api/auth/login`|登录并设置会话 Cookie，返回 200 `{user:{id,email}}`。邮箱或密码不对返回 401 `邮箱或密码不正确`；同一邮箱 10 分钟内失败 5 次后返回 429|
|POST|`/api/auth/logout`|删除当前会话并清除 Cookie，返回 200 `{ok:true}`；未登录时同样返回 200|
|GET|`/api/auth/me`|当前学生 `{user:{id,email}}`；未登录返回 401 `请先登录`|

`GET /api/health`、注册和登录之外的所有 `/api` 接口都要求有效会话，未登录返回 401 `请先登录`，鉴权未通过时不解析请求体。拒绝写入后，连接关闭前最多丢弃 64 KiB 在途数据，避免 Windows 客户端收不到错误响应。教学网扩展不携带 Cookie：连接码 `GET /api/connector` 只发给已登录学生，每个账号一个，退出登录即失效；`POST /api/blackboard/imports` 仍凭 `X-Keji-Key` 写入。写接口继续校验 Host 与 Origin，Cookie 会话因此不会被跨站请求利用。

登录决定谁能读写课程数据，课程数据按账号隔离：每个学生只看到和修改自己的课程、资料、课件文件、回放和学习任务，访问其他账号的记录返回 404。两位学生用同一个课程编号或导入同一份字幕时各存一份。旧版单用户库升级时，表改名为 `legacy_*` 保留但不迁移，需要重新导入。管理员会话不能读写课程、查看模型设置或获取教学网连接码。AI 设置（`ai-config.json`）仍是全站一份，所有学生共用同一个模型配置和密钥。

### 教学网登录设置

`POST /api/settings/teaching` 要求学生会话、与本机 Host 一致的 HTTP Origin、JSON 格式和当前 `userId`。上限 4096 字节。请求只接受下列字段，不能提交明文学号、密码或指定登录网址。

| action | 除 userId 和 action 外的字段 | 返回 |
|---|---|---|
| status | 无 | `{revision}`，未配置为空字符串 |
| save | revision、keyId、sealed | `{revision}`，新值为本次 keyId |
| open | revision | `{sealed}`，仅包含密文封装 |
| clear | revision | `{revision:""}` |

密钥编号 keyId 为随机 UUID 去掉连字符的 32 位小写十六进制串。sealed 以 Base64 编码 12 字节随机 IV 和 AES-256-GCM 密文（含认证标签），附加认证数据使用 UTF-8 编码的 `keji-teaching-v1:用户ID:密钥编号`。密钥在浏览器 IndexedDB 中以不可导出的 CryptoKey 保存。服务端表 `teaching_logins` 按用户保存编号和密文。未登录返回 401，账号或来源不匹配返回 403，版本过期或读取已清除的配置返回 409。管理员修改邮箱、重置密码或删除用户时一并删除登录密文。使用限制见[扩展说明](../../browser-extension/README.md#可选的校园卡自动登录)。

### 管理员

按 [运行说明](../../README.md#管理员配置) 指定一个已有账号。登录和 `GET /api/auth/me` 仅对管理员在 `user` 内额外返回 `isAdmin: true`。管理接口未登录返回 401，学生返回 403。仅支持以下方法，写入使用 JSON，成功返回 200 `{ok:true}`。

| 方法 | 路径 | 字段与行为 |
| --- | --- | --- |
| GET | `/api/admin/users` | 返回 `{users:[{id,email,createdAt}]}`，仅列出学生，注册时间为 UTC ISO 8601 |
| POST | `/api/admin/users/{id}/email` | `currentEmail`、新 `email`，重复返回 409 |
| POST | `/api/admin/users/{id}/reset` | `currentEmail`、`password`，临时密码只在请求中提交，有效 30 分钟 |
| POST | `/api/admin/users/{id}/delete` | `currentEmail` 由管理员再次输入；`data` 为 `keep`（默认）或 `delete`，选择保留还是一并删除该学生的课程数据 |
| GET | `/api/admin/orphans` | 返回 `{orphans:[{userId,email,deletedAt,deletedBy,data:{courses,records,replays,tasks,files,bytes}}]}`，账号已删除但数据保留的记录 |
| POST | `/api/admin/orphans/{id}/delete` | 删除该无主数据及课件文件；不存在或已删除返回 404 |

前三个接口写入时校验目标 ID 和当前邮箱，清除无主数据只校验目标 ID。修改管理员返回 403，找不到用户或无主数据返回 404，邮箱已变更返回 409，格式错误返回 400。成功后撤销该学生全部会话与连接码。删除账号时，`data` 省略或为 `keep` 会保留该学生的课程数据，并在 `orphaned_accounts` 记下原邮箱、删除时间和管理员，之后由 `GET /api/admin/orphans` 列出、`POST /api/admin/orphans/{id}/delete` 清除；`data` 为 `delete` 则在同一事务里删除该学生的全部业务行，提交后按每个文件保存时的目录删除课件文件，并清除该账号的资料目录设置，不留无主数据；其他取值返回 400。`account_events` 的操作记为 `delete`、`delete-data` 或 `purge`。SQLite 新增 `account_events` 记录操作者 ID、目标 ID、操作和时间，`temporary_passwords` 只记账号 ID 和失效时间。临时密码沿用原密码的哈希存储。

用有效临时密码登录时，`POST /api/auth/login` 返回 428 且不设置会话。客户端重新提交 `email`、临时 `password` 和不同的 `newPassword`（8 至 128 位），成功后才签发会话。过期返回 401，需再次重置。

## 事务与状态

字幕 ID 根据课程 ID 和规范化字幕内容计算；同一内容换文件名仍是同一回放，跨课程不会合并。原始字幕记录不被重新生成覆盖。

`replay_versions` 使用 `(user_id, replay_id, version)` 主键。每次生成和编辑都追加版本；人工编辑使用 `baseVersion` 乐观锁。`learning_tasks` 对 `(user_id, replay_id)` 建唯一约束，并保存确认时的章节及引用快照。重新生成、失败重试、重复导入不会改动任务或完成状态。

`replay_jobs` 持久化状态，数据库部分唯一索引防止同一账号的同一回放出现两个活动任务。默认五个工作线程、总容量二十五；超限返回 429。启动恢复将未结束的旧任务标记为 `INTERRUPTED`，不自动调用付费模型，用户可手动重试。模型请求总超时由保存的设置决定，最长 300 秒，输出最多 512 KiB，无自动网络重试或重定向；失败不会切换成本地结果。

所有 SQLite 连接显式关闭。旧版本数据库通过 `CREATE TABLE IF NOT EXISTS` 增加表，不删除或改写阶段二资料。`users` 与 `sessions` 按同样方式加入现有数据库；没有 `user_id` 的旧版业务表改名为 `legacy_*`，内容保留、不再读取。数据库位置由 `--db` 或 `KEJI_DB_PATH` 指定，默认 `.local-data/courses.sqlite3`。过期会话在登录和访问时清理。备份使用 SQLite Backup API，恢复测试验证课程、摘要版本、任务与完成状态一致。

## 参考依据

- [OpenAI Chat API 官方参考](https://developers.openai.com/api/reference/resources/chat)：兼容消息及 JSON 输出接口。
- [MDN WebVTT 格式](https://developer.mozilla.org/en-US/docs/Web/API/WebVTT_API/Web_Video_Text_Tracks_Format)：时间行、标识、NOTE 与样式块。

语音转写通过本机 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 运行 [SenseVoice Small int8](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2)。运行包包含对应许可证。
