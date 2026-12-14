---
name: research-archivist
description: Intake, organize, deduplicate, version and archive a batch of research files (papers, manuscripts, instrument data, tables, reference lists) with a reproducible, hash-verified manifest. Use when a task asks to inventory / 入库 / 整理 / 去重 / 版本管理 / 归档 / 检索 a research document library, repair metadata, resolve aliases or version notes, answer lookup questions with file-level evidence, or produce a handover/archive package. Copies (never moves) files, decides duplicates and versions by content, records provenance for every metadata value and logs every skip, failure and conflict.
---

# Research Archivist Skill（科研资料入库、版本管理与归档）

A deterministic toolkit (`scripts/archivist.py`, Python 3 stdlib only) does the heavy, error-prone work in **one command**; you (the agent) read the task, feed it the right inputs, resolve what only a human-readable note can resolve (via an evidenced `overrides.json`), and write the final `result.json`.

Skill root at evaluation time: `/skills/weekly-skill` (below: `$S`). If absent, use the directory containing this file.

## Hard rules（必须遵守）

1. **Never modify, move or delete anything under `/input`** (or other source dirs). Work in `/app/work`, deliver in `/app/output`.
2. **Read real files.** Do not infer content from file names, labels or the domain; do not invent DOIs, authors, years, versions, software state or scientific data. Unknown → `null` + reason.
3. **Duplicates/versions by content**, names are only hints. Cite the evidence (sha256, similarity, version note line).
4. **Every metadata value needs a source locator** (`filename:`, `content:line N`, `embedded:`, `sidecar:file#row=N`, `override:<evidence>`).
5. **No silent skips.** Everything not archived appears in `failures` with kind + recovery. Never report "all done" when `failures.json` has errors; use `status: "partial"` and say what is missing.
6. Save an honest partial `result.json` **early** (after step 2), then improve it.

## Budget plan (64 requests / 900 s)

| Step | Requests | What |
|---|---|---|
| 1 Recon | 2–4 | read task + case, list files |
| 2 Pipeline | 1–2 | run archivist, write partial result.json |
| 3 Review | 2–6 | read summary + `agent_review.md`, spot-check notes / registers |
| 4 Overrides + rerun | 2–4 | only if notes/registers contradict the automatic result |
| 5 Task-specific ops | 3–15 | answer questions, recovery, index ops |
| 6 Finalize | 2–4 | write result.json, run `finalize`, fix |

Batch shell commands (`&&`) to save requests. Do not cat huge files: use `head`, `grep`, or `archivist.py search`.

## Step 1 — Recon

```bash
cat /input/task.md; cat /input/case.json; ls environment/resources.yaml /input 2>/dev/null
find /input -maxdepth 4 | head -200; find /input -type f | wc -l
```
Extract from task/case: `case_id`, the **output_contract** field list, required directory layout / naming rules, required metadata fields, questions / searches, recovery or index operations, retention/access info. Note any material directories outside `/input` mentioned in case.json (the tool also auto-adds absolute paths found in case.json that exist).

## Step 2 — Run the pipeline (one command)

```bash
mkdir -p /app/work /app/output
python3 $S/scripts/archivist.py run --input /input --work /app/work --output /app/output \
  --case /input/case.json [--input /other/material/dir] [--config $S/config/default_config.json] \
  [--set 'directory_template="{project}/{year}/{data_type}"'] [--set 'retention="10 years"']
cp /app/output/result_draft.json /app/output/result.json   # early partial save; fix later
```
- Templates may use `{data_type} {year} {project} {family} {stem} {ext} {version} {id}`. If the task prescribes a layout or naming rule, encode it with `--set` (see `docs/naming_and_directory_rules.md`).
- Set `retention` / `access_scope` / `source_organization` **only** from values stated in the task; otherwise they stay "unspecified (not given in input)".
- `--set 'copy_versions="latest"'` only if the task asks to keep only current versions (superseded ones are then logged, not copied).
- Archives (zip/tar) are expanded into `/app/work/extracted` (zip-slip safe); members are inventoried as `archive.zip!/member`.

Outputs in `/app/output` (all text except library copies/zip):

| File | Content |
|---|---|
| `library/` | organized copies (sha256-verified); `_quarantine/` = corrupt/empty files |
| `manifest.json` / `manifest.csv` | one row per source file: id, status, source path, library path, sha256, size, mtime, data_type, family/version, duplicate_of, metadata{value,source,confidence,conflicts}, aliases, warnings |
| `duplicates.json` | exact (sha256) groups + near-duplicate pairs (text Jaccard) |
| `versions.json` | families, ordered chains, `supersedes`, diff summary, order evidence, `constraints_used` (parsed version-note lines / overrides), `uncertain_order` |
| `conflicts.json` | metadata disagreements and which source won |
| `failures.json` | skipped / failed / permission / corrupt / symlink / `register_entry_missing_file` / `reference_entry_without_file`, each with recovery |
| `agent_review.md` | **read this first**: prioritized checklist (uncertain chains, note constraints, missing/renamed refs, damaged files + recovery candidates, conflicts, weak fields) |
| `recovery_plan.json` | for every damaged/failed file or dangling reference: candidates (`same_name_intact_copy`, `same_family_version`, `similar_name`, `renamed_candidate`) — proposals only |
| `operations.jsonl` | every action in order (hash, expand, copy, skip, collision, override …) |
| `checksums.sha256`, `tree.txt`, `HANDOVER.md`, `summary.json`, `run_config.json` | verification, layout, human handover, counts + replay command |
| `search_index.json`, `search_results.json` | full-text/metadata index; auto-retrieval for questions found in case.json |
| `archive/archive_<case>.zip` (+`.sha256`) | BagIt-style package: data/, manifest-sha256.txt, bag-info.txt, metadata/ |
| `result_draft.json` | contract-shaped draft, unknown fields = `TODO_AGENT` |

## Step 3 — Review (where the base agent usually fails)

```bash
cd /app/output && cat summary.json && cat agent_review.md
```
Already automatic (verify, don't redo): version-note sentences such as `A 替代 B`, `A 被 B 取代`, `A → B`, `A supersedes B`, `A 是 B 的旧版`, `最新版: X`, `X 别名 Y` are parsed from note/README/changelog files into ordering constraints and aliases (each with `notes:<file> line N`); `.bib/.ris/CSL-JSON` entries are linked to files by file field → DOI → title and add authors/year/DOI/citekey-alias; register rows whose file is missing get renamed-file suggestions.

Check, and fix via Step 4 if wrong:
- **Version chains**: `UNCERTAIN` families in agent_review §1; any note line the parser did not catch (open the note file and compare with `constraints_used`).
- **Missing / renamed refs** (§3): confirm a suggested candidate by reading/hashing it before adding it as alias; otherwise report as missing.
- **Metadata**: weak fields and conflicts (§5). Verify by reading the actual file (`head`, `pdftotext file - | head -60`).
- **Exact dups are certain** (sha256). Near-dups are *candidates*: decide version vs re-export by reading the diff in `versions.json`.

## Step 4 — Evidenced overrides, then rerun (idempotent)

Write `/app/work/overrides.json` (every entry must cite where you saw it):
```json
{
  "version_order": [{"order": ["notes/report_v1.txt", "report_FINAL.txt"], "evidence": "版本说明.md line 4: 'FINAL 替代 v1'"}],
  "families": [{"members": ["F0003", "old_name.pdf"], "evidence": "same DOI on page 1 of both"}],
  "metadata": {"paper_a.pdf": {"year": {"value": "2019", "evidence": "pdftotext page 1 line 3: '© 2019'"},
                               "alias": {"value": ["ZhangCat19"], "evidence": "aliases.txt line 7"}}},
  "exclude": {"tmp_export.csv": "task.md says exports are out of scope"}
}
```
Refs may be item id (`F0001`), file name, stem, relative path or sha256 prefix. Rerun Step 2's command with `--overrides /app/work/overrides.json` (it rebuilds only what it owns in `/app/output`).

## Step 5 — Task-specific operations

- **Questions / searches**: `python3 $S/scripts/archivist.py search "query words" --output /app/output --work /app/work` returns files, matched fields, line numbers and snippets. Open the hit and quote the exact line. If nothing supports an answer, answer `null` with `"insufficient evidence"`; never guess.
- **Recovery** (corrupt/missing/overwritten file): read `recovery_plan.json`. `python3 $S/scripts/archivist.py recover --output /app/output --apply-safe --reason "<evidence>"` restores unique same-name intact copies; `--pick F0012=F0031` restores a candidate you verified. Copies go to `/app/output/recovered/`, are hash-verified and logged to `recovery_log.json` + `operations.jsonl`. A `same_family_version` is a *substitute* (different version) — say so. No intact source → status `unrecoverable`, never fabricate.
- **Index / catalog operations**: derive from `manifest.csv` (filter/sort with python); keep ids and sha256 so every row is traceable.
- Editable Office outputs (if the task requires xlsx/docx): also render a PDF/PNG preview if a converter exists (`soffice --headless --convert-to pdf`); if not, state it.

## Step 6 — Final result.json

`/app/output/result.json` must contain `case_id` and **every field of case.json `output_contract`** (same names, same nesting where specified), plus:
- `status`: `completed` | `partial` | `failed` (honest; `partial` if any error-severity failure is unresolved),
- `sources` / evidence locators for each answer, `uncertainty` list, `change_records` (summary of operations.jsonl + your manual ops), `failures` (from failures.json, plus your own),
- `artifacts`: paths of manifest, versions, checksums, log, archive.

Then:
```bash
python3 $S/scripts/archivist.py finalize --output /app/output --case /input/case.json
python3 $S/scripts/archivist.py verify --output /app/output
```
Fix every reported problem (missing contract field, `TODO_AGENT`, case_id mismatch, `_draft_note`).

## Exception handling quick reference

| Situation | Tool behaviour | Your action |
|---|---|---|
| permission denied | `permission_denied` failure, not archived | report; do not chmod source |
| same name, different content | target renamed `name__<sha8>.ext`, logged `name_collision` | nothing overwritten |
| same content, different name | `deduplicated`, `duplicate_of`, names kept as aliases | mention in duplicates |
| corrupt PDF / OOXML / zip, empty file | `_quarantine/`, failure with recovery hint | look for intact version (Step 5) |
| copy hash mismatch | retried once, then `copy_failed_or_hash_mismatch` | rerun; report if persistent |
| disk full | `insufficient_space` | report partial |
| missing metadata | field absent (fill-rate in summary) | fill only from evidence |
| undecodable / special-char / deep paths | handled; display name sanitized, warning kept | none |
| symlink / temp / OS junk | recorded as skipped with reason | none |

See `README.md` (usage), `docs/method.md` (algorithms), `docs/field_dictionary.md`, `docs/naming_and_directory_rules.md`, `examples/minimal/` (illustrative example, not a formal case).
