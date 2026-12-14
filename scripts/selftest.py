#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-test: builds a synthetic messy research folder in a temp dir, runs
archivist.py on it and asserts the key guarantees (hash-faithful copies,
content-based dedupe, version chains, no silent skips, result draft).
Usage:  python3 selftest.py [--keep]
The fixture is synthetic test data, NOT a formal case and NOT an answer."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "archivist.py")


def mini_pdf(text):
    """A tiny valid single-page PDF with one text line."""
    content = ("BT /F1 12 Tf 72 720 Td (%s) Tj ET" % text).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            b"<< /Title (Catalytic CO2 reduction on Cu) /Author (Zhang San) >>"]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def mini_docx(path, title, creator, paras):
    body = "".join("<w:p><w:r><w:t>%s</w:t></w:r></w:p>" % p for p in paras)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("docProps/core.xml",
                   '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                   'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>%s</dc:title><dc:creator>%s</dc:creator></cp:coreProperties>' % (title, creator))
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body></w:document>' % body)


def build(root):
    def w(rel, data):
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if isinstance(data, bytes) else "w", **({} if isinstance(data, bytes) else {"encoding": "utf-8", "newline": ""})) as f:
            f.write(data)
        return p
    base = "Methods: samples were measured on a Bruker AVANCE 400 NMR.\n" + "\n".join(
        "Line %d of the analysis describes catalyst batch %d and yield %d percent." % (i, i % 7, 40 + i) for i in range(60))
    w("张三/分析报告_v1.txt", "title: 铜催化CO2还原分析报告\nproject: NSFC-22173001\n" + base)
    w("张三/分析报告_v2.txt", "title: 铜催化CO2还原分析报告\nproject: NSFC-22173001\n" + base.replace("yield 45", "yield 47") + "\nAdded section: error bars.\n")
    w("备份/分析报告_final (1).txt", "title: 铜催化CO2还原分析报告\nproject: NSFC-22173001\n" + base.replace("yield 45", "yield 47") + "\nAdded section: error bars.\nFinal check done.\n")
    w("misc/renamed_old_copy.txt", "title: 铜催化CO2还原分析报告\nproject: NSFC-22173001\n" + base)  # exact dup of v1, different name
    w("papers/2021_Zhang_CO2.pdf", mini_pdf("doi 10.1021/jacs.1c01234 Catalytic CO2 reduction"))
    w("papers/corrupt paper [scan].pdf", b"%PDF-1.4\n garbage truncated")
    w("papers/空文件.txt", b"")
    w("papers/~$temp.docx", b"lock")
    mini_docx(w("drafts/Manuscript draft 2023-03-01.docx", b""), "CO2 reduction manuscript", "Li Si", ["Intro text alpha.", "Results beta."])
    mini_docx(w("drafts/Manuscript revised 2023-05-10.docx", b""), "CO2 reduction manuscript", "Li Si", ["Intro text alpha.", "Results beta gamma.", "New figure 4."])
    w("deep/a/b/c/d/e/f/spec#1 (NMR)&co.jdx", "##TITLE= sample 1\n##JCAMP-DX= 4.24\n##ORIGIN= Bruker\n1 2\n3 4\n")
    w("登记表.csv", "文件名,作者,年份,项目号,别名\n2021_Zhang_CO2.pdf,Zhang San,2021,NSFC-22173001,ZS2021\nspec#1 (NMR)&co.jdx,Wang Wu,2022,NSFC-22173001,NMR-1\n")
    zp = os.path.join(root, "upload_batch.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("batch/xrd_run1.xy", "10 100\n20 200\n")
        z.writestr("batch/分析报告_v2.txt", open(os.path.join(root, "张三", "分析报告_v2.txt"), "rb").read())
    w("bad.zip", b"PK\x03\x04 not really a zip")
    os.makedirs(os.path.join(root, "empty_dir"), exist_ok=True)
    w("case.json", json.dumps({"case_id": "selftest-001", "output_contract": ["case_id", "inventory", "duplicates",
                                                                         "version_chains", "failures", "answer"],
                               "questions": ["哪个文件记录了 Bruker NMR?", "CO2 reduction manuscript"]}, ensure_ascii=False))


def build_repair(root):
    """Library-repair scenario: version notes without version tokens (mtimes deliberately
    inverted), alias declarations, a .bib library, a register pointing at a renamed file,
    and a corrupt file with an intact backup."""
    def w(rel, data, mtime=None):
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        if mtime:
            os.utime(p, (mtime, mtime))
        return p
    para = "\n".join("Paragraph %d: electrolyte screening for Li-S cells, capacity %d mAh/g." % (i, 900 + i) for i in range(40))
    w("docs/protocol_alpha.md", "# Li-S electrolyte protocol\n" + para + "\n", mtime=1700000000)          # newer content, OLD mtime
    w("docs/protocol_beta.md", "# Li-S electrolyte protocol\n" + para.replace("capacity 905", "capacity 950") + "\nRevision: corrected cell 5.\n", mtime=1600000000)
    w("docs/summary_old.md", "# Group summary\n" + para[:800] + "\n", mtime=1650000000)
    w("docs/summary_now.md", "# Group summary\n" + para[:800] + "\nUpdated conclusions.\n", mtime=1640000000)
    w("refs/Chen_LiS_review.md", "Chen et al. A review of Li-S electrolytes. Journal of Batteries 2019.\ndoi: 10.1000/jb.2019.77\n" + para[:400])
    w("refs/Smith2020-final.md", "Smith. Sulfur cathodes revisited.\n" + para[:300])
    w("library.bib", "@article{chen2019,\n  title = {A review of Li-S electrolytes},\n  author = {Chen, Wei and Liu, Fang},\n  year = {2019},\n  doi = {10.1000/jb.2019.77},\n}\n"
                     "@article{ghost2018,\n  title = {A paper whose PDF was never delivered},\n  year = {2018},\n  file = {ghost2018.pdf},\n}\n")
    w("register.csv", "filename,project,alias\nSmith2020_final.md,PRJ-LIS,SM20\nprotocol_beta.md,PRJ-LIS,\n")
    w("版本说明.md", "# 版本说明\n- protocol_alpha.md 替代 protocol_beta.md（修正 cell 5）\n- summary_old.md → summary_now.md\n- Chen_LiS_review.md 别名 CHEN-REV\n")
    w("data/run7.csv", b"\x00\x01garbage-not-csv")
    w("data/run7_bad.pdf", b"%PDF-1.4 truncated")
    w("backup/run7_bad.pdf", mini_pdf("run 7 spectrum"))


def main():
    keep = "--keep" in sys.argv
    tmp = tempfile.mkdtemp(prefix="archivist_selftest_")
    inp, work, out = (os.path.join(tmp, x) for x in ("input", "work", "output"))
    os.makedirs(inp)
    build(inp)
    snapshot = {}
    for dp, _, fns in os.walk(inp):
        for fn in fns:
            p = os.path.join(dp, fn)
            snapshot[p] = os.path.getmtime(p), os.path.getsize(p)
    r = subprocess.run([sys.executable, TOOL, "run", "--input", inp, "--work", work, "--output", out,
                        "--case", os.path.join(inp, "case.json")], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        raise SystemExit("run failed")
    man = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))["items"]
    by = {m["source_rel"].replace("\\", "/"): m for m in man}
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))

    check("source tree untouched", all(os.path.getmtime(p) == v[0] and os.path.getsize(p) == v[1] for p, v in snapshot.items()))
    check("exact dup detected by content (renamed_old_copy == v1)",
          by["misc/renamed_old_copy.txt"].get("duplicate_of") == by["张三/分析报告_v1.txt"]["id"]
          or by["张三/分析报告_v1.txt"].get("duplicate_of") == by["misc/renamed_old_copy.txt"]["id"])
    zipped = [m for m in man if m["source_rel"].endswith("batch/分析报告_v2.txt")][0]
    check("dup inside zip detected", zipped.get("duplicate_of") == by["张三/分析报告_v2.txt"]["id"])
    v1, v2, fin = by["张三/分析报告_v1.txt"], by["张三/分析报告_v2.txt"], by["备份/分析报告_final (1).txt"]
    fam_ok = v1.get("family_id") and v1.get("family_id") == v2.get("family_id") == fin.get("family_id")
    check("version family v1/v2/final", fam_ok)
    check("version order v1<v2<final", fam_ok and v1["version_index"] < v2["version_index"] < fin["version_index"] and fin["is_latest"])
    d1 = by["drafts/Manuscript draft 2023-03-01.docx"]
    d2 = by["drafts/Manuscript revised 2023-05-10.docx"]
    check("docx draft->revised chain", d1.get("family_id") == d2.get("family_id") and d2.get("supersedes", True) and d2["version_index"] > d1["version_index"])
    check("corrupt pdf quarantined", by["papers/corrupt paper [scan].pdf"]["status"] == "quarantined")
    check("empty file quarantined", by["papers/空文件.txt"]["status"] == "quarantined")
    check("temp file recorded as skipped", by["papers/~$temp.docx"]["status"] == "skipped")
    check("bad zip quarantined", by["bad.zip"]["status"] == "quarantined")
    check("title from key:value, no self-conflict", by["张三/分析报告_v1.txt"]["metadata"]["title"]["value"] == "铜催化CO2还原分析报告")
    check("bad zip recorded", any(f["kind"] == "archive_expand_failed" for f in json.load(open(os.path.join(out, "failures.json"), encoding="utf-8"))))
    pdf = by["papers/2021_Zhang_CO2.pdf"]
    check("sidecar metadata with provenance", pdf["metadata"].get("authors", {}).get("source", "").startswith("sidecar:")
          and pdf["metadata"]["year"]["value"] == "2021")
    check("alias from register", any(a["value"] == "ZS2021" for a in pdf.get("aliases", [])))
    jdx = by["deep/a/b/c/d/e/f/spec#1 (NMR)&co.jdx"]
    check("deep special-char file archived", jdx["status"] == "archived" and jdx["library_path"])
    check("control files excluded", "case.json" not in by)
    ver = subprocess.run([sys.executable, TOOL, "verify", "--output", out], capture_output=True, text=True)
    check("verify passes", ver.returncode == 0)
    draft = json.load(open(os.path.join(out, "result_draft.json"), encoding="utf-8"))
    check("result draft has contract fields", all(k in draft for k in ["case_id", "inventory", "duplicates", "version_chains", "failures", "answer"]))
    check("unknown contract field left as TODO", "TODO_AGENT" in str(draft["answer"]))
    sr = json.load(open(os.path.join(out, "search_results.json"), encoding="utf-8"))
    check("case questions searched", len(sr["results"]) == 2 and sr["results"][0]["hits"])
    # idempotent rerun
    r2 = subprocess.run([sys.executable, TOOL, "run", "--input", inp, "--work", work, "--output", out,
                         "--case", os.path.join(inp, "case.json")], capture_output=True, text=True, encoding="utf-8")
    man2 = json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))["items"]
    check("rerun reproducible (same ids/hashes/paths)", r2.returncode == 0 and
          [(m["id"], m.get("sha256"), m.get("library_path")) for m in man] == [(m["id"], m.get("sha256"), m.get("library_path")) for m in man2])
    # agent overrides: version note says revised file actually predates the draft (contrived) + metadata fix
    ov = os.path.join(work, "overrides.json")
    with open(ov, "w", encoding="utf-8") as f:
        json.dump({"version_order": [{"order": ["drafts/Manuscript revised 2023-05-10.docx", "drafts/Manuscript draft 2023-03-01.docx"],
                                      "evidence": "selftest: 版本说明.txt line 3"}],
                   "metadata": {"分析报告_v1.txt": {"year": {"value": "2020", "evidence": "selftest: register row 9"}}}},
                  f, ensure_ascii=False)
    r3 = subprocess.run([sys.executable, TOOL, "run", "--input", inp, "--work", work, "--output", out,
                         "--case", os.path.join(inp, "case.json"), "--overrides", ov], capture_output=True, text=True, encoding="utf-8")
    man3 = {m["source_rel"]: m for m in json.load(open(os.path.join(out, "manifest.json"), encoding="utf-8"))["items"]}
    check("override reorders version chain", r3.returncode == 0 and
          man3["drafts/Manuscript draft 2023-03-01.docx"]["version_index"] > man3["drafts/Manuscript revised 2023-05-10.docx"]["version_index"])
    y = man3["张三/分析报告_v1.txt"]["metadata"]["year"]
    check("override metadata carries evidence", y["value"] == "2020" and y["source"].startswith("override:"))
    # ---------------- library-repair scenario
    inp2, out2, work2 = (os.path.join(tmp, x) for x in ("input2", "output2", "work2"))
    os.makedirs(inp2)
    build_repair(inp2)
    r4 = subprocess.run([sys.executable, TOOL, "run", "--input", inp2, "--work", work2, "--output", out2],
                        capture_output=True, text=True, encoding="utf-8")
    check("repair scenario runs", r4.returncode == 0)
    m4 = {m["source_rel"]: m for m in json.load(open(os.path.join(out2, "manifest.json"), encoding="utf-8"))["items"]}
    a, b = m4["docs/protocol_alpha.md"], m4["docs/protocol_beta.md"]
    check("version note overrides inverted mtime (beta < alpha)", a["family_id"] == b["family_id"] and a["version_index"] > b["version_index"])
    so, sn = m4["docs/summary_old.md"], m4["docs/summary_now.md"]
    check("arrow note orders summary_old -> summary_now", so["family_id"] == sn["family_id"] and sn["version_index"] > so["version_index"])
    fams = json.load(open(os.path.join(out2, "versions.json"), encoding="utf-8"))["families"]
    check("note-ordered families not flagged uncertain", all(not f["uncertain_order"] for f in fams if f["family_id"] in (a["family_id"], so["family_id"])))
    check("reference library not merged into a document family", all(f["members"] == 1 for f in fams if any(n["path"] == "library.bib" for n in f["chain"])))
    chen = m4["refs/Chen_LiS_review.md"]
    check("alias declared in note", any(x["value"] == "CHEN-REV" for x in chen.get("aliases", [])))
    check("bib entry linked by DOI (authors+citekey)", chen["metadata"].get("authors", {}).get("source", "").startswith("sidecar:library.bib")
          and any(x["value"] == "chen2019" for x in chen.get("aliases", [])))
    fl = json.load(open(os.path.join(out2, "failures.json"), encoding="utf-8"))
    check("bib entry without file reported", any(x["kind"] == "reference_entry_without_file" and "ghost2018" in x["detail"] for x in fl))
    reg = [x for x in fl if x["kind"] == "register_entry_missing_file"]
    check("register row -> renamed file suggested", reg and "Smith2020-final.md" in reg[0]["recovery"])
    rp = json.load(open(os.path.join(out2, "recovery_plan.json"), encoding="utf-8"))["plan"]
    bad = [p for p in rp if p["path"] == "data/run7_bad.pdf"]
    check("recovery plan finds intact backup", bad and any(c["type"] == "same_name_intact_copy" for c in bad[0]["candidates"]))
    r5 = subprocess.run([sys.executable, TOOL, "recover", "--output", out2, "--apply-safe", "--reason", "selftest"],
                        capture_output=True, text=True, encoding="utf-8")
    rl = json.load(open(os.path.join(out2, "recovery_log.json"), encoding="utf-8"))
    check("recover --apply-safe restores + verifies", r5.returncode == 0 and any(x["verified"] and x["target_path"] == "data/run7_bad.pdf" for x in rl))
    check("agent_review.md written", os.path.exists(os.path.join(out2, "agent_review.md")))
    ok = all(c for _, c in checks)
    for n, c in checks:
        print(("PASS " if c else "FAIL ") + n)
    print("output:", out if keep else "(deleted)")
    if not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
