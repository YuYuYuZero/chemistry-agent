# 字段字典 / Field dictionary（manifest.json / manifest.csv）

每个源文件一条记录（包括被跳过、失败、重复的文件——不会静默消失）。

## 文件级字段

| 字段 | 类型 | 含义 | 来源 |
|---|---|---|---|
| `id` | str | 本次运行内稳定编号 `F0001…`（按遍历顺序，同输入重跑一致） | 工具 |
| `status` | enum | `archived` 已落库 / `deduplicated` 与他文件字节一致未重复拷贝 / `quarantined` 损坏或空文件放入 `_quarantine/` / `skipped` 临时文件、符号链接等 / `failed` 无权限、读失败、拷贝校验失败 / `excluded` overrides 排除 / `superseded_not_copied` 仅保留最新版模式下的旧版 | 工具 |
| `source_path` / `source_rel` | str | 源绝对路径 / 相对输入根的路径（压缩包成员为 `pkg.zip!/inner/path`） | 文件系统 |
| `origin` | enum | `input` 或 `archive`（来自压缩包展开） | 工具 |
| `archive_parent` | str | 压缩包成员所属压缩包的 id | 工具 |
| `library_path` | str/null | 落库副本相对 output 的路径；未落库为 null | 工具 |
| `sha256` | str | 源文件内容哈希；副本拷贝后重新计算并比对 | 计算 |
| `size`, `mtime`, `mode` | | 字节数、修改时间（ISO8601）、权限位 | `lstat` |
| `data_type` | enum | paper / manuscript / slides / table / reference / note / figure / structure / raw_data / code / config / archive / other | 扩展名映射（`EXT_TYPES`） |
| `integrity` | enum | `empty` / `corrupt`（PDF 缺头或 `%%EOF`，OOXML 非法 zip）/ `corrupt_archive` | 结构检查 |
| `canonical` | bool | 是否为该内容（sha256）的保留副本 | 去重 |
| `duplicate_of` | id | 字节一致的保留副本 id | 去重 |
| `family_id`, `family_slug` | | 版本族编号与名称（名称取可信标题或去版本号后的文件名） | 版本 |
| `version_index`, `is_latest` | int, bool | 族内顺序（1 = 最早）与是否最新 | 版本 |
| `superseded_by` | id | 被哪个版本替代 | 版本 |
| `version_token` | obj | 文件名中解析出的 `{num, stage, label}` | 文件名 |
| `name_date` | str | 文件名中的日期 | 文件名 |
| `aliases` | list | `{value, source}`，来自登记表或 overrides | sidecar / override |
| `text_method`, `text_chars` | | 文本抽取方式（pdftotext / pypdf / ooxml / text:编码）与长度 | 工具 |
| `embedded_created/modified/revision`, `last_modified_by` | | Office 文档内嵌属性 | docProps/core.xml |
| `references` | list | `.bib/.ris` 解析出的条目（key/title/author/year/doi/file） | 内容 |
| `warnings` | list | 非致命问题 | 工具 |

## 元数据字段（`metadata.<field>`）

每个字段都是对象：`{"value", "source", "confidence", ["conflicts"], ["also_supported_by"]}`。

| 字段 | 说明 | 可能来源（优先级高→低） |
|---|---|---|
| `title` | 标题 | override > sidecar > 内嵌属性(PDF Info / docProps) > 内容 `title:` 行 > 内容首个标题样式行 |
| `authors` | 作者（原样字符串，不拆分不猜测） | 同上 |
| `year` | 年份（4 位） | override > sidecar > 内容(©/published/收稿…) > 文件名日期/年份 |
| `doi` | DOI | 内容（前 20k 字符）/ 文件名 |
| `project` | 项目号 / 课题号 | sidecar > 内容 `project:` 行 > 文件名中的编码模式（低置信度 0.35） |
| `instrument` | 仪器型号 | sidecar > 内容中的厂商名+型号 |
| `version_label` | 文件名中的版本标签 | 文件名 / sidecar |
| `page_count` | PDF 页数 | pdfinfo / pypdf |
| `journal`, `retention`, `access`, `source`, `status`, `note`, `data_type` | 登记表中出现时保留 | sidecar / override |

`source` 定位格式：
- `filename:<name> (date token)`
- `content:line N` / `content:line N (key: value)` / `content:line N (first heading-like line)`
- `embedded:pdf_info.Title`、`embedded:docProps/core.xml:creator`
- `sidecar:<register path>#row=N,col=<header>`
- `override:<agent 填写的证据>`

冲突：不同值时按优先级（同优先级取更高置信度）保留胜者，败者写入 `conflicts` 字段和 `conflicts.json`，不丢弃。

## 其他输出文件字段

- `versions.json.families[]`: `family_id, name, members, latest, chain[{id, path, sha256, version_index, supersedes, diff{size_delta, page_delta, text_similarity, lines_added, lines_removed, sample}, order_evidence, aliases_same_content}], order_rule, uncertain_order, links[{a, b, evidence}]`
- `duplicates.json`: `exact[{sha256, canonical, canonical_path, duplicates[], evidence, rule}]`, `near_duplicates[{a, b, jaccard5}]`
- `versions.json.families[].constraints_used[]`: `{older, newer, kind(override|note|note-latest), evidence}`
- `recovery_plan.json.plan[]`: `target, path, problem, candidates[{id, path, type(same_name_intact_copy|same_family_version|similar_name|renamed_candidate), ...}], action`
- `recovery_log.json[]`: `target, target_path, candidate, candidate_path, restored_to, sha256, verified, status, reason, ts`
- `summary.json`: 计数、字段填充率、`version_note_constraints`、`reference_links`、`referenced_but_missing`、`recovery_plan_entries`、`replay_command`
- `failures.json[]`: `item_id, path, kind, severity(error|warning|info), detail, recovery, ts`
- `operations.jsonl`: 每行 `{seq, ts, op, status, ...}`，op ∈ run_start, read_case, hash, expand_archive, control_file, skip, empty_dir, failure, sidecar_applied, override_*, dedupe_exact, version_note, alias_from_note, version_notes_parsed, reference_library, version_constraint_conflict, version_order_uncertain, recovery_plan, recover, copy, skip_copy, name_collision, copy_hash_mismatch, index_built, verify_library, archive_package, result_draft, run_end
