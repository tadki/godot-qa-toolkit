"""§SPEC-055 覆盖外测试方式普查台账（机器可读单源）与逐类机器核验。

七类运行时依赖类别逐类给出必要性、范围内等价做法、落在三种在范围内声明方式中的
哪一种与实测证据命令；手抄登记表逐项记录处置（退役 / 生成器派生 / 带理由保留）。
所有计数由机器从当前代码树实时计算，不在台账里写死手抄数量。
"""
from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path
import tomllib

SCRIPT_DIR = Path(__file__).absolute().parent

# 三种在范围内的声明方式（Owner 13:48 与 §SPEC-055 口径）
IN_SCOPE_WAYS = {
    "source_annotation": "源文件内注解（.py 单行 import 行尾 # gazelle:include_dep，Gazelle 写 deps）",
    "rule_attribute": "目标自身规则里生成器不管理的属性（根级/手写规则 BUILD 内 data/deps，附 keep_reason）",
    "helper_library": "声明了该输入的辅助库（py_library 载体或 tests/support 模块经 deps 引入）",
}

REQUIRED_CATEGORY_KEYS = (
    "repo_file_reads",
    "cli_subprocess",
    "test_subprocess",
    "dynamic_import",
    "external_tools_and_samples",
    "environment_variables",
    "lane_markers_and_lists",
)

CATEGORIES = {
    "repo_file_reads": {
        "title": "运行时读取仓库文件",
        "necessity": "静态 lint / 契约对账类测试的判据对象就是真实源码树或冻结夹具数据，部分扫描不可被 import 完全替代（必要且等价已逐条判定）。",
        "equivalence": "非扫描行为改进程内合成夹具 / 录制回放（D-015 已改一批）；确需读树的声明对应目录类别载体，保证改目录文件即失效重跑。",
        "in_scope_way": "source_annotation",
        "mechanism": ".py import 行尾 # gazelle:include_dep //:cat_<类别>_info，由 Gazelle 写 deps，机器审计未声明即红。",
        "evidence_cmd": "PYTHONPATH=\"$PWD/src\" python3 tools/lint/scan_input_decl_audit.py --ledger <台账>",
    },
    "cli_subprocess": {
        "title": "起子进程运行项目命令行工具（gqt CLI）",
        "necessity": "CLI 契约（退出码、stdout JSON 信封、stderr 具名错误）必须经真实进程入口验证；原手抄名单里许多条导入闭包根本没有子进程（属误挂），不需要 CLI 运行输入。",
        "equivalence": "导入闭包无真子进程的目标直接移出名单、零替代（输入更精确且行为不变）；确有子进程的目标统一挂 CLI 辅助库载体，gqt_cli runfiles 补齐全部 src .py 闭包。",
        "in_scope_way": "helper_library",
        "mechanism": "辅助库载体 //:cli_subproc_py_info（py_library data=gqt_cli）经 .py # gazelle:include_dep 声明进 deps，gqt_cli 本身 data 挂完整 src 文件包闭包。",
        "evidence_cmd": "bazel test --nocache_test_results //:gazelle_out_of_scope_lint_test",
    },
    "test_subprocess": {
        "title": "子进程里再跑测试（pytest 子进程）",
        "necessity": "仅验收集期行为（如 --strict-markers 下未注册 marker 被 pytest 拒绝）无法靠进程内断言替代，确属必要；合成 CompletedProcess 桩的测试并不起子进程。",
        "equivalence": "统一用 sys.executable -m pytest 调用当前 hermetic 解释器内的 pytest（不依赖 PATH 上的外部 pytest），子进程输入经已声明 tests/fixtures 类别覆盖。",
        "in_scope_way": "source_annotation",
        "mechanism": "sys.executable 取当前解释器 + tests_all / features_all 类别载体自声明被收集测试目录，机器核验每个真实 pytest 子进程调用点满足二者。",
        "evidence_cmd": "bazel test --nocache_test_results //tests/unit:test_see1825_gazelle_scope_census",
    },
    "dynamic_import": {
        "title": "动态导入项目模块（import_module / spec_from_file_location）",
        "necessity": "部分测试需验证模块独立可导入或按录制数据回放模块全局变量，模块名在运行时才能确定；字面量 import_module 由 Gazelle 原生解析。",
        "equivalence": "字面量 import 交给 Gazelle deps；非字面量模块名通过显式模块 include_dep 或 src_all 类别声明输入；脚本 spec 加载由声明审计强制 src_all。",
        "in_scope_way": "source_annotation",
        "mechanism": "# gazelle:include_dep //src/...:<模块目标>（精确模块）或 //:cat_src_all_info（运行时变量模块名场景），由动态导入机器检查把关。",
        "evidence_cmd": "bazel test --nocache_test_results //:gazelle_out_of_scope_lint_test",
    },
    "external_tools_and_samples": {
        "title": "依赖外部可执行文件或样本包（Godot/GUT/ruff/bash/git/KOL tar）",
        "necessity": "引擎执行、GUT 断言与 KOL 语料是产品被测对象的外部运行时，系统 bash/git 是脚本契约执行环境，均不可由仓库源码推导。",
        "equivalence": "外部可执行文件通过 Bazel 外部仓库标签（@godot_engine、@gut、@pypi//ruff）放进目标 data（真机名单目标由宏按生成名单自动挂载），系统工具按文档约定依赖宿主 PATH，样本 tar 由目标 data 或 KOL 名单标签挂载。",
        "in_scope_way": "rule_attribute",
        "mechanism": "目标规则 data 属性挂外部依赖标签（或经宏按派生真机/KOL 名单挂载外部标签），不依赖测试自建路径猜测；os.environ.get('GQT_GODOT_BIN') 读取点机器核验车道或 data 已提供。",
        "evidence_cmd": "bazel test --nocache_test_results //tests/unit:test_see1825_gazelle_scope_census",
    },
    "environment_variables": {
        "title": "读取环境变量",
        "necessity": "产品开关 GQT_* 是运行期行为输入，Bazel runner 变量（TEST_SRCDIR/TEST_TMPDIR）是沙箱定位标准接口，测试自有开关用于测试隔离。",
        "equivalence": "Bazel runner 变量由测试框架原生提供；GQT_* 产品变量由测试 monkeypatch 自设或由宏 env 注入（真机车道变量在宏 env 声明）；测试自有环境开关必须在普查白名单内写明用途。",
        "in_scope_way": "rule_attribute",
        "mechanism": "外部注入的环境变量经规则 env 属性声明（如宏对真机车道注入 GQT_GODOT_BIN），测试自设变量用 monkeypatch.setenv；机器审计检查读取字面量均在已解释分组内。",
        "evidence_cmd": "bazel test --nocache_test_results //tests/unit:test_see1825_gazelle_scope_census",
    },
    "lane_markers_and_lists": {
        "title": "按标记或名单分车道（real_godot / KOL / fast）",
        "necessity": "真机引擎测试耗时长、依赖外部 Godot 二进制，必须与快车道分开调度；分车道标记本身是 Bazel/pytest 原生机制。",
        "equivalence": "真机名单不再手抄：REAL_GODOT_LABELS 由生成器按 pytest.mark.real_godot AST 标记自动派生写进生成文件 bazel/test_tables.bzl，check_stale 常设保鲜；KOL 名单保留与 txt 双向机器对账。",
        "in_scope_way": "rule_attribute",
        "mechanism": "生成器从标记派生名单（结构约定）→ 宏把 full_tags/tags 接线到规则属性；新增/删除带标记测试只跑生成器即可，check_stale 拦忘跑生成器。",
        "evidence_cmd": "bazel test --nocache_test_results //tests/unit:test_see1825_real_godot_lane_consistency",
    },
}

TABLE_DISPOSITIONS = {
    "SCAN_TEST_LABELS": {"disposition": "retired", "where": "bazel/test_tables.bzl", "reason": "D-014 退役，由目录类别文件包 + 源文件 include_dep 替代"},
    "EXTRA_DATA_BY_LABEL": {"disposition": "retired", "where": "bazel/test_tables.bzl", "reason": "D-014 退役，原成员迁目录类别声明或目标自身 data"},
    "CLI_SUBPROC_TEST_LABELS": {"disposition": "retired", "where": "bazel/test_tables.bzl", "reason": "D-016 退役：导入闭包无真子进程的条目全部移出零替代，确有子进程的目标改挂 //:cli_subproc_py_info 辅助库载体"},
    "EXTRA_DEPS_BY_LABEL": {"disposition": "retired", "where": "bazel/test_tables.bzl", "reason": "D-016 退役：8 条全部迁各目标 .py # gazelle:include_dep 模块标签，宏 _extra_for 同步删除"},
    "REAL_GODOT_LABELS": {"disposition": "generated", "where": "bazel/test_tables.bzl", "reason": "D-016 改为生成器从 pytest.mark.real_godot 标记派生，check_stale 保鲜，不属手抄"},
    "CAT_SPECS": {"disposition": "generated", "where": "bazel/repo_pkg_filegroups.bzl", "reason": "生成器产出类别规格（非手抄名单），check_stale 保鲜，钉审计对生成文件豁免 label-table 枚举"},
    "KOL_TARGET_LABELS": {"disposition": "retained_with_reason", "where": "bazel/defs.bzl", "reason": "与 bazel/kol_targets_see1819.txt 双向机器对账（kol_targets_manifest_test 常设），Leader 裁决写明理由保留"},
}

ENV_BAZEL_OS_NAMES = frozenset({
    "TEST_SRCDIR", "RUNFILES_DIR", "TEST_TMPDIR", "TEST_BINARY", "XML_OUTPUT_FILE",
    "TEST_SHARD_INDEX", "TEST_TOTAL_SHARDS", "TEST_SHARD_STATUS_FILE",
    "PYTHONPATH", "TMPDIR", "HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
    "PATH", "LANG", "LC_ALL", "TERM", "WSLENV", "USER", "SHELL",
})
ENV_HARNESS_NAMES = {
    "SEE1726_CHANGED_EVENTS": "事件流测试在子进程内传递的合成事件计数参数（测试自身写入）",
    "SEE1819_CAP_REPORT_ONLY": "收集条数上限核对工具开关（tools/lint/see1819_cap.py 自设）",
    "SEE1288_REPO": "KOL fork_cli 测试定位样本仓库的环境变量（目标 data/测试设置）",
    "SEE1288_LAUNCHER": "KOL fork_cli 测试启动器路径开关（测试设置）",
    "SEE1288_SERVER_DIR": "KOL MCP server 目录开关（测试设置）",
    "SEE1288_SKIP_KOL": "KOL 不可用时跳过开关（测试自设）",
    "SEE1819_KOL_TREE2": "KOL 树 2 tar 路径开关（目标 data 提供 tar）",
    "SEE1819_KOL_TAR": "KOL tar 路径开关（目标 data 提供 tar）",
    "SEE1684_RUN_ROOT": "测试隔离运行根目录开关（测试自设 tmp 路径）",
    "GODOT_MCP_FORK_CLI": "fork_cli 二进制路径开关（测试夹具提供）",
}


def _load_sibling(filename: str, modname: str):
    spec = importlib.util.spec_from_file_location(modname, str(SCRIPT_DIR / filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _env_literal_names(tree: ast.AST) -> set:
    names = set()
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call) or not n.args:
            continue
        fn = n.func
        a = n.args[0]
        if not (isinstance(a, ast.Constant) and isinstance(a.value, str)):
            continue
        val = a.value
        if isinstance(fn, ast.Attribute) and fn.attr == "get" and isinstance(fn.value, ast.Attribute) and fn.value.attr == "environ":
            names.add(val)
        elif (isinstance(fn, ast.Attribute) and fn.attr == "get" and isinstance(fn.value, ast.Name) and fn.value.id == "environ") or (isinstance(fn, ast.Name) and fn.id == "getenv"):
            names.add(val)
    for n in ast.walk(tree):
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute) and n.value.attr == "environ" and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            names.add(n.slice.value)
    return names


def _env_var_violations(root: Path, rule_map: dict) -> list:
    bad = []
    for lbl, r in sorted(rule_map.items()):
        rel = r["file"]
        if not rel or not rel.startswith("tests/") or not rel.endswith(".py"):
            continue
        p = Path(root) / rel
        if not p.is_file():
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        unknown = []
        for nm in sorted(_env_literal_names(tree)):
            if nm.startswith("GQT_") or nm in ENV_BAZEL_OS_NAMES or nm in ENV_HARNESS_NAMES:
                continue
            unknown.append(nm)
        if unknown:
            bad.append({"label": lbl, "unknown_env_names": unknown})
    return bad


def _pytest_subprocess_callers(root: Path, rule_map: dict) -> list:
    callers = []
    for lbl, r in sorted(rule_map.items()):
        rel = r["file"]
        if not rel or not rel.startswith("tests/") or not rel.endswith(".py"):
            continue
        p = Path(root) / rel
        if not p.is_file():
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and n.args:
                fn = n.func.attr if isinstance(n.func, ast.Attribute) else (n.func.id if isinstance(n.func, ast.Name) else "")
                if fn in ("run", "Popen", "check_call", "check_output", "call") and "pytest" in ast.unparse(n.args[0]):
                    callers.append(lbl)
                    break
    return callers


def _pytest_subprocess_violations(root: Path, rule_map: dict) -> list:
    bad = []
    for lbl, r in sorted(rule_map.items()):
        rel = r["file"]
        if not rel or not rel.startswith("tests/") or not rel.endswith(".py"):
            continue
        p = Path(root) / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        hit = False
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and n.args:
                fn = n.func.attr if isinstance(n.func, ast.Attribute) else (n.func.id if isinstance(n.func, ast.Name) else "")
                if fn in ("run", "Popen", "check_call", "check_output", "call"):
                    call_str = ast.unparse(n.args[0])
                    if "pytest" in call_str:
                        hit = True
        if not hit:
            continue
        has_sys_exe = any(isinstance(n, ast.Attribute) and n.attr == "executable" for n in ast.walk(tree))
        deps = r["deps"] | r["data"]
        has_tests_decl = any(d.startswith("//:cat_") or d.startswith("//tests/") for d in deps)
        if not (has_sys_exe and has_tests_decl):
            bad.append({"label": lbl, "has_sys_executable": has_sys_exe, "has_tests_dep": has_tests_decl})
    return bad


def _reads_godot_bin_env(tree: ast.AST) -> bool:
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and n.args and isinstance(n.func, ast.Attribute) and n.func.attr == "get":
            v = n.func.value
            if isinstance(v, ast.Attribute) and v.attr == "environ" and isinstance(n.args[0], ast.Constant) and n.args[0].value == "GQT_GODOT_BIN":
                return True
        if (isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load)
                and isinstance(n.value, ast.Attribute) and n.value.attr == "environ"
                and isinstance(n.slice, ast.Constant) and n.slice.value == "GQT_GODOT_BIN"):
            return True
    return False


def _external_tools_violations(root: Path, rule_map: dict, real_labels: set) -> list:
    bad = []
    for lbl, r in sorted(rule_map.items()):
        rel = r["file"]
        if not rel or not rel.startswith("tests/") or not rel.endswith(".py"):
            continue
        p = Path(root) / rel
        if not p.is_file():
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        if not _reads_godot_bin_env(tree):
            continue
        deps = r["deps"] | r["data"]
        ok = lbl in real_labels or any("godot" in d for d in deps) or "external" in r["tags"]
        if not ok:
            bad.append({"label": lbl, "why": "reads GQT_GODOT_BIN env without lane or godot data label"})
    return bad


def evaluate_census(root) -> dict:
    root = Path(root).resolve()
    aud = _load_sibling("scan_input_decl_audit.py", "census_aud")
    gen = _load_sibling("gen_repo_filegroups.py", "census_gen")
    pa = _load_sibling("see1825_pin_audit.py", "census_pa")
    lint = _load_sibling("gazelle_scope_lint.py", "census_lint")

    rm = aud._build_rule_map(root)
    real_labels = set(aud._real_godot_labels(root))
    decl = aud.audit_declarations(root)
    stale = gen.check_stale(root)

    # 真机标记独立集合（AST 直接算，与生成器对账）
    derived_real = set(gen.expected_real_godot_labels(root))
    lane_synced = sorted(real_labels) == sorted(derived_real)

    cat_checks = {
        "repo_file_reads": decl["ok"],
        "cli_subprocess": lint._subprocess_cli_violations(root, rm) == [],
        "test_subprocess": _pytest_subprocess_violations(root, rm) == [],
        "dynamic_import": lint._dynamic_import_violations(root, rm) == [],
        "external_tools_and_samples": _external_tools_violations(root, rm, real_labels) == [],
        "environment_variables": _env_var_violations(root, rm) == [],
        "lane_markers_and_lists": lane_synced and stale == [],
    }

    # 手抄表处置机器核验
    table_checks = {}
    for tname, spec_d in TABLE_DISPOSITIONS.items():
        rel = spec_d["where"]
        p = root / rel
        disp = spec_d["disposition"]
        present_assign = False
        if p.is_file():
            try:
                ttree = ast.parse(p.read_text(encoding="utf-8"))
                present_assign = any(isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == tname for n in ttree.body)
            except SyntaxError:
                present_assign = True
        if disp == "retired":
            ok = not present_assign
        elif disp == "generated":
            ok = present_assign and stale == []
            if tname == "CAT_SPECS":
                pin_lbl_positions = [x["file"] for x in pa.enumerate_pins(root) if x["kind"] == "label-table"]
                ok = ok and rel not in pin_lbl_positions
        else:  # retained_with_reason
            ok = present_assign and len(spec_d["reason"].strip()) >= 12 and not lint._retained_table_violations(root)
        table_checks[tname] = {"disposition": disp, "ok": ok}

    hand_table_viol = lint._hand_table_violations(root)
    keys_exact = set(CATEGORIES) == set(REQUIRED_CATEGORY_KEYS)
    ways_valid = all(v["in_scope_way"] in IN_SCOPE_WAYS for v in CATEGORIES.values())
    texts_complete = all(len(v["necessity"]) >= 15 and len(v["equivalence"]) >= 15
                         and len(v["mechanism"]) >= 10 and len(v["evidence_cmd"]) >= 5
                         for v in CATEGORIES.values())

    ok = (keys_exact and ways_valid and texts_complete and all(cat_checks.values())
          and all(v["ok"] for v in table_checks.values()) and not hand_table_viol)

    registered_markers = []
    conf = root / "tests/conftest.py"
    if conf.is_file():
        try:
            ctree = ast.parse(conf.read_text(encoding="utf-8"))
            for n in ast.walk(ctree):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                        and n.func.attr == "addinivalue_line" and len(n.args) >= 2
                        and isinstance(n.args[0], ast.Constant) and n.args[0].value == "markers"
                        and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str)):
                    registered_markers.append(n.args[1].value.split(":", 1)[0].strip())
        except SyntaxError:
            registered_markers = []

    return {
        "ok": ok,
        "categories_present_exact": keys_exact,
        "in_scope_ways_valid": ways_valid,
        "category_texts_complete": texts_complete,
        "category_checks": cat_checks,
        "table_checks": table_checks,
        "hand_table_violations": hand_table_viol,
        "counts": {
            "reader_targets": decl["checked_count"],
            "real_godot_labels_derived": len(real_labels),
            "cli_subproc_carrier_targets": sum(
                1 for r in rm.values() if "//:cli_subproc_py_info" in (r["deps"] | r["data"])),
            "pytest_subprocess_callers": len(_pytest_subprocess_callers(root, rm)),
            "registered_pytest_markers": len(registered_markers),
        },
        "registered_pytest_markers": registered_markers,
    }


def census_negative_selftest(tmp_root: Path) -> dict:
    """对普查机器核验的独立负控：伪造未登记保留表/漏类台账描述判红（在独立合成副本上）。"""
    # 直接对纯数据校验逻辑与手抄表扫描做小合成验证，不跑全树慢函数
    root = Path(tmp_root)
    (root / "bazel").mkdir(parents=True, exist_ok=True)
    bad_bzl = root / "bazel" / "zz_census_nt.bzl"
    bad_bzl.write_text('CENSUS_INPUT_BY_LABEL = {"//tests/unit:test_a": ["x"]}\n', encoding="utf-8")
    lint = _load_sibling("gazelle_scope_lint.py", "census_nt_lint")
    hand_bad = lint._hand_table_violations(root)
    bad_bzl.unlink()
    clean_after_remove = lint._hand_table_violations(root)
    return {"ok": bool(hand_bad) and not clean_after_remove, "injected_red": bool(hand_bad), "removed_green": not clean_after_remove}


if __name__ == "__main__":
    import sys
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).absolute().parents[2]
    res = evaluate_census(root)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    sys.exit(0 if res["ok"] else 1)
