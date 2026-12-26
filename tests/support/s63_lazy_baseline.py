"""SEE-1594 s63 懒基线共享 harness（自 test_see1594_s63_lazy_baseline
迁出，S4：测试模块不得互相 import）。fixture 与 fake-GUT 逐字节未改。"""


from __future__ import annotations

import json
import re
import subprocess as sp
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.orchestrator import (
    REPORT_VERSION,
    run_measurement,
)

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

_FAIL_FLOW = (
    "Godot Engine v4.4.1\n"
    "res://tests/unit/test_game.gd\n"
    "  * test_font_row\n"
    "\t\ttest_font_row [Failed]\n"
    "= Run Summary\n"
    "res://tests/unit/test_game.gd\n"
    "- test_font_row\n"
    "    [Failed]:  row height drifted\n"
)
# 同一失败的两种披露形态（运行流归因对 + Run Summary 回显）。


@pytest.fixture(autouse=True)
def _restore_subprocess():
    orig_run = sp.run
    yield
    sp.run = orig_run


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="lazy-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _recipe(project: Path, tmp_path: Path) -> dict:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    from tests.unit.attribution_fixtures import install_recipe
    install_recipe(project)
    recipe, error = build_recipe(project)
    assert error is None, error
    return recipe


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


class LazyScenarioGodot:
    """按 argv 形态分流的 fake GUT：

    - `.gqt-run-`（acceptance 私有目录）→ manifest 驱动 flow + 全量 sink
    - `-gpre_run_script=`（插桩 gut_full）→ 写全量 sink + 失败流（触发懒获取）
    - 其余 gut_cmdln 调用 = 懒基线运行（无插桩无钩子）→ 按 scenario 给输出
    """

    def __init__(self, project_root: Path, scenario: str = "absorb"):
        self.real_run = sp.run
        self.calls: list[list[str]] = []
        self.lazy_calls: list[list[str]] = []
        self.root = project_root
        self.scenario = scenario

    def __call__(self, *a, **k):
        argv = list(a[0])
        self.calls.append(argv)
        cmd = " ".join(argv)
        if "gut_cmdln.gd" not in cmd:
            return self.real_run(*a, **k)
        if ".gqt-run-" in cmd:
            return self._resp(0, self._acceptance_flow(cmd, k.get("env") or {}))
        if "-gpre_run_script=" in cmd:
            self._write_sinks(k.get("env") or {}, cmd)
            if self.scenario == "green":
                # SEE-1631 §SPEC-019：全绿场景（插桩零失败）
                return self._resp(0, _FAIL_FLOW.replace("[Failed]", "[Passed]"))
            return self._resp(1, _FAIL_FLOW)
        # 懒基线运行（无插桩无钩子）
        self.lazy_calls.append(argv)
        if self.scenario == "absorb":
            return self._resp(1, _FAIL_FLOW)
        if self.scenario == "new_failure":
            return self._resp(
                1, _FAIL_FLOW.replace("test_font_row", "test_other_fail"))
        return self._resp(1, "Godot Engine v4.4.1 — nothing ran")

    # --- helpers ---
    def _resp(self, rc: int, out: str):
        class R:
            returncode = rc
            stdout = out
            stderr = ""
        return R()

    def _acceptance_flow(self, cmd: str, env: dict) -> str:
        m = re.search(r"-gdir=res://(\S+)/generated", cmd)
        if not m:
            return ""
        self._write_sinks(env, cmd)
        gen = self.root / m.group(1) / "generated"
        parts = []
        for man_path in sorted(gen.glob("*.manifest.json")):
            man = json.loads(man_path.read_text(encoding="utf-8"))
            parts.append("res://" + m.group(1) + "/generated/test_"
                         + man_path.name.replace(".manifest.json", ".gd"))
            for att in man.get("attribution", []):
                parts.append("* " + att["test_name"])
        return "\n".join(parts)

    def _write_sinks(self, env: dict, cmd: str = "") -> None:
        # SEE-1810 保真度（DEF-4）：槽化后插桩文本只在执行根（`--path`
        # 槽）内——取证按执行根，缺省回落构造根
        from tests.support.execroot import exec_root_of

        src_root = exec_root_of(cmd, self.root)
        pg = src_root / "project.godot"
        proj = re.search(r'config/name\s*=\s*"([^"]+)"',
                         pg.read_text(encoding="utf-8")).group(1)
        xdg = env.get("XDG_DATA_HOME")
        dest = (Path(xdg) / "godot" / "app_userdata" / proj
                if xdg else src_root)
        for gd in src_root.glob("src_game/*.gd"):
            src = gd.read_text(encoding="utf-8")
            # runtime-pid sink 形态 + 三种探针点数形态（与 canonical
            # FakeGodot 同款：direct 逐 id 函数 / R3 store_string / R4 flag）
            pid_pairs = re.findall(
                r'qa-coverage-hits-([0-9a-f-]{8,36})-" \+ '
                r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                src)
            pairs = [(u, k, True) for u, k in pid_pairs]
            for m2 in re.finditer(
                    r"qa-coverage-hits-([0-9a-f-]{8,36})-([0-9a-f]{8})\.txt",
                    src):
                if (m2.group(1), m2.group(2)) not in pid_pairs:
                    pairs.append((m2.group(1), m2.group(2), False))
            for uuid, key8, _pid in pairs:
                sink = (f"qa-coverage-hits-{uuid}-99999-{key8}.txt"
                        if _pid else f"qa-coverage-hits-{uuid}-{key8}.txt")
                probe_ids = set(re.findall(r"__qa_cov_probe_(\d+)\(\)", src)) | set(
                    re.findall(r"__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1", src))
                ids = sorted(int(i) for i in probe_ids)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / sink).write_text(
                    "".join(f"{i}\n" for i in ids), encoding="utf-8")


def _map_doc(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "map.json").read_text(encoding="utf-8"))



_GREEN_FLOW = (
    "Godot Engine v4.4.1\n"
    "res://tests/unit/test_game.gd\n"
    "  * test_font_row\n"
    "\t\ttest_font_row [Passed]\n"
    "= Run Summary\n"
    "res://tests/unit/test_game.gd\n"
    "- test_font_row\n"
)



class CleanLazyGodot(LazyScenarioGodot):
    """懒基线运行返回全绿流（0 失败对）——插桩失败对即疑似不耐受。"""

    def __call__(self, *a, **k):
        argv = list(a[0])
        cmd = " ".join(argv)
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd \
                and "-gpre_run_script=" not in cmd:
            self.lazy_calls.append(argv)
            return self._resp(0, _GREEN_FLOW)
        return super().__call__(*a, **k)
