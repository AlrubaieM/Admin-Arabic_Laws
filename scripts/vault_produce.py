"""One command from the input PDFs to the published, checked vault (revision 07/12/2026 (2)).

    pipeline.py all [--volume <id> | --all] [--accept-wording] [--skip-ocr]

Steps, stopping at the first failure:
  1. preflight: the configured input files exist with their SHA-256; the installed packages equal the pins of
     pyproject.toml; the second reader is Poppler pdftotext (xpdf is refused); Tesseract, when present, has Arabic data;
  2. build (the wording lock of revision 07/12/2026 (1) applies);
  3. ocr-confirm for every volume whose OCR record is missing or not tied to the published quoted text (when Tesseract
     is present and --skip-ocr is not given), then build again;
  4. verify and cross-check (a missing second reader fails);
  5. pipeline.py final-report: one report per volume and a collection summary under work/reports/.
The producer writes Saudi-Principles/ only through pipeline build.
"""

from __future__ import annotations

import importlib.metadata as md
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pipeline
import vault_emit as em
import vault_verify as vv


def _run_tool(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=60)
    except OSError as exc:
        return f"(could not run: {exc})"
    return (out.stdout or "") + (out.stderr or "")


def pinned_packages(root: Path) -> dict[str, str]:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    pins = {}
    for dep in data.get("project", {}).get("dependencies", []):
        m = re.fullmatch(r"\s*([A-Za-z0-9_.-]+)\s*==\s*([^\s;]+)\s*", dep)
        if m:
            pins[m.group(1)] = m.group(2)
    return pins


def tool_facts() -> dict:
    """Identity and versions of the second reader and the OCR engine."""
    facts: dict = {"python": sys.version.split()[0]}
    pdftotext = vv._pdftotext_path()
    if pdftotext:
        text = _run_tool([pdftotext, "-v"])
        facts["pdftotext"] = {"path": pdftotext, "version": (text.strip().splitlines() or [""])[0], "poppler": "Poppler" in text}
    tesseract = vv._tesseract_path()
    if tesseract:
        version = (_run_tool([tesseract, "--version"]).strip().splitlines() or [""])[0]
        langs = [l.strip().replace("\\", "/").split("/")[-1] for l in _run_tool([tesseract, "--list-langs"]).splitlines()[1:]]
        facts["tesseract"] = {"path": tesseract, "version": version, "arabic": "ara" in langs}
    return facts


def preflight(project, volume_ids: list[str]) -> tuple[list[str], dict]:
    """Problems that stop the producer, and the facts recorded in the final report."""
    problems: list[str] = []
    facts = tool_facts()
    packages = {}
    for name, pin in pinned_packages(project.root).items():
        try:
            installed = md.version(name)
        except md.PackageNotFoundError:
            installed = None
        packages[name] = installed
        if installed != pin:
            problems.append(f"package {name}: installed {installed or 'none'}, pinned {pin} (pyproject.toml)")
    facts["packages"] = packages
    inputs = []
    for vid in volume_ids:
        for entry in project.load_config(vid).get("source_files") or []:
            path = project.source_path(vid, entry)
            if not path.exists():
                problems.append(f"{vid}: input missing: {path.relative_to(project.root).as_posix()}")
                continue
            digest = pipeline.sha256_file(path)
            inputs.append({"volume_id": vid, "file": path.name, "sha256": digest})
            if entry.get("sha256") and digest != entry["sha256"].lower():
                problems.append(f"{vid}: input {path.name} has SHA-256 {digest[:12]}…, the configuration says {entry['sha256'][:12]}…")
    facts["inputs"] = inputs
    reader = facts.get("pdftotext")
    if not reader:
        problems.append("second reader missing: set PRINCIPLES_VAULT_PDFTOTEXT to Poppler's pdftotext")
    elif not reader["poppler"]:
        problems.append(f"second reader {reader['path']} is not Poppler pdftotext ({reader['version']}); xpdf's pdftotext is refused")
    ocr = facts.get("tesseract")
    if ocr and not ocr["arabic"]:
        problems.append(f"Tesseract {ocr['path']} has no Arabic data (ara)")
    return problems, facts


def ocr_state(project, vid: str) -> str:
    """current | missing | untied (record made before quoted-text digests) | stale (text changed since)."""
    path = project.work / "review" / f"ocr-{vid}.yaml"
    if not path.exists():
        return "missing"
    recorded = em.load_yaml(path.read_text(encoding="utf-8")).get("quoted_text_sha256")
    if recorded is None:
        return "untied"
    published = project.vault / vid
    current = pipeline.digests_sha256(pipeline.quoted_text_digests(vid, vv.published_files(published))) if published.exists() else None
    return "current" if recorded == current else "stale"


def _latest(project, vid: str, kind: str) -> Path | None:
    reports = project.work / "reports"
    exact = reports / f"{vid}-{kind}.md"
    if exact.exists():
        return exact
    runs = [(int(m.group(1)), p) for p in reports.glob(f"{vid}-{kind}-r*.md") if (m := re.search(r"-r(\d+)\.md$", p.name))]
    return max(runs)[1] if runs else None


def _result(path: Path | None) -> str:
    if path is None:
        return "no report"
    m = re.search(r"^RESULT: (.+)$", path.read_text(encoding="utf-8"), re.M)
    return m.group(1).strip() if m else "no RESULT line"


def cmd_final_report(project, volume_ids: list[str], facts: dict | None = None) -> int:
    """Compile, without re-deriving anything, the latest build, verify and cross-check reports, the OCR record, the
    wording lock, the review and anomaly files and the tool and package versions (task 2)."""
    facts = facts if facts is not None else preflight(project, volume_ids)[1]
    rows = []
    for vid in volume_ids:
        build, verify, cross = _latest(project, vid, "build"), _latest(project, vid, "verify"), _latest(project, vid, "crosscheck")
        lock = project.root.joinpath(*pipeline.WORDING_DIR, f"{vid}.yaml")
        locked = len((em.load_yaml(lock.read_text(encoding="utf-8")) or {}).get("principles") or {}) if lock.exists() else 0
        review_path, anomaly_path = project.work / "review" / f"{vid}.yaml", project.work / "anomalies" / f"{vid}.yaml"
        review = (em.load_yaml(review_path.read_text(encoding="utf-8")) or {}).get("items") or [] if review_path.exists() else []
        anomalies = (em.load_yaml(anomaly_path.read_text(encoding="utf-8")) or {}).get("items") or [] if anomaly_path.exists() else []
        ocr_path = project.work / "review" / f"ocr-{vid}.yaml"
        ocr = em.load_yaml(ocr_path.read_text(encoding="utf-8")) if ocr_path.exists() else {}
        published = project.vault / vid / "Principles"
        files = len(list(published.glob("*.md"))) if published.exists() else 0
        row = {"vid": vid, "files": files, "locked": locked, "build": build.name if build else "none", "verify": _result(verify),
               "crosscheck": _result(cross), "ocr": ocr_state(project, vid), "review_open": sum(1 for i in review if i.get("status") == "open"),
               "anomalies": len(anomalies)}
        rows.append(row)
        lines = [f"# Final report — {vid}", "",
                 f"- principle and decision files published: {files}; quoted texts locked: {locked}",
                 f"- latest build report: {row['build']}",
                 f"- verify: {row['verify']}; cross-check (second reader): {row['crosscheck']}",
                 f"- OCR record: {row['ocr']} (confirmed {ocr.get('confirmed')}, disagreeing {ocr.get('disagreeing')}, "
                 f"kept automatically {ocr.get('auto_kept')}, unacknowledged {ocr.get('unacknowledged')})",
                 f"- review items open: {row['review_open']} of {len(review)}; anomalies recorded: {len(anomalies)}",
                 "- inputs: " + "; ".join(f"{i['file']} ({i['sha256'][:12]}…)" for i in facts.get("inputs", []) if i["volume_id"] == vid),
                 *_tool_lines(facts), ""]
        pipeline.write_text(project.work / "reports" / f"{vid}-final-report.md", "\n".join(lines))
    table = ["# Final report — collection", "", "| Volume | Files | Locked | Verify | Cross-check | OCR record | Open review items | Anomalies |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    table += [f"| {r['vid']} | {r['files']} | {r['locked']} | {r['verify']} | {r['crosscheck']} | {r['ocr']} | {r['review_open']} | {r['anomalies']} |" for r in rows]
    table += ["", *_tool_lines(facts), ""]
    pipeline.write_text(project.work / "reports" / "final-report.md", "\n".join(table))
    print("\n".join(table))
    ok = all(r["verify"] == "PASS" and r["crosscheck"] == "PASS" for r in rows)
    return 0 if ok else 1


def _tool_lines(facts: dict) -> list[str]:
    reader, ocr = facts.get("pdftotext") or {}, facts.get("tesseract") or {}
    return [f"- Python {facts.get('python')}; packages: " + ", ".join(f"{k} {v}" for k, v in sorted((facts.get("packages") or {}).items())),
            f"- second reader: {reader.get('version', 'not found')}; OCR: {ocr.get('version', 'not found')}"
            + (" (Arabic data present)" if ocr.get("arabic") else "")]


def cmd_all(project, volume_ids: list[str], accept_wording: bool = False, skip_ocr: bool = False) -> int:
    problems, facts = preflight(project, volume_ids)
    print("== preflight: " + ("ok" if not problems else "FAILED"))
    for line in _tool_lines(facts):
        print(line)
    if problems:
        for p in problems:
            print(f"- {p}")
        return 1
    print("== build", flush=True)
    pipeline.cmd_build(project, volume_ids, accept_wording=accept_wording)
    stale = [vid for vid in volume_ids if ocr_state(project, vid) != "current"]
    if stale and not skip_ocr and facts.get("tesseract"):
        print(f"== ocr-confirm ({', '.join(stale)})", flush=True)
        vv.cmd_ocr_confirm(project, stale, pipeline.build_volume_files)
        print("== build (after OCR confirmation)", flush=True)
        pipeline.cmd_build(project, volume_ids)
    elif stale:
        print(f"== ocr-confirm skipped ({'--skip-ocr' if skip_ocr else 'Tesseract not found'}); not current: {', '.join(stale)}")
    print("== verify", flush=True)
    rc = vv.cmd_verify(project, volume_ids, pipeline.build_volume_files)
    print("== crosscheck", flush=True)
    rc |= vv.cmd_crosscheck(project, volume_ids)
    print("== final-report", flush=True)
    rc |= cmd_final_report(project, volume_ids, facts)
    print("== vault produced and checked" if rc == 0 else "== FAILED: see the reports in work/reports/")
    return rc
