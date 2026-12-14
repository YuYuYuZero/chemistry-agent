# 方法说明 / Method

## 总体设计：确定性工具 + 证据驱动的 Agent 修正

基础 Agent 在资料整理任务上的典型失败：只给建议不落库；移动文件不留哈希与日志；对特殊字符、深层目录、无权限文件静默跳过；同名覆盖导致版本链断裂；按文件名猜元数据。

本 Skill 把**可确定的部分**（遍历、哈希、解包、结构校验、文本抽取、去重、版本候选、落库、复核、归档、索引）交给一条命令完成，保证可复跑；把**只能靠阅读判断的部分**（管理性版本说明、登记表名称不一致、问题回答）留给 Agent，并要求 Agent 通过带证据的 `overrides.json` 回写，再次运行使结果一致。这样：

- 预算友好：主体处理 1 次调用，Agent 的请求用于真正需要理解的部分；
- 可复核：所有结论都能从 `operations.jsonl` + `run_config.json` + `overrides.json` 重放出来。

## 流水线

1. **盘点**：`os.walk(followlinks=False)`，`onerror` 捕获无权限目录；`lstat` 区分普通文件、符号链接、特殊文件；控制文件（case.json/task.md）单独记录；OS 垃圾与 Office 锁文件记录为 skipped。
2. **哈希**：sha256 流式计算（1 MiB 块，可处理大文件）；读失败分 `permission_denied` / `read_error`。
3. **解包**：zip / tar(.gz/.bz2/.xz) 展开到 work 区；拒绝绝对路径与 `..`（zip-slip）；检测加密成员、CRC 错误、总大小上限；GBK 编码的旧 zip 文件名自动转码；最多嵌套 2 层。损坏压缩包记失败并隔离。
4. **完整性与文本**：PDF 检查 `%PDF-` 头与 `%%EOF` 尾；文本用 pdftotext → pypdf → 原始扫描三级降级；docx/xlsx/pptx 解析 XML 与 `docProps/core.xml`；纯文本按 utf-8 / gb18030 / utf-16 / latin-1 依次解码。
5. **元数据**：文件名（日期、年份、版本号、阶段词、项目编码模式）→ 内容（DOI、`key: value` 行、标题行、©年份、仪器厂商型号）→ 内嵌属性 → 登记表（csv/tsv/xlsx/json 中含文件名或别名列的表格，按文件名/主干/相对路径匹配）→ overrides。每个值保留出处与置信度；冲突按优先级裁决并保留败者。
6. **去重**：sha256 相同即为同一内容；保留副本选非压缩包来源、最早 mtime、最短路径。近重复：5 字符 shingle 的 Jaccard ≥ 0.85 记录候选。
5b. **参考文献库对齐**：解析 `.bib`、`.ris`、CSL-JSON/Zotero 导出条目，依次按 `file` 字段 → DOI → 标题（等于元数据标题或出现在正文前 6000 字符）匹配实际文件。补全作者、年份、DOI、期刊，并把 citekey 记为别名；匹配不到文件的条目记 `reference_entry_without_file`，附相似文件名候选。登记表中找不到文件的行逐行记 `register_entry_missing_file`，附改名候选（difflib 相似度）。
6b. **管理性版本说明解析**：在说明、README、changelog 类文本中逐行查找已知文件名、主干名和别名的提及（最长匹配优先、ASCII 词边界），再按关系词判断方向：
    - 后者为新：`被…替代/取代`、`superseded by`、`replaced by`、`更新为`、`→`、`->`
    - 前者为新：`替代`、`取代`、`supersedes`、`replaces`、`基于`、`based on`、`←`
    - 判断式：`A 是 B 的旧版/新版`、`A is the older/newer version of B`
    - 单个文件的状态：`最新/现行/定稿/latest/current` 标为最新，`作废/obsolete/withdrawn` 标为作废
    - 等价与别名：`别名/又名/aka/alias`

    每条约束都带 `notes:<文件> line N: <原文>` 证据。
7. **版本族**：并查集合并以下证据：去版本号后的文件名键（同类扩展名）、相同 DOI、文本 Jaccard ≥ 0.55、版本说明约束与等价、overrides。登记表和文献库本身不参与归族。族内先按启发式排序（无编号 final 排最后 > 版本号 > 阶段词 > 文件名日期 > mtime），再在约束下做**稳定拓扑排序**；出现环时按强度丢弃最弱一类约束（note-latest < note < override），并记 `version_constraint_conflict`。只有当每一对相邻版本都有证据（约束、版本号、阶段词或文件名日期）时，才标为确定，否则标 `uncertain_order`。相邻版本计算差异（大小、页数、行级 diff 比例、增删行数与样例）。
8. **落库**：按模板 `shutil.copy2` 拷贝，**拷贝后重算哈希**，不一致重试一次后记失败；重名不同内容加哈希后缀；磁盘空间预检。
9. **复核**：生成 `checksums.sha256`（可直接 `sha256sum -c`）并全量复验。
10. **索引**：英文/数字词（含 `_ - .` 拆分子词）+ 中文二元组倒排索引，记录命中字段与行号；文件名/别名命中权重 3、元数据 2、正文 1，乘 IDF。case.json 中的 questions/queries 自动检索作为证据。
11. **归档包**：BagIt 风格 zip（`bagit.txt`、`bag-info.txt`、`manifest-sha256.txt`、`data/`、`metadata/`），`testzip` 校验并生成包的 sha256。保存期限与权限范围只在输入给出时填写。
11b. **恢复计划**：对损坏、空、失败的文件以及登记表/文献库中的悬空引用，列出候选：同名完好副本、同族其他版本（注明是替代而非原样恢复）、相似文件名。`recover --apply-safe` 只自动执行“唯一同名完好副本”这一种情况，`--pick` 执行 Agent 确认过的候选。恢复后的文件写入 `recovered/`，经哈希校验，并记入 `recovery_log.json` 和 `operations.jsonl`。
11c. **Agent 复核清单** `agent_review.md`：按优先级列出不确定的版本链及其约束证据、作废标记、悬空引用及候选、损坏文件及恢复候选、元数据冲突与弱字段、文献库链接和错误，减少 Agent 的阅读请求。
12. **result 草稿**：读取 `output_contract`，按字段名启发式映射已有结果，未知字段写 `TODO_AGENT`，`finalize` 子命令检查缺漏。

## 幂等与安全

- 只删除自己创建的目录（带 `.archivist_owned` 标记）；output 下存在他人非空目录时拒绝运行。
- 同一输入重跑：id、哈希、落库路径一致（自测验证）。
- 不访问网络，不修改源目录，不执行输入中的任何代码。

## 自测覆盖（`scripts/selftest.py`，35 项；Windows 与 Linux/WSL 均通过，Linux 另测了无权限目录和文件、符号链接）

源目录不被修改；改名的重复文件按内容识别；压缩包内重复识别；v1→v2→final 版本链与顺序；docx draft→revised；损坏 PDF / 空文件 / 坏 zip 隔离；临时文件记录；登记表元数据与别名带出处；深层目录+特殊字符文件；控制文件排除；复核通过；result 草稿含全部合同字段且未知字段标 TODO；问题检索；重跑可复现；overrides 改写版本顺序与元数据并带证据。文档库修复场景：版本说明可以推翻故意颠倒的 mtime；箭头式说明；按约束排出的版本链不标不确定；说明中的别名声明；.bib 条目按 DOI 关联（作者和 citekey）；无文件的文献条目被报告；登记表断链给出改名候选；文献库不被并入文档族；恢复计划找到完好备份；`recover --apply-safe` 恢复并校验；agent_review.md 生成。

## 已知限制

- 版本顺序在缺少版本号、日期与说明文件时只能依据 mtime，会标记不确定。
- 版本说明解析基于关系词规则，否定句和复杂句式可能漏判或误判；每条约束都附原文，供 Agent 在 agent_review.md 中核对，必要时用 override 纠正（override 优先级最高）。
- 文本相似度只对可抽取文本的文件有效；图像、二进制仪器数据只能做字节级去重。
- 元数据启发式只抽取有明确标记的值；没有证据的字段保持为空（填充率在 summary 中如实给出）。
- 不展开 7z/rar；不做 OCR；不处理需要账户登录的远程资料库。
