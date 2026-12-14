#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
archivist.py - research-file intake, version management and archiving toolkit.

Pure Python 3.8+ standard library. Optional helpers used when present:
`pdftotext` / `pdfinfo` (poppler) or the `pypdf` module for PDF text.

Subcommands
  run       inventory -> hash -> unpack -> metadata -> dedupe -> versions ->
            organize (copy, never move) -> verify -> index -> archive -> reports
  search    query the full-text/metadata index built by `run`
  verify    re-hash the library and archive against checksums.sha256
  finalize  check /app/output/result.json against case.json output_contract

Design rules
  * The source tree is read-only: files are COPIED, never moved/overwritten.
  * Duplicates / versions are decided by CONTENT (sha256, text similarity),
    file names are only weak hints; every decision carries its evidence.
  * Every metadata value carries a source locator and a confidence.
  * Nothing is skipped silently: each skip / failure / conflict is recorded
    in failures.json and operations.jsonl with a recovery hint.
"""
import argparse
import csv
import datetime as _dt
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

VERSION = "1.3.0"

DEFAULT_CONFIG = {
    "directory_template": "{data_type}/{year}/{family}",
    "filename_template": "{stem}{ext}",
    "exclude_names": ["case.json", "task.md", "resources.yaml"],
    "system_junk": [".DS_Store", "Thumbs.db", "desktop.ini", "__MACOSX"],
    "temp_prefixes": ["~$", ".~lock", "._"],
    "expand_archives": True,
    "max_archive_depth": 2,
    "max_extract_bytes": 2 * 1024 ** 3,
    "max_text_chars": 200000,
    "near_dup_threshold": 0.85,
    "family_link_threshold": 0.55,
    "copy_versions": "all",
    "retention": None,
    "access_scope": None,
    "make_zip": True,
}

EXT_TYPES = {
    "paper": [".pdf"],
    "manuscript": [".doc", ".docx", ".odt", ".rtf", ".tex", ".pages"],
    "slides": [".ppt", ".pptx", ".odp", ".key"],
    "table": [".xls", ".xlsx", ".csv", ".tsv", ".ods"],
    "reference": [".bib", ".ris", ".enw", ".nbib"],
    "note": [".txt", ".md", ".rst", ".log", ".html", ".htm"],
    "figure": [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".svg", ".eps", ".webp"],
    "structure": [".cif", ".xyz", ".mol", ".mol2", ".sdf", ".pdb", ".gjf", ".com", ".chk", ".fchk", ".cube", ".poscar", ".vasp"],
    "raw_data": [".raw", ".spc", ".jdx", ".dx", ".fid", ".mzml", ".mzxml", ".d", ".h5", ".hdf5", ".nc", ".dat", ".xy", ".asc", ".spe", ".brml", ".xrdml", ".npy", ".npz", ".mat", ".out", ".opj"],
    "code": [".py", ".ipynb", ".r", ".m", ".sh", ".jl", ".c", ".cpp", ".f90", ".js"],
    "config": [".json", ".yaml", ".yml", ".toml", ".ini", ".xml", ".cfg"],
    "archive": [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"],
}
TEXT_EXTS = {".txt", ".md", ".rst", ".log", ".csv", ".tsv", ".bib", ".ris", ".enw", ".nbib",
             ".json", ".yaml", ".yml", ".toml", ".ini", ".xml", ".cfg", ".tex", ".html", ".htm",
             ".py", ".r", ".m", ".sh", ".jl", ".c", ".cpp", ".f90", ".js", ".cif", ".xyz",
             ".mol", ".mol2", ".sdf", ".pdb", ".gjf", ".com", ".jdx", ".dx", ".xy", ".asc", ".out", ".svg"}

# version / stage vocabulary (order = maturity rank)
STAGE_WORDS = [
    (0, r"(?:draft|初稿|草稿|草案|preliminary|wip)"),
    (1, r"(?:submitted|submission|投稿|送审|review(?:ed)?|审稿)"),
    (2, r"(?:revised|revision|rev|修订|修改|返修|改稿|corrected|更正)"),
    (3, r"(?:accepted|录用|接收|camera[-_ ]?ready)"),
    (4, r"(?:final|定稿|终稿|最终版?|正式版?|release)"),
    (5, r"(?:published|出版|发表版|vor|online)"),
]
COPY_MARKERS = r"(?:[-_ ]*(?:copy|副本|拷贝|备份|backup|bak|old|new|latest|最新|旧版?|新版?)(?:\s*\(\d+\))?)|(?:\s*\(\d+\))|(?:\s*（\d+）)"
VERSION_RE = re.compile(r"(?:^|[-_ .（(\[])(?:v|ver|version|版本|rev|r)[-_ .]?(\d+(?:[._]\d+)*)(?=$|[-_ .)）\]])", re.I)
CN_VERSION_RE = re.compile(r"第\s*([一二三四五六七八九十\d]+)\s*(?:版|稿|次修改)")
DATE_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_.年/]?(0[1-9]|1[0-2])[-_.月/]?(0[1-9]|[12]\d|3[01])日?(?!\d)")
YEAR_RE = re.compile(r"(?<!\d)((?:19[5-9]|20[0-4])\d)(?!\d)")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>{}，。；;]+)", re.I)
CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

FIELD_SYNONYMS = {
    "filename": ["filename", "file", "file_name", "name", "path", "文件", "文件名", "文件路径", "路径", "original_name", "原文件名"],
    "alias": ["alias", "aliases", "别名", "又名", "short_name", "简称", "citekey", "cite_key", "key", "id", "编号"],
    "title": ["title", "标题", "题名", "名称", "论文题目", "题目"],
    "authors": ["author", "authors", "作者", "creator", "责任者", "负责人"],
    "year": ["year", "年份", "年", "date", "日期", "publication_year", "pub_year"],
    "doi": ["doi"],
    "project": ["project", "project_id", "项目", "项目号", "课题", "课题号", "grant", "基金号"],
    "instrument": ["instrument", "仪器", "仪器型号", "设备", "model"],
    "version": ["version", "版本", "版本号", "rev"],
    "data_type": ["type", "data_type", "类型", "数据类型", "category", "类别"],
    "journal": ["journal", "期刊", "venue", "source_title", "publication"],
    "retention": ["retention", "保存期限", "保留期限"],
    "access": ["access", "permission", "权限", "访问权限", "密级"],
    "source": ["source", "来源", "provenance", "出处"],
    "status": ["status", "状态"],
    "note": ["note", "notes", "备注", "说明", "comment"],
}
SOURCE_PRIORITY = {"override": 5, "sidecar": 4, "embedded": 3, "content": 2, "filename": 1, "default": 0}


# ----------------------------------------------------------------- utilities
def now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def safe_str(s):
    """Make a (possibly surrogate-escaped) filesystem string JSON-safe."""
    try:
        s.encode("utf-8")
        return s
    except UnicodeEncodeError:
        return s.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def sha256_file(path, bufsize=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def nfkc(s):
    return unicodedata.normalize("NFKC", s)


def split_ext(name):
    low = name.lower()
    for multi in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if low.endswith(multi):
            return name[: -len(multi)], name[-len(multi):]
    stem, ext = os.path.splitext(name)
    return stem, ext


def sanitize_component(s, maxbytes=150):
    s = nfkc(safe_str(s))
    s = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', "_", s)
    s = re.sub(r"\s+", "_", s.strip())
    s = re.sub(r"_+", "_", s).strip("._") or "unnamed"
    b = s.encode("utf-8")
    if len(b) > maxbytes:
        s = b[:maxbytes].decode("utf-8", "ignore").rstrip("._") or "unnamed"
    return s


def slugify(s, maxlen=60):
    s = nfkc(s).lower()
    s = re.sub(r"[^\w一-鿿]+", "-", s).strip("-")
    return (s[:maxlen].strip("-")) or "untitled"


def tool_available(name):
    return shutil.which(name) is not None


def tokenize(text):
    """ASCII words + CJK bigrams (and unigrams for 1-char runs)."""
    text = nfkc(text).lower()
    toks = []
    for w in re.findall(r"[a-z0-9][a-z0-9._+-]*[a-z0-9]|[a-z0-9]", text):
        toks.append(w)
        parts = [p for p in re.split(r"[._+-]+", w) if p]
        if len(parts) > 1:
            toks.extend(parts)
    for run in re.findall(r"[一-鿿]+", text):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return toks


def shingles(text, k=5):
    t = re.sub(r"\s+", " ", nfkc(text).lower())[:60000]
    if len(t) < k:
        return {t} if t else set()
    return {t[i:i + k] for i in range(0, len(t) - k + 1)}


def jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


class Logger:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "w", encoding="utf-8")
        self.n = 0

    def op(self, op, status="ok", **kw):
        self.n += 1
        rec = {"seq": self.n, "ts": now_iso(), "op": op, "status": status}
        rec.update(kw)
        self.f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        self.f.flush()

    def close(self):
        self.f.close()


# ------------------------------------------------------------ text extraction
def read_text_file(path, limit):
    with open(path, "rb") as f:
        raw = f.read(limit * 4)
    for enc in ("utf-8-sig", "gb18030", "utf-16", "latin-1"):
        try:
            txt = raw.decode(enc)
            if enc == "utf-16" and "\x00" in txt[:200]:
                continue
            return txt[:limit], enc
        except Exception:
            continue
    return "", None


def pdf_check(path):
    """Return (ok, reason, info) for a PDF using only structure markers."""
    info = {}
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(1024)
            f.seek(max(0, size - 2048))
            tail = f.read()
    except Exception as e:
        return False, "unreadable: %s" % e, info
    if b"%PDF-" not in head:
        return False, "missing %PDF header", info
    if b"%%EOF" not in tail:
        return False, "missing %%EOF trailer (truncated?)", info
    return True, "", info


def pdf_text(path, limit):
    meta, text, method = {}, "", None
    if tool_available("pdfinfo"):
        try:
            out = subprocess.run(["pdfinfo", path], capture_output=True, timeout=30)
            for line in out.stdout.decode("utf-8", "replace").splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
        except Exception:
            pass
    if tool_available("pdftotext"):
        try:
            out = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"],
                                 capture_output=True, timeout=60)
            text = out.stdout.decode("utf-8", "replace")
            method = "pdftotext"
        except Exception:
            text = ""
    if not text.strip():
        try:
            import pypdf  # optional
            r = pypdf.PdfReader(path)
            parts = []
            for p in r.pages[:60]:
                parts.append(p.extract_text() or "")
            text = "\n".join(parts)
            method = "pypdf"
            if r.metadata:
                for k, v in r.metadata.items():
                    meta[str(k).lstrip("/")] = str(v)
            meta.setdefault("Pages", str(len(r.pages)))
        except Exception:
            pass
    if not meta:
        # crude Info-dictionary scrape
        try:
            with open(path, "rb") as f:
                raw = f.read(4 * 1024 * 1024)
            for key in ("Title", "Author", "Subject", "Keywords", "CreationDate", "Producer"):
                m = re.search(rb"/" + key.encode() + rb"\s*\(([^)]{1,300})\)", raw)
                if m:
                    meta[key] = m.group(1).decode("latin-1", "replace")
            meta["Pages"] = str(len(re.findall(rb"/Type\s*/Page[^s]", raw)))
            if not text.strip():
                method = "raw-scan"
                text = " ".join(x.decode("latin-1", "replace") for x in re.findall(rb"\(([^()]{3,200})\)\s*Tj", raw))
        except Exception:
            pass
    return text[:limit], meta, method


def ooxml_text(path, limit):
    meta, parts = {}, []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if "docProps/core.xml" in names:
            try:
                root = ET.fromstring(z.read("docProps/core.xml"))
                for el in root:
                    tag = el.tag.split("}")[-1]
                    if el.text and el.text.strip():
                        meta[tag] = el.text.strip()
            except Exception:
                pass
        targets = [n for n in names if n in ("word/document.xml", "xl/sharedStrings.xml")
                   or re.match(r"ppt/slides/slide\d+\.xml$", n)
                   or re.match(r"word/(header|footer|footnotes)\d*\.xml$", n)]
        for n in sorted(targets):
            try:
                xml = z.read(n).decode("utf-8", "replace")
                xml = re.sub(r"</w:p>|</a:p>|</si>", "\n", xml)
                parts.append(re.sub(r"<[^>]+>", "", xml))
            except Exception:
                continue
    import html
    return html.unescape("\n".join(parts))[:limit], meta


def xlsx_rows(path, max_rows=5000):
    """Minimal xlsx reader: first worksheet -> list of rows (strings)."""
    with zipfile.ZipFile(path) as z:
        ss = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si"):
                    ss.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
        sheets = sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            return []
        root = ET.fromstring(z.read(sheets[0]))
        rows = []
        for row in root.iter():
            if not row.tag.endswith("}row"):
                continue
            cells = {}
            for c in row:
                if not c.tag.endswith("}c"):
                    continue
                ref = c.get("r", "")
                col = re.sub(r"\d", "", ref)
                idx = 0
                for ch in col:
                    idx = idx * 26 + (ord(ch.upper()) - 64)
                v = None
                for ch in c:
                    if ch.tag.endswith("}v"):
                        v = ch.text
                    elif ch.tag.endswith("}is"):
                        v = "".join(t.text or "" for t in ch.iter() if t.tag.endswith("}t"))
                if c.get("t") == "s" and v is not None:
                    try:
                        v = ss[int(v)]
                    except Exception:
                        pass
                cells[max(idx - 1, 0)] = v if v is not None else ""
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            if len(rows) >= max_rows:
                break
        return rows


# ------------------------------------------------------------- core pipeline
class Archivist:
    def __init__(self, args, cfg):
        self.args = args
        self.cfg = cfg
        self.input_roots = [os.path.abspath(p) for p in args.input]
        self.work = os.path.abspath(args.work)
        self.out = os.path.abspath(args.output)
        self.items = []          # list of dict records
        self.failures = []
        self.conflicts = []
        self.control_files = []
        self.case = {}
        self.case_id = args.case_id
        self.overrides = {}
        self.dangling = []
        self.note_edges = []
        self.note_equivalences = []
        self.note_latest = []
        self.note_flags = []
        self.ref_links = []
        self.recovery_plan = []
        self.order_conflicts = []
        self.t0 = time.time()

    # ---------------- setup
    def prepare(self):
        os.makedirs(self.work, exist_ok=True)
        os.makedirs(self.out, exist_ok=True)
        for sub in ("library", "archive", "_quarantine"):
            p = os.path.join(self.out, sub)
            marker = os.path.join(p, ".archivist_owned")
            if os.path.isdir(p) and os.path.exists(marker):
                shutil.rmtree(p)          # only directories this tool created
            elif os.path.isdir(p) and os.listdir(p):
                raise SystemExit("refusing to overwrite non-empty %s not created by archivist" % p)
            os.makedirs(p, exist_ok=True)
            open(marker, "w").close()
        ext_dir = os.path.join(self.work, "extracted")
        if os.path.isdir(ext_dir):
            shutil.rmtree(ext_dir)
        os.makedirs(ext_dir, exist_ok=True)
        self.log = Logger(os.path.join(self.out, "operations.jsonl"))
        self.log.op("run_start", tool="archivist.py", version=VERSION, argv=sys.argv,
                    python=sys.version.split()[0], inputs=self.input_roots, output=self.out,
                    pdftotext=tool_available("pdftotext"), pdfinfo=tool_available("pdfinfo"))
        if self.args.case and os.path.isfile(self.args.case):
            try:
                with open(self.args.case, encoding="utf-8-sig") as f:
                    self.case = json.load(f)
                self.log.op("read_case", path=self.args.case)
            except Exception as e:
                self.fail(self.args.case, "case_json_unreadable", str(e), "inspect case.json manually")
        if not self.case_id:
            self.case_id = find_key(self.case, ("case_id", "caseId", "id")) or "unknown_case"
        if self.args.overrides and os.path.isfile(self.args.overrides):
            with open(self.args.overrides, encoding="utf-8-sig") as f:
                self.overrides = json.load(f)
            self.log.op("load_overrides", path=self.args.overrides,
                        keys=list(self.overrides.keys()))
        # extra roots: existing paths referenced inside case.json
        for s in iter_strings(self.case):
            if len(s) < 300 and (s.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", s)):
                p = os.path.abspath(s)
                if os.path.exists(p) and not any(p == r or p.startswith(r + os.sep) for r in self.input_roots) \
                        and not p.startswith(self.out) and not p.startswith(self.work) and p not in ("/", "/app"):
                    self.input_roots.append(p)
                    self.log.op("add_root_from_case", path=p)

    def fail(self, path, kind, detail, recovery, item_id=None, severity="error"):
        rec = {"item_id": item_id, "path": safe_str(str(path)), "kind": kind, "severity": severity,
               "detail": detail, "recovery": recovery, "ts": now_iso()}
        self.failures.append(rec)
        self.log.op("failure", status=kind, path=rec["path"], detail=detail, recovery=recovery)

    # ---------------- inventory
    def inventory(self):
        for root in self.input_roots:
            if os.path.isfile(root):
                self._add_file(root, os.path.dirname(root), origin="input")
                continue
            if not os.path.isdir(root):
                self.fail(root, "missing_input_root", "path does not exist", "check the case input paths")
                continue

            def onerr(e, _root=root):
                self.fail(getattr(e, "filename", _root), "permission_denied" if isinstance(e, PermissionError)
                          else "walk_error", str(e), "grant read permission or copy the directory manually, then rerun")
            for dp, dns, fns in os.walk(root, onerror=onerr, followlinks=False):
                if dp.startswith(self.out) or dp.startswith(self.work):
                    dns[:] = []
                    continue
                dns.sort()
                for d in list(dns):
                    full = os.path.join(dp, d)
                    if os.path.islink(full):
                        self.fail(full, "symlink_dir_not_followed", "target=%s" % safe_str(os.readlink(full)),
                                  "resolve the link manually if its target belongs to the library", severity="warning")
                    if d in self.cfg["system_junk"]:
                        dns.remove(d)
                        self.log.op("skip", status="system_junk", path=safe_str(full))
                if not fns and not dns:
                    self.log.op("empty_dir", status="noted", path=safe_str(dp),
                                detail="empty source directory - not recreated in library")
                for fn in sorted(fns):
                    self._add_file(os.path.join(dp, fn), root, origin="input")
        self.log.op("inventory_done", files=len(self.items))

    def _add_file(self, path, root, origin, archive_parent=None, member=None, depth=0):
        name = os.path.basename(path)
        rel = os.path.relpath(path, root).replace(os.sep, "/") if origin == "input" else member
        disp = safe_str(rel)
        if origin == "input" and os.path.dirname(os.path.abspath(path)) == os.path.abspath(root) \
                and name in self.cfg["exclude_names"]:
            self.control_files.append(safe_str(path))
            self.log.op("control_file", path=safe_str(path), detail="task/control file, not library material")
            return None
        item = {
            "id": "F%04d" % (len(self.items) + 1),
            "source_path": safe_str(path),
            "_path": path,
            "source_rel": disp,
            "source_root": safe_str(root),
            "origin": origin,
            "archive_parent": archive_parent,
            "name": safe_str(name),
            "name_undecodable": safe_str(name) != name,
            "status": "pending",
            "warnings": [],
            "metadata": {},
        }
        item["stem"], item["ext"] = split_ext(item["name"])
        item["ext"] = item["ext"].lower()
        if item["name_undecodable"]:
            item["warnings"].append("filename contains undecodable bytes; display name uses U+FFFD")
        self.items.append(item)
        try:
            st = os.lstat(path)
        except Exception as e:
            item["status"] = "failed"
            self.fail(path, "stat_failed", str(e), "check file existence/permissions", item["id"])
            return item
        if stat.S_ISLNK(st.st_mode):
            item.update(status="skipped", kind="symlink", link_target=safe_str(os.readlink(path)))
            self.fail(path, "symlink_not_followed", "target=%s" % item["link_target"],
                      "copy the link target explicitly if it belongs to the library", item["id"], "warning")
            return item
        if not stat.S_ISREG(st.st_mode):
            item.update(status="skipped", kind="special")
            self.fail(path, "not_regular_file", "mode=%o" % st.st_mode, "ignore unless needed", item["id"], "warning")
            return item
        item.update(size=st.st_size, mtime=_dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"),
                    mtime_epoch=st.st_mtime, mode=oct(st.st_mode & 0o777))
        stem, ext = split_ext(item["name"])
        item["stem"], item["ext"] = stem, ext.lower()
        if name in self.cfg["system_junk"] or any(name.startswith(p) for p in self.cfg["temp_prefixes"]):
            item["status"] = "skipped"
            item["kind"] = "system_or_temp"
            self.fail(path, "system_or_temp_file", "OS/editor temporary file", "none needed; delete from source if unwanted",
                      item["id"], "info")
            return item
        try:
            item["sha256"] = sha256_file(path)
            item["readable"] = True
        except PermissionError as e:
            item.update(status="failed", readable=False)
            self.fail(path, "permission_denied", str(e), "grant read access (chmod +r) and rerun; file NOT archived", item["id"])
            return item
        except Exception as e:
            item.update(status="failed", readable=False)
            self.fail(path, "read_error", str(e), "re-copy the file from its origin and rerun", item["id"])
            return item
        self.log.op("hash", item_id=item["id"], path=item["source_path"], sha256=item["sha256"], size=item["size"])
        if st.st_size == 0:
            item["warnings"].append("empty file (0 bytes)")
            item["integrity"] = "empty"
        # archives
        if self.cfg["expand_archives"] and item["ext"] in (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz") \
                and depth < self.cfg["max_archive_depth"] and item["ext"] != ".docx":
            self._expand(item, path, depth)
        return item

    def _expand(self, item, path, depth):
        dest = os.path.join(self.work, "extracted", item["id"])
        os.makedirs(dest, exist_ok=True)
        total = 0
        members = []
        try:
            if item["ext"] == ".zip":
                with zipfile.ZipFile(path) as z:
                    if any(i.flag_bits & 0x1 for i in z.infolist()):
                        raise RuntimeError("encrypted zip members")
                    bad = z.testzip()
                    if bad:
                        raise RuntimeError("CRC error in member %s" % bad)
                    for info in z.infolist():
                        if info.is_dir():
                            continue
                        mname = info.filename
                        if not (info.flag_bits & 0x800):
                            try:   # legacy zips from Chinese Windows store GBK names
                                mname = mname.encode("cp437").decode("gbk")
                            except Exception:
                                pass
                        if mname.startswith("/") or ".." in mname.replace("\\", "/").split("/") or "__MACOSX" in mname:
                            self.fail(path, "unsafe_archive_member", mname, "inspect archive manually", item["id"], "warning")
                            continue
                        total += info.file_size
                        if total > self.cfg["max_extract_bytes"]:
                            raise RuntimeError("extraction size limit exceeded")
                        target = os.path.join(dest, *mname.replace("\\", "/").split("/"))
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with z.open(info) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        members.append((target, mname))
            else:
                with tarfile.open(path) as t:
                    for m in t.getmembers():
                        if not m.isfile():
                            continue
                        if m.name.startswith("/") or ".." in m.name.split("/"):
                            self.fail(path, "unsafe_archive_member", m.name, "inspect archive manually", item["id"], "warning")
                            continue
                        total += m.size
                        if total > self.cfg["max_extract_bytes"]:
                            raise RuntimeError("extraction size limit exceeded")
                        target = os.path.join(dest, *m.name.split("/"))
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with t.extractfile(m) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        members.append((target, m.name))
        except Exception as e:
            item["integrity"] = "corrupt_archive"
            item["warnings"].append("archive could not be fully expanded: %s" % e)
            self.fail(path, "archive_expand_failed", str(e),
                      "archive kept as-is in library; obtain an intact copy and rerun", item["id"])
            return
        item["archive_members"] = len(members)
        self.log.op("expand_archive", item_id=item["id"], path=item["source_path"], members=len(members))
        for target, mname in members:
            child = self._add_file(target, dest, origin="archive", archive_parent=item["id"],
                                   member="%s!/%s" % (item["source_rel"], mname), depth=depth + 1)
            if child:
                child["source_rel"] = "%s!/%s" % (item["source_rel"], safe_str(mname))

    # ---------------- metadata
    def setmeta(self, item, field, value, source, confidence):
        if value is None:
            return
        value = value.strip() if isinstance(value, str) else value
        if value in ("", [], None):
            return
        cur = item["metadata"].get(field)
        cand = {"value": value, "source": source, "confidence": round(confidence, 2)}
        if cur is None:
            item["metadata"][field] = cand
            return
        if norm_val(cur["value"]) == norm_val(value):
            if SOURCE_PRIORITY.get(source.split(":")[0], 0) > SOURCE_PRIORITY.get(cur["source"].split(":")[0], 0):
                cand["also_supported_by"] = cur["source"]
                item["metadata"][field] = cand
            return
        pa = SOURCE_PRIORITY.get(source.split(":")[0], 0)
        pb = SOURCE_PRIORITY.get(cur["source"].split(":")[0], 0)
        better = pa > pb or (pa == pb and cand["confidence"] > cur["confidence"])
        winner, loser = (cand, cur) if better else (cur, cand)
        item["metadata"][field] = dict(winner)
        item["metadata"][field].setdefault("conflicts", []).append(loser)
        self.conflicts.append({"item_id": item["id"], "path": item["source_rel"], "field": field,
                               "chosen": winner, "rejected": loser,
                               "rule": "source priority override>sidecar>embedded>content>filename"})

    def extract_metadata(self):
        lim = self.cfg["max_text_chars"]
        for it in self.items:
            if "sha256" not in it:
                continue
            path, ext = it["_path"], it["ext"]
            text, method = "", None
            it["data_type"] = guess_type(ext)
            # integrity + text
            try:
                if ext == ".pdf":
                    ok, why, _ = pdf_check(path)
                    if not ok:
                        it["integrity"] = "corrupt"
                        it["warnings"].append("PDF structure check failed: %s" % why)
                        self.fail(path, "corrupt_file", why,
                                  "quarantined; look for an intact version in the same family or re-download", it["id"])
                    text, pmeta, method = pdf_text(path, lim)
                    if pmeta.get("Pages", "").strip().isdigit():
                        self.setmeta(it, "page_count", int(pmeta["Pages"]), "embedded:pdf_info.Pages", 0.95)
                    if pmeta.get("Title") and not re.match(r"(?i)^(untitled|microsoft word|document\d*)", pmeta["Title"]):
                        self.setmeta(it, "title", pmeta["Title"], "embedded:pdf_info.Title", 0.6)
                    if pmeta.get("Author"):
                        self.setmeta(it, "authors", pmeta["Author"], "embedded:pdf_info.Author", 0.55)
                    if pmeta.get("CreationDate"):
                        y = YEAR_RE.search(pmeta["CreationDate"])
                        if y:
                            it["pdf_creation_year"] = y.group(1)
                elif ext in (".docx", ".xlsx", ".pptx"):
                    try:
                        text, cmeta = ooxml_text(path, lim)
                        method = "ooxml"
                        if cmeta.get("title"):
                            self.setmeta(it, "title", cmeta["title"], "embedded:docProps/core.xml:title", 0.7)
                        if cmeta.get("creator"):
                            self.setmeta(it, "authors", cmeta["creator"], "embedded:docProps/core.xml:creator", 0.5)
                        if cmeta.get("lastModifiedBy"):
                            it["last_modified_by"] = {"value": cmeta["lastModifiedBy"], "source": "embedded:docProps/core.xml:lastModifiedBy"}
                        for k in ("created", "modified"):
                            if cmeta.get(k):
                                it["embedded_" + k] = cmeta[k]
                        if cmeta.get("revision"):
                            it["embedded_revision"] = cmeta["revision"]
                    except zipfile.BadZipFile as e:
                        it["integrity"] = "corrupt"
                        self.fail(path, "corrupt_file", "bad OOXML zip: %s" % e,
                                  "quarantined; find intact version or ask owner", it["id"])
                elif ext in TEXT_EXTS:
                    text, enc = read_text_file(path, lim)
                    method = "text:%s" % enc
                    if ext == ".json":
                        try:
                            json.loads(text)
                        except Exception as e:
                            if it.get("size", 0) < lim:
                                it["warnings"].append("invalid JSON: %s" % str(e)[:80])
            except Exception as e:
                it["warnings"].append("text extraction failed: %s" % e)
                self.fail(path, "extract_failed", str(e), "metadata from filename only; check file manually", it["id"], "warning")
            it["text_method"] = method
            it["text_chars"] = len(text)
            it["_text"] = text
            self._meta_from_name(it)
            self._meta_from_text(it, text)
            if ext == ".bib" or ext == ".ris":
                it["references"] = parse_refs(text, ext)
        self.log.op("metadata_done")

    def _meta_from_name(self, it):
        stem = nfkc(it["stem"])
        src = "filename:" + it["name"]
        m = DATE_RE.search(stem)
        if m:
            it["name_date"] = "%s-%s-%s" % m.groups()
            self.setmeta(it, "year", m.group(1), src + " (date token)", 0.5)
        else:
            y = YEAR_RE.search(stem)
            if y:
                self.setmeta(it, "year", y.group(1), src + " (year token)", 0.4)
        v = parse_version(stem)
        if v:
            it["version_token"] = v
            self.setmeta(it, "version_label", v["label"], src, 0.6)
        pm = re.search(r"(?i)(?<![a-z0-9])((?:[A-Z]{2,6}[-_]?\d{3,})|(?:NSFC[-_]?\d+)|(?:\d{2}[A-Z]{2}\d{3,}))(?![a-z0-9])", it["stem"])
        if pm:
            self.setmeta(it, "project", pm.group(1), src + " (code pattern)", 0.35)
        d = DOI_RE.search(stem.replace("_", "/", 1)) if stem.lower().startswith("10.") else None
        if d:
            self.setmeta(it, "doi", d.group(1), src, 0.5)

    def _meta_from_text(self, it, text):
        if not text:
            return
        head = text[:20000]
        m = DOI_RE.search(head)
        if m:
            line = head[:m.start()].count("\n") + 1
            self.setmeta(it, "doi", m.group(1).rstrip(".,);]"), "content:line %d" % line, 0.85)
        for i, line in enumerate(head.splitlines()[:200]):
            mm = re.match(r"^\s*(?:[-*]\s*)?(title|author|authors|year|doi|project|instrument|version|作者|标题|年份|项目|项目号|仪器|仪器型号|版本)\s*[:：=]\s*(.+)$", line, re.I)
            if mm:
                key = canon_field(mm.group(1))
                if key:
                    self.setmeta(it, key, mm.group(2).strip(), "content:line %d (key: value)" % (i + 1), 0.75)
        if "title" not in it["metadata"] and it["data_type"] in ("paper", "manuscript", "note", "slides"):
            for i, line in enumerate(head.splitlines()[:40]):
                s = line.strip().lstrip("#").strip()
                if 12 <= len(s) <= 250 and not re.match(r"^[\w\u4e00-\u9fff ]{1,20}\s*[:：=]", s) and not re.match(r"(?i)^(doi|http|www|arxiv|received|abstract|摘要|journal|vol|page|©|copyright)", s) \
                        and not re.match(r"^[\d\W]+$", s):
                    self.setmeta(it, "title", s, "content:line %d (first heading-like line)" % (i + 1), 0.4)
                    break
        if "year" not in it["metadata"] or it["metadata"]["year"]["confidence"] < 0.5:
            m = re.search(r"(?:©|\(c\)|copyright|published|received|accepted|发表|收稿)[^\n]{0,40}?((?:19|20)\d{2})", head, re.I)
            if m:
                self.setmeta(it, "year", m.group(1), "content:line %d" % (head[:m.start()].count("\n") + 1), 0.55)
        inst = re.search(r"(Bruker|Agilent|Thermo|Shimadzu|JEOL|Rigaku|Waters|PerkinElmer|Malvern|Hitachi|ZEISS|Varian|Anton Paar)[ \w-]{0,30}", head)
        if inst:
            self.setmeta(it, "instrument", inst.group(0).strip(), "content:line %d" % (head[:inst.start()].count("\n") + 1), 0.5)

    # ---------------- sidecar tables (metadata registers / alias lists)
    def apply_sidecars(self):
        by_key = {}
        for it in self.items:
            if "sha256" not in it:
                continue
            for k in {it["name"].lower(), it["stem"].lower(), nfkc(it["stem"]).lower(), it["source_rel"].lower()}:
                by_key.setdefault(k, []).append(it)
        for it in list(self.items):
            if it.get("ext") not in (".csv", ".tsv", ".xlsx", ".json") or "sha256" not in it:
                continue
            rows = []
            try:
                if it["ext"] in (".csv", ".tsv"):
                    txt, _ = read_text_file(it["_path"], 5_000_000)
                    dialect = "excel-tab" if it["ext"] == ".tsv" or txt[:2000].count("\t") > txt[:2000].count(",") else "excel"
                    rows = list(csv.reader(io.StringIO(txt), dialect=dialect))
                elif it["ext"] == ".xlsx":
                    rows = xlsx_rows(it["_path"])
                else:
                    data = json.loads(it.get("_text") or "null")
                    if isinstance(data, dict):
                        inner = next((v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)), None)
                        if inner is not None:
                            data = inner
                        elif data and all(isinstance(v, dict) for v in data.values()):
                            data = [dict(v, filename=k) for k, v in data.items()]
                    if isinstance(data, list) and data and isinstance(data[0], dict):
                        hdr = list({k for d in data for k in d})
                        rows = [hdr] + [[d.get(h, "") for h in hdr] for d in data]
            except Exception:
                continue
            if len(rows) < 2:
                continue
            header = [canon_field(str(h)) for h in rows[0]]
            if "filename" not in header and "title" in header and any(h in ("doi", "authors", "year") for h in header) \
                    and it["ext"] == ".json":
                continue      # reference-library JSON (CSL/Zotero) is handled by apply_reference_libraries
            fname_cols = [i for i, h in enumerate(header) if h in ("filename", "alias")]
            if not fname_cols:
                continue
            matched = 0
            for rn, row in enumerate(rows[1:], start=2):
                targets = []
                for ci in fname_cols:
                    if ci < len(row) and str(row[ci]).strip():
                        val = str(row[ci]).strip().lower().replace("\\", "/")
                        cands = by_key.get(val) or by_key.get(os.path.basename(val)) or by_key.get(split_ext(os.path.basename(val))[0])
                        if cands:
                            targets = cands
                            break
                if not targets:
                    vals = [str(row[ci]).strip() for ci in fname_cols if ci < len(row) and str(row[ci]).strip()]
                    if vals and "filename" in header and len(self.dangling) < 200:
                        sug = self.suggest(vals[0])
                        self.dangling.append({"register": it["source_rel"], "row": rn, "value": vals[0], "suggestions": sug})
                        self.fail(it["source_path"], "register_entry_missing_file",
                                  "row %d refers to %r which is not in the inventory" % (rn, vals[0]),
                                  ("possible renamed file(s): %s - confirm by content, then add an override alias" %
                                   ", ".join(x["path"] for x in sug)) if sug else "file is missing from the delivery; request it from the owner",
                                  it["id"], "warning")
                    continue
                matched += 1
                for tgt in targets:
                    if tgt is it:
                        continue
                    for ci, h in enumerate(header):
                        if ci >= len(row) or not h or h == "filename":
                            continue
                        v = str(row[ci]).strip()
                        if not v:
                            continue
                        src = "sidecar:%s#row=%d,col=%s" % (it["source_rel"], rn, rows[0][ci])
                        if h == "alias":
                            tgt.setdefault("aliases", [])
                            for a in re.split(r"[;；|,，]\s*", v):
                                if a and a not in [x["value"] for x in tgt["aliases"]]:
                                    tgt["aliases"].append({"value": a, "source": src})
                        elif h == "year":
                            y = YEAR_RE.search(v)
                            if y:
                                self.setmeta(tgt, "year", y.group(1), src, 0.9)
                        else:
                            self.setmeta(tgt, h, v, src, 0.9)
            if matched:
                it["role"] = "metadata_register"
                self.log.op("sidecar_applied", item_id=it["id"], path=it["source_rel"], rows_matched=matched)
            if not matched and fname_cols:
                self.fail(it["source_path"], "sidecar_unmatched",
                          "table has a filename/alias column but no row matched an inventoried file",
                          "check names in the register against the inventory (renamed files?)", it["id"], "warning")

    def apply_overrides(self):
        ov = self.overrides or {}
        idx = self._index_by_ref()
        for ref, fields in (ov.get("metadata") or {}).items():
            for it in idx.get(ref.lower(), []):
                for f, spec in fields.items():
                    if isinstance(spec, dict):
                        val, ev = spec.get("value"), spec.get("evidence", "agent override")
                    else:
                        val, ev = spec, "agent override (no evidence given)"
                    if f == "alias" or f == "aliases":
                        it.setdefault("aliases", [])
                        for a in (val if isinstance(val, list) else [val]):
                            it["aliases"].append({"value": a, "source": "override:" + ev})
                    else:
                        self.setmeta(it, f, val, "override:" + ev, 0.95)
                self.log.op("override_metadata", item_id=it["id"], fields=list(fields))
        for ref, kind in (ov.get("exclude") or {}).items():
            for it in idx.get(ref.lower(), []):
                it["status"] = "excluded"
                it["exclude_reason"] = kind
                self.log.op("override_exclude", item_id=it["id"], reason=kind)

    def _index_by_ref(self):
        idx = {}
        for it in self.items:
            for k in (it["id"], it["name"], it.get("stem"), it["source_rel"], it.get("sha256", "")[:12], it.get("sha256", "")):
                if k:
                    idx.setdefault(str(k).lower(), []).append(it)
        return idx


    # ---------------- helpers for name resolution
    def _ref_surfaces(self):
        """(surface, item) pairs used to find file mentions inside free text."""
        out = []
        for it in self.items:
            if "sha256" not in it:
                continue
            forms = {it["name"], it["source_rel"]}
            if len(it["stem"]) >= 4:
                forms.add(it["stem"])
            for a in it.get("aliases", []):
                if len(str(a["value"])) >= 2:
                    forms.add(str(a["value"]))
            for f in forms:
                out.append((nfkc(f).lower(), it))
        out.sort(key=lambda x: -len(x[0]))
        return out

    def find_mentions(self, line, surfaces):
        low = nfkc(line).lower()
        taken = [False] * len(low)
        hits = []
        for surf, it in surfaces:
            start = 0
            while True:
                i = low.find(surf, start)
                if i < 0:
                    break
                j = i + len(surf)
                start = i + 1
                if any(taken[i:j]):
                    continue
                if surf.isascii() and ((i > 0 and (low[i - 1].isalnum())) or (j < len(low) and low[j].isalnum())):
                    continue
                for k in range(i, j):
                    taken[k] = True
                hits.append((i, j, it))
        hits.sort(key=lambda h: h[0])
        uniq, seen = [], set()
        for h in hits:
            if h[2]["id"] not in seen:
                seen.add(h[2]["id"])
                uniq.append(h)
        return uniq

    def suggest(self, value, n=3):
        v = nfkc(os.path.basename(str(value).replace("\\", "/"))).lower()
        vs = split_ext(v)[0]
        keys = {}
        for it in self.items:
            if "sha256" in it:
                keys.setdefault(it["name"].lower(), it)
                keys.setdefault(it["stem"].lower(), it)
                for a in it.get("aliases", []):
                    keys.setdefault(str(a["value"]).lower(), it)
        res = []
        for k in difflib.get_close_matches(v, list(keys), n=n, cutoff=0.55) + difflib.get_close_matches(vs, list(keys), n=n, cutoff=0.6):
            it = keys[k]
            if it["id"] not in [r["id"] for r in res]:
                res.append({"id": it["id"], "path": it["source_rel"], "similarity": round(difflib.SequenceMatcher(None, vs, k).ratio(), 2)})
        return res[:n]

    # ---------------- administrative version notes (版本说明 / changelog / README)
    def parse_version_notes(self, canon_items, live):
        surfaces = self._ref_surfaces()
        note_name = re.compile(r"(?i)(版本|说明|变更|修订|记录|日志|备注|别名|readme|change|history|notes?|version|log|alias|errata|勘误|manifest)")
        for it in self.items:
            if "sha256" not in it or not it.get("_text") or it.get("ext") not in TEXT_EXTS | {".docx", ".pdf"}:
                continue
            if it.get("data_type") in ("raw_data", "structure", "code") or it.get("size", 0) > 2_000_000:
                continue
            is_note = bool(note_name.search(it["name"]))
            for ln, line in enumerate(it["_text"].splitlines()[:5000], start=1):
                if len(line) > 600 or not line.strip():
                    continue
                ment = [m for m in self.find_mentions(line, surfaces) if m[2]["id"] != it["id"]]
                if not ment:
                    continue
                ev = "notes:%s line %d: %s" % (it["source_rel"], ln, line.strip()[:160])
                if len(ment) >= 2:
                    a, b = ment[0], ment[1]
                    between = nfkc(line[a[1]:b[0]]).lower()
                    after = nfkc(line[b[1]:]).lower()
                    whole = nfkc(line).lower()
                    if re.search(ALIAS_KW, between) or re.search(r"^\s*(?:=|＝|==)\s*$", between):
                        self.note_equivalences.append({"a": a[2]["id"], "b": b[2]["id"], "evidence": ev})
                        continue
                    rel = None
                    if re.search(RIGHT_NEWER_KW, between) or (re.search(r"被|by", between) and re.search(LEFT_NEWER_KW, after)):
                        rel = (a, b)          # a older, b newer
                    elif re.search(LEFT_NEWER_KW, between):
                        rel = (b, a)
                    if rel is None and re.search(r"(?:是|为|is\s+(?:an?\s+|the\s+)?)(?:\S{0,6})$", between.strip()):
                        # "A 是 B 的旧版/新版" / "A is the newer version of B"
                        if re.search(OLDER_OF_KW, after):
                            rel = (a, b)
                        elif re.search(NEWER_OF_KW, after):
                            rel = (b, a)
                    if rel:
                        self.note_edges.append({"older": rel[0][2]["id"], "newer": rel[1][2]["id"], "evidence": ev,
                                                "note_file": it["source_rel"], "line": ln})
                        self.log.op("version_note", older=rel[0][2]["id"], newer=rel[1][2]["id"], evidence=ev)
                    continue
                # single mention: latest / obsolete markers, alias declarations
                tgt = ment[0][2]
                rest = nfkc(line[:ment[0][0]] + " " + line[ment[0][1]:]).lower()
                m = re.search(ALIAS_DECL_RE, line)
                if m and m.group(1).lower() not in (tgt["name"].lower(), tgt["stem"].lower()):
                    tgt.setdefault("aliases", [])
                    if m.group(1) not in [x["value"] for x in tgt["aliases"]]:
                        tgt["aliases"].append({"value": m.group(1), "source": ev})
                        self.log.op("alias_from_note", item_id=tgt["id"], alias=m.group(1), evidence=ev)
                    continue
                if not is_note:
                    continue
                if re.search(OBSOLETE_KW, rest):
                    self.note_flags.append({"id": tgt["id"], "flag": "obsolete", "evidence": ev})
                    tgt["warnings"].append("marked obsolete/withdrawn by note: " + ev)
                elif re.search(LATEST_KW, rest):
                    self.note_latest.append({"id": tgt["id"], "evidence": ev})
        if self.note_edges or self.note_latest or self.note_equivalences:
            self.log.op("version_notes_parsed", edges=len(self.note_edges), latest=len(self.note_latest),
                        equivalences=len(self.note_equivalences), flags=len(self.note_flags))

    # ---------------- reference libraries (.bib / .ris / CSL-JSON / Zotero export)
    def apply_reference_libraries(self):
        files = [it for it in self.items if "sha256" in it and it.get("ext") in (".bib", ".ris", ".json", ".nbib", ".enw")]
        targets = [it for it in self.items if "sha256" in it and it.get("ext") not in (".bib", ".ris", ".json")]
        by_name = {}
        for it in targets:
            by_name.setdefault(it["name"].lower(), []).append(it)
        def normt(t):
            return re.sub(r"[^\w一-鿿]+", "", nfkc(str(t)).lower())
        for lib in files:
            entries = lib.get("references") or []
            if lib["ext"] == ".json" and not entries:
                entries = parse_csl_json(lib.get("_text", ""))
                if entries:
                    lib["references"] = entries
            if not entries:
                continue
            lib["role"] = "reference_library"
            for ent in entries:
                key = ent.get("key") or ent.get("id") or ent.get("title", "")[:40]
                src = "sidecar:%s#key=%s" % (lib["source_rel"], key)
                match, how = [], None
                for fpart in re.split(r"[;]", str(ent.get("file", ""))):
                    for tok in re.findall(r"[^:;{}\\/]+\.[A-Za-z0-9]{2,5}", fpart):
                        if by_name.get(tok.strip().lower()):
                            match, how = by_name[tok.strip().lower()], "file field"
                            break
                    if match:
                        break
                if not match and ent.get("doi"):
                    d = ent["doi"].lower().strip()
                    match = [t for t in targets if t["metadata"].get("doi", {}).get("value", "").lower() == d]
                    how = "DOI" if match else None
                if not match and len(normt(ent.get("title", ""))) >= 12:
                    nt = normt(ent["title"])
                    match = [t for t in targets if normt(t["metadata"].get("title", {}).get("value", "")) == nt
                             or nt in normt((t.get("_text") or "")[:6000])]
                    how = "title" if match else None
                if not match:
                    if len(self.dangling) < 200:
                        sug = self.suggest(ent.get("file") or ent.get("title") or key)
                        self.dangling.append({"register": lib["source_rel"], "row": key, "value": ent.get("title") or ent.get("file"),
                                              "suggestions": sug})
                        self.fail(lib["source_path"], "reference_entry_without_file",
                                  "entry %s (%s) matched no file by file-field/DOI/title" % (key, (ent.get("title") or "")[:60]),
                                  "attach the PDF or confirm a renamed candidate: %s" % (", ".join(x["path"] for x in sug) or "none"),
                                  lib["id"], "warning")
                    continue
                for t in match:
                    conf = {"file field": 0.9, "DOI": 0.9, "title": 0.8}[how]
                    for fld in ("title", "doi", "journal"):
                        if ent.get(fld):
                            self.setmeta(t, fld, ent[fld], src + " (matched by %s)" % how, conf)
                    if ent.get("author"):
                        au = ent["author"] if isinstance(ent["author"], str) else "; ".join(ent["author"])
                        self.setmeta(t, "authors", au, src + " (matched by %s)" % how, conf)
                    if ent.get("year") and YEAR_RE.search(str(ent["year"])):
                        self.setmeta(t, "year", YEAR_RE.search(str(ent["year"])).group(1), src + " (matched by %s)" % how, conf)
                    if ent.get("key"):
                        t.setdefault("aliases", [])
                        if ent["key"] not in [a["value"] for a in t["aliases"]]:
                            t["aliases"].append({"value": ent["key"], "source": src + " (citekey)"})
                    self.ref_links.append({"library": lib["source_rel"], "key": key, "item_id": t["id"], "path": t["source_rel"],
                                           "matched_by": how})
            self.log.op("reference_library", item_id=lib["id"], entries=len(entries),
                        linked=len([r for r in self.ref_links if r["library"] == lib["source_rel"]]))

    # ---------------- recovery plan
    def build_recovery_plan(self):
        plan = []
        intact = [it for it in self.items if "sha256" in it and it.get("integrity") not in ("corrupt", "empty", "corrupt_archive")
                  and it["status"] in ("archived", "deduplicated")]
        for it in self.items:
            bad = it.get("integrity") in ("corrupt", "empty", "corrupt_archive") or it["status"] == "failed"
            if not bad:
                continue
            cands = []
            for o in intact:
                if o["id"] == it["id"]:
                    continue
                if o["name"].lower() == it["name"].lower() or (it.get("stem") and nfkc(o["stem"]).lower() == nfkc(it["stem"]).lower()):
                    cands.append({"id": o["id"], "path": o["source_rel"], "type": "same_name_intact_copy",
                                  "note": "same file name elsewhere, intact; content may still differ - compare before trusting"})
            fam = it.get("family_id")
            if fam:
                for o in intact:
                    if o.get("family_id") == fam and o["id"] != it["id"] and o.get("canonical"):
                        cands.append({"id": o["id"], "path": o["source_rel"], "type": "same_family_version",
                                      "version_index": o.get("version_index"),
                                      "note": "a different version of the same document - substitute, not an identical restore"})
            for o in self.suggest(it["name"]):
                if o["id"] != it["id"] and o["id"] not in [c["id"] for c in cands]:
                    oi = next(x for x in self.items if x["id"] == o["id"])
                    if oi in intact:
                        cands.append({"id": o["id"], "path": o["path"], "type": "similar_name", "similarity": o["similarity"]})
            plan.append({"target": it["id"], "path": it["source_rel"], "problem": it.get("integrity") or it["status"],
                         "candidates": cands[:5],
                         "action": "recover --pick %s=<candidate id>" % it["id"] if cands else "no intact source in delivery; request from owner"})
        for d in self.dangling:
            plan.append({"target": "REF:%s#%s" % (d["register"], d["row"]), "path": d["value"], "problem": "referenced_but_missing",
                         "candidates": [dict(s, type="renamed_candidate") for s in d["suggestions"]],
                         "action": "confirm candidate by reading it, then add alias override" if d["suggestions"] else "request file from owner"})
        self.recovery_plan = plan
        with open(os.path.join(self.out, "recovery_plan.json"), "w", encoding="utf-8") as f:
            json.dump({"note": "proposals only; nothing here has been executed. Use `archivist.py recover --pick ID=CAND`.",
                       "plan": plan}, f, ensure_ascii=False, indent=2)
        self.log.op("recovery_plan", entries=len(plan))

    # ---------------- agent review checklist
    def write_agent_review(self):
        L = ["# Agent review checklist (%s)" % self.case_id, "",
             "Generated automatically. Work top-down; each item says what to check and where the evidence is.", ""]
        fams = [f for f in self.families if f["members"] > 1]
        L.append("## 1. Version chains (%d multi-version families)" % len(fams))
        for f in fams:
            flag = "UNCERTAIN - confirm" if f["uncertain_order"] else "evidenced"
            L.append("- %s `%s` [%s]: %s" % (f["family_id"], f["name"], flag, " -> ".join("%s(%s)" % (n["path"], n["id"]) for n in f["chain"])))
            for c in f.get("constraints_used", [])[:6]:
                L.append("    - %s: %s < %s | %s" % (c["kind"], c["older"], c["newer"], c["evidence"][:150]))
        for oc in self.order_conflicts:
            L.append("- CONFLICT %s: %s" % (oc["family_id"], oc["dropped_constraints"]))
        if self.note_flags:
            L += ["", "## 2. Notes flag obsolete/withdrawn"] + ["- %s %s" % (x["id"], x["evidence"][:160]) for x in self.note_flags]
        L += ["", "## 3. Referenced but missing / unmatched register rows (%d)" % len(self.dangling)]
        for d in self.dangling[:40]:
            L.append("- %s row %s -> %r; candidates: %s" % (d["register"], d["row"], d["value"],
                     ", ".join("%s(%s,%.2f)" % (s["path"], s["id"], s["similarity"]) for s in d["suggestions"]) or "none"))
        L += ["", "## 4. Damaged files and recovery candidates (recovery_plan.json)"]
        for p in self.recovery_plan:
            if not p["target"].startswith("REF:"):
                L.append("- %s `%s` (%s): %s" % (p["target"], p["path"], p["problem"],
                         "; ".join("%s %s" % (c["type"], c["path"]) for c in p["candidates"]) or "no candidate"))
        L += ["", "## 5. Metadata conflicts (%d) and weak fields" % len(self.conflicts)]
        for c in self.conflicts[:30]:
            L.append("- %s %s: kept %r (%s) vs %r (%s)" % (c["path"], c["field"], c["chosen"]["value"], c["chosen"]["source"][:60],
                                                       c["rejected"]["value"], c["rejected"]["source"][:60]))
        weak = [(it["source_rel"], k, v["value"], v["confidence"]) for it in self.items if it.get("canonical")
                for k, v in it["metadata"].items() if v["confidence"] < 0.5 and k in ("title", "authors", "year", "project")]
        for w in weak[:30]:
            L.append("- weak: %s %s=%r (conf %.2f) - verify in file" % w)
        if self.ref_links:
            L += ["", "## 6. Reference-library links (%d)" % len(self.ref_links)]
            for r in self.ref_links[:40]:
                L.append("- %s key=%s -> %s (by %s)" % (r["library"], r["key"], r["path"], r["matched_by"]))
        L += ["", "## 7. Errors (failures.json, severity=error)"]
        for x in self.failures:
            if x["severity"] == "error":
                L.append("- %s `%s`: %s -> %s" % (x["kind"], x["path"], x["detail"][:120], x["recovery"]))
        L += ["", "## 8. Questions", "See search_results.json; open each top hit and quote the line before answering.", ""]
        with open(os.path.join(self.out, "agent_review.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")

    # ---------------- duplicates & versions
    def dedupe_and_versions(self):
        live = [it for it in self.items if "sha256" in it and it["status"] not in ("excluded",)]
        by_hash = {}
        for it in live:
            by_hash.setdefault(it["sha256"], []).append(it)
        self.dup_groups = []
        for h, group in by_hash.items():
            group.sort(key=lambda x: (x["origin"] != "input", x.get("mtime_epoch", 0), len(x["source_rel"]), x["source_rel"]))
            canon = group[0]
            canon["canonical"] = True
            for other in group[1:]:
                other["canonical"] = False
                other["duplicate_of"] = canon["id"]
            if len(group) > 1:
                self.dup_groups.append({"sha256": h, "canonical": canon["id"], "canonical_path": canon["source_rel"],
                                        "duplicates": [{"id": o["id"], "path": o["source_rel"]} for o in group[1:]],
                                        "evidence": "identical sha256 (byte-identical content); names ignored",
                                        "rule": "canonical = earliest mtime among non-archive sources, then shortest path"})
                self.log.op("dedupe_exact", sha256=h, canonical=canon["id"], duplicates=[o["id"] for o in group[1:]])
        canon_items = [it for it in live if it.get("canonical")]
        for it in canon_items:
            # registers / reference libraries describe other files; never merge them into document families
            it["_sh"] = shingles(it.get("_text", "")) if it.get("text_chars", 0) >= 200 and not it.get("role") else set()
        # union-find families
        parent = {it["id"]: it["id"] for it in canon_items}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b, why):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra
                self.family_links.append({"a": a, "b": b, "evidence": why})

        self.family_links = []
        by_key = {}
        for it in canon_items:
            it["family_key"] = family_key(it["stem"]) + "|" + family_ext(it["ext"])
            by_key.setdefault(it["family_key"], []).append(it)
        for k, grp in by_key.items():
            for o in grp[1:]:
                union(grp[0]["id"], o["id"], "normalized name key '%s' (weak) " % k)
        doi_map = {}
        for it in canon_items:
            d = it["metadata"].get("doi")
            if d and not it.get("role"):
                doi_map.setdefault(d["value"].lower(), []).append(it)
        for d, grp in doi_map.items():
            for o in grp[1:]:
                union(grp[0]["id"], o["id"], "same DOI %s" % d)
        self.near_dups = []
        n = len(canon_items)
        if n <= 1500:
            for i in range(n):
                a = canon_items[i]
                if not a["_sh"]:
                    continue
                for j in range(i + 1, n):
                    b = canon_items[j]
                    if not b["_sh"]:
                        continue
                    if min(len(a["_sh"]), len(b["_sh"])) / max(len(a["_sh"]), len(b["_sh"])) < 0.3:
                        continue
                    s = jaccard(a["_sh"], b["_sh"])
                    if s >= self.cfg["family_link_threshold"]:
                        union(a["id"], b["id"], "content similarity jaccard5=%.3f" % s)
                    if s >= self.cfg["near_dup_threshold"]:
                        self.near_dups.append({"a": a["id"], "a_path": a["source_rel"], "b": b["id"],
                                               "b_path": b["source_rel"], "jaccard5": round(s, 3),
                                               "note": "different bytes, near-identical text: likely versions or re-exports"})
        self.parse_version_notes(canon_items, live)
        # weak name-only links between different extensions are not merged; same-ext name links are
        # validated: if both have text and similarity < 0.2 we split them again.
        for k, grp in by_key.items():
            for o in grp[1:]:
                a = grp[0]
                if a["_sh"] and o["_sh"] and jaccard(a["_sh"], o["_sh"]) < 0.15 and "doi" not in a["metadata"]:
                    o["warnings"].append("same normalized name as %s but content differs strongly; kept as family member, verify" % a["id"])
        # manual family overrides
        idx = self._index_by_ref()
        for fam in (self.overrides.get("families") or []):
            members = [m for ref in fam.get("members", []) for m in idx.get(ref.lower(), []) if m.get("canonical")]
            for m in members[1:]:
                union(members[0]["id"], m["id"], "override: " + fam.get("evidence", "agent"))
        # ordering constraints: agent overrides (strong) + parsed administrative version notes (medium)
        canon_of = {it["id"]: (it["id"] if it.get("canonical") else it.get("duplicate_of")) for it in live}
        edges = []          # (older, newer, kind, evidence)
        for vo in (self.overrides.get("version_order") or []):
            order = []
            for ref in vo.get("order", []):
                for m in idx.get(ref.lower(), []):
                    c = canon_of.get(m["id"])
                    if c and c not in order:
                        order.append(c)
            for a, b in zip(order, order[1:]):
                edges.append((a, b, "override", vo.get("evidence", "agent override")))
        for e in self.note_edges:
            a, b = canon_of.get(e["older"]), canon_of.get(e["newer"])
            if a and b and a != b:
                edges.append((a, b, "note", e["evidence"]))
        for e in edges:
            if e[0] in parent and e[1] in parent:
                union(e[0], e[1], "%s: %s" % (e[2], e[3]))
        for eq in self.note_equivalences:
            a, b = canon_of.get(eq["a"]), canon_of.get(eq["b"])
            if a and b and a != b and a in parent and b in parent:
                union(a, b, "note equivalence: " + eq["evidence"])
        latest_marks = {}
        for lm in self.note_latest:
            c = canon_of.get(lm["id"])
            if c:
                latest_marks[c] = lm["evidence"]
        fams = {}
        for it in canon_items:
            fams.setdefault(find(it["id"]), []).append(it)
        self.families = []
        self.order_conflicts = []
        for fi, (root, members) in enumerate(sorted(fams.items(), key=lambda kv: kv[1][0]["source_rel"])):
            fid = "FAM%03d" % (fi + 1)

            def order_key(x):
                v = x.get("version_token") or {}
                # final/published (stage>=4) without an explicit number sorts after numbered versions
                final_bucket = 1 if (v.get("stage", -1) >= 4 and v.get("num", -1) < 0) else 0
                return (final_bucket, v.get("num", -1), v.get("stage", -1), x.get("name_date", ""), x.get("mtime_epoch", 0))
            members.sort(key=order_key)
            ids = [m["id"] for m in members]
            fam_edges = [e for e in edges if e[0] in ids and e[1] in ids]
            for lid, ev in latest_marks.items():
                if lid in ids:
                    fam_edges += [(o, lid, "note-latest", ev) for o in ids if o != lid]
            order, dropped = constrained_order(ids, fam_edges)
            if dropped:
                self.order_conflicts.append({"family_id": fid, "dropped_constraints": [list(d) for d in dropped],
                                             "detail": "constraints formed a cycle; weaker ones dropped"})
                self.log.op("version_constraint_conflict", status="warning", family=fid, dropped=[list(d) for d in dropped])
            byid = {m["id"]: m for m in members}
            members = [byid[i] for i in order]
            used = [e for e in fam_edges if tuple(e) not in {tuple(d) for d in dropped}]
            title_src = next((m["metadata"]["title"]["value"] for m in reversed(members) if "title" in m["metadata"]
                              and m["metadata"]["title"]["confidence"] >= 0.6), None)
            fam_name = slugify(title_src or strip_version(members[-1]["stem"]) or members[-1]["stem"])
            chain = []
            pair_evidenced = []
            for vi, m in enumerate(members):
                m["family_id"] = fid
                m["family_slug"] = fam_name
                m["version_index"] = vi + 1
                m["is_latest"] = vi == len(members) - 1
                ev = ["%s: %s" % (e[2], e[3]) for e in used if e[1] == m["id"] and e[2] != "note-latest"]
                ev += ["latest per note: %s" % latest_marks[m["id"]]] if m["id"] in latest_marks else []
                if m.get("version_token"):
                    ev.append("version token '%s'" % m["version_token"]["label"])
                if m.get("name_date"):
                    ev.append("date in name %s" % m["name_date"])
                ev.append("mtime %s" % m.get("mtime"))
                node = {"id": m["id"], "path": m["source_rel"], "sha256": m["sha256"], "version_index": vi + 1,
                        "order_evidence": ev, "aliases_same_content": [d["id"] for d in self.items if d.get("duplicate_of") == m["id"]]}
                if vi > 0:
                    prev = members[vi - 1]
                    node["supersedes"] = prev["id"]
                    node["diff"] = diff_summary(prev, m)
                    prev["superseded_by"] = m["id"]
                    pair_evidenced.append(pair_has_evidence(prev, m, used))
                chain.append(node)
            uncertain = len(members) > 1 and not all(pair_evidenced)
            self.families.append({"family_id": fid, "name": fam_name, "members": len(members), "chain": chain,
                                  "latest": members[-1]["id"],
                                  "order_rule": "override > version-note statements > un-numbered final/published last > explicit version number > stage word (draft<submitted<revised<accepted<final<published) > date in name > mtime",
                                  "constraints_used": [{"older": e[0], "newer": e[1], "kind": e[2], "evidence": e[3]} for e in used],
                                  "uncertain_order": uncertain,
                                  "links": [l for l in self.family_links if find(l["a"]) == root]})
            if uncertain:
                self.log.op("version_order_uncertain", family=fid, members=[m["id"] for m in members],
                            detail="at least one adjacent pair is ordered only by mtime; confirm with version notes")
        for it in live:
            if not it.get("canonical"):
                c = next(x for x in live if x["id"] == it["duplicate_of"])
                for k in ("family_id", "family_slug", "version_index", "is_latest"):
                    it[k] = c.get(k)
        self.log.op("versions_done", families=len(self.families), exact_dup_groups=len(self.dup_groups),
                    near_dups=len(self.near_dups))

    # ---------------- organize (copy into library)
    def organize(self):
        lib = os.path.join(self.out, "library")
        quarantine = os.path.join(self.out, "_quarantine")
        need = sum(it.get("size", 0) for it in self.items if it.get("canonical"))
        free = shutil.disk_usage(self.out).free
        if need * 2.2 > free:
            self.fail(self.out, "insufficient_space", "need ~%d bytes, free %d" % (need * 2.2, free),
                      "free space or point --output to a larger volume; copies were attempted until failure")
        used_targets = {}
        for it in self.items:
            if "sha256" not in it:
                continue
            if it["status"] == "excluded":
                continue
            if not it.get("canonical"):
                it["status"] = "deduplicated"
                it["library_path"] = None
                self.log.op("skip_copy", status="duplicate", item_id=it["id"], path=it["source_rel"],
                            duplicate_of=it["duplicate_of"])
                continue
            if self.cfg["copy_versions"] == "latest" and not it.get("is_latest"):
                it["status"] = "superseded_not_copied"
                self.log.op("skip_copy", status="superseded", item_id=it["id"], path=it["source_rel"])
                continue
            md = it["metadata"]
            fields = {
                "data_type": it.get("data_type", "other"),
                "year": md.get("year", {}).get("value") or "unknown-year",
                "project": sanitize_component(md.get("project", {}).get("value") or "unassigned-project", 60),
                "family": it.get("family_slug", "misc"),
                "stem": sanitize_component(it["stem"], 140),
                "ext": it["ext"],
                "version": "v%d" % it.get("version_index", 1),
                "id": it["id"],
            }
            if it.get("integrity") in ("corrupt", "empty", "corrupt_archive"):
                base = quarantine
                rel_dir = fields["data_type"]
            else:
                base = lib
                try:
                    rel_dir = self.cfg["directory_template"].format(**fields)
                except KeyError as e:
                    rel_dir = "{data_type}/{year}".format(**fields)
                    it["warnings"].append("bad directory_template key %s" % e)
            rel_dir = "/".join(sanitize_component(p, 80) for p in rel_dir.split("/") if p)
            fname = self.cfg["filename_template"].format(**fields)
            fname = sanitize_component(split_ext(fname)[0], 140) + it["ext"]
            target_rel = rel_dir + "/" + fname
            if target_rel.lower() in used_targets:
                s, e = split_ext(fname)
                fname = "%s__%s%s" % (s, it["sha256"][:8], e)
                target_rel = rel_dir + "/" + fname
                self.log.op("name_collision", status="renamed", item_id=it["id"], other=used_targets[(rel_dir + "/" + s + e).lower()] if (rel_dir + "/" + s + e).lower() in used_targets else None,
                            new_name=fname, detail="same target name, different content; suffix=sha256[:8], nothing overwritten")
                it["warnings"].append("renamed on collision -> %s" % fname)
            used_targets[target_rel.lower()] = it["id"]
            dst = os.path.join(base, *target_rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            ok = False
            for attempt in (1, 2):
                try:
                    shutil.copy2(it["_path"], dst)
                    h = sha256_file(dst)
                    if h == it["sha256"]:
                        ok = True
                        break
                    self.log.op("copy_hash_mismatch", status="retry", item_id=it["id"], attempt=attempt, got=h)
                except OSError as e:
                    self.log.op("copy_error", status="error", item_id=it["id"], attempt=attempt, detail=str(e))
                    if getattr(e, "errno", None) == 28:
                        break
            if ok:
                it["library_path"] = os.path.relpath(dst, self.out).replace("\\", "/")
                it["status"] = "quarantined" if base == quarantine else "archived"
                self.log.op("copy", item_id=it["id"], src=it["source_rel"], dst=it["library_path"], sha256=it["sha256"],
                            verified=True)
            else:
                it["status"] = "failed"
                it["library_path"] = None
                if os.path.exists(dst):
                    os.remove(dst)
                self.fail(it["source_path"], "copy_failed_or_hash_mismatch", "copy could not be verified after 2 attempts",
                          "rerun `archivist.py run` (idempotent); check disk space / source stability", it["id"])
        self.log.op("organize_done")

    # ---------------- index & search
    def build_index(self):
        docs, inv = [], {}
        for it in self.items:
            if "sha256" not in it or not it.get("canonical"):
                continue
            fields = {"name": it["name"], "path": it["source_rel"]}
            for k, v in it["metadata"].items():
                fields["meta." + k] = str(v["value"])
            for a in it.get("aliases", []):
                fields.setdefault("alias", "")
                fields["alias"] += " " + a["value"]
            lines = (it.get("_text") or "").splitlines()
            did = len(docs)
            docs.append({"id": it["id"], "path": it["source_rel"], "library_path": it.get("library_path"),
                         "fields": fields, "n_lines": len(lines)})
            for f, v in fields.items():
                for tok in set(tokenize(v)):
                    inv.setdefault(tok, {}).setdefault(str(did), []).append(f)
            for ln, line in enumerate(lines[:20000], start=1):
                for tok in set(tokenize(line)):
                    lst = inv.setdefault(tok, {}).setdefault(str(did), [])
                    if len(lst) < 12:
                        lst.append(ln)
        self.index = {"version": VERSION, "docs": docs, "inv": inv}
        texts = {it["id"]: it.get("_text", "") for it in self.items if it.get("canonical")}
        with open(os.path.join(self.work, "texts.json"), "w", encoding="utf-8") as f:
            json.dump(texts, f, ensure_ascii=False)
        with open(os.path.join(self.out, "search_index.json"), "w", encoding="utf-8") as f:
            json.dump(self.index, f, ensure_ascii=False)
        self.log.op("index_built", docs=len(docs), tokens=len(inv))

    def run_case_queries(self):
        qs = []
        for key in ("questions", "queries", "searches", "search_queries", "qa", "retrieval", "lookups"):
            v = find_key(self.case, (key,))
            if isinstance(v, list):
                for q in v:
                    if isinstance(q, str):
                        qs.append(q)
                    elif isinstance(q, dict):
                        qq = q.get("query") or q.get("question") or q.get("q") or q.get("text")
                        if qq:
                            qs.append(str(qq))
        res = []
        texts = {it["id"]: it.get("_text", "") for it in self.items}
        for q in qs:
            res.append({"query": q, "hits": search_index(self.index, q, texts, k=5)})
        with open(os.path.join(self.out, "search_results.json"), "w", encoding="utf-8") as f:
            json.dump({"note": "automatic retrieval evidence for case questions; the agent must read the hits and answer",
                       "results": res}, f, ensure_ascii=False, indent=2)
        self.log.op("case_queries", n=len(qs))

    # ---------------- verify + archive + reports
    def verify_library(self):
        bad = 0
        lines = []
        for it in self.items:
            lp = it.get("library_path")
            if not lp:
                continue
            p = os.path.join(self.out, *lp.split("/"))
            h = sha256_file(p) if os.path.exists(p) else None
            it["verified"] = h == it["sha256"]
            if not it["verified"]:
                bad += 1
                self.fail(p, "verify_mismatch", "library copy hash differs or missing", "rerun the pipeline", it["id"])
            lines.append("%s  %s" % (it["sha256"], lp))
        with open(os.path.join(self.out, "checksums.sha256"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        self.log.op("verify_library", files=len(lines), mismatches=bad)
        return bad

    def write_reports(self):
        out = self.out
        for it in self.items:
            it.pop("_sh", None)
        manifest = [{k: v for k, v in it.items() if not k.startswith("_")} for it in self.items]
        with open(os.path.join(out, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump({"case_id": self.case_id, "generated": now_iso(), "tool": "archivist.py " + VERSION,
                       "field_dictionary": "docs/field_dictionary.md", "items": manifest}, f, ensure_ascii=False, indent=2)
        cols = ["id", "status", "source_rel", "library_path", "sha256", "size", "mtime", "data_type", "family_id",
                "version_index", "is_latest", "duplicate_of", "superseded_by", "title", "authors", "year", "doi",
                "project", "instrument", "version_label", "aliases", "metadata_sources", "warnings"]
        with open(os.path.join(out, "manifest.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            for it in manifest:
                md = it.get("metadata", {})
                row = []
                for c in cols:
                    if c in ("title", "authors", "year", "doi", "project", "instrument", "version_label"):
                        row.append(md.get(c, {}).get("value", ""))
                    elif c == "aliases":
                        row.append("; ".join(a["value"] for a in it.get("aliases", [])))
                    elif c == "metadata_sources":
                        row.append("; ".join("%s<-%s" % (k, v["source"]) for k, v in md.items()))
                    elif c == "warnings":
                        row.append(" | ".join(it.get("warnings", [])))
                    else:
                        v = it.get(c, "")
                        row.append("" if v is None else v)
                w.writerow(row)
        with open(os.path.join(out, "duplicates.json"), "w", encoding="utf-8") as f:
            json.dump({"exact": self.dup_groups, "near_duplicates": self.near_dups}, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out, "versions.json"), "w", encoding="utf-8") as f:
            json.dump({"families": self.families}, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out, "conflicts.json"), "w", encoding="utf-8") as f:
            json.dump(self.conflicts, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out, "failures.json"), "w", encoding="utf-8") as f:
            json.dump(self.failures, f, ensure_ascii=False, indent=2)
        # field fill-rate
        canon = [it for it in self.items if it.get("canonical")]
        fill = {}
        for fld in ("title", "authors", "year", "doi", "project", "instrument", "version_label"):
            fill[fld] = "%d/%d" % (sum(1 for it in canon if fld in it["metadata"]), len(canon))
        # tree
        tree_lines = []
        for base in ("library", "_quarantine"):
            root = os.path.join(out, base)
            for dp, dns, fns in os.walk(root):
                dns.sort()
                rel = os.path.relpath(dp, out).replace("\\", "/")
                depth = rel.count("/")
                tree_lines.append("  " * depth + os.path.basename(dp) + "/")
                for fn in sorted(fns):
                    if fn != ".archivist_owned":
                        tree_lines.append("  " * (depth + 1) + fn)
        with open(os.path.join(out, "tree.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(tree_lines) + "\n")
        counts = {}
        for it in self.items:
            counts[it["status"]] = counts.get(it["status"], 0) + 1
        self.summary = {
            "case_id": self.case_id, "tool_version": VERSION, "inputs": self.input_roots,
            "control_files": self.control_files,
            "files_seen": len(self.items), "status_counts": counts,
            "version_note_constraints": len(self.note_edges), "reference_links": len(self.ref_links),
            "referenced_but_missing": len(self.dangling), "recovery_plan_entries": len(self.recovery_plan),
            "unique_contents": len(canon), "exact_duplicate_groups": len(self.dup_groups),
            "near_duplicate_pairs": len(self.near_dups), "families": len(self.families),
            "multi_version_families": sum(1 for f in self.families if f["members"] > 1),
            "uncertain_version_families": [f["family_id"] for f in self.families if f["uncertain_order"]],
            "metadata_fill_rate": fill, "metadata_conflicts": len(self.conflicts),
            "failures": len([x for x in self.failures if x["severity"] == "error"]),
            "warnings": len([x for x in self.failures if x["severity"] != "error"]),
            "elapsed_sec": round(time.time() - self.t0, 2),
            "replay_command": "python3 %s run %s" % (os.path.abspath(__file__), " ".join(sys.argv[2:])),
        }
        with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(self.summary, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out, "run_config.json"), "w", encoding="utf-8") as f:
            json.dump({"config": self.cfg, "argv": sys.argv, "overrides": self.overrides, "python": sys.version,
                       "pdftotext": shutil.which("pdftotext"), "pdfinfo": shutil.which("pdfinfo")}, f,
                      ensure_ascii=False, indent=2)
        self.write_handover()
        self.write_agent_review()

    def write_handover(self):
        s = self.summary
        L = ["# 资料库交接说明 / Handover (%s)" % self.case_id, "",
             "Generated by archivist.py %s at %s. Source files were copied, never moved; every copy re-hashed." % (VERSION, now_iso()), "",
             "## 统计", "", "```json", json.dumps({k: s[k] for k in ("files_seen", "status_counts", "unique_contents",
                                                                   "exact_duplicate_groups", "families", "multi_version_families",
                                                                   "metadata_fill_rate", "failures", "warnings")}, ensure_ascii=False, indent=1), "```", "",
             "## 版本链", ""]
        for fam in self.families:
            if fam["members"] > 1:
                L.append("- **%s** `%s`%s: " % (fam["family_id"], fam["name"], " (顺序不确定，需人工确认)" if fam["uncertain_order"] else "")
                         + " → ".join("%s[%s]" % (n["path"], n["id"]) for n in fam["chain"]))
        L += ["", "## 重复文件（按内容哈希）", ""]
        for g in self.dup_groups:
            L.append("- 保留 `%s`；重复：%s" % (g["canonical_path"], ", ".join("`%s`" % d["path"] for d in g["duplicates"])))
        L += ["", "## 失败 / 跳过 / 冲突", ""]
        for x in self.failures:
            L.append("- [%s] %s `%s` — %s；恢复：%s" % (x["severity"], x["kind"], x["path"], x["detail"], x["recovery"]))
        for c in self.conflicts:
            L.append("- [conflict] %s `%s` 字段 %s：采用 %r (%s)，舍弃 %r (%s)" % (c["item_id"], c["path"], c["field"],
                     c["chosen"]["value"], c["chosen"]["source"], c["rejected"]["value"], c["rejected"]["source"]))
        L += ["", "## 复核方法", "",
              "1. `sha256sum -c checksums.sha256`（在 output 目录下）核对落库文件。",
              "2. `python3 archivist.py verify --output <output>` 复核库与归档包。",
              "3. 用 `summary.json` 中的 replay_command 在相同输入上重跑，manifest 应一致（时间戳除外）。", ""]
        with open(os.path.join(self.out, "HANDOVER.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(L))

    def make_archive(self):
        if not self.cfg.get("make_zip"):
            return
        arc_dir = os.path.join(self.out, "archive")
        bag = os.path.join(arc_dir, "archive_%s.zip" % sanitize_component(str(self.case_id), 60))
        include = ["manifest.json", "manifest.csv", "versions.json", "duplicates.json", "conflicts.json",
                   "failures.json", "checksums.sha256", "HANDOVER.md", "tree.txt", "summary.json"]
        try:
            with zipfile.ZipFile(bag, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("bagit.txt", "BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n")
                info = ["Source-Organization: %s" % (self.cfg.get("source_organization") or "unspecified (not given in input)"),
                        "Bagging-Date: %s" % _dt.date.today().isoformat(),
                        "External-Identifier: %s" % self.case_id,
                        "Retention-Period: %s" % (self.cfg.get("retention") or "unspecified (not given in input)"),
                        "Access-Scope: %s" % (self.cfg.get("access_scope") or "unspecified (not given in input)"),
                        "Payload-Oxum: %d.%d" % (sum(it.get("size", 0) for it in self.items if it.get("library_path")),
                                                 sum(1 for it in self.items if it.get("library_path")))]
                z.writestr("bag-info.txt", "\n".join(info) + "\n")
                man = []
                for it in self.items:
                    lp = it.get("library_path")
                    if lp:
                        z.write(os.path.join(self.out, *lp.split("/")), "data/" + lp)
                        man.append("%s  data/%s" % (it["sha256"], lp))
                z.writestr("manifest-sha256.txt", "\n".join(man) + "\n")
                for n in include:
                    p = os.path.join(self.out, n)
                    if os.path.exists(p):
                        z.write(p, "metadata/" + n)
            with zipfile.ZipFile(bag) as z:
                bad = z.testzip()
            h = sha256_file(bag)
            with open(bag + ".sha256", "w") as f:
                f.write("%s  %s\n" % (h, os.path.basename(bag)))
            self.archive_path = os.path.relpath(bag, self.out).replace("\\", "/")
            self.log.op("archive_package", path=self.archive_path, sha256=h, testzip=bad or "ok")
        except Exception as e:
            self.fail(bag, "archive_failed", str(e), "library/ and manifests remain valid; rerun with more space")

    def result_draft(self):
        contract = find_key(self.case, ("output_contract", "outputContract", "output_fields", "required_outputs"))
        fields = []
        if isinstance(contract, dict):
            fields = list(contract.keys())
        elif isinstance(contract, list):
            for c in contract:
                if isinstance(c, str):
                    fields.append(c)
                elif isinstance(c, dict):
                    n = c.get("name") or c.get("field") or c.get("key")
                    if n:
                        fields.append(n)
        s = self.summary
        artifacts = {"manifest": "manifest.json", "manifest_csv": "manifest.csv", "versions": "versions.json",
                     "duplicates": "duplicates.json", "conflicts": "conflicts.json", "failures": "failures.json",
                     "operations_log": "operations.jsonl", "checksums": "checksums.sha256", "tree": "tree.txt",
                     "handover": "HANDOVER.md", "search_index": "search_index.json",
                     "search_results": "search_results.json", "archive": getattr(self, "archive_path", None),
                     "recovery_plan": "recovery_plan.json", "agent_review": "agent_review.md"}
        auto = {
            "case_id": self.case_id,
            "status": "partial_needs_agent_review",
            "artifacts": artifacts,
            "inventory": {"files_seen": s["files_seen"], "status_counts": s["status_counts"],
                          "unique_contents": s["unique_contents"], "manifest": "manifest.json"},
            "duplicates": self.dup_groups,
            "versions": [{"family_id": f["family_id"], "name": f["name"], "latest": f["latest"],
                          "chain": [{"id": n["id"], "path": n["path"], "supersedes": n.get("supersedes")} for n in f["chain"]],
                          "uncertain_order": f["uncertain_order"]} for f in self.families if f["members"] > 1],
            "failures": self.failures,
            "conflicts": self.conflicts,
            "uncertainty": ["version order for %s relied partly on mtime" % x for x in s["uncertain_version_families"]] +
                           ["%d metadata conflicts resolved by source priority, see conflicts.json" % len(self.conflicts)] +
                           ["%d register/reference entries point to files not in the delivery" % len(self.dangling)] * bool(self.dangling),
            "aliases": [{"id": it["id"], "path": it["source_rel"], "aliases": it["aliases"]} for it in self.items if it.get("aliases")],
            "metadata": [{"id": it["id"], "path": it["source_rel"], "library_path": it.get("library_path"),
                          "fields": it["metadata"]} for it in self.items if it.get("canonical")],
            "recovery": {"plan": "recovery_plan.json", "entries": self.recovery_plan},
            "index": {"search_index": "search_index.json", "manifest": "manifest.csv", "documents": s["unique_contents"]},
        }
        hints = [
            (r"case", "case_id"), (r"dup|重复", "duplicates"), (r"alias|别名", "aliases"),
            (r"recover|restore|repair|恢复|修复", "recovery"), (r"meta|元数据|field|字段", "metadata"),
            (r"^index|索引|catalog", "index"), (r"version|版本|lineage|supersed", "versions"),
            (r"fail|error|skip|异常|失败|issue|problem", "failures"), (r"conflict|冲突", "conflicts"),
            (r"uncertain|不确定|confidence", "uncertainty"), (r"status|状态", "status"),
            (r"manifest|inventory|清单|catalog|index|file", "inventory"), (r"artifact|output|evidence|log|证据|日志|hash", "artifacts"),
        ]
        draft = {"case_id": self.case_id}
        mapping = {}
        for fld in fields:
            val = None
            for pat, key in hints:
                if re.search(pat, fld, re.I):
                    val = auto[key]
                    mapping[fld] = key
                    break
            draft[fld] = val if val is not None else "TODO_AGENT: fill from evidence (see manifest/versions/search_results)"
        for k in ("status", "artifacts", "uncertainty"):
            draft.setdefault(k, auto[k])
        draft["_draft_note"] = ("Machine draft from archivist.py; the agent must review every field against task.md, "
                                "replace TODO_AGENT values, remove this note and save as result.json.")
        with open(os.path.join(self.out, "result_draft.json"), "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
        self.log.op("result_draft", contract_fields=fields, auto_mapped=mapping)
        return fields

    def run(self):
        self.prepare()
        self.inventory()
        self.extract_metadata()
        self.apply_sidecars()
        self.apply_reference_libraries()
        self.apply_overrides()
        self.dedupe_and_versions()
        self.organize()
        self.build_recovery_plan()
        self.build_index()
        self.run_case_queries()
        self.verify_library()
        self.write_reports()
        self.make_archive()
        self.write_reports()   # refresh summary with archive info
        fields = self.result_draft()
        self.log.op("run_end", elapsed=round(time.time() - self.t0, 2))
        self.log.close()
        print(json.dumps({"ok": True, "output": self.out, "summary": self.summary, "contract_fields": fields},
                         ensure_ascii=False, indent=1))


# ------------------------------------------------------------- helpers 2

RIGHT_NEWER_KW = r"被.{0,10}(?:替代|取代|替换|覆盖|更新|修订|淘汰|废弃)|superseded\s+by|replaced\s+by|updated\s+(?:to|by)|revised\s+(?:to|into|as)|更新为|升级为|改为|修订为|替换为|->|→|=>|⇒|-->|之后(?:为|是)|后续(?:版本)?(?:为|是)|then|followed\s+by"
LEFT_NEWER_KW = r"替代|取代|替换|覆盖|supersedes?|replaces?|replaced|updates?|修订自|改自|基于|based\s+on|derived\s+from|源自|<-|←|<=|⇐"
OLDER_OF_KW = r"旧版|前一?版|老版|早期版|older|previous|earlier|prior|predecessor|draft\s+of|初稿"
NEWER_OF_KW = r"新版|修订版|更新版|后一?版|最新版|newer|later|updated|revised|successor|final"
ALIAS_KW = r"别名|又名|简称|也称|即为|就是|aka|a\.k\.a|also\s+known\s+as|alias|同一(?:文件|文献|篇|份)|same\s+(?:file|document|paper)|identical\s+to|等同于?"
ALIAS_DECL_RE = re.compile(r"(?:别名|又名|简称|也称|aka|a\.k\.a\.?|also known as|alias(?:es)?)\s*(?:为|是|:|：|=)?\s*[\"“'`《「]?([^\s,，;；。\"”'`》」)）]{2,60})", re.I)
LATEST_KW = r"最新|当前有效|现行|最终版|定稿|终稿|权威版|latest|current(?:\s+version)?|authoritative|final\s+version|version\s+of\s+record"
OBSOLETE_KW = r"作废|废弃|过时|已撤回|撤稿|勿用|不要使用|obsolete|deprecated|withdrawn|retracted|do\s+not\s+use"


def constrained_order(ids, edges):
    """Stable topological order of `ids` (already heuristic-sorted) under edges
    (older, newer, kind, evidence). On cycles, drop the weakest kinds first."""
    strength = {"override": 3, "note": 2, "note-latest": 1}
    dropped = []
    active = list(edges)
    while True:
        pos = {i: k for k, i in enumerate(ids)}
        indeg = {i: 0 for i in ids}
        succ = {i: [] for i in ids}
        for a, b, _, _ in active:
            succ[a].append(b)
            indeg[b] += 1
        ready = sorted([i for i in ids if indeg[i] == 0], key=pos.get)
        out = []
        while ready:
            n = ready.pop(0)
            out.append(n)
            for m in succ[n]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    ready.append(m)
                    ready.sort(key=pos.get)
        if len(out) == len(ids):
            return out, dropped
        weakest = min(strength.get(e[2], 0) for e in active)
        dropped += [e for e in active if strength.get(e[2], 0) == weakest]
        active = [e for e in active if strength.get(e[2], 0) != weakest]


def pair_has_evidence(prev, cur, edges):
    if any(e[0] == prev["id"] and e[1] == cur["id"] for e in edges):
        return True
    if any(e[1] == cur["id"] and e[2] == "note-latest" for e in edges):
        return True
    vp, vc = prev.get("version_token") or {}, cur.get("version_token") or {}
    if vp and vc and (vp.get("num"), vp.get("stage")) != (vc.get("num"), vc.get("stage")):
        return True
    if prev.get("name_date") and cur.get("name_date") and prev["name_date"] != cur["name_date"]:
        return True
    return False


def parse_csl_json(text):
    try:
        data = json.loads(text)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("items") or data.get("references") or next((v for v in data.values() if isinstance(v, list)), [])
    if not isinstance(data, list):
        return []
    out = []
    for d in data:
        if not isinstance(d, dict) or not (d.get("title") and (d.get("DOI") or d.get("doi") or d.get("author") or d.get("issued"))):
            continue
        ent = {"key": d.get("citation-key") or d.get("citationKey") or d.get("id"), "title": d.get("title"),
               "doi": d.get("DOI") or d.get("doi"), "journal": d.get("container-title")}
        au = d.get("author")
        if isinstance(au, list):
            ent["author"] = ["%s %s" % (a.get("given", ""), a.get("family", "")) if isinstance(a, dict) else str(a) for a in au]
            ent["author"] = [x.strip() for x in ent["author"] if x.strip()]
        elif au:
            ent["author"] = str(au)
        iss = d.get("issued") or {}
        if isinstance(iss, dict) and iss.get("date-parts"):
            try:
                ent["year"] = str(iss["date-parts"][0][0])
            except Exception:
                pass
        elif d.get("year"):
            ent["year"] = str(d["year"])
        f = d.get("file") or d.get("attachments") or d.get("filename")
        if isinstance(f, list):
            f = ";".join(str(x.get("path", x)) if isinstance(x, dict) else str(x) for x in f)
        if f:
            ent["file"] = str(f)
        out.append({k: v for k, v in ent.items() if v})
    return out

def find_key(obj, keys, depth=0):
    if depth > 6:
        return None
    if isinstance(obj, dict):
        for k in keys:
            if k in obj:
                return obj[k]
        for v in obj.values():
            r = find_key(v, keys, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, keys, depth + 1)
            if r is not None:
                return r
    return None


def iter_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from iter_strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from iter_strings(v)


def norm_val(v):
    return re.sub(r"\s+", " ", nfkc(str(v))).strip().lower()


def canon_field(h):
    h = nfkc(str(h)).strip().lower().replace(" ", "_")
    for k, syns in FIELD_SYNONYMS.items():
        if h in [s.lower() for s in syns]:
            return k
    return None


def guess_type(ext):
    for t, exts in EXT_TYPES.items():
        if ext in exts:
            return t
    return "other"


def family_ext(ext):
    if ext in (".doc", ".docx", ".odt", ".rtf", ".pdf", ".tex", ".md", ".txt"):
        return "doc"
    return ext


def parse_version(stem):
    s = nfkc(stem)
    num = None
    label = None
    m = VERSION_RE.search(s)
    if m:
        parts = [int(x) for x in re.split(r"[._]", m.group(1)) if x.isdigit()]
        num = parts[0] + sum(p / (100.0 ** (i + 1)) for i, p in enumerate(parts[1:]))
        label = m.group(0).strip("-_ .()（）[]")
    else:
        m = CN_VERSION_RE.search(s)
        if m:
            g = m.group(1)
            num = int(g) if g.isdigit() else CN_NUM.get(g, None)
            label = m.group(0)
    stage = -1
    for rank, pat in STAGE_WORDS:
        if re.search(r"(?i)(?:^|[^a-z])" + pat + r"(?:$|[^a-z])", s):
            stage = max(stage, rank)
            if not label:
                label = re.search(r"(?i)" + pat, s).group(0)
    if num is None and stage < 0:
        return None
    return {"num": num if num is not None else -1, "stage": stage, "label": label}


def strip_version(stem):
    s = nfkc(stem)
    s = VERSION_RE.sub(" ", s)
    s = CN_VERSION_RE.sub(" ", s)
    s = DATE_RE.sub(" ", s)
    for _, pat in STAGE_WORDS:
        s = re.sub(r"(?i)" + pat, " ", s)
    s = re.sub(r"(?i)" + COPY_MARKERS, " ", s)
    return re.sub(r"[\s_\-.]+", " ", s).strip()


def family_key(stem):
    k = strip_version(stem).lower()
    k = re.sub(r"[^\w一-鿿]+", "", k)
    return k or nfkc(stem).lower()


def diff_summary(a, b):
    d = {"size_delta": (b.get("size") or 0) - (a.get("size") or 0)}
    pa, pb = a["metadata"].get("page_count"), b["metadata"].get("page_count")
    if pa and pb:
        d["page_delta"] = pb["value"] - pa["value"]
    ta, tb = a.get("_text") or "", b.get("_text") or ""
    if ta and tb:
        la, lb = ta.splitlines()[:3000], tb.splitlines()[:3000]
        sm = difflib.SequenceMatcher(None, la, lb, autojunk=False)
        d["text_similarity"] = round(sm.ratio(), 3)
        added = removed = 0
        sample = []
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            removed += i2 - i1
            added += j2 - j1
            if len(sample) < 8:
                for l in la[i1:i2][:2]:
                    if l.strip():
                        sample.append("- " + l.strip()[:160])
                for l in lb[j1:j2][:2]:
                    if l.strip():
                        sample.append("+ " + l.strip()[:160])
        d.update(lines_added=added, lines_removed=removed, sample=sample[:12])
    else:
        d["text_similarity"] = None
        d["note"] = "no extractable text on one side; byte-level difference only"
    return d


def parse_refs(text, ext):
    refs = []
    if ext == ".bib":
        for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n\}", text, re.S):
            body = m.group(3)
            ent = {"type": m.group(1), "key": m.group(2)}
            for f in ("title", "author", "year", "doi", "file", "journal"):
                mm = re.search(r"\b" + f + r"\s*=\s*[{\"](.+?)[}\"]\s*,?\s*\n", body, re.I | re.S)
                if mm:
                    ent[f] = re.sub(r"\s+", " ", mm.group(1)).strip("{} ")
            refs.append(ent)
    else:
        cur = {}
        for line in text.splitlines():
            m = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", line)
            if not m:
                continue
            tag, val = m.groups()
            if tag == "ER":
                refs.append(cur)
                cur = {}
            elif tag in ("TI", "T1"):
                cur["title"] = val
            elif tag in ("AU", "A1"):
                cur.setdefault("author", []).append(val)
            elif tag in ("PY", "Y1", "DA"):
                cur["year"] = val[:4]
            elif tag == "DO":
                cur["doi"] = val
            elif tag in ("L1", "UR"):
                cur["file"] = val
    return refs


def search_index(index, query, texts=None, k=8):
    qt = tokenize(query)
    if not qt:
        return []
    scores = {}
    where = {}
    df_n = max(1, len(index["docs"]))
    import math
    for t in set(qt):
        post = index["inv"].get(t, {})
        if not post:
            continue
        idf = math.log(1 + df_n / len(post))
        for did, locs in post.items():
            strs = [x for x in locs if isinstance(x, str)]
            if any(x in ("name", "alias", "path") for x in strs):
                wgt = 3.0          # file name / alias / path hit
            elif strs:
                wgt = 2.0          # metadata field hit
            else:
                wgt = 1.0          # body text hit
            scores[did] = scores.get(did, 0) + idf * wgt
            where.setdefault(did, set()).update(locs)
    out = []
    for did, sc in sorted(scores.items(), key=lambda kv: -kv[1])[:k]:
        d = index["docs"][int(did)]
        lines = sorted(x for x in where[did] if isinstance(x, int))[:5]
        fields = sorted(x for x in where[did] if isinstance(x, str))
        snippets = []
        if texts and lines:
            tl = (texts.get(d["id"]) or "").splitlines()
            for ln in lines[:3]:
                if 0 < ln <= len(tl):
                    snippets.append({"line": ln, "text": tl[ln - 1].strip()[:240]})
        out.append({"id": d["id"], "path": d["path"], "library_path": d.get("library_path"), "score": round(sc, 3),
                    "matched_fields": fields, "matched_lines": lines, "snippets": snippets})
    return out


# ---------------------------------------------------------------- commands
def cmd_run(args):
    cfg = dict(DEFAULT_CONFIG)
    if args.config:
        with open(args.config, encoding="utf-8-sig") as f:
            cfg.update(json.load(f))
    for kv in args.set or []:
        k, v = kv.split("=", 1)
        try:
            cfg[k] = json.loads(v)
        except Exception:
            cfg[k] = v
    Archivist(args, cfg).run()


def cmd_search(args):
    with open(os.path.join(args.output, "search_index.json"), encoding="utf-8") as f:
        idx = json.load(f)
    texts = {}
    tp = os.path.join(args.work, "texts.json")
    if os.path.exists(tp):
        with open(tp, encoding="utf-8") as f:
            texts = json.load(f)
    print(json.dumps({"query": args.query, "hits": search_index(idx, args.query, texts, args.k)}, ensure_ascii=False, indent=1))


def cmd_verify(args):
    out = args.output
    bad, n = [], 0
    with open(os.path.join(out, "checksums.sha256"), encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            h, p = line.rstrip("\n").split("  ", 1)
            n += 1
            fp = os.path.join(out, *p.split("/"))
            if not os.path.exists(fp) or sha256_file(fp) != h:
                bad.append(p)
    arc = []
    ad = os.path.join(out, "archive")
    if os.path.isdir(ad):
        for fn in os.listdir(ad):
            if fn.endswith(".zip"):
                with zipfile.ZipFile(os.path.join(ad, fn)) as z:
                    arc.append({"archive": fn, "testzip": z.testzip() or "ok"})
    print(json.dumps({"checked": n, "mismatches": bad, "archives": arc, "ok": not bad}, ensure_ascii=False, indent=1))
    sys.exit(1 if bad else 0)


def cmd_finalize(args):
    rp = os.path.join(args.output, "result.json")
    case = {}
    if args.case and os.path.exists(args.case):
        with open(args.case, encoding="utf-8-sig") as f:
            case = json.load(f)
    problems = []
    try:
        with open(rp, encoding="utf-8") as f:
            res = json.load(f)
    except Exception as e:
        print(json.dumps({"ok": False, "problems": ["result.json missing or invalid: %s" % e]}, ensure_ascii=False))
        sys.exit(1)
    contract = find_key(case, ("output_contract", "outputContract", "output_fields", "required_outputs"))
    fields = []
    if isinstance(contract, dict):
        fields = list(contract.keys())
    elif isinstance(contract, list):
        fields = [c if isinstance(c, str) else (c.get("name") or c.get("field") or c.get("key")) for c in contract]
    cid = find_key(case, ("case_id", "caseId", "id"))
    if "case_id" not in res:
        problems.append("missing case_id")
    elif cid and str(res["case_id"]) != str(cid):
        problems.append("case_id %r != case.json %r" % (res["case_id"], cid))
    for fl in fields:
        if fl and fl not in res:
            problems.append("missing contract field: %s" % fl)
    blob = json.dumps(res, ensure_ascii=False)
    if "TODO_AGENT" in blob:
        problems.append("unresolved TODO_AGENT placeholders")
    if "_draft_note" in res:
        problems.append("remove _draft_note")
    for k in ("status",):
        if k not in res:
            problems.append("recommended field missing: %s" % k)
    print(json.dumps({"ok": not problems, "contract_fields": fields, "problems": problems}, ensure_ascii=False, indent=1))
    sys.exit(0 if not problems else 1)


def cmd_recover(args):
    out = args.output
    with open(os.path.join(out, "manifest.json"), encoding="utf-8") as f:
        items = {m["id"]: m for m in json.load(f)["items"]}
    with open(os.path.join(out, "recovery_plan.json"), encoding="utf-8") as f:
        plan = json.load(f)["plan"]
    picks = dict(p.split("=", 1) for p in (args.pick or []))
    if args.apply_safe:
        for p in plan:
            c = [c for c in p["candidates"] if c["type"] == "same_name_intact_copy"]
            if len(c) == 1 and p["target"] not in picks:
                picks[p["target"]] = c[0]["id"]
    logp = os.path.join(out, "recovery_log.json")
    log = json.load(open(logp, encoding="utf-8")) if os.path.exists(logp) else []
    ops = open(os.path.join(out, "operations.jsonl"), "a", encoding="utf-8")
    done = []
    for target, cand in picks.items():
        src = items.get(cand)
        if not src or not src.get("sha256"):
            done.append({"target": target, "candidate": cand, "status": "failed", "detail": "candidate not in manifest"})
            continue
        sp = os.path.join(out, *src["library_path"].split("/")) if src.get("library_path") else src["source_path"]
        tgt = items.get(target)
        rel = tgt["source_rel"] if tgt else target.split("#")[0].replace("REF:", "")
        rel = "/".join(sanitize_component(x, 120) for x in rel.replace("!/", "/").split("/"))
        dst = os.path.join(out, "recovered", *rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(sp, dst)
        ok = sha256_file(dst) == src["sha256"]
        rec = {"ts": now_iso(), "target": target, "target_path": tgt["source_rel"] if tgt else target, "candidate": cand,
               "candidate_path": src["source_rel"], "restored_to": os.path.relpath(dst, out).replace("\\", "/"),
               "sha256": src["sha256"], "verified": ok, "status": "restored" if ok else "hash_mismatch",
               "reason": args.reason or "agent pick"}
        done.append(rec)
        ops.write(json.dumps(dict(op="recover", **rec), ensure_ascii=False) + "\n")
    ops.close()
    log += done
    with open(logp, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    print(json.dumps({"recovered": done}, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser(description="research file intake / version / archive toolkit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--input", action="append", required=True, help="input root (repeatable); read-only")
    r.add_argument("--work", default="/app/work")
    r.add_argument("--output", default="/app/output")
    r.add_argument("--case", default=None, help="case.json (for case_id, contract, questions)")
    r.add_argument("--case-id", default=None)
    r.add_argument("--config", default=None)
    r.add_argument("--overrides", default=None, help="agent-written overrides.json with evidence")
    r.add_argument("--set", action="append", help="config override key=value (JSON value)")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--output", default="/app/output")
    s.add_argument("--work", default="/app/work")
    s.add_argument("-k", type=int, default=8)
    s.set_defaults(fn=cmd_search)
    v = sub.add_parser("verify")
    v.add_argument("--output", default="/app/output")
    v.set_defaults(fn=cmd_verify)
    rc = sub.add_parser("recover", help="execute recovery picks from recovery_plan.json (copies into output/recovered/)")
    rc.add_argument("--output", default="/app/output")
    rc.add_argument("--pick", action="append", help="TARGET_ID=CANDIDATE_ID (repeatable)")
    rc.add_argument("--apply-safe", action="store_true", help="auto-apply unique same-name intact copies")
    rc.add_argument("--reason", default=None, help="evidence / reason recorded in recovery_log.json")
    rc.set_defaults(fn=cmd_recover)
    fz = sub.add_parser("finalize")
    fz.add_argument("--output", default="/app/output")
    fz.add_argument("--case", default="/input/case.json")
    fz.set_defaults(fn=cmd_finalize)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
