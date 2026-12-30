#!/usr/bin/env python3
"""
lg_coder.py – coding agent v LangGraph (planner → agent ⇄ tools → verify).

Výchozí model je DeepSeek (https://api.deepseek.com); funguje i s jiným OpenAI-kompatibilním API
(llama.cpp / ik_llama.cpp llama-server, vLLM, OpenAI…).

Instalace:
    pip install -U langgraph langchain-openai
    pip install -U langgraph-checkpoint-sqlite      # volitelné: ukládání sezení na disk

Spuštění:
    python lg_coder.py --workdir ~/projekty/neco
    python lg_coder.py --workdir . --verify "python -m pytest -x -q"
    LLM_BASE_URL=https://ai.kalensky.org/v1 LLM_MODEL=gpt-oss-20b-abliterated python lg_coder.py
    LLM_MODEL=deepseek-v4-pro python lg_coder.py       # výchozí je deepseek-flash
    (API klíč: pro DeepSeek DEEPSEEK_API_KEY, pro jiný server LLM_API_KEY nebo AI_API_KEY;
     .env se načte automaticky
     z --workdir, aktuálního adresáře nebo nadřazených adresářů skriptu)

Příkazy v CLI:
    /plan    zobrazí aktuální plán         /undo   vrátí změny souborů z posledního úkolu
    /new     nové sezení (čistý kontext)   /yolo   přepne automatické schvalování příkazů
    /exit    konec

Pozn.: llama-server spouštěj s --jinja, jinak model nevrací tool_calls.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import textwrap
import time
import sys
import threading
import uuid
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from typing_extensions import TypedDict
from langchain_core.messages import (AIMessage, AnyMessage, HumanMessage, SystemMessage,
                                     ToolMessage)
from langchain_core.tools import InjectedToolCallId, tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import InjectedState, ToolNode
from langgraph.types import Command, interrupt

# ══════════════════════════ Konfigurace ══════════════════════════
class Cfg:
    workdir: Path = Path.cwd()
    max_steps: int = 60            # max. volání modelu na jeden úkol
    max_verify: int = 3            # kolikrát smí agent opravovat po neúspěšném ověření
    max_output: int = 10_000       # ořez výstupu nástroje (znaky)
    history_chars: int = 40_000    # rozpočet znaků pro celé výstupy nástrojů v historii
    max_readonly_streak: int = 10  # po kolika odpovědích jen se čtením agenta popohnat k úpravám
    dedup_min_chars: int = 1_500   # opakovaný výstup menší než toto se prostě vrátí znovu
    reasoning: str | None = None   # low | medium | high | max (None = výchozí serveru)
    keep_reasoning: int = 6        # u kolika posledních tahů s nástroji vracet modelu jeho úvahu
    repo_map_chars: int = 9_000
    verify_cmd: str | None = None  # None = autodetekce
    use_planner: bool = True
    shell_timeout: int = 180
    allow_shell: bool = True       # False = model nástroj run_shell vůbec nedostane
    review: bool = False           # po úspěšném ověření nechat model zkontrolovat diff proti zadání
    strong: bool = False           # silný model s velkým kontextem a cache prefixu (viz use_strong_profile)

CFG = Cfg()


def use_strong_profile():
    """DeepSeek: 1M kontext a vstup z cache je řádově levnější než mimo ni. Cache platí jen pro
    nezměněný začátek konverzace, proto se systémový prompt ani historie během sezení nepřepisují."""
    CFG.strong = True
    CFG.max_output = 30_000
    CFG.history_chars = 400_000    # teprve nad tímto se starší výstupy začnou krátit
    CFG.max_readonly_streak = 25


SKIP_DIRS = {".git", "venv", ".venv", "env", "node_modules", "__pycache__", ".mypy_cache",
             ".pytest_cache", "htmlcov", "dist", "build", ".lg_coder", ".idea", ".vscode"}
TEXT_EXT = {".py", ".c", ".cpp", ".h", ".hpp", ".cs", ".js", ".ts", ".tsx", ".jsx", ".html",
            ".css", ".json", ".toml", ".yaml", ".yml", ".md", ".txt", ".sh", ".sql", ".ini",
            ".cfg", ".rs", ".go", ".java", ".kt", ".php", ".rb", ".xml", ".cmake", ""}

# Zálohy souborů pro /undo: zásobník úkolů, každý {cesta: původní obsah | None}
BACKUPS: list[dict[str, str | None]] = []
# ToolNode spouští nástroje z jedné odpovědi souběžně; bez zámku by se úpravy téhož souboru přepsaly
WRITE_LOCK = threading.Lock()
# Spotřeba tokenů od posledního vypsání
USAGE = {"calls": 0, "input": 0, "cached": 0, "output": 0}


# ══════════════════════════ Pomocné funkce ══════════════════════════
def safe_path(path: str) -> Path:
    p = (CFG.workdir / path).resolve()
    root = CFG.workdir.resolve()
    if p != root and root not in p.parents:
        raise ValueError(f"Cesta mimo pracovní adresář: {path}")
    return p


def rel(p: Path) -> str:
    return str(p.relative_to(CFG.workdir.resolve()))


def clip(text: str, limit: int | None = None) -> str:
    limit = limit or CFG.max_output
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n… [oříznuto {len(text) - limit} znaků] …\n{text[-half:]}"


def _git_files(root: Path) -> list[Path]:
    """Sledované i nové soubory pod root podle .gitignore; prázdné, když root není v gitu
    nebo je celý ignorovaný."""
    try:
        r = subprocess.run(["git", "ls-files", "-z", "-co", "--exclude-standard"], cwd=root,
                           capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode:
        return []
    return [root / f for f in sorted(set(r.stdout.decode("utf-8", errors="surrogateescape").split("\0"))) if f]


def iter_files(root: Path):
    if root.is_file():
        yield root
        return
    if any(part in SKIP_DIRS for part in root.relative_to(CFG.workdir.resolve()).parts):
        return
    if files := _git_files(root):
        for p in files:
            if not any(part in SKIP_DIRS for part in p.relative_to(root).parts) and p.is_file():
                yield p
        return
    for d, dirs, files in os.walk(root):     # do SKIP_DIRS vůbec nevstupovat (.venv má tisíce souborů)
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for name in sorted(files):
            p = Path(d) / name
            if name not in SKIP_DIRS and p.is_file():
                yield p


def backup(p: Path):
    if not BACKUPS:
        BACKUPS.append({})
    key = str(p)
    if key not in BACKUPS[-1]:
        BACKUPS[-1][key] = p.read_bytes().decode("utf-8", errors="surrogateescape") if p.exists() else None


def _py_symbols(p: Path) -> str:
    try:
        tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return "(SyntaxError!)"
    names = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(f"{n.name}()")
        elif isinstance(n, ast.ClassDef):
            meths = [m.name for m in n.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
            names.append(f"class {n.name}[{', '.join(meths[:8])}]")
    return "; ".join(names)


def repo_map() -> str:
    """Seznam souborů projektu + u .py souborů třídy/funkce. Malým modelům hodně pomáhá.
    Cesty mají přednost před symboly; src/ před tests/ před ostatním; skryté adresáře se vynechají
    (jinak mapu zaplní např. .CoderDefinitions a skutečný kód projektu se do ní nevejde)."""
    root = CFG.workdir.resolve()
    files = [p for p in iter_files(root) if p.suffix in TEXT_EXT and p.stat().st_size <= 400_000
             and not any(part.startswith(".") for part in p.relative_to(root).parts[:-1])]

    def prio(p: Path) -> int:
        r = rel(p)
        return 0 if r.startswith("src/") else 1 if r.startswith(("tests/", "test/")) else 2

    files.sort(key=lambda p: (prio(p), rel(p)))
    budget, used, skipped, lines = CFG.repo_map_chars, 0, 0, {}
    for p in files:                                   # 1) cesty
        r = rel(p)
        if used + len(r) + 1 > budget:
            skipped += 1
            continue
        lines[p] = r
        used += len(r) + 1
    for p in list(lines):                             # 2) symboly do zbytku rozpočtu
        if p.suffix == ".py" and prio(p) < 2 and (sym := _py_symbols(p)):
            add = "  →  " + (sym if len(sym) <= 200 else sym[:200] + "…")
            if used + len(add) <= budget:
                lines[p] += add
                used += len(add)
    out = list(lines.values())
    if skipped:
        out.append(f"… (+{skipped} dalších souborů – použij list_files)")
    return "\n".join(out) or "(prázdný adresář)"


def clip_verify(text: str, limit: int) -> str:
    """Jako clip, ale řádky pytestu s chybou ("E   …") z oříznutého prostředku zachová."""
    short = clip(text, limit)
    lost = [l for l in text.splitlines() if re.match(r"E\s", l) and l not in short]
    return short + ("\n\nChybové řádky z oříznuté části:\n" + clip("\n".join(lost), 3000) if lost else "")


def detect_verify(changed: list[str]) -> str | None:
    if CFG.verify_cmd:
        return CFG.verify_cmd
    root = CFG.workdir
    has_tests = (root / "tests").is_dir() or any(root.glob("test_*.py")) or any(root.glob("*_test.py"))
    if has_tests and shutil.which("pytest") or has_tests and _has_module("pytest"):
        return f"{sys.executable} -m pytest -x -q"
    py = [f for f in changed if f.endswith(".py") and (root / f).exists()]
    if py:
        return f"{sys.executable} -m py_compile " + " ".join(json.dumps(f) for f in py)
    return None


def _has_module(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


# ══════════════════════════ State ══════════════════════════
def merge_files(a: list[str] | None, b: list[str] | None) -> list[str]:
    if b is None:                      # None = reset (začátek nového úkolu)
        return []
    return sorted(set(a or []) | set(b))


def last_wins(a, b):
    return b


def plan_reducer(a: list | None, b: list | dict) -> list:
    """list = nový plán; dict {index: změny} = záplata (bezpečné i pro paralelní complete_step)."""
    if isinstance(b, dict):
        plan = [dict(s) for s in a or []]
        for i, patch in b.items():
            plan[int(i)].update(patch)
        return plan
    return b


class Step(TypedDict):
    text: str
    status: str   # todo | done | skipped
    note: str


class State(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    task: str
    plan: Annotated[list[Step], plan_reducer]
    changed_files: Annotated[list[str], merge_files]
    steps: int
    verify_attempts: int
    approved: Annotated[list[str], last_wins]   # tool_call_id schválených příkazů
    auto_approve: bool
    plan_nudged: bool
    reviewed: bool
    repo_map: str          # snímek ze začátku sezení (jen CFG.strong)


# ══════════════════════════ Nástroje ══════════════════════════
READ_ONLY = {"read_file", "search_code", "list_files"}
MUTATING = {"edit_file", "write_file", "run_shell"}
DEDUP_PREFIX = "[DUPLICITA]"


def _sig(tc: dict) -> str:
    return f"{tc['name']}:{json.dumps(tc['args'], sort_keys=True)}"


def _tool_calls(msgs: list[AnyMessage]) -> list[dict]:
    return [tc for m in msgs if isinstance(m, AIMessage) for tc in (m.tool_calls or [])]


def already_seen(state: dict, tool_call_id: str) -> str | None:
    """Stejné čtecí volání, jehož celý výstup model pořád vidí a od kterého se nic neměnilo
    → vrátí krátkou zprávu místo opakovaného výstupu (šetří kontext i kroky)."""
    msgs = state.get("messages") or []
    calls = _tool_calls(msgs)
    idx = next((i for i, tc in enumerate(calls) if tc["id"] == tool_call_id), None)
    if idx is None:
        return None
    sig, visible = _sig(calls[idx]), full_tool_ids(msgs)
    sizes = {m.tool_call_id: len(str(m.content)) for m in msgs if isinstance(m, ToolMessage)}
    for tc in reversed(calls[:idx]):
        if tc["name"] in MUTATING:
            return None
        if (_sig(tc) == sig and tc["id"] in visible
                and sizes.get(tc["id"], 0) >= CFG.dedup_min_chars):
            return (f"{DEDUP_PREFIX} Tento výstup už máš výše (stejné volání, soubory se od té doby "
                    "nezměnily). Neopakuj ho – použij, co už víš, a pokračuj dalším krokem "
                    "(nejspíš úpravou přes edit_file).")
    return None


@tool
def list_files(tool_call_id: Annotated[str, InjectedToolCallId],
               state: Annotated[dict, InjectedState], path: str = ".") -> str:
    """Rekurzivně vypíše soubory v adresáři (ignoruje .git, venv, node_modules…)."""
    if dup := already_seen(state, tool_call_id):
        return dup
    return clip("\n".join(rel(p) for p in iter_files(safe_path(path))) or "(prázdné)")


@tool
def search_code(pattern: str, tool_call_id: Annotated[str, InjectedToolCallId],
                state: Annotated[dict, InjectedState], path: str = ".", file_glob: str = "*") -> str:
    """Hledá regulární výraz v souborech (jako grep -n). Vrací 'soubor:řádek: text'.
    path může být adresář i jeden soubor.
    Použij k nalezení, kde je funkce/proměnná definována nebo používána."""
    if dup := already_seen(state, tool_call_id):
        return dup
    literal = re.escape(pattern)
    try:
        rx, note = re.compile(pattern), ""
    except re.error:                     # malé modely hledají kód se závorkami jako regex
        rx, note = re.compile(literal), "(neplatný regex – hledáno doslova)\n"
    hits = _grep(rx, path, file_glob)
    if not hits and not note and literal != pattern:   # např. "f(x)" je platný regex, ale míněn doslova
        hits, note = _grep(re.compile(literal), path, file_glob), "(hledáno doslova)\n"
    if len(hits) > 200:
        return note + "\n".join(hits[:200]) + "\n… (víc než 200 výsledků, zpřesni dotaz)"
    return (note + "\n".join(hits)) if hits else "Nic nenalezeno."


def _grep(rx: re.Pattern, path: str, file_glob: str) -> list[str]:
    hits = []
    for p in iter_files(safe_path(path)):
        if not p.match(file_glob) or p.suffix not in TEXT_EXT:
            continue
        try:
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel(p)}:{i}: {line.strip()[:200]}")
                    if len(hits) > 200:
                        return hits
        except OSError:
            pass
    return hits


@tool
def read_file(path: str, tool_call_id: Annotated[str, InjectedToolCallId],
              state: Annotated[dict, InjectedState], start_line: int = 1, end_line: int = 0) -> str:
    """Přečte soubor s čísly řádků. Pro velké soubory zadej rozsah start_line..end_line
    (1-based, end_line=0 = do konce). Čísla řádků NEJSOU součástí souboru."""
    if dup := already_seen(state, tool_call_id):
        return dup
    p = safe_path(path)
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    end = min(end_line or len(lines), len(lines))
    out, size, last = [], 0, start_line - 1
    for i in range(start_line, end + 1):   # celé řádky do limitu – nikdy neořezávat uprostřed
        row = f"{i:5}| {lines[i - 1]}"
        if out and size + len(row) + 1 > CFG.max_output:
            break
        out.append(row)
        size += len(row) + 1
        last = i
    head = f"[{path}: řádky {start_line}-{last} z {len(lines)}]\n"
    tail = (f"\n[… pokračování: read_file(path={path!r}, start_line={last + 1})]"
            if last < end else "")
    return head + "\n".join(out) + tail


def _changed(path: str, msg: str, tool_call_id: str) -> Command:
    return Command(update={
        "changed_files": [path],
        "messages": [ToolMessage(msg, tool_call_id=tool_call_id)],
    })


@tool
def write_file(path: str, content: str,
               tool_call_id: Annotated[str, InjectedToolCallId]) -> Command:
    """Vytvoří nový soubor nebo celý přepíše existující. Na úpravy existujícího kódu
    preferuj edit_file."""
    with WRITE_LOCK:
        return _write_file(path, content, tool_call_id)


def _write_file(path: str, content: str, tool_call_id: str) -> Command | str:
    p = safe_path(path)
    before, eol = read_keep_eol(p)
    if p.exists() and (err := syntax_regression(p, before, content.replace("\r\n", "\n"))):
        return err
    backup(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    write_keep_eol(p, content, eol)
    return _changed(path, f"Zapsáno {content.count(chr(10)) + 1} řádků do {path}", tool_call_id)


def syntax_regression(p: Path, before: str, after: str) -> str | None:
    """U .py souborů: pokud byl kód před úpravou platný a po ní ne, vrátí popis chyby
    (úprava se pak nezapíše). Malé modely často v `new` zapomenou uzavírací závorku."""
    if p.suffix != ".py":
        return None
    try:
        compile(before, str(p), "exec", dont_inherit=True)
    except SyntaxError:
        return None                      # už předtím rozbitý – nebráníme opravám
    except ValueError:
        return None
    try:
        compile(after, str(p), "exec", dont_inherit=True)
        return None
    except SyntaxError as e:
        lines = after.splitlines()
        lo, hi = max(1, (e.lineno or 1) - 3), min(len(lines), (e.lineno or 1) + 2)
        ctx = "\n".join(f"{i:>6}| {lines[i - 1]}" for i in range(lo, hi + 1))
        return (f"CHYBA: úprava by rozbila syntaxi Pythonu ({e.msg}, řádek {e.lineno}) – NEZAPSÁNO, "
                f"soubor je beze změny. Nejspíš v `new` chybí závorka/čárka, kterou `old` obsahoval "
                f"(`new` musí obsahovat i všechny řádky z `old`, které mají zůstat). "
                f"Takhle by to vypadalo:\n{ctx}")


def read_keep_eol(p: Path) -> tuple[str, str]:
    """Obsah s normalizovanými konci řádků (\\n) + původní konec řádku souboru."""
    raw = p.read_bytes().decode("utf-8", errors="replace") if p.exists() else ""
    return raw.replace("\r\n", "\n"), ("\r\n" if "\r\n" in raw else "\n")


def write_keep_eol(p: Path, text: str, eol: str = "\n"):
    """Zapíše text s daným koncem řádku (CRLF soubory zůstanou CRLF – žádný diff přes celý soubor)."""
    text = text.replace("\r\n", "\n")
    p.write_bytes((text.replace("\n", "\r\n") if eol == "\r\n" else text).encode("utf-8"))


def _fuzzy_matches(text: str, old: str) -> tuple[list[str], list[str], list[int]]:
    """Řádky souboru, řádky `old` (bez okrajových bílých znaků) a indexy všech shod."""
    flines = text.splitlines(keepends=True)
    olines = [l.strip() for l in old.strip("\n").splitlines()]
    if not olines:
        return flines, olines, []
    return flines, olines, [i for i in range(len(flines) - len(olines) + 1)
                            if all(flines[i + j].strip() == olines[j] for j in range(len(olines)))]


def _fuzzy_replace(text: str, old: str, new: str, i: int, flines: list[str], n_old: int) -> str:
    """Nahradí n_old řádků od indexu i; zachová odsazení prvního řádku originálu,
    pokud model poslal new bez odsazení (malé modely často pokazí odsazení)."""
    orig_indent = re.match(r"[ \t]*", flines[i]).group(0)
    new_lines = textwrap.dedent(new.strip("\n")).splitlines()
    new_lines = [orig_indent + l if l.strip() else "" for l in new_lines]
    repl = "\n".join(new_lines) + ("\n" if new_lines else "")
    return "".join(flines[:i]) + repl + "".join(flines[i + n_old:])


def _reindent_replace(text: str, old: str, new: str) -> str | None:
    """Záchrana pro úpravu, která rozbila syntaxi kvůli odsazení: nahradí celé řádky shodné
    s `old` (bez ohledu na odsazení) a řádkům z `new` s menším odsazením, než má cílové místo,
    dá odsazení cílového místa. Vrací None, když `old` neodpovídá jednoznačně celým řádkům."""
    flines, olines, matches = _fuzzy_matches(text, old)
    if len(matches) != 1:
        return None
    i = matches[0]
    base = re.match(r"[ \t]*", flines[i]).group(0)
    out = []
    for l in new.strip("\n").splitlines():
        ind = re.match(r"[ \t]*", l).group(0)
        out.append("" if not l.strip() else (base + l.lstrip() if len(ind) < len(base) else l))
    repl = "\n".join(out) + ("\n" if out else "")
    return "".join(flines[:i]) + repl + "".join(flines[i + len(olines):])


def _ambiguous(n: int, lines: list[int]) -> str:
    return (f"CHYBA: `old` se v souboru vyskytuje {n}x (řádky {', '.join(map(str, lines))}). "
            "Text je správně, jen není jednoznačný – přidej do `old` i new několik okolních řádků "
            "(např. název třídy nebo sousední pole), aby odpovídal jen jednomu místu.")


LINE_NO = re.compile(r"^ *\d+\| ?")


def strip_line_numbers(text: str) -> str:
    """Odstraní prefixy čísel řádků z read_file ("   49| "), které malé modely kopírují do `old`/`new`.
    Jen když je má aspoň polovina neprázdných řádků – jinak jde o skutečný obsah."""
    lines = text.split("\n")
    filled = [l for l in lines if l.strip()]
    if not filled or sum(bool(LINE_NO.match(l)) for l in filled) * 2 < len(filled):
        return text
    return "\n".join(LINE_NO.sub("", l, count=1) for l in lines)


@tool
def edit_file(path: str, old: str, new: str,
              tool_call_id: Annotated[str, InjectedToolCallId]) -> Command | str:
    """Nahradí text `old` textem `new` v souboru. `old` musí být přesná kopie části souboru
    (BEZ čísel řádků z read_file) a musí být jednoznačný – přidej pár okolních řádků.
    Pro smazání dej new=""."""
    with WRITE_LOCK:
        return _edit_file(path, old, new, tool_call_id)


def _edit_file(path: str, old: str, new: str, tool_call_id: str) -> Command | str:
    p = safe_path(path)
    text, eol = read_keep_eol(p)
    old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
    if (o2 := strip_line_numbers(old)) != old:   # model zkopíroval i čísla řádků
        old, new = o2, strip_line_numbers(new)
    n = text.count(old) if old else 0
    if n > 1:
        starts = [m.start() for m in re.finditer(re.escape(old), text)]
        return _ambiguous(n, [text.count("\n", 0, i) + 1 for i in starts])
    if n == 1:
        result, how = text.replace(old, new, 1), "přesná shoda"
    else:
        flines, olines, matches = _fuzzy_matches(text, old)
        if len(matches) > 1:
            return _ambiguous(len(matches), [i + 1 for i in matches])
        if not matches:
            return ("CHYBA: `old` nenalezen (ani bez ohledu na odsazení). Přečti znovu příslušné "
                    "řádky přes read_file a zkopíruj text přesně (bez čísel řádků).")
        result = _fuzzy_replace(text, old, new, matches[0], flines, len(olines))
        how = "shoda bez ohledu na odsazení"
    if err := syntax_regression(p, text, result):
        fixed = _reindent_replace(text, old, new)
        if fixed is None or syntax_regression(p, text, fixed):
            return err
        result, how = fixed, "opraveno odsazení"
    backup(p)
    write_keep_eol(p, result, eol)
    return _changed(path, f"Upraveno {path} ({how}).", tool_call_id)


@tool
def run_shell(command: str, tool_call_id: Annotated[str, InjectedToolCallId],
              state: Annotated[dict, InjectedState]) -> str:
    """Spustí shellový příkaz v kořeni projektu (testy, python skript, pip, git…).
    Vrací exit code, stdout a stderr. Nespouštěj interaktivní ani nekonečně běžící programy."""
    if not state.get("auto_approve") and tool_call_id not in (state.get("approved") or []):
        return "Uživatel spuštění tohoto příkazu ODMÍTL. Zkus jiný postup nebo se zeptej proč."
    try:
        r = subprocess.run(command, shell=True, cwd=CFG.workdir, capture_output=True,
                           text=True, timeout=CFG.shell_timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"Timeout po {CFG.shell_timeout}s – příkaz nejspíš čeká na vstup nebo běží donekonečna."
    return clip(f"exit={r.returncode}\n--- stdout ---\n{r.stdout}\n--- stderr ---\n{r.stderr}")


@tool
def complete_step(step: int, note: str, tool_call_id: Annotated[str, InjectedToolCallId],
                  state: Annotated[dict, InjectedState], skipped: bool = False) -> Command | str:
    """Označí krok plánu (číslo od 1) jako hotový, nebo přeskočený (skipped=true).
    note = jednou větou co se udělalo. Volej po dokončení každého kroku."""
    plan = state.get("plan") or []
    if not 1 <= step <= len(plan):
        return f"CHYBA: plán má kroky 1–{len(plan)}."
    msg = f"Krok {step} uzavřen ({'přeskočen' if skipped else 'hotovo'})."
    return Command(update={
        "plan": {step - 1: {"status": "skipped" if skipped else "done", "note": note}},
        "messages": [ToolMessage(msg, tool_call_id=tool_call_id)]})


TOOLS = [list_files, search_code, read_file, edit_file, write_file, run_shell, complete_step]


# ══════════════════════════ Prompty ══════════════════════════
PLANNER_PROMPT = """Jsi plánovač programovacího agenta. Dostaneš úkol a mapu repozitáře.
Napiš KRÁTKÝ plán: očíslovaný seznam 1–7 konkrétních kroků, každý na jeden řádek,
ve tvaru "1. ...". Kroky mají jmenovat soubory, kterých se týkají.
Poslední krok má být ověření (spuštění testů/programu), pokud dává smysl.
Plánuj jen to, co úkol skutečně žádá: žádný commit, push, dokumentace, migrace ani
"kontrola schématu", pokud o to úkol výslovně nežádá.
Je-li úkol triviální nebo jen dotaz, napiš jediný krok. Nic jiného nepiš."""

AGENT_PROMPT = """Jsi zkušený programovací agent. Pracuješ v kořeni projektu: {workdir}

Pravidla:
- Než něco změníš, přečti si to (read_file / search_code). Nikdy si nevymýšlej obsah souborů.
- Úpravy dělej přes edit_file s malými, jednoznačnými bloky `old`. write_file jen pro nové soubory
  nebo kompletní přepis malého souboru.
- Drž se stylu a konvencí existujícího kódu. Neměň, co úkol nevyžaduje.
- Nevytvářej soubory, o které úkol nežádá (např. __init__.py, README, konfigurace),
  pokud bez nich kód nefunguje – a pak to ve shrnutí zdůvodni.
- run_shell běží v kořeni projektu: používej RELATIVNÍ cesty (např. `python -m pytest -q`),
  ne absolutní. Když příkaz selže, neopakuj ho beze změny.
- IHNED po dokončení každého kroku plánu zavolej complete_step s jeho číslem
  (klidně ve stejné odpovědi jako poslední úpravu daného kroku).
- Když narazíš na chybu, přečti chybovou hlášku a oprav příčinu, ne symptom.
- Až je vše hotovo, odpověz BEZ volání nástrojů stručným shrnutím: co jsi změnil a proč.
  Ve shrnutí nevypisuj jako „další kroky“ nic, co jsi už udělal.

Aktuální plán:
{plan}"""


# Během sezení se nesmí měnit (cache prefixu) – plán a další proměnlivé věci patří do zpráv.
STRONG_PROMPT = """Jsi zkušený programovací agent. Pracuješ v kořeni projektu: {workdir}

- Než něco změníš, přečti si to. Nezávislá čtení, hledání i úpravy volej najednou v jedné odpovědi.
- Čti jen to, co k úkolu potřebuješ; soubor po vlastní úpravě znovu nečti, nástroj hlásí výsledek.
- Existující soubory upravuj přes edit_file, write_file je pro nové soubory.
- Zadání uživatele má přednost před konvencemi projektu i před vzory v kódu a dokumentaci.
  Když žádá něco „stejné jako X“, převezmi to přesně (nejlépe importem), nic nepřidávej.
- Jinak se drž konvencí okolního kódu. Neměň a nevytvářej nic, co úkol nevyžaduje.
- Existující logiku sdílej (import, dědění), nekopíruj ji.
- Po tvé poslední odpovědi se automaticky spustí ověření (testy) a případnou chybu dostaneš zpět.
  Celou sadu testů proto sám nespouštěj.{shell}
- Oprav příčinu chyby, ne symptom.
- Až je hotovo, odpověz bez volání nástrojů shrnutím v několika větách. Výslovně v něm přiznej
  každou odchylku od zadání a vše, co se nepovedlo.

Mapa repozitáře na začátku sezení:
{repo_map}"""


SHELL_HINT = " run_shell používej, jen když bez něj nejde pokračovat."

REVIEW_PROMPT = """Testy prošly. Teď zkontroluj svou práci proti zadání, testy samy odchylky neodhalí.

Původní zadání:
{task}

Tvoje změny:
{diff}

Projdi zadání požadavek po požadavku a porovnej ho s tím, co kód skutečně dělá. Zaměř se na
oprávnění a role, okrajové případy, věci navíc, které nikdo nechtěl, a zkopírovanou logiku,
kterou šlo sdílet. Odchylky rovnou oprav. Pak odpověz konečným shrnutím celého úkolu; pokud
není co opravit, jen shrnutím."""


def task_diff(changed: list[str]) -> str:
    """Diff aktuálního úkolu proti zálohám pro /undo (po --resume v novém procesu zálohy chybí)."""
    if not BACKUPS or not BACKUPS[-1]:
        return "Změněné soubory (přečti si je): " + ", ".join(changed)
    out = []
    for path, before in BACKUPS[-1].items():
        p = Path(path)
        after = read_keep_eol(p)[0]
        out += difflib.unified_diff((before or "").replace("\r\n", "\n").splitlines(), after.splitlines(),
                                    "a/" + rel(p), "b/" + rel(p), lineterm="")
    return clip("\n".join(out), 80_000)


def render_plan(plan: list[Step] | None) -> str:
    if not plan:
        return "(bez plánu)"
    mark = {"todo": "[ ]", "done": "[x]", "skipped": "[-]"}
    return "\n".join(f"{i}. {mark.get(s['status'], '[ ]')} {s['text']}"
                     + (f"  — {s['note']}" if s.get("note") else "")
                     for i, s in enumerate(plan, 1))


def parse_plan(text: str, task: str) -> list[Step]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    # toleruje markdown před číslem: "**1. Krok**", "### 1. Krok", "> 1) Krok"
    steps = [m.group(1).replace("**", "").strip(" *_") for m in
             re.finditer(r"^[ \t>#*_]*\d+[.)]\**[ \t]+(.+)$", text, re.M)]
    if not steps:   # záloha: odrážky "- ..." / "* ..."
        steps = [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+(.+)$", text, re.M)]
    steps = [s for s in steps if s][:10] or [task]
    return [{"text": s, "status": "todo", "note": ""} for s in steps]


# ══════════════════════════ Správa kontextu ══════════════════════════
def _norm(path: Any) -> str:
    return os.path.normpath(str(path or "."))


def _shown_range(content: str) -> tuple[int, int] | None:
    m = re.match(r"\[.*?: řádky (\d+)-(\d+) z \d+\]", content)
    return (int(m.group(1)), int(m.group(2))) if m else None


def with_reasoning(msgs: list[AnyMessage]) -> list[AnyMessage]:
    """gpt-oss: úvahu (reasoning_content) posledních tahů s nástroji vrátí modelu v `content`.
    Šablona llama-serveru ji vykreslí jako kanál analysis; reasoning_content/thinking zahazuje.
    Bez toho model v každém tahu začíná přemýšlet od nuly a opakuje průzkum."""
    idx = [i for i, m in enumerate(msgs) if isinstance(m, AIMessage) and m.tool_calls
           and not m.content and m.additional_kwargs.get("reasoning_content")]
    keep = set(idx[-CFG.keep_reasoning:]) if CFG.keep_reasoning > 0 else set()
    return [m.model_copy(update={"content": clip(m.additional_kwargs["reasoning_content"], 3000)})
            if i in keep else m for i, m in enumerate(msgs)]


def full_tool_ids(msgs: list[AnyMessage]) -> set[str]:
    """tool_call_id výstupů, které model uvidí celé. Od nejnovějších: přeskočí výstupy nahrazené
    novějším stejným voláním nebo novějším čtením téhož souboru, čtení souborů změněných později
    (zastaralý obsah) a vše nad rozpočet CFG.history_chars."""
    outputs = [m for m in msgs if isinstance(m, ToolMessage)]
    if CFG.strong and sum(len(str(m.content)) for m in outputs) <= CFG.history_chars:
        return {m.tool_call_id for m in outputs}      # historii nepřepisovat kvůli cache
    calls = {tc["id"]: tc for tc in _tool_calls(msgs)}
    keep: set[str] = set()
    budget = CFG.history_chars
    seen_sigs: set[str] = set()
    read_ranges: dict[str, list[tuple[int, int]]] = {}   # novější zobrazené rozsahy řádků
    edited_later: set[str] = set()
    for m in reversed(msgs):
        if not isinstance(m, ToolMessage):
            continue
        tc = calls.get(m.tool_call_id)
        content = str(m.content)
        if tc is None or content.startswith(DEDUP_PREFIX):
            keep.add(m.tool_call_id)
            continue
        name, path = tc["name"], _norm(tc["args"].get("path"))
        if name in ("edit_file", "write_file"):
            edited_later.add(path)
        superseded = name in READ_ONLY and _sig(tc) in seen_sigs
        if name == "read_file" and (rng := _shown_range(content)):
            covered = any(a <= rng[0] and rng[1] <= b for a, b in read_ranges.get(path, []))
            superseded = superseded or covered or path in edited_later
            read_ranges.setdefault(path, []).append(rng)
        if name in READ_ONLY:
            seen_sigs.add(_sig(tc))
        if not superseded and len(content) <= budget:
            keep.add(m.tool_call_id)
            budget -= len(content)
    return keep


def compact_history(msgs: list[AnyMessage]) -> list[AnyMessage]:
    """Výstupy nástrojů mimo full_tool_ids zkrátí. Páry tool_call ↔ ToolMessage zůstávají
    zachované (jinak API vrátí chybu)."""
    keep = full_tool_ids(msgs)
    out = []
    for m in msgs:
        if isinstance(m, ToolMessage) and m.tool_call_id not in keep and len(str(m.content)) > 400:
            m = m.model_copy(update={"content": str(m.content)[:300] +
                                     "\n… [starší výstup zkrácen – soubor mohl být mezitím změněn nebo "
                                     "existuje novější výstup; v případě potřeby přečti znovu]"})
        out.append(m)
    return out


def readonly_streak(msgs: list[AnyMessage]) -> int:
    """Kolik posledních odpovědí modelu volalo jen čtecí nástroje."""
    n = 0
    for m in reversed(msgs):
        if isinstance(m, HumanMessage):
            break
        if isinstance(m, AIMessage) and m.tool_calls:
            if not all(tc["name"] in READ_ONLY for tc in m.tool_calls):
                break
            n += 1
    return n


def loop_warning(msgs: list[AnyMessage]) -> str | None:
    sigs = []
    for m in reversed(msgs):
        if isinstance(m, AIMessage) and m.tool_calls:
            sigs += [f"{tc['name']}:{json.dumps(tc['args'], sort_keys=True)}" for tc in m.tool_calls]
        if len(sigs) >= 16:
            break
    for s in set(sigs):
        if sigs.count(s) >= 3:
            return (f"POZOR: voláš opakovaně stejný nástroj se stejnými argumenty ({s[:120]}). "
                    "Zastav se, shrň co víš a zvol jiný postup.")
    return None


# ══════════════════════════ Graf ══════════════════════════
def build_graph(llm, checkpointer=None):
    tools = [t for t in TOOLS if CFG.allow_shell or t is not run_shell]
    if CFG.strong:
        llm_tools = llm.bind_tools([t for t in tools if CFG.use_planner or t is not complete_step])
    else:
        llm_tools = llm.bind_tools(tools, parallel_tool_calls=False)   # harmony paralelní volání neumí

    def planner(state: State) -> dict:
        reset = {"changed_files": None, "steps": 0, "verify_attempts": 0, "approved": [],
                 "plan_nudged": False, "reviewed": False}
        BACKUPS.append({})
        if CFG.strong:
            reset["repo_map"] = state.get("repo_map") or repo_map()
        if not CFG.use_planner:
            return {**reset, "plan": [{"text": state["task"], "status": "todo", "note": ""}]}
        resp = llm.invoke([
            SystemMessage(PLANNER_PROMPT),
            HumanMessage(f"Úkol:\n{state['task']}\n\nMapa repozitáře:\n{reset.get('repo_map') or repo_map()}"),
        ])
        plan = parse_plan(str(resp.content), state["task"])
        if CFG.strong:
            reset["messages"] = [HumanMessage(
                f"Plán (po dokončení každého kroku zavolej complete_step):\n{render_plan(plan)}")]
        return {**reset, "plan": plan}

    def agent(state: State) -> dict:
        steps = state.get("steps", 0)
        if steps >= CFG.max_steps:
            return {"messages": [AIMessage(f"Zastaveno: dosažen limit {CFG.max_steps} kroků. "
                                           f"Stav plánu:\n{render_plan(state.get('plan'))}")],
                    "steps": steps + 1}
        if CFG.strong:
            sys_msgs = [SystemMessage(STRONG_PROMPT.format(workdir=CFG.workdir,
                                                           shell=SHELL_HINT if CFG.allow_shell else "",
                                                           repo_map=state.get("repo_map") or ""))]
        else:
            sys_msgs = [SystemMessage(AGENT_PROMPT.format(workdir=CFG.workdir,
                                                          plan=render_plan(state.get("plan"))))]
        if steps == 0 and not CFG.strong:   # jedna systémová zpráva – šablona harmony bere jako instrukce jen první
            sys_msgs = [SystemMessage(f"{sys_msgs[0].content}\n\nMapa repozitáře:\n{repo_map()}")]
        history = compact_history(state["messages"])
        if not is_deepseek():      # DeepSeek dostává reasoning_content přímo, viz ReasoningChatOpenAI
            history = with_reasoning(history)
        if w := loop_warning(history):
            history.append(HumanMessage(w))
        if (n := readonly_streak(state["messages"])) >= CFG.max_readonly_streak:
            history.append(HumanMessage(
                f"POZOR: posledních {n} odpovědí jen čteš a hledáš. Informace už máš – teď proveď "
                "úpravu pro aktuální krok plánu přes edit_file (nebo write_file pro nový soubor)."))
        resp = llm_tools.invoke(sys_msgs + history)
        if not resp.tool_calls and not str(resp.content).strip():
            # gpt-oss občas nechá shrnutí jen v kanálu analysis
            rc = resp.additional_kwargs.get("reasoning_content", "")
            resp.content = f"(model neodpověděl textem; jeho poslední úvaha:)\n{rc}" if rc else "(prázdná odpověď modelu)"
        return {"messages": [resp], "steps": steps + 1}

    def approve(state: State) -> dict:
        """Human-in-the-loop: interrupt() pozastaví graf, CLI se zeptá, pak se pokračuje.
        Je to samostatný uzel bez vedlejších efektů, takže opakované spuštění po resume je bezpečné."""
        last = state["messages"][-1]
        cmds = [tc for tc in last.tool_calls if tc["name"] == "run_shell"]
        answer = interrupt({"commands": [tc["args"].get("command", "") for tc in cmds]})
        if answer == "always":
            return {"auto_approve": True}
        return {"approved": [tc["id"] for tc in cmds] if answer == "yes" else []}

    def verify(state: State) -> Command[Literal["agent", "__end__"]]:
        todo = [i for i, s in enumerate(state.get("plan") or [], 1) if s["status"] == "todo"]
        if not state.get("changed_files"):
            if CFG.use_planner and len(state.get("plan") or []) > 1 and todo:
                return Command(goto=END, update={"messages": [AIMessage(
                    f"⚠  Agent nezměnil žádný soubor a kroky plánu {todo} nejsou hotové – "
                    "shrnutí výše nemusí odpovídat skutečnosti.", name="verify")]})
            return Command(goto=END)
        review = None
        if CFG.review and not state.get("reviewed") and state.get("steps", 0) < CFG.max_steps:
            review = Command(goto="agent", update={"reviewed": True, "messages": [HumanMessage(
                REVIEW_PROMPT.format(task=state["task"], diff=task_diff(state["changed_files"])),
                name="review")]})
        cmd = detect_verify(state.get("changed_files") or [])
        if not cmd:
            return review or Command(goto=END)
        try:
            r = subprocess.run(cmd, shell=True, cwd=CFG.workdir, capture_output=True, text=True,
                               timeout=CFG.shell_timeout, stdin=subprocess.DEVNULL)
            ok, out = r.returncode == 0, f"{r.stdout}\n{r.stderr}"
        except subprocess.TimeoutExpired:
            ok, out = False, f"Timeout po {CFG.shell_timeout}s"
        attempts = state.get("verify_attempts", 0)
        if ok and review:
            return review
        if ok:
            return Command(goto=END, update={"messages": [
                AIMessage(f"✅ Ověření prošlo (`{cmd}`)." + (
                    f"\n⚠  Ale kroky plánu {todo} nejsou označené jako hotové – úkol nemusí být kompletní."
                    if CFG.use_planner and todo else ""), name="verify")]})
        if attempts >= CFG.max_verify or state.get("steps", 0) > CFG.max_steps:
            why = (f"po {attempts} opravách" if attempts >= CFG.max_verify
                   else f"a byl dosažen limit {CFG.max_steps} kroků")
            return Command(goto=END, update={"messages": [AIMessage(
                f"❌ Ověření `{cmd}` selhává {why}. Poslední výstup:\n"
                f"{clip_verify(out, 3000)}", name="verify")]})
        return Command(goto="agent", update={
            "verify_attempts": attempts + 1,
            "messages": [HumanMessage(
                f"Automatické ověření `{cmd}` SELHALO (pokus {attempts + 1}/{CFG.max_verify}). "
                f"Oprav to:\n{clip_verify(out, 4000)}")]})

    def plan_check(state: State) -> dict:
        todo = [i for i, s in enumerate(state.get("plan") or [], 1) if s["status"] == "todo"]
        return {"plan_nudged": True, "messages": [HumanMessage(
            f"Kroky plánu {todo} nejsou označené. Pokud jsou hotové, zavolej pro každý "
            "complete_step. Pokud ne, dokonči je, nebo je označ skipped=true s důvodem. "
            "Pak napiš finální shrnutí.")]}

    def after_agent(state: State) -> str:
        last = state["messages"][-1]
        if state.get("steps", 0) > CFG.max_steps:
            return "verify"
        if isinstance(last, AIMessage) and last.tool_calls:
            needs_ok = any(tc["name"] == "run_shell" for tc in last.tool_calls)
            return "approve" if needs_ok and not state.get("auto_approve") else "tools"
        plan = state.get("plan") or []
        if (CFG.use_planner and len(plan) > 1 and not state.get("plan_nudged")
                and any(s["status"] == "todo" for s in plan)):
            return "plan_check"
        return "verify"

    g = StateGraph(State)
    g.add_node("planner", planner)
    g.add_node("agent", agent)
    g.add_node("approve", approve)
    g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    g.add_node("verify", verify)
    g.add_node("plan_check", plan_check)
    g.add_edge(START, "planner")
    g.add_edge("planner", "agent")
    g.add_conditional_edges("agent", after_agent, ["approve", "tools", "verify", "plan_check", END])
    g.add_edge("plan_check", "agent")
    g.add_edge("approve", "tools")
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=checkpointer)


# ══════════════════════════ Model a checkpointer ══════════════════════════
def load_dotenv(*dirs: Path):
    """Načte KEY=VALUE z .env (první nalezený v dirs). Existující proměnné prostředí nepřepisuje."""
    for d in dirs:
        f = d / ".env"
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.removeprefix("export ").split("=", 1)
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            os.environ.setdefault(key, val)
        return f
    return None


DEEPSEEK_URL = "https://api.deepseek.com"


def base_url() -> str:
    return os.getenv("LLM_BASE_URL") or DEEPSEEK_URL


def is_deepseek() -> bool:
    return urlparse(base_url()).hostname == "api.deepseek.com"


class ReasoningChatOpenAI(ChatOpenAI):
    """Uloží reasoning_content (DeepSeek, llama.cpp, vLLM…) do AIMessage.additional_kwargs
    a DeepSeeku ho v dalších požadavcích vrací."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        # DeepSeek s nástroji vyžaduje reasoning_content u všech předchozích odpovědí (jinak 400);
        # ChatOpenAI ho při převodu zpráv zahazuje.
        if is_deepseek() and payload.get("tools"):
            for src, dst in zip(self._convert_input(input_).to_messages(), payload["messages"]):
                if isinstance(src, AIMessage):
                    dst["reasoning_content"] = src.additional_kwargs.get("reasoning_content", "")
        return payload

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        data = response if isinstance(response, dict) else response.model_dump()
        for gen, choice in zip(result.generations, data.get("choices") or []):
            rc = (choice.get("message") or {}).get("reasoning_content")
            if rc:
                gen.message.additional_kwargs["reasoning_content"] = rc
        u = data.get("usage") or {}
        USAGE["calls"] += 1
        USAGE["input"] += u.get("prompt_tokens") or 0
        USAGE["output"] += u.get("completion_tokens") or 0
        USAGE["cached"] += (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        return result


def make_llm():
    if is_deepseek():
        key = os.getenv("DEEPSEEK_API_KEY") or os.getenv("LLM_API_KEY")
        if not key:
            sys.exit("Chybí DEEPSEEK_API_KEY (v .env nebo v prostředí).")
        model = "deepseek-flash"
        extra = {"reasoning_effort": CFG.reasoning} if CFG.reasoning else None
    else:
        key = os.getenv("LLM_API_KEY") or os.getenv("AI_API_KEY") or "none"
        model = "gpt-oss-20b-abliterated"
        # gpt-oss na llama-serveru: úroveň uvažování jde do šablony harmony přes chat_template_kwargs
        extra = {"chat_template_kwargs": {"reasoning_effort": CFG.reasoning}} if CFG.reasoning else None
    return ReasoningChatOpenAI(
        base_url=base_url(),
        api_key=key,
        model=os.getenv("LLM_MODEL") or model,
        temperature=float(os.getenv("LLM_TEMPERATURE", "0.2")),   # DeepSeek při uvažování ignoruje
        extra_body=extra,
        timeout=900,
        max_retries=2,
    )


def make_checkpointer():
    """SQLite na disk (sezení přežije restart), jinak paměť."""
    try:
        import sqlite3
        from langgraph.checkpoint.sqlite import SqliteSaver
        db = CFG.workdir / ".lg_coder" / "sessions.db"
        db.parent.mkdir(exist_ok=True)
        return SqliteSaver(sqlite3.connect(db, check_same_thread=False)), f"SQLite {rel(db)}"
    except ImportError:
        from langgraph.checkpoint.memory import InMemorySaver
        return InMemorySaver(), "paměť (pip install langgraph-checkpoint-sqlite pro trvalé sezení)"


# ══════════════════════════ CLI ══════════════════════════
C = {"dim": "\033[2m", "cyan": "\033[36m", "yel": "\033[33m", "grn": "\033[32m", "red": "\033[31m",
     "b": "\033[1m", "x": "\033[0m"} if sys.stdout.isatty() else {k: "" for k in
     ("dim", "cyan", "yel", "grn", "red", "b", "x")}


def show_update(update: dict[str, Any]):
    for node, data in update.items():
        if node == "__interrupt__" or not data:
            continue
        if isinstance(data, list):      # ToolNode s více Command vrací seznam aktualizací
            data = {"messages": [m for d in data if isinstance(d, dict)
                                 for m in d.get("messages", [])]}
        if node == "planner" and CFG.use_planner:
            print(f"\n{C['b']}📋 Plán:{C['x']}\n{render_plan(data.get('plan'))}")
        for m in data.get("messages", []) or []:
            if isinstance(m, AIMessage) and m.tool_calls:
                for tc in m.tool_calls:
                    args = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in tc["args"].items())
                    print(f"  {C['cyan']}🔧 {tc['name']}{C['x']}({args[:160]})")
            elif isinstance(m, ToolMessage):
                first = str(m.content).strip().splitlines()[0] if str(m.content).strip() else ""
                col = C["red"] if "CHYBA" in first or first.startswith("Error") else C["dim"]
                print(f"    {col}↳ {first[:150]}{C['x']}")
            elif isinstance(m, AIMessage) and m.content:
                print(f"\n{C['grn'] if m.name == 'verify' else ''}{m.content}{C['x']}")
            elif isinstance(m, HumanMessage) and node == "plan_check":
                print(f"  {C['yel']}📋 Připomínka: neoznačené kroky plánu{C['x']}")
            elif isinstance(m, HumanMessage) and m.name == "review":
                print(f"\n{C['yel']}🔎 Ověření prošlo – agent kontroluje změny proti zadání…{C['x']}")
            elif isinstance(m, HumanMessage) and node == "verify":
                print(f"\n{C['red']}❌ Ověření selhalo – agent opravuje…{C['x']}")


def is_transient(e: BaseException) -> bool:
    """Přechodná chyba serveru/sítě (503 při restartu llama-serveru, timeout, výpadek spojení)?"""
    while e is not None:
        code = getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)
        if code in (408, 429, 500, 502, 503, 504):
            return True
        if any(k in type(e).__name__ for k in ("Connection", "Timeout", "RemoteProtocol")):
            return True
        e = e.__cause__ or e.__context__
    return False


def show_usage():
    if USAGE["calls"]:
        print(f"{C['dim']}Σ {USAGE['calls']} volání | vstup {USAGE['input']} tokenů "
              f"(z cache {USAGE['cached']}) | výstup {USAGE['output']}{C['x']}")
    USAGE.update(dict.fromkeys(USAGE, 0))


def run_task(graph, inp, cfg):
    try:
        return _run_task(graph, inp, cfg)
    finally:
        show_usage()


def _run_task(graph, inp, cfg):
    budget = float(os.getenv("LLM_RETRY_WAIT", "600"))   # celkové čekání na server, s
    waited, delay = 0.0, 30.0
    while True:
        interrupted = None
        try:
            for upd in graph.stream(inp, cfg, stream_mode="updates"):
                show_update(upd)
                waited, delay = 0.0, 30.0            # server zase odpovídá
                if "__interrupt__" in upd:
                    interrupted = upd["__interrupt__"][0].value
        except Exception as e:  # noqa: BLE001
            if not is_transient(e) or waited >= budget:
                tid = cfg["configurable"]["thread_id"]
                msg = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(e))).strip()   # HTML stránka proxy → text
                print(f"\n{C['red']}Chyba: {type(e).__name__}: {msg[:200]}{C['x']}\n"
                      f"Sezení je uložené – naváž: --session {tid} --resume")
                return False
            d = min(delay, budget - waited)
            print(f"{C['yel']}⏳ Server nedostupný ({type(e).__name__}), zkusím znovu za {d:.0f} s…{C['x']}",
                  flush=True)
            time.sleep(d)
            waited, delay, inp = waited + d, delay * 2, None   # None = pokračuj z checkpointu
            continue
        if not interrupted:
            return True
        print(f"\n{C['yel']}⚠  Agent chce spustit:{C['x']}")
        for c in interrupted["commands"]:
            print(f"   $ {c}")
        ans = input("   Povolit? [y]es / [n]o / [a]lways: ").strip().lower()
        inp = Command(resume={"y": "yes", "a": "always"}.get(ans[:1], "no"))


def verify_failed(graph, cfg) -> bool:
    msgs = graph.get_state(cfg).values.get("messages") or []
    return bool(msgs) and msgs[-1].name == "verify" and str(msgs[-1].content).startswith("❌")


def undo():
    if not BACKUPS or not any(BACKUPS):
        print("Není co vracet.")
        return
    while BACKUPS and not BACKUPS[-1]:
        BACKUPS.pop()
    for path, content in BACKUPS.pop().items():
        p = Path(path)
        if content is None:
            p.unlink(missing_ok=True)
            print(f"  smazán {rel(p)}")
        else:
            p.write_bytes(content.encode("utf-8", errors="surrogateescape"))
            print(f"  obnoven {rel(p)}")


def main():
    ap = argparse.ArgumentParser(description="LangGraph coding agent")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--verify", help="příkaz pro ověření, např. 'python -m pytest -x -q'")
    plan = ap.add_mutually_exclusive_group()
    plan.add_argument("--plan", action="store_true",
                      help="zapnout plánovač (pro DeepSeek je jinak vypnutý)")
    plan.add_argument("--no-plan", action="store_true", help="vypnout plánovač")
    ap.add_argument("--no-shell", action="store_true", help="nedat modelu nástroj run_shell")
    ap.add_argument("--no-review", action="store_true",
                    help="vynechat závěrečnou kontrolu změn proti zadání (jen DeepSeek)")
    ap.add_argument("--yolo", action="store_true", help="schvalovat příkazy automaticky")
    ap.add_argument("--session", default=None, help="ID sezení k obnovení")
    ap.add_argument("--resume", action="store_true",
                    help="s --session: navázat přerušený běh (např. po výpadku serveru)")
    ap.add_argument("--max-steps", type=int, default=CFG.max_steps, help="max. volání modelu na úkol")
    ap.add_argument("--reasoning", choices=("low", "medium", "high", "max"),
                    default=os.getenv("LLM_REASONING") or None,
                    help="úroveň uvažování modelu (výchozí: $LLM_REASONING, jinak serveru)")
    ap.add_argument("task", nargs="*", help="úkol (bez něj interaktivní režim)")
    args = ap.parse_args()

    CFG.workdir = Path(args.workdir).resolve()
    load_dotenv(CFG.workdir, Path.cwd(), *Path(__file__).resolve().parents)
    CFG.verify_cmd = args.verify
    if is_deepseek():
        use_strong_profile()
    CFG.allow_shell = not args.no_shell
    CFG.review = CFG.strong and not args.no_review
    CFG.use_planner = args.plan or not (args.no_plan or CFG.strong)
    CFG.max_steps = args.max_steps
    CFG.reasoning = args.reasoning or os.getenv("LLM_REASONING") or None
    saver, saver_desc = make_checkpointer()
    graph = build_graph(make_llm(), saver)
    thread = args.session or uuid.uuid4().hex[:8]
    auto = args.yolo

    def cfg():
        return {"configurable": {"thread_id": thread}, "recursion_limit": 4 * CFG.max_steps + 20}

    print(f"{C['b']}LangGraph coder{C['x']} | {CFG.workdir} | sezení {thread} | {saver_desc}")

    if args.resume:
        if not args.session or not graph.get_state(cfg()).next:
            sys.exit("Není co navázat (chybí --session, nebo sezení doběhlo).")
        ok = run_task(graph, None, cfg())
        sys.exit(0 if ok and not verify_failed(graph, cfg()) else 1)

    if args.task:
        ok = run_task(graph, {"messages": [HumanMessage(" ".join(args.task))],
                              "task": " ".join(args.task), "auto_approve": auto}, cfg())
        sys.exit(0 if ok and not verify_failed(graph, cfg()) else 1)

    print("Příkazy: /plan /undo /new /yolo /exit")
    while True:
        try:
            task = input(f"\n{C['b']}>{C['x']} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not task:
            continue
        if task in ("/exit", "/quit"):
            break
        if task == "/undo":
            undo(); continue
        if task == "/new":
            thread = uuid.uuid4().hex[:8]; print(f"Nové sezení {thread}"); continue
        if task == "/yolo":
            auto = not auto; print(f"Automatické schvalování: {'ZAP' if auto else 'VYP'}"); continue
        if task == "/plan":
            st = graph.get_state(cfg()).values
            print(render_plan(st.get("plan"))); continue
        try:
            run_task(graph, {"messages": [HumanMessage(task)], "task": task,
                             "auto_approve": auto}, cfg())
        except KeyboardInterrupt:
            print(f"\n{C['yel']}Přerušeno.{C['x']}")
        except Exception as e:  # noqa: BLE001
            print(f"\n{C['red']}Chyba: {type(e).__name__}: {e}{C['x']}")


if __name__ == "__main__":
    main()
