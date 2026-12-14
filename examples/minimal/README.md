# 最小调用示例（示例，非正式案例）

> 示例文件名使用 ASCII（便于跨平台打包），文件内容含中文；工具本身完整支持中文、特殊字符文件名（见 selftest）。
>
> `example_output_ILLUSTRATIVE/` 下的文件是**示意输出**，由下面这条命令在本目录的合成输入上生成，只用来说明接口。它不是平台正式案例的结果，也不是任何案例的答案。

## 输入 `input/`

| 文件 | 设计意图 |
|---|---|
| `drafts/report_v1.md`、`drafts/report_v2.md` | 同一报告的两个版本，内容有少量差异 |
| `backup/report - copy.md` | 改名备份，字节与 v1 完全相同，应判为重复 |
| `raw/GC_run#3 (2024-05-02).csv` | 文件名含特殊字符的仪器原始数据 |
| `register.csv` | 登记表，提供年份、项目号、仪器型号、别名 |
| `version_notes.txt` | 管理性版本说明（中文内容），由工具自动解析，供 Agent 核对 |
| `case.json` / `task.md` | 示例任务与输出合同 |

## 调用

```bash
python3 scripts/archivist.py run --input examples/minimal/input --work /tmp/ex_work \
  --output /tmp/ex_out --case examples/minimal/input/case.json
python3 scripts/archivist.py search "Agilent 7890B GC 的原始数据是哪个文件?" --output /tmp/ex_out --work /tmp/ex_work -k 3
```

## 示意输出要点（见 `example_output_ILLUSTRATIVE/`）

- `tree.txt`：报告 v1 和 v2 落在同一个版本族目录；GC 数据按登记表年份归到 `table/2024/`。
- `duplicates.json`：`backup/report - copy.md` 按 sha256 判为 `drafts/report_v1.md` 的重复，没有再拷贝一份。
- `versions.json`：`FAM001` 链为 v1 → v2，附 diff 摘要（`Batch 5` 转化率 25→26，新增 error analysis）。顺序证据中包含工具从 `version_notes.txt` 第 1 行“report_v2.md 替代 report_v1.md”**自动解析**出的约束，见 `constraints_used` 和 `agent_review.md`。
- `manifest.csv`：GC 数据的年份、项目号、仪器型号来自 `sidecar:register.csv#row=2`，别名为 `GC-3`。
- 检索：问题的第一命中是 `raw/GC_run#3 (2024-05-02).csv`，命中字段为文件名、别名和仪器型号。
- `result_draft.json`：`answers` 字段为 `TODO_AGENT`。Agent 读完检索证据后填写，再运行 `finalize`。

Agent 最终写出的 `result.json` 示意（**示例**）：

```json
{
  "case_id": "example-001",
  "status": "completed",
  "inventory": {"files_seen": 6, "archived": 5, "deduplicated": 1, "manifest": "manifest.json"},
  "duplicates": [{"canonical": "drafts/report_v1.md", "duplicates": ["backup/report - copy.md"], "evidence": "identical sha256"}],
  "version_chains": [{"family": "cu-zno-催化-co2-加氢报告", "chain": ["drafts/report_v1.md", "drafts/report_v2.md"],
                      "evidence": ["version token v1/v2", "version_notes.txt line 1"]}],
  "failures": [],
  "answers": [{"question": "Agilent 7890B GC 的原始数据是哪个文件?", "answer": "raw/GC_run#3 (2024-05-02).csv",
               "evidence": "register.csv row 2 (仪器型号=Agilent 7890B, 别名 GC-3)"}],
  "uncertainty": [],
  "artifacts": {"manifest": "manifest.json", "versions": "versions.json", "log": "operations.jsonl", "checksums": "checksums.sha256"}
}
```
