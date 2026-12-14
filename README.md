# research-archivist：科研资料入库、版本管理与归档 Skill

这个 Skill 供 Agent 调用。它把一批杂乱的科研文件（论文 PDF、稿件、仪器导出数据、表格、参考文献库、压缩包）按约定**真实落库**，并输出可复核的清单、哈希、版本链、操作日志和归档包。重复与版本关系**按内容**判断，不按文件名判断。所有跳过、失败和冲突都会记录下来，不会被静默丢弃。

- Skill 入口：[`SKILL.md`](SKILL.md)（Agent 执行手册）
- 核心工具：[`scripts/archivist.py`](scripts/archivist.py)，只用 Python 3.8+ 标准库，不需要安装任何包
- 自测：[`scripts/selftest.py`](scripts/selftest.py)
- 文档：[字段字典](docs/field_dictionary.md) · [目录与命名规范](docs/naming_and_directory_rules.md) · [方法说明](docs/method.md)
- 最小示例：[`examples/minimal/`](examples/minimal/)

## 依赖

| 依赖 | 必需 | 用途 |
|---|---|---|
| Python ≥ 3.8 | 是 | 运行全部功能（仅用标准库） |
| poppler-utils（`pdftotext`、`pdfinfo`） | 否 | 提高 PDF 文本和页数抽取质量；缺失时降级为 pypdf 或原始扫描 |
| `pypdf` | 否 | PDF 文本抽取的备选方案 |

## 快速使用

```bash
S=/skills/weekly-skill          # 或本仓库路径
python3 $S/scripts/archivist.py run --input /input --work /app/work --output /app/output --case /input/case.json
python3 $S/scripts/archivist.py search "关键词 或 question" --output /app/output --work /app/work
python3 $S/scripts/archivist.py recover --output /app/output --apply-safe   # 按恢复计划恢复损坏件（只做安全情形）
python3 $S/scripts/archivist.py verify --output /app/output          # 复核哈希与归档包
python3 $S/scripts/archivist.py finalize --output /app/output --case /input/case.json   # 检查 result.json
```

常用参数：

- `--input` 可以重复给出多个；case.json 中引用的已存在的绝对路径会自动加入。
- `--config config/default_config.json`：使用配置文件。
- `--set key=<JSON值>`：单项覆盖配置，例如 `--set 'directory_template="{project}/{year}/{data_type}"'`。
- `--overrides overrides.json`：Agent 依据版本说明或登记表写的修正。每一条都要带 `evidence`，格式见 SKILL.md 第 4 步。

## 输入与输出

- **输入**：一个或多个只读目录或文件，可选 case.json（提供 `case_id`、`output_contract`、questions）。
- **输出**（位于 `--output`）：
  - 落库副本：`library/`、`_quarantine/`
  - 清单与证据：`manifest.json/csv`、`versions.json`、`duplicates.json`、`conflicts.json`、`failures.json`、`operations.jsonl`、`checksums.sha256`、`tree.txt`、`HANDOVER.md`、`summary.json`、`run_config.json`
  - 检索：`search_index.json`、`search_results.json`
  - 归档包：`archive/*.zip`
  - result 草稿：`result_draft.json`

各字段的含义见字段字典。

## 自查方法

```bash
python3 scripts/selftest.py         # 构造 16 个文件的合成“问题资料库”（重复、改名、版本、压缩包、损坏、空文件、深层目录、特殊字符、登记表…），另含一个“文档库修复”场景（版本说明、别名、.bib、登记表断链、损坏件恢复），共验证 35 项保证，结果应全部 PASS
cd /app/output && sha256sum -c checksums.sha256
```

## 适用与不适用

适用于本地或挂载目录中的科研资料，用来入库、去重、做版本链、补元数据、生成交接清单和归档包。

不适用的情况：
- 云盘或 Zotero 账户同步（工具不联网）
- 7z/rar 解包
- OCR
- 对科学结论本身的判断

详见 [method.md](docs/method.md)。

## 维护信息

- 版本 1.3.0，许可证 MIT。
- 问题反馈：在本仓库提交 Issue。
