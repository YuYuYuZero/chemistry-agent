# 目录规范与命名规则 / Directory & naming rules

## 默认目录模板

```
/app/output/
  library/{data_type}/{year}/{family}/{stem}{ext}     # 正式库
  _quarantine/{data_type}/{stem}{ext}                 # 损坏 / 空文件 / 坏压缩包，仍可追溯
  archive/archive_<case_id>.zip (+ .sha256)           # 归档包
  manifest.* versions.json duplicates.json ...        # 清单与证据
```

- `year` 缺失时为 `unknown-year`（不猜测）。
- `family` = 版本族名称：优先可信标题（置信度 ≥ 0.6）的 slug，否则为去掉版本号、日期、副本标记后的文件名。同一族所有版本放在同一目录，便于对照。
- 每个**不同内容**只落库一次；字节一致的重复文件只在清单中记录 `duplicate_of`。

## 可用占位符

| 占位符 | 值 |
|---|---|
| `{data_type}` | 见字段字典 |
| `{year}` | 元数据年份或 `unknown-year` |
| `{project}` | 项目号或 `unassigned-project` |
| `{family}` | 版本族 slug |
| `{stem}` / `{ext}` | 规范化后的原文件名主干 / 小写扩展名 |
| `{version}` | `v<族内序号>` |
| `{id}` | 文件 id |

示例：

```bash
# 项目/年份/类型
--set 'directory_template="{project}/{year}/{data_type}"'
# 文件名带族内版本号
--set 'filename_template="{family}_{version}{ext}"'
# 只保留最新版（旧版仅记录）
--set 'copy_versions="latest"'
```

## 命名规范化（`sanitize_component`）

1. Unicode NFKC 规范化（全角→半角，兼容字符统一），保留中文。
2. 替换 `/ \ : * ? " < > |` 与控制字符为 `_`；空白合并为 `_`；去除首尾 `.` `_`。
3. 每个路径段最多 150 字节（UTF-8 截断不破坏字符）；扩展名小写。
4. 无法解码的文件名字节以 U+FFFD 显示，并在 `warnings` 中注明；实际读取用原始路径。

## 重名冲突

目标路径已被**不同内容**占用时：新文件命名为 `<stem>__<sha256前8位><ext>`，记录 `name_collision` 操作，**绝不覆盖**。比较大小写不敏感（兼容 Windows/macOS 文件系统）。

## 版本识别词表

- 显式版本号：`v2`、`v1.3`、`ver2`、`version_3`、`rev4`、`r2`、`第二版`、`第3稿`
- 阶段词（成熟度递增）：draft/初稿/草稿 < submitted/投稿/送审 < revised/rev/修订/返修 < accepted/录用 < final/定稿/终稿/最终 < published/发表版
- 副本标记（仅用于归族，不代表版本）：`copy`、`副本`、`备份`、`backup`、`bak`、`old`、`new`、`(1)`、`（2）`
- 日期：`20230301`、`2023-03-01`、`2023年3月1日`

排序规则：overrides 明确顺序 > 无编号的 final/published 排最后 > 显式版本号 > 阶段词 > 文件名日期 > mtime。若排序依赖 mtime，族标记 `uncertain_order: true`，需 Agent 根据版本说明确认。

## 适用 / 不适用

- 适用：数百至数万个文件、本地或挂载目录、需要可追溯整理与交接的科研资料（文献、稿件、仪器导出数据、表格、结构文件、参考文献库）。
- 不适用：需要登录的云盘/Zotero 账户同步（本工具不访问网络）；7z/rar 解包（只记录，不展开）；扫描件 OCR（无文字层的 PDF 只能做哈希与文件名元数据）；语义层面“哪个结论更正确”的判断。
