"""Provenance and integrity of the vendored Open SEO Crawler modules.

Verifies: the exact upstream commit SHA and the MIT licence are documented, vendored files are byte-identical
to what was reviewed (SHA-256), the vendored code contains no network/exec capability (AST scan), and the
upstream test-suites still pass against the vendored copies.
"""
import ast
import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

VENDOR = Path(__file__).resolve().parent.parent / "argos" / "vendor" / "open_seo_crawler"
UPSTREAM_SHA = "73bf41a1d8e1f7d5cdd217dfe53b40de3066263b"
MODULES = ("page_checks.py", "crawl_throttle.py")


def upstream_md() -> str:
    return (VENDOR / "UPSTREAM.md").read_text()


def test_commit_sha_and_repo_documented():
    md = upstream_md()
    assert UPSTREAM_SHA in md
    assert re.fullmatch(r"[0-9a-f]{40}", UPSTREAM_SHA)
    assert "https://github.com/puneetindersingh/open-seo-crawler" in md
    assert "MIT" in md


def test_mit_license_file_is_present_and_intact():
    text = (VENDOR / "LICENSE").read_text()
    assert text.lstrip().startswith("MIT License")
    assert "Puneet Inder Singh" in text
    assert "Permission is hereby granted, free of charge" in text
    assert "THE SOFTWARE IS PROVIDED \"AS IS\"" in text


def test_license_is_referenced_from_top_level_docs():
    root = VENDOR.parent.parent.parent
    notice = (root / "docs" / "OPEN_SEO_CRAWLER_EVALUATION.md").read_text()
    assert UPSTREAM_SHA in notice and "MIT" in notice


def documented_hashes() -> dict[str, str]:
    block = re.search(r"```\n(.*?)```", upstream_md(), re.S).group(1)
    out = {}
    for line in block.strip().splitlines():
        h, name = line.split()
        out[name] = h
    return out


@pytest.mark.parametrize("name,expected", sorted(documented_hashes().items()))
def test_vendored_files_match_documented_sha256(name, expected):
    actual = hashlib.sha256((VENDOR / name).read_bytes()).hexdigest()
    assert actual == expected, f"{name} was modified; vendored files must stay verbatim (wrap them in argos/engines instead)"


def test_all_vendored_files_are_covered_by_the_hash_table():
    listed = set(documented_hashes())
    actual = {str(p.relative_to(VENDOR)) for p in VENDOR.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts and p.name not in ("UPSTREAM.md", "__init__.py")}
    assert actual == listed


FORBIDDEN_IMPORTS = {"socket", "ssl", "http", "urllib.request", "urllib.error", "urllib2", "requests", "httpx", "subprocess", "os", "shutil", "ctypes", "pickle",
                     "importlib", "multiprocessing", "asyncio", "ftplib", "smtplib", "telnetlib"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__", "open", "input"}


@pytest.mark.parametrize("module", MODULES)
def test_vendored_code_has_no_network_process_or_dynamic_exec(module):
    tree = ast.parse((VENDOR / module).read_text())
    def forbidden(mod: str) -> bool:
        parts = mod.split(".")
        return any(".".join(parts[:i]) in FORBIDDEN_IMPORTS for i in range(1, len(parts) + 1))

    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bad += [a.name for a in node.names if forbidden(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if forbidden(node.module) or (node.module == "urllib" and any(a.name in ("request", "error") for a in node.names)):
                bad.append(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
            bad.append(node.func.id + "()")
    assert not bad, f"{module} uses forbidden capabilities: {bad}"


@pytest.mark.parametrize("test_file,expected_checks", [("test_page_checks.py", 188), ("test_crawl_throttle.py", 41)])
def test_upstream_test_suites_pass_against_vendored_copies(tmp_path, test_file, expected_checks):
    """The upstream tests are plain scripts that import their modules from the same folder (flat upstream layout)."""
    for m in MODULES:
        shutil.copy(VENDOR / m, tmp_path / m)
    shutil.copy(VENDOR / "tests" / test_file, tmp_path / test_file)
    r = subprocess.run([sys.executable, "-I", str(tmp_path / test_file)], capture_output=True, text=True, cwd=tmp_path, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout
    m = re.search(r"(\d+)/(\d+) \w+ checks passed", r.stdout)
    assert m, r.stdout
    assert int(m.group(1)) == int(m.group(2)) == expected_checks, r.stdout


def test_argos_wrapper_uses_the_vendored_module_not_a_copy():
    from argos.engines import page_parser
    from argos.vendor.open_seo_crawler import page_checks
    assert page_parser.pc is page_checks
