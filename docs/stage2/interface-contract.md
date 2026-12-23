# 资料接口约定（第二阶段定稿）

第二阶段让一门课的课表、截止与课件出现在看板和资料页。下表记录当前可运行接口，含后续新增的个人作业。回放生成后来在服务器进程内实现，字段以 [第三阶段接口](../stage3/api.md) 为准。

## 当前可运行接口

|方法与路径|输入/返回|作用|
|---|---|---|
|GET /api/health|服务状态|启动检查|
|GET /api/catalog/revision|userId、revision|按账号检测导入、附件和个人作业版本变化。客户端只比较版本是否相同|
|GET /api/catalog|courses/materials/deadlines/schedules/collections|看板和资料页只读数据|
|GET /api/connector|内存临时连接码|连接本机Chrome采集助手|
|POST /api/blackboard/imports|教学网快照；`inserted/updated/unchanged`，以及 `materials:[{id,source}]`|仅保存用户确认的采集结果。返回的资料编号用于随后保存附件|
|POST /api/imports|带来源的人工补充清单；同上计数和 `materials`|文字/JSON补充|
|GET /api/records/{id}/history|历次版本及原始记录|来源与变化追溯|
|GET /api/materials/storage|`directory`、`defaultDirectory`、`custom`|当前资料目录；默认是数据库旁边的 `materials`|
|POST /api/materials/storage|`{directory}`；空字符串恢复默认|设置本机绝对路径并创建文件夹。不能放在项目源码里|
|POST /api/records/{id}/files|`{filename,contentBase64,sourceUrl?}`|把课件或附件写入资料目录。新建 201，相同内容 200。单文件不超过 20MB|
|GET /api/records/{id}/files/{fileId}|文件字节|从当前资料目录取回已保存的文件|
|GET /api/records/{id}/files/{fileId}/pages|`pages:[{page,text}]`|能解析时的页码和页内文字。PDF 只记页数|
|POST /api/homework|个人作业和确认标记，返回 `{id,version}`|创建个人截止项|
|PATCH /api/homework/{id}|全部字段及 `baseVersion`，返回 `{id,version}`|按版本更新本人的手填或粘贴记录|
|PATCH /api/deadlines/{id}|done布尔值|仅修改学生本地完成标记|

导入完整字段由server/domain.py校验。稳定ID由记录类型、课程ID、来源URL、来源定位生成，与采集时间无关。所有导入先校验、后单事务保存，错误返回400且零写入。GET 只读目录，不改变教学网。资料导入使用 POST，与回放摘要任务分开。

课表记录为schedules数组，含title、weekday（1至7）、startTime/endTime（HH:mm，北京时间）、periods、location、rawText、note、source。只记录课程页明确给出的每周安排，不推算日期和教学周次；未识别到课表时不编造记录。版本和来源规则与其他记录一致。

## 课堂实录目录

教学网快照的可选字段 `collection.recordings` 为最多 500 条的数组。每项只接受 `title`（1 至 200 字，禁止链接或凭据）和 `time`（北京时间，如 `2026-10-13 13:00:00`）。同一课程的时间和名称组合不能重复。不要提交观看地址。缺少此字段时保留上次目录并标记 `recordingsStale: true`，显式空数组表示本次已确认无课次。已转写的回放独立保留。

`GET /api/catalog` 的 `collections[]` 在有实录快照时返回 `recordingsCheckedAt` 及 `recordings`，每项由后端补充当前账号和课程范围内的 `id`。转写后使用[回放接口](../stage3/api.md#语音转字幕与补充来源)关联。

## 个人作业

使用学生会话。预览在浏览器内完成。示例为已有课程 `se` 的 `POST /api/homework` 请求。

```json
{
  "courseId": "se",
  "title": "迭代验收报告",
  "due": "2026-12-22T23:59:00+08:00",
  "submission": "上传 PDF",
  "requirements": "列出验收条件和一条失败用例。",
  "sourceText": "截止时间：2026-12-22 23:59",
  "confirmed": true
}
```

- 课程须属于当前账号。新建课程先调用 `POST /api/courses`（`id`、`name`），两次写入独立，作业保存失败时已建课程仍在。标题、提交方式和要求分别限 200、500、5000 字。原文可省略，最多 10000 字。截止须是有效的北京时间，精确到分钟，固定后缀 `:00+08:00`。
- 创建返回 201，编号由服务端随机生成。更新请求另需正整数 `baseVersion`，不允许换课。返回 200，内容相同则版本不变。记录和历史在同一写事务内保存，完成状态仍走 `PATCH /api/deadlines/{id}`。
- `GET /api/catalog` 的 `deadlines` 中，个人记录含 `manual: true`、提交方式、要求和原文。来源标题是“个人录入”或“粘贴通知”，`source.url` 和 `source.locator` 为空，不生成外链。按 `GET /api/records/{id}/history` 读取历次版本。
- 参数异常或未确认返回 400，未登录 401，管理员 403，课程或可编辑记录不存在 404。旧版本写入，或新增、改名、改期时与同课的其他同名同刻记录冲突，返回 409。后续导入原件与个人记录独立，允许继续修改个人要求。

## 资料文件

课件和附件的文件字节保存在本机资料目录，元数据在同一 SQLite 的 `material_files`。目录默认是数据库旁边的 `materials`（也就是 `.local-data/materials`）。资料页不展示这个位置，也不提供手工填写或 JSON 清单。`POST /api/materials/storage` 仍可改目录，选择写在数据库旁边的 `materials-dir.json`；更换后新文件写入新位置，已保存的文件留在原文件夹。

`GET /api/catalog` 的每条资料增加 `files`，包含 `id`、`filename`、`size`、`pageCount`、`sourceUrl`、`savedAt`，不含文件字节。允许的扩展名为 pdf、ppt、pptx、doc、docx、txt、md、png、jpg、zip。服务不向教学网发起下载，也不接收 Cookie。教学网导入助手在当前课程页下载课件和附件，再以原始字节提交；文件名没有后缀时，服务按内容类型和文件头补上。mp4 在导入时跳过，不写入资料目录。单个文件不超过 256 MiB。页面不要求学生另行上传。txt、md 和 pptx 会记下每页文字；PDF 只记下页数。

## 生成任务

回放已经按进程内任务落地：创建任务后立即返回编号，前端再查询状态。来源由服务端解析，失败保留上一版成功结果，确认和勾选单独写入。路径和字段见 [第三阶段接口](../stage3/api.md)。

作业辅导和备考的服务端生成尚未实现。[分析设计](analysis-design.md) 里的 `/api/guidance-jobs`、`/api/guidance-jobs/{id}`、`/api/drafts/{id}/review` 仍是设计，当前服务没有注册，不能在演示中当成可调用接口。实现时在同一进程里新增任务类型：固定材料快照，生成结果经引用校验后保存，学生确认单独写入。产品不代交教学网。
