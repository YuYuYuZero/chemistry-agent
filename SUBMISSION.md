# SUBMISSION：科研资料入库、版本管理与归档 Skill（research-archivist v1.3.0）

## 提交包结构（全部为 UTF-8 文本，27 个文件，约 200KB；另有 .gitignore、.gitattributes）

```
SKILL.md                         Skill 本体（YAML frontmatter: name / description），Agent 执行手册
README.md                        使用说明、依赖、接口、自查方法、适用边界、维护信息
SUBMISSION.md                    本文件
GITHUB_URL.txt                   GitHub 公开链接
scripts/archivist.py             核心工具（只用 Python 标准库）：run / search / recover / verify / finalize
scripts/selftest.py              自测：两个合成问题资料库 + 35 项断言
config/default_config.json       默认配置（目录模板、命名模板、阈值等）
docs/field_dictionary.md         字段字典（含每个元数据字段的出处格式）
docs/naming_and_directory_rules.md  目录规范、命名规则、版本词表、重名策略
docs/method.md                   方法、算法、限制
examples/minimal/                最小调用示例：输入、命令、示意输出（标注为示例）
```

所有文件都由作者编写，提交包里没有预制答案，也没有正式案例的输出。

---

## 核心亮点

1. **版本说明 → 可验证的版本链**（基础 Agent 最容易断链的地方）
   - 工具自动读取说明、README、changelog 类文件，识别如下句式：
     - 后者为新：`A 被 B 取代`、`A → B`、`A superseded by B`
     - 前者为新：`A 替代 B`、`A supersedes B`
     - 判断式：`A 是 B 的旧版`
     - 状态与别名：`最新版：X`、`X 作废`、`X 别名 Y`
   - 这些句子被转成带原文行号的版本约束，再与版本号、阶段词（初稿 < 投稿 < 修订 < 录用 < 定稿 < 发表）、文件名日期一起做**稳定拓扑排序**。约束出现矛盾时，按强度丢弃最弱的一类，并记录冲突。
   - 只有每一对相邻版本都有证据时，才把版本链标为确定，否则标 `uncertain_order`，交给 Agent 核对。
   - 自测中故意把新版本的 mtime 设得更早，工具仍能按说明排对顺序。

2. **按内容判断重复，从不覆盖文件**
   - 用 sha256 判定完全重复，用 5-gram Jaccard 找近重复候选；文件名只作弱线索。
   - 改了名的备份、压缩包里的重复文件都能识别。
   - 落库时只拷贝、不移动，拷贝后重新校验哈希；重名但内容不同时加哈希后缀，**绝不覆盖**。

3. **每个元数据值都有出处，资料库可以对齐**
   - 元数据来自文件名、正文行、内嵌属性、登记表行、文献库条目或 Agent 修正，每个值都注明来源，如 `sidecar:register.csv#row=2`、`content:line 3`、`sidecar:library.bib#key=chen2019`。
   - `.bib`、`.ris`、CSL-JSON（Zotero 导出）条目按 file 字段 → DOI → 标题匹配到实际文件，并把 citekey 记为别名。
   - 登记表或文献库指向不存在的文件时（悬空引用）逐条报告，并给出改名候选。

4. **失败不隐藏，恢复可追溯**
   - 无权限、损坏、空文件、坏压缩包、符号链接、临时文件、拷贝校验失败、空间不足，都会写进 `failures.json`，并附恢复方式。
   - `recovery_plan.json` 为每个问题文件列出候选来源：同名完好副本、同族其他版本（注明是替代而非原样恢复）、相似文件名。
   - `recover` 子命令执行恢复，恢复后的文件经哈希校验，并写入日志。

5. **为 Agent 预算设计**
   - 主体处理只需 1 条命令；`agent_review.md` 按优先级列出需要人判断的事项。
   - Agent 用带 evidence 的 `overrides.json` 修正后重跑，结果幂等、可以完整重放。
   - `finalize` 检查合同字段是否齐全、有没有遗留 TODO、case_id 是否一致。整个流程适配平台的 64 次请求、900 秒预算。

---

## 1. 好任务：解决什么真实问题，为什么值得做

科研资料到交接或结题时往往很乱：
- 同一份稿件存着 `v1`、`final`、`final (1)`、`- 副本` 等多个版本；
- 哪个替代了哪个，只写在一份管理性的"版本说明"里；
- 登记表和文献库（.bib/Zotero）里的文件名和实际文件对不上；
- 压缩包里套着重复文件，有些 PDF 已经损坏。

基础 Agent 在这类任务上常见的问题有：
1. 只给出分类建议，并不真正落库；
2. 移动文件时不留哈希和日志；
3. 遇到特殊字符、深层目录、无权限或损坏的文件时静默跳过，却报告"全部完成"；
4. 同名文件直接覆盖，版本链断裂；
5. 按文件名或 mtime 猜版本和元数据。

这些错误都很难事后发现，结果是整理过的资料反而更不可信。

本作品聚焦"**目录组织 + 元数据维护 + 版本管理 + 恢复 + 长期归档**"这一条完整、可检查的链路。判断是否做对，只看三件事：
- 落库目录树和清单是否与约定一致；
- 重复和版本是否按内容与证据判断；
- 他人能否按记录复跑并核对结果。

## 2. 好作品：怎么用，关键流程、输入输出和适用条件

```bash
python3 $S/scripts/archivist.py run --input /input --work /app/work --output /app/output --case /input/case.json
cat /app/output/agent_review.md                      # Agent 按清单核对
python3 $S/scripts/archivist.py search "问题" ...     # 检索证据（文件、行号、片段）
python3 $S/scripts/archivist.py recover --apply-safe | --pick ID=CAND
python3 $S/scripts/archivist.py run ... --overrides /app/work/overrides.json   # 带证据修正后重跑
python3 $S/scripts/archivist.py finalize / verify
```

`run` 的流水线：
1. 盘点 → sha256 → 安全解包（防 zip-slip、识别加密/CRC/GBK 文件名）→ 完整性检查；
2. 文本与元数据抽取 → 登记表映射 → 文献库对齐 → 版本说明解析；
3. 内容去重 → 版本族与约束排序（附 diff）；
4. 按模板**拷贝**落库并逐个复核哈希；
5. 生成恢复计划 → 检索索引 → BagIt 风格归档包 → 交接说明、复核清单、result 草稿。

**输入**：`/input/case.json`、`task.md` 和资料目录（只读）。

**输出**：`/app/output/` 下的以下内容：
- `library/` 和 `_quarantine/`
- `manifest.json/csv`、`versions.json`、`duplicates.json`、`conflicts.json`、`failures.json`
- `recovery_plan.json`、`recovery_log.json`、`recovered/`
- `operations.jsonl`、`checksums.sha256`、`tree.txt`、`HANDOVER.md`、`agent_review.md`
- `search_index.json`、`search_results.json`、`archive/*.zip`
- `result.json`

**适用条件**：Linux、macOS 或 Windows，Python ≥ 3.8，零第三方依赖；有 poppler 时 PDF 抽取效果更好。不联网，不修改源目录。

**不适用**：云端账户同步、7z/rar 解包、OCR、对科学结论的判断。

## 3. 好效果：对比与效果

**正式对比**由平台完成：3 个固定案例，每个条件各跑 3 次，比较基础 Agent 和加载本 Skill 的 Agent。本作品不提供、也不编造任何 benchmark 分数。

**作者侧可复现的证据**：`python3 scripts/selftest.py` 共 35 项，在 Windows 和 Linux（WSL Ubuntu 22.04，无 poppler）上全部 PASS。Linux 上还以非 root 用户实测了无权限目录、无权限文件和符号链接。下表把基础做法（按文件名或 mtime 整理）常见的结果与本 Skill 的实测行为放在一起对照：

| 难点（合成测试数据） | 按文件名 / mtime 整理的常见结果 | 本 Skill 实测行为 |
|---|---|---|
| 改名备份（与 v1 字节相同） | 当作新文件，重复入库 | 按 sha256 判为 `duplicate_of`，不重复拷贝 |
| 压缩包内的重复文件 | 不展开或直接覆盖 | 安全展开，识别为重复 |
| `v1` / `v2` / `final (1)`（分散在不同目录） | 版本链断裂，或 `final` 排序错误 | 归为同一族，v1 → v2 → final，附 diff |
| 版本名不带版本号，**mtime 被颠倒** | 按 mtime 排出错误顺序 | 依据版本说明"alpha 替代 beta"、"old → new"排对，并附原文行号 |
| 说明中的"X 别名 Y" | 被忽略 | 记为 X 的别名，可以检索 |
| .bib 条目（无 file 字段，有 DOI） | 与实际文件脱节 | 按 DOI 关联，补全作者，citekey 记为别名 |
| .bib 条目对应的 PDF 没有交付 | 不报告 | 记为 `reference_entry_without_file` |
| 登记表写 `Smith2020_final.md`，实际文件是 `Smith2020-final.md` | 静默丢失元数据 | 报告断链，并给出改名候选 |
| 损坏的 PDF，`backup/` 里有完好的同名文件 | 损坏件入库，或静默跳过 | 隔离损坏件；恢复计划找到备份；`recover --apply-safe` 恢复并校验哈希 |
| 空文件、伪 zip、Office 锁文件 | 混入资料库 | 前两者隔离，锁文件记为跳过，每项都附原因 |
| 深层目录 + `#()&` 特殊字符 | 偶尔失败 | 正常落库，哈希校验通过 |
| 无权限目录和文件（Linux） | 静默跳过 | 记为 `permission_denied`（error），状态为 partial |
| 重跑 | 结果不一致或重复拷贝 | id、哈希、路径完全一致 |

**预期增益**（有待平台对照验证）：
- **落库正确性**：文件与清单一一对应，有哈希复核。
- **版本与重复**：按内容和证据判断，不确定处明确标出。
- **字段可信度**：每个字段都有出处。
- **恢复与断链**：可以发现，并可以追溯。
- **效率**：主体处理只需 1 次调用，加上复核清单，Agent 的请求留给真正需要阅读的部分。

**限制**（如实说明）：
- 版本说明解析基于关系词规则，否定句和复杂句式可能漏判，所以每条约束都附原文，供 Agent 复核，Agent 修正的优先级最高。
- 缺少任何证据时，版本顺序只能依据 mtime，并会标记为不确定。
- 无文字层的扫描 PDF 只能做哈希和文件名层面的处理。
