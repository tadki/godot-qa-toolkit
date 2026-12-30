"""SEE-1704 M6 lint S8 用例（7 条）：src/ 内引擎拉起单点门。

正门：交付树上 src/ 的直接 Godot 拉起只在 `gutexec/engine.py`（放行文
件）与一条具名豁免（Gherkin `_spawn_worker`；SEE-1705 M7 起常驻 worker
的拉起已并入 engine，resident 条目摘除），每条豁免恰好命中一次。负对
照 a–f（issue §SPEC-002②）各一遍并点名文件与行：a. engine.py 之外新增
`--version` 拉起；b. `--headless --import` 拉起（字面量 argv[0] 变体走
导入模式特征分支）；c. `Popen` / `check_output` 形态（含
`<expr>.subprocess` 接缝链）；d. `import subprocess as sp` 与
`from subprocess import run` 别名写法；e. Gherkin 目录内豁免之外新增
一处直接拉起（豁免按文件+函数具名，不按目录放行）；f. 往 resident.py
放回一处直接拉起判红并点名文件与行（SEE-1705 M7）、陈旧条目照旧判红。
"""
from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info

import ast

from tests.unit.lint_rules_see1658_s8 import (
    _S8_ALLOW_FUNCS,
    _S8_ALLOWED_FILE,
    launch_offenders,
    offenders,
    src_files,
)


def _off(src_rel: str, code: str) -> list:
    tree = ast.parse(code)
    return launch_offenders([(src_rel, tree)])


def _lines(offenders_list: list) -> set:
    out = set()
    for o in offenders_list:
        marker = "（L"
        i = o.find(marker)
        assert i >= 0, f"违规文案缺行号点名: {o}"
        j = o.find("，", i)
        out.add(o[i + len(marker):j])
    return out


def test_s8_src_launch_single_site_gate():
    files = src_files()
    assert any(rel == _S8_ALLOWED_FILE for rel, _t in files)
    problems = offenders(files)
    assert not problems, "S8 违规：\n" + "\n".join(problems)


def test_s8_negative_a_version_launch_named():
    code = (
        "import subprocess\n"
        "\n"
        "\n"
        "def probe(godot):\n"
        "    r = subprocess.run([godot, '--version'], capture_output=True)\n"
        "    return r\n")
    hits = _off("src/godot_qa_toolkit/measurement/newmod.py", code)
    assert len(hits) == 1, hits
    assert "src/godot_qa_toolkit/measurement/newmod.py" in hits[0], hits
    assert "L5" in hits[0] and "宿主 probe" in hits[0], hits


def test_s8_negative_b_import_launch_named():
    # 字面量非引擎 argv[0] + --headless --import 特征 → 导入模式分支判红
    code = (
        "import subprocess\n"
        "\n"
        "\n"
        "def boot(root):\n"
        "    r = subprocess.run(['launcher', '--headless', '--import',\n"
        "                        '--path', root], capture_output=True)\n"
        "    return r\n")
    hits = _off("src/godot_qa_toolkit/projectroot2.py", code)
    assert len(hits) == 1, hits
    assert "L5" in hits[0] and "宿主 boot" in hits[0], hits
    # 非引擎字面量调用（git，无导入模式特征）不误报
    ok_code = (
        "import subprocess\n"
        "\n"
        "\n"
        "def changed(root):\n"
        "    return subprocess.run(['git', 'status', '--porcelain',\n"
        "                           '-C', root], capture_output=True)\n")
    assert _off("src/godot_qa_toolkit/projectroot2.py", ok_code) == []


def test_s8_negative_c_popen_check_output_named():
    code = (
        "import subprocess\n"
        "\n"
        "\n"
        "def spawn(godot, root):\n"
        "    p = subprocess.Popen([godot, '--headless', '--path', root])\n"
        "    return p\n"
        "\n"
        "\n"
        "def probe(godot):\n"
        "    out = subprocess.check_output([godot, '--version'])\n"
        "    return out\n"
        "\n"
        "\n"
        "def seam(wc, godot, root):\n"
        "    return wc.subprocess.Popen([godot, '--path', root])\n")
    hits = _off("src/godot_qa_toolkit/gherkin/newworker.py", code)
    assert len(hits) == 3, hits
    assert _lines(hits) == {"5", "10", "15"}, hits


def test_s8_negative_d_alias_forms_named():
    code = (
        "import subprocess as sp\n"
        "from subprocess import run\n"
        "\n"
        "\n"
        "def via_alias(godot):\n"
        "    return sp.run([godot, '--version'], capture_output=True)\n"
        "\n"
        "\n"
        "def via_direct_import(godot):\n"
        "    return run([godot, '--version'], capture_output=True)\n")
    hits = _off("src/godot_qa_toolkit/timing2.py", code)
    assert len(hits) == 2, hits
    assert _lines(hits) == {"6", "10"}, hits


def test_s8_negative_e_gherkin_new_launch_named():
    body = (
        "import subprocess\n"
        "\n"
        "\n"
        "def {fn}(godot, root):\n"
        "    return subprocess.Popen([godot, '--headless', '--path', root])\n")
    # 豁免目录内的非具名函数照旧判红——豁免不按目录放行
    hits = _off("src/godot_qa_toolkit/gherkin/newrunner.py",
                body.format(fn="_spawn_other"))
    assert len(hits) == 1, hits
    assert "src/godot_qa_toolkit/gherkin/newrunner.py" in hits[0], hits
    assert "宿主 _spawn_other" in hits[0], hits
    # SEE-1720 H-5：mutate_runner._spawn_worker 改经
    # engine.spawn_worker_engine 拉起，豁免条目摘除——同款裸 Popen 放回
    # 具名宿主即判红（接缝迁移由测试与 S8 共同钉住）
    hits_now = _off("src/godot_qa_toolkit/gherkin/mutate_runner.py",
                    body.format(fn="_spawn_worker"))
    assert len(hits_now) == 1, hits_now
    assert "宿主 _spawn_worker" in hits_now[0], hits_now


def test_s8_negative_f_resident_relapse_turns_red():
    # SEE-1705 M7：resident.py 内放回一处直接拉起（原豁免宿主同名形态）
    # → 判红并点名文件、行与宿主
    body = (
        "import subprocess\n"
        "\n"
        "\n"
        "class WorkerSession:\n"
        "    def start(self, godot, root):\n"
        "        return subprocess.Popen([godot, '--headless',\n"
        "                                 '--path', root])\n")
    hits = _off("src/godot_qa_toolkit/gutexec/resident.py", body)
    assert len(hits) == 1, hits
    assert "src/godot_qa_toolkit/gutexec/resident.py" in hits[0], hits
    assert "宿主 WorkerSession.start" in hits[0] and "L6" in hits[0], hits
    # 陈旧条目（对应拉起已不存在）判红
    files = src_files()
    stale = _S8_ALLOW_FUNCS | {
        ("src/godot_qa_toolkit/gherkin/mutate_runner.py",
         "_spawn_worker_gone")}
    hygiene = [o for o in offenders(files, stale)
               if o.startswith("S8 豁免条目")]
    assert len(hygiene) == 1 and "_spawn_worker_gone" in hygiene[0], hygiene
