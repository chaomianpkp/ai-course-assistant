# 课迹

课迹把一门课的资料、截止日期和回放放在一起。回放整理可以从教学网课堂实录选讲，也可以导入本地视频。整理时可以附上资料收集里已保存的课件，整份文件发给模型。笔记可打开字幕原文或课件文件，确认后加入课程看板。已经保存的画面回放仍可打开。软件首次启动时课程、回放和学习任务均为空。

登录后的「课程助手」支持通过本机 Codex、Claude Code 或自定义 API 做课程问答、作业辅导、备考练习、回放整理和截止核查。历史交接见 [阶段交接](docs/stage3/README.md)。

## 运行可运行版

在 [PR #6](https://github.com/chaomianpkp/ai-course-assistant/pull/6) 对应的 **Course assistant checks** 工作流页面，可从 **Artifacts** 下载 Windows x64 运行包 `keji-windows-x64`。解开下载文件和其中的 `keji-windows-x64.zip`，进入 `keji-stage3` 双击 `start-keji.cmd`。包内含离线语音引擎、模型和演示素材，需安装 Python 3.10 或以上版本。

用 [CS50P《Unit Tests》公开课节选](examples/cs50p-unit-tests/README.md) 可试用从声音生成字幕、字幕与画面联合整理，以及带图引用。MP4 和官方英文参考字幕位于同一目录，须由使用者手动选择导入。

Windows x64 完整版使用 `课迹_语音字幕与多模态整理版.zip`。解压后，在含有 `speech` 的 `keji-stage3` 目录双击 `start-keji.cmd`，需 Python 3.10+。升级时停止旧服务，把包内的程序文件更新到原启动目录，保留原目录的 `.local-data`，再重新启动。

在「回放整理」页右上角点「导入指南与示例」。约 8 秒的中文有声视频仍可在 [本机说明](http://127.0.0.1:8765/guide/replay) 播放和下载。[离线使用教程](docs/stage3/AI使用教程.md) · [示例视频](examples/voice-demo.mp4)

**从视频的声音生成字幕**：在「导入一讲视频」选择视频，由本页把声音转成字幕，预览后确认导入。页面不再接受手写字幕，也不从新视频抽取画面。已有纯画面回放可在详情的「为这条回放添加字幕」中选择原视频或 SRT/VTT，保存并打开联合回放。语音识别无需 API Key。整理知识点必须先配置模型。

源码运行使用 Python 3.10+。在仓库根目录按系统安装语音组件。

- macOS（Apple Silicon 或 Intel）先准备 FFmpeg，可用 Homebrew 执行 `brew install ffmpeg`。再运行 `python3 tools/prepare_speech.py`，脚本按架构选择 sherpa-onnx 静态程序。
- Windows x64 运行 `python tools/prepare_speech.py`，脚本同时准备引擎、依赖 DLL 和 FFmpeg。

两端共用 SenseVoice INT8 模型和词表。首次联网下载并校验 SHA-256，缓存位于 `.tools/asr-cache`，本地运行文件位于 `.tools/speech`。已启动的服务刷新回放页即可检测新组件。也可以设置 `KEJI_SENSEVOICE_CLI`、`KEJI_SENSEVOICE_MODEL`、`KEJI_SENSEVOICE_TOKENS` 和 `KEJI_FFMPEG`。构建网页后，`python tools/package_release.py --with-speech` 仍生成 Windows x64 包。

也可在解压目录执行：

```sh
python server/app.py
```

打开 <http://127.0.0.1:8765>，先用邮箱和密码注册、登录。服务只监听本机，课程数据和账号都保存到 `.local-data/courses.sqlite3`（可用 `KEJI_DB_PATH` 或 `--db` 指定其他位置），密码只存哈希。每个账号只能看到和修改自己的课程、资料、课件文件、回放和学习任务；这不是公网多人版本。从没有账号的旧版本升级时，旧数据保留在 `legacy_*` 表里但不迁移，需要重新导入。Windows 启动日志在 `.runtime/`；前台命令用 Ctrl+C 退出。后台启动器记录 `.runtime/server.pid`，可在任务管理器中核对该进程后结束。

可选导入明确标注的合成示例（不会代替用户确认学习任务）：

```sh
python tools/seed_demo.py
```

## 从源码构建

Node 22.12+、Python 3.10+。后端没有第三方 Python 依赖。

```sh
npm ci
npm test
npm run build
npm start
```

`npm` 脚本会探测 `py -3`、`python`、`python3`；解释器不在 PATH 时，设置 `KEJI_PYTHON` 为绝对路径。开发时分别运行 `npm run api` 与 `npm run dev`，打开 <http://127.0.0.1:5173>；API 默认端口 8765，变更时同时修改 Vite 代理。

## 部署

默认运行方式仍只监听本机。第四组课程机为 `8.130.213.80`，SSH 端口为 `1021`。**网页端口和映射尚待老师确认**。需要分别确认容器内的监听端口、对外端口、持久化目录和常驻进程许可。不得将 SSH 端口填成网页端口。仅在获得部署授权后操作课程机。

### 准备发布包

开发电脑使用 Node 22.12+ 和 Python 3.10+，执行 `npm ci`、`npm run build`、`python tools/package_release.py --output keji.zip`。只传发布包，不传数据库、个人配置、凭据和原始课程资料。Linux 运行只需 Python 3.10+（含 SQLite），无需 Node 或 Docker。把压缩包放入第四组用户目录，用 `python3 -m zipfile -e keji.zip release` 解压，进入 `release/keji-stage3`。

### Linux 启停与验收

先在可信终端设置 `KEJI_PORT`、`WEB_PORT` 和 `DATA_DIR`，分别表示内部端口、外部端口、代码目录外的本组专用持久化绝对目录。端口可以不同。脚本不自动读取 .env 文件。以下 HTTP 示例仅适用于受控的合成数据演示。正式账号和真实资料应通过受信任的 HTTPS 入口访问，入口须保留外部 Host，后端仅向该入口开放。不同端口不能隔离同一 IP 下的浏览器 Cookie，不要在共享 IP 上使用真实密码。

```bash
export KEJI_PORT="${KEJI_PORT:?先指定内部端口}"
export KEJI_BIND=0.0.0.0
export KEJI_PUBLIC_ORIGIN="http://8.130.213.80:${WEB_PORT:?先确认外部端口}"
export KEJI_DB_PATH="${DATA_DIR:?先指定持久化目录}/courses.sqlite3"
python3 tools/deploy.py check
python3 tools/deploy.py start
python3 tools/deploy.py status
```

- 访问地址只填协议、IPv4 和非默认端口，不含尾斜杠。若 HTTPS 由同机代理提供，使用 `KEJI_BIND=127.0.0.1` 和实际的 `https://` 地址。监听地址不会自动开通公网映射。
- 数据目录须归当前用户且权限为 700。库、附件目录 `materials/`、日志 `keji.log` 和进程记录写入这里。请保留发布目录直至旧服务停止。先等任务完成，升级前执行 `python3 tools/deploy.py stop` 并备份整个数据目录。同一安装重启用 `python3 tools/deploy.py restart`。后台进程可脱离终端，不保证容器重建后自行恢复。
- 如需 AI，由管理员将 `KEJI_AI_BASE_URL`、`KEJI_AI_MODEL`、`KEJI_AI_API_KEY` 注入服务环境。不要在客户端或仓库保存密钥。服务端不使用个人 CLI 账号。启用共享模型前需限制访问范围和费用。未配置时仍可管理课程和查看已有记录。
- 服务器版从「课程资料」选择课迹 JSON 文件，核对数量后导入。示例见 `examples/software-engineering.json`。教学网扩展配对、校园卡登录、选讲下载和自定义本机存储目录只在本机版提供。Linux 语音转写需另备 ffmpeg、适配 Linux 的 sherpa-onnx 离线程序、SenseVoice 模型及词表，路径见 `.env.example`。缺少这些组件不影响基础网页运行。
- `status` 只检查内部监听。在另一台电脑请求 `http://8.130.213.80:网页端口/api/health`，应返回 `status=ok`、`mode=server` 和构建文件名。核实未登录访问课程返回 401、两个账号互不可见、同一账号跨设备能看到课程、回放和学习任务完成状态。关闭开发电脑的本机服务再复查。仅 SSH 转发不能满足公网验收。
- 本地验证用 `npm test`、`npm run build`、`node tests/deployment.e2e.mjs` 和 `npm run test:e2e`。部署浏览器测试在本机临时数据库运行，可设置 `KEJI_DEPLOY_TEST_PORT` 避开已有服务。
### 第四组自动部署

仅原仓库 `main` 的 push 在单元测试、构建和浏览器检查通过后发布。PR 不运行发布任务。工作流生成最小 Linux 包，解压检查依赖后上传。部署任务使用独立 SSH 密钥传包，服务器从 GitHub 公开 API 核对工作流、提交、最新主分支和包内容摘要。服务器必须能访问 GitHub API，且 Actions 执行机必须能连接课程机的 SSH 端口。

首次启用由第四组维护者完成。

1. 修改课程机初始密码。保留原有 `~/keji-22/service.sh` 的挂载检查、配置和备份逻辑，在同目录创建 `current` 软链接指向正在使用的 `release-*` 目录，将脚本的工作目录改为 `"$BASE/current"`，执行 `./service.sh status`。保留旧版本供回滚。
2. 将已审查的 `tools/receive_release.py` 放在 `~/keji-22/ops22/`，独立于发布目录。为部署单独生成 SSH 密钥，仅将公钥以 `restrict,command="/usr/local/bin/python3 -I /home/group4/keji-22/ops22/receive_release.py" ssh-ed25519 …` 形式加入第四组的 `authorized_keys`。先确认解释器和主目录路径。禁止使用个人登录密钥。接收脚本有变化时需单独审核更新。
3. 在仓库 Settings → Secrets and variables → Actions 设置仓库级 `KEJI_DEPLOY_KEY`（专用私钥全文）和 `KEJI_KNOWN_HOSTS`（已核实的 `[8.130.213.80]:1021` 主机公钥记录）。不要在日志、聊天或工单中粘贴私钥。限制可修改工作流和主分支的成员。撤销部署时同时移除该公钥与 Secrets。
4. 合并后检查 Actions 的 deploy 日志和服务器 `./service.sh status`。发布会短暂停服，备份后切换版本。启动或健康检查失败时尝试切回旧程序，任务仍报错。不会自动覆盖数据库，涉及不兼容的表结构变更时应暂停发布并人工迁移。旧版本和快照需定期检查占用。内网健康检查通过仍需单独验证公网访问。

### 服务器备份与恢复

数据目录放在已确认挂载的私有卷上，每次启动前检查挂载和已有数据库，避免卷丢失后误建空库。指定独立的私有备份目录 `BACKUP_DIR`，不要放在数据目录内。升级前暂停写入，等任务完成后停服。以下命令在发布目录执行。

```sh
umask 077
snap="${BACKUP_DIR:?请指定备份目录}/$(date -u +%Y%m%dT%H%M%SZ)"
python3 tools/snapshot.py backup "${DATA_DIR:?请指定数据目录}" "$snap"
python3 tools/snapshot.py verify "$snap"
```

恢复时选定已校验的快照，将 `RESTORE_DIR` 指向不存在的新目录，执行 `python3 tools/snapshot.py restore "$snap" "${RESTORE_DIR:?请指定新目录}"`。恢复会重定位附件并清除登录会话。停服后把启动配置中的数据目录和 `KEJI_DB_PATH` 指向恢复位置，重启并核对课程及附件，再决定是否保留旧库。快照包含账号信息和关联资料，须限制访问并另存到受保护的独立存储。手动快照不包含程序、环境配置或日志。

### Linux 离线转写

在 x86_64 Linux 上首次安装需要联网，或提前将脚本列出的三个文件按指定名称放入缓存。安装器校验文件后写入新目录。将以下环境变量加入服务启动环境，再重启服务，用示例视频确认可生成字幕。

```sh
speech="$HOME/keji-speech"
python3 tools/install_linux_speech.py "$speech" --cache "$HOME/.cache/keji-speech"
export KEJI_FFMPEG="$speech/ffmpeg"
export KEJI_SENSEVOICE_CLI="$speech/bin/sherpa-onnx-offline"
export KEJI_SENSEVOICE_MODEL="$speech/model.int8.onnx"
export KEJI_SENSEVOICE_TOKENS="$speech/tokens.txt"
export LD_LIBRARY_PATH="$speech/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
```


## 使用

第一次用课迹，可以点登录页的「登录帮助」，或登录后点导航里的「帮助」。输入「插件」「转写」「作业」等关键词即可查找操作步骤和常见问题。查看帮助无需配置 AI。

1. 在 Chrome 中保持课迹登录，可在「资料收集 → 导入教学网课程 → 教学网登录设置」[加密保存校园卡账号](browser-extension/README.md#可选的校园卡自动登录)。进入教学网课程，点 [课迹导入助手 0.14](browser-extension/README.md)。新标签页自动采集并识别课迹账号，核对后点击「确认导入课迹」即可同步通知、作业、课件、课表、截止和课堂实录目录。保存期间可切换标签，请保留课程页和导入页。回到课迹后会自动检查更新。「我的课程」下可直接打开各门课的资料和回放。资料页支持按课程名、文件名或正文搜索，并区分本机文件与链接。
2. 在「回放整理」的「课堂实录」中按课程、日期、名称或转写状态选讲。点「只转写」或「开始分析」，[导入助手](browser-extension/README.md#按需获取课堂实录)会在静音的后台标签页进入北大播放器，用内置的 [PKU Art](https://github.com/zhuozhiyongde/PKU-Art) 下载代码获取本讲，整讲识别完成后自动保存字幕。也可以展开「导入一讲视频」，选择本地文件，预览字幕后确认保存。
3. 打开已保存回放，可选一份已入库课件，再点击“生成摘要”。整理知识点必须先配置模型；配置后把课件的整个文件发给模型。处理过程中可离开页面。
4. 点击时间引用定位带时间的文字，可编辑摘要并保存新版本，查看旧版本或导出包含原文引用的 JSON。切换课程或确认导入其他回放前，请先保存或取消编辑。
5. 在知识点旁边点击“确认成学习任务”。每讲最多一条任务，保留确认版本的来源快照；在看板勾选后刷新仍保留。从看板可以打开确认时的那条回放。
6. 在「作业辅导」核对作业要求和当前 AI 服务后点「生成作业草稿」。页面会显示检索进度，生成完成后自动打开结果。对照每段来源，编辑并保存新版本，确认后可导出 Markdown。材料不足时先补齐再生成。确认草稿不改变截止清单，也不会代交。
7. 在「备考练习」选择课程，可指定重点资料和复习范围。点「生成大纲」或「生成模拟卷」即可开始，可在当前页面取消。模拟卷答完后交卷，核对成绩、逐题解析与原文，重新练习后可以切换历史答卷。

看板支持粘贴门户课表、手动补录时段，默认折叠历史截止。在「截止清单」点「添加作业」，选课或新建课程。可直接填写，也可粘贴逐行带标签的通知，点「按通知重新填写」。检查原文和北京时间，预览后确认保存。个人作业可以更新、查看变更历史和同课资料。教学网导入项保留来源。提醒只在看板显示，勾选只记录个人进度。[作业说明与通知格式](docs/features.md#个人作业与截止提醒)

「导入一讲视频」只接收视频并在本页转成字幕。已经入库的画面回放仍可在详情里选择画面、字幕或两者。新的画面取样不再从导入页进行。预览并确认后，仍可在详情单独选择本次生成使用的来源，并可选一份课件。

在「已保存回放」勾选多条记录，选择结果所属课程并点击「合并所选回放」。打开合并记录后点击「生成摘要」。AI 综合所选来源去重，画面知识点就地展示可放大的原图，各条引用保留原回放和时间。确认任务后可在看板复核配图。涉及画面时需配置支持多图输入的模型。`npm run test:e2e` 自带 8 秒合成视频，可离线验证模拟模型流程。

## 管理员配置

默认不开启管理入口。先注册专用账号，核实本人控制该账号，再在该账号登录的浏览器打开 [当前账号](http://127.0.0.1:8765/api/auth/me)，核对邮箱并取得 ID。不要仅凭注册邮箱认定身份。停止旧服务，在同一 PowerShell 窗口设置以下变量并启动。

```powershell
$env:KEJI_ADMIN_EMAIL = '替换为已核验的邮箱'
$env:KEJI_ADMIN_ID = '替换为同一账号的 ID'
python server/app.py
```

两项均匹配且账号不处于临时改密期才会启用。服务重启后管理员需重新登录。取消配置时清除这两个变量并重启。管理员只进入「用户管理」，用普通学生账号使用课程功能。修改邮箱、重置密码或删除账号都会撤销该学生的会话与采集连接码。删除账号时可选择保留或一并删除该学生的课程数据；保留的数据进入「无主数据」，之后可在管理页清除。一并删除或清除时，课件文件也会从磁盘删除。

重置前先核实学生身份。点击「重置并复制临时密码」后，确认成功再私下转交，并清理剪贴板。学生须在 30 分钟内登录并设置新密码。若浏览器不允许复制，使用本机地址并允许写入剪贴板。详见[管理员接口](docs/stage3/api.md#管理员)。

## 连接课程助手

看板的「作业辅导」和「备考」直接打开对应页面并选中作业或课程。配置并选择当前 AI 服务后，点击生成按钮即会向该服务发送本课相关内容，可能消耗额度。每个登录会话同时只能生成一份草稿、大纲或模拟卷，普通问答可以继续。切换页面或刷新后可回到作业或备考页查看进度和记录。取消后不再接收本次结果，已经发出的模型请求仍可能计费。只用终端配对时，可通过「手动连接课程助手」在面板里生成并保存。

顶部「课程助手」随时可打开。从看板点「问答」会预选课程，资料旁的「问这份资料」还会选中具体条目。核对后输入问题，点「发送」才会提问。若已连接另一门课，可以保留当前课程，或导出需要的内容后结束会话再切换。

在自己的电脑上安装并登录 Codex CLI 或 Claude Code，确保课迹服务能在 PATH 或 `~/.local/bin` 找到对应程序。一键连接只适用于本人使用的本机服务，不要在共享服务器上开放个人模型账号。

### 一次配置

在课迹数据库旁创建 `agent-local.json`，默认位置是 `.local-data/agent-local.json`。在「AI 服务设置 → 本机账号与数据范围」查看当前课迹账号 ID。把示例中的 ID 替换为本人 ID，只保留需要的客户端。目录可用绝对路径或以 `~/` 开头的路径。请勿填入密码、Cookie、令牌或密钥。

```json
{
  "userId": "替换为本人的课迹账号ID",
  "codex": "~/.codex",
  "claude": "~/.claude",
  "claude-cogai": "~/.claude-cogai"
}
```

首次也可只填写 `userId`。登录该账号，在「AI 服务设置」的 Codex 或 Claude Code 卡片点击「配置」。在弹窗中确认配置目录，Claude 可选默认账号或 cogai。填写主目录下已有的客户端目录，例如 `~/.codex`、`~/.codex-school` 或 `~/.claude-cogai`，点击「验证并保存」。页面只接受主目录下以对应客户端名称命名的目录，不接受符号链接。其他路径由本机所有者在配置文件中指定。不要把配置文件加入版本控制。

已关联的账号可点击「修改配置」在弹窗中更换目录，登录验证失败会保留旧设置。两个 Claude 账号均已配置时，可在卡片上切换要管理的账号。点击「解除配置」再在弹窗中点击「确认解除」，只移除当前卡片所选账号的关联，保留客户端目录和登录状态。修改或解除会断开对应的助手会话，请先导出需要保留的临时回答。解除当前服务后需要重新选择服务。

设置页展示 Codex、Claude Code 和自定义 API 的配置状态。已配置表示有对应设置，点击「验证登录」可检查原生账号。点击「设为当前」切换服务，配置会保留。回放整理和课程助手共用当前选择。原生客户端支持回放字幕，处理视频画面或附带整份课件请使用支持这些输入的 API。切换后先导出旧助手会话内容，再结束会话重新连接。自定义 API 地址、模型和密钥沿用本机服务共享设置，当前服务选择按学生账号保存。

### 手动配对

未配置一键连接时，可生成一次性配对码，把页面命令复制到终端运行，Windows 使用 PowerShell。输入配对码后保持终端打开。手动模式的 Claude Code 需确认本地开发通道 `server:keji`，仅限本地开发测试。手动模式的 cogai 需要 zsh 别名。组织禁用通道时可在会话中输入「继续」。

两种方式均可指定一条资料或作业，查看工具进度与来源，编辑和导出 Markdown。普通回答只在当前会话保留，请在切换课程或结束会话前导出。发送前可在「生成结果」选择保存作业草稿、复习大纲或模拟卷。通过校验的记录按账号和课程保存在本机，清空对话后仍可从对应页面打开。收起面板不会断开。手动配对码 5 分钟有效，连接最长 1 小时，单轮超时 10 分钟。

原生客户端使用自己的登录和额度。提问、当前课程的检索片段及近期问答可能发送给所选模型。课迹不读取客户端登录凭据。请只选择允许分享的课程。课迹工具不提供代交、改写课程或勾选完成的操作。

课程助手只注册课迹的课程工具，字幕整理不注册工具。启动器关闭命令执行和外部工具，跳过个人工具配置，保留所选账号登录。依赖个人配置的自定义模型、代理和插件可能无法使用。若客户端不支持限制参数，请升级客户端或改用自定义 API。更新后请重启课迹并重新配对。

可在启动服务的同一 Python 环境运行 `python -m pip install "pypdf>=6,<8"` 改善 PDF 提取。未安装时使用内置解析器，部分课件可能读不到正文。仅支持 24 MiB 以内的 PDF，不含图片 OCR。详见[架构说明](docs/architecture.md#原生课程助手)。

## 模型服务配置

打开侧栏 **AI 服务设置**（`/settings/ai`），在「自定义 API」卡片点「配置 API」或「编辑配置」。在弹窗输入服务商的 API 地址、模型 ID 和 API Key。可选读取模型列表，再点击「测试连接与摘要」和「保存并启用」。返回回放页选择「AI 字幕整理」「AI 视频画面整理」或「AI 画面与字幕联合整理」。涉及画面时需要模型支持多图输入。

支持 OpenAI 兼容 `POST /chat/completions`，接受 Base URL 或完整接口地址；支持 JSON 模式开关和 5–300 秒生成超时。测试仅发送合成字幕，最多等待 20 秒，不保存配置、不创建课程或学习任务。密钥由后端保存在被忽略的 `.local-data/ai-config.json`（未加密），不会回显或放入浏览器存储；不要分享该文件。更换地址需重新输入密钥，停用会清除本机保存的密钥。

**完整步骤、地址示例、字幕工作流、故障排查、数据备份见 [AI 使用教程](docs/stage3/AI使用教程.md)。与上一阶段汇报和推进规划的对照见 [阶段衔接核查](docs/stage3/stage2-alignment.md)。**

已有环境配置仍可沿用：在**后端进程环境**设置下面三个变量后启动；页面配置优先，可在设置页切回环境变量。`.env.example` 仅作为说明，不会被自动读取。不要将密钥写进 `VITE_` 变量或源码。

```powershell
$env:KEJI_AI_BASE_URL = 'https://your-provider.example/v1'
$env:KEJI_AI_MODEL = 'your-model-name'
# KEJI_AI_API_KEY 由本机环境或密钥管理工具注入，不写入项目文件。
npm start
```

启用模型后，含字幕的回放可选「AI 字幕整理」。单次来源 JSON 最多 60000 字符。长字幕会先精简格式，仍超限时自动分段请求模型并汇总成一个版本，可能增加耗时和用量。模型选择来源 ID，后端据此取得原文、配图和时间供核对。失败后可在原回放点「重试整理」，无需重新转写。

## 验证与备份

```sh
npm test
npm run build
npx playwright install chromium
npm run test:e2e
python tools/backup.py
```

可设置 `KEJI_BROWSER_CHANNEL=msedge` 让普通页面测试使用 Edge。后台回放测试需要上述 Playwright Chromium，以便在隔离配置中加载真实扩展。测试使用 8766 端口及 `.runtime/` 内独立数据库，报告与截图写入 `test-results/`。备份通过 SQLite Backup API 完成，可在服务运行时执行；恢复时停止服务，保留原库，将备份复制为数据库路径后重启。

## 文档

根目录保留入口和日常协作。跨模块说明在 `docs/`。各阶段提交材料分目录保存。

| 文档 | 内容 |
| --- | --- |
| [架构说明](docs/architecture.md) | 四层职责、五个功能的做法、接口和已落地范围 |
| [功能说明](docs/features.md) | 学生在页面上能做什么 |
| [协作流程](docs/workflow.md) | 需求、Project、Milestone 和发布 |
| [贡献指南](CONTRIBUTING.md) | 分支、PR、文档怎么建、AI 怎么用 |
| [AI 协作提示词](docs/ai-prompts.md) | 各阶段怎样把任务材料拼成提示词 |
| [Agent 要求](AGENTS.md) | AI 阅读顺序和执行边界 |
| [阶段计划](docs/gantt-tasks.md) | 课程阶段日期；执行情况以阶段进度文档为准 |
| [第二阶段材料](docs/stage2/README.md) | 采集、分析设计和当时的验收 |
| [第三阶段交接](docs/stage3/README.md) | [接口约定](docs/stage3/api.md)、运行教程和验证 |
| 第四阶段 | [测试分析](docs/stage4/test-analysis.md) · [测试阶段 AI 使用说明](docs/stage4/ai-testing.md) |
| 第五阶段 | [项目开发总结、部署与演示](docs/stage5/project-summary.md) |

## 代码位置

当前生成在 `server/` 进程内完成。下表按 [架构说明](docs/architecture.md) 的分层，列出仓库里已经存在的路径。

| 层 | 路径 | 作用 |
| --- | --- | --- |
| 材料 | `browser-extension/` | 教学网采集 |
| 材料 | `server/blackboard.py`、`server/domain.py`、`server/repository.py`、`server/material_files.py` | 校验与入库；课表、资料、截止、完成勾选，以及资料目录里的课件和附件 |
| 材料 | `server/subtitles.py`、`server/speech.py`、`server/video_frames.py`、`server/replay_sources.py` | 字幕、语音转写、画面取样与来源 |
| 生成 | `server/replays.py`、`server/summarizers.py`、`server/ai_settings.py` | 回放任务队列、摘录或模型适配器、模型配置 |
| 调用 | `server/app.py`、`server/auth.py` | 本机 API、来源校验、账号与会话、静态页面 |
| 前端 | `src/views/DashboardView.vue`、`MaterialsView.vue`、`ReplayView.vue`、`src/components/ReplayImport.vue` | 看板、资料、回放与字幕导入 |
| 前端 | `src/components/DeadlineList.vue`、`HomeworkEditor.vue`、`src/utils/homework.js` | 看板截止清单、个人作业确认与提醒 |
| 前端 | `src/views/LoginView.vue` | 注册、登录；未登录时不加载课程数据 |
| 前端 | `src/views/StudyView.vue`、`src/components/DraftReview.vue`、`src/components/PracticePaper.vue` | 作业辅导、备考练习与历史记录 |
| 后端 | `server/study.py` | 草稿版本与确认、复习大纲、模拟卷及答卷评分 |
| 前端 | `src/views/AISettingsView.vue` | 模型配置、密钥保留或清除、连接测试 |
| 测试与说明 | `tests/`、`docs/stage3/` | 回归与浏览器测试；接口、验收和演示步骤 |

课程助手入口为 `src/components/CourseAgent.vue`，后台调用在 `server/local_agent.py`，MCP 与终端启动器为 `tools/keji_agent.py`，会话和资料查询见 `server/agent.py`、`server/agent_tools.py`，五类任务说明在 `server/agent_skills/`。

`/demo/dashboard`、`/demo/materials`、`/demo/replay` 和 `/test/hello` 不在导航中，地址栏打开也不会进入合成数据页。
