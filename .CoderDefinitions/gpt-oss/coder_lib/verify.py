"""Ověřování práce agenta: analýza historie, spouštění testů harnessem a brána pro TASK_COMPLETED."""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pydantic_ai.messages import ModelMessage, ToolReturnPart

from .common import _extract_tool_info, _is_tool_call, _tool_target
from .progress import is_state_path

WRITE_TOOLS = ("write_file", "edit_file")

# Příkazy, které se počítají jako "ověření" (testy, linter, kontrola syntaxe, build)
_VERIFY_RE = re.compile(
    r"\b(pytest|unittest|tox|nox|nosetests|ruff|flake8|pylint|mypy|pyright|pyflakes|black\s+--check|"
    r"eslint|tsc|jest|vitest|mocha|phpunit|rspec|"
    r"py_compile|compileall|"
    r"python[\d.]*\s+(?:\S*/)?(?:test_\w+|\w+_test)\.py|"
    r"go\s+(test|vet|build)|cargo\s+(test|check|build|clippy)|dotnet\s+(test|build)|"
    r"mvn|gradle|ctest|"
    r"(npm|yarn|pnpm)\s+(run\s+)?(test|lint|build|check|typecheck)|"
    r"make(\s+\w+)?\s*$|make\s+(test|check|lint|build))\b"
)

_EXIT_CODE_RE = re.compile(r'"exit_code"\s*:\s*(-?\d+)')


def parse_exit_code(content: object) -> Optional[int]:
    """Z výsledku shell nástroje vytáhne návratový kód (poslední řádek je JSON se stavem)."""
    matches = _EXIT_CODE_RE.findall(str(content))
    return int(matches[-1]) if matches else None


def is_verification_command(command: str) -> bool:
    return bool(_VERIFY_RE.search(command or ""))


@dataclass
class Activity:
    """Co agent v historii udělal z hlediska ověřování."""

    write_count: int = 0                 # kolik zápisů souborů (mimo stavovou složku) proběhlo
    verified_since_last_write: bool = False  # proběhl po posledním zápisu úspěšný ověřovací příkaz?
    last_verify_failed: bool = False     # poslední ověřovací příkaz po zápisu skončil chybou


def analyze_activity(messages: list[ModelMessage]) -> Activity:
    """Projde historii v pořadí a zjistí, zda byla práce po posledním zápisu ověřena."""
    calls: dict[str, tuple[str, dict]] = {}
    act = Activity()

    for msg in messages:
        for part in getattr(msg, "parts", []):
            if _is_tool_call(part):
                name, args = _extract_tool_info(part)
                call_id = getattr(part, "tool_call_id", None)
                if call_id:
                    calls[call_id] = (name, args)
            elif isinstance(part, ToolReturnPart):
                name, args = calls.get(part.tool_call_id, (part.tool_name, {}))
                if name in WRITE_TOOLS:
                    target = _tool_target(args) or ""
                    if target and is_state_path(target):
                        continue
                    text = str(part.content).lower()
                    if "not found" in text or "denied" in text or "failed" in text:
                        continue  # neúspěšná úprava nic nezměnila
                    act.write_count += 1
                    act.verified_since_last_write = False
                    act.last_verify_failed = False
                elif name == "shell":
                    command = str(args.get("command", ""))
                    if is_verification_command(command):
                        code = parse_exit_code(part.content)
                        if code == 0:
                            act.verified_since_last_write = True
                            act.last_verify_failed = False
                        elif code is not None:
                            act.verified_since_last_write = False
                            act.last_verify_failed = True
    return act


@dataclass
class TestResult:
    __test__ = False  # pytest nemá tuto třídu sbírat jako test

    command: str
    returncode: int
    output: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def run_test_command(workspace: Path, command: str, timeout: int = 300) -> TestResult:
    """Spustí testovací příkaz ve workspace (stdout i stderr dohromady)."""
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=workspace,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return TestResult(command, proc.returncode, proc.stdout or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return TestResult(command, -1, out, timed_out=True)
    except Exception as exc:
        return TestResult(command, -1, f"Nelze spustit příkaz: {exc}")


# Řádky souhrnu pytestu ("FAILED tests/x.py::test_a - AssertionError", "ERROR tests/y.py")
_FAILED_TEST_RE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.MULTILINE)


def failing_tests(output: str) -> set[str]:
    """Identifikátory selhávajících testů z výstupu pytestu (prázdná množina, pokud je nejde poznat)."""
    return set(_FAILED_TEST_RE.findall(output or ""))


def new_failures(result: TestResult, baseline: set[str]) -> Optional[set[str]]:
    """
    Které selhávající testy NEselhávaly už před začátkem práce.
    Vrací prázdnou množinu, pokud testy prošly nebo selhávají jen dříve selhávající testy,
    a None, pokud se to nedá poznat (výstup bez seznamu testů, časový limit).
    """
    if result.ok:
        return set()
    if result.timed_out:
        return None
    failed = failing_tests(result.output)
    if not failed:
        return None
    return failed - baseline


def passes_against_baseline(result: TestResult, baseline: set[str]) -> bool:
    """Testy jsou v pořádku: buď prošly, nebo selhávají jen testy, které selhávaly už před začátkem."""
    return new_failures(result, baseline) == set()


def format_test_report(result: TestResult, max_chars: int = 3000, baseline: Optional[set[str]] = None) -> str:
    """Zpráva pro model: stav testů a KONEC výstupu (tam bývají chyby)."""
    output = result.output.strip()
    if len(output) > max_chars:
        output = "...[začátek výstupu vynechán]\n" + output[-max_chars:]
    baseline = baseline or set()
    if result.timed_out:
        status = "PŘEKROČEN ČASOVÝ LIMIT"
    elif result.ok:
        status = "PROŠLY"
    elif baseline and passes_against_baseline(result, baseline):
        status = (
            f"SELHÁVAJÍ JEN TESTY, KTERÉ SELHÁVALY UŽ PŘED ZAČÁTKEM PRÁCE (kód {result.returncode}). "
            "To je v pořádku: tyto testy neopravuj a kvůli nim neměň sdílený kód"
        )
    else:
        status = f"SELHALY (kód {result.returncode})"
        fresh = new_failures(result, baseline) if baseline else None
        if fresh:
            status += ". NOVĚ selhávají: " + ", ".join(sorted(fresh)[:15])
    return f"[VÝSLEDEK TESTŮ spuštěných harnessem: `{result.command}` -> {status}]\n{output}"


def baseline_hint(baseline: set[str], command: str) -> str:
    """Pokyn pro model: které testy selhávaly už před začátkem práce."""
    shown = "\n".join(f"- {name}" for name in sorted(baseline)[:40])
    more = f"\n- ... a dalších {len(baseline) - 40}" if len(baseline) > 40 else ""
    return (
        f"POZOR: příkaz `{command}` už PŘED začátkem tvé práce hlásí tyto selhávající testy:\n{shown}{more}\n"
        "Nejsou součástí úkolu. Neopravuj je a neměň kvůli nim sdílený / infrastrukturní kód. "
        "Úkol je hotový, když tvé změny nepřidají žádné NOVÉ selhání."
    )


MAX_GATE_REJECTIONS = 2  # bez --test-cmd: kolikrát smí brána odmítnout TASK_COMPLETED, než se přijme s varováním


def completion_hint_without_tests(act: Activity) -> Optional[str]:
    """
    Bez --test-cmd: když agent psal soubory a po posledním zápisu nic neověřil, vrátí pokyn pro model.
    Vrací None, pokud je dokončení v pořádku.
    """
    if act.write_count == 0:
        return None  # úkol bez změn souborů (analýza, vysvětlení): není co ověřovat
    if act.verified_since_last_write:
        return None
    if act.last_verify_failed:
        return (
            "TASK_COMPLETED NEBYLO PŘIJATO: poslední ověřovací příkaz po tvých úpravách selhal. "
            "Oprav chyby, které způsobily TVÉ změny, a spusť ověření znovu. Pokud selhávají jen testy, které "
            "selhávaly už před tvými změnami, neopravuj je a neměň kvůli nim sdílený kód: spusť testy, které se "
            "týkají tvé změny, a až projdou, napiš TASK_COMPLETED a dřívější selhání uveď v souhrnu."
        )
    return (
        "TASK_COMPLETED NEBYLO PŘIJATO: po posledních úpravách souborů jsi nespustil žádné ověření. "
        "Spusť přes `shell` relevantní testy / linter / kontrolu syntaxe, a až projdou, napiš TASK_COMPLETED."
    )
