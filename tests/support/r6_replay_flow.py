"""SEE-1695 §SPEC-002/007/008：c3r6 case_b / case_d / case_e 录制回放共享流程。

驱动脚本（tests/integration/record_c3r6_replay.py）、真机重录比对用例与
快车道回放用例的单一出处：项目小夹具组装、模板基线（串行 --jobs 1）、
场景步（in-process CLI + 接缝）、录制件组装与重录比对。场景步与
test_c3r6_fakekill_see1631.py 的原断言逐字对应（断言不减、不放宽）。

执行形态（断言映射表登记项）：mutation 显式 --jobs 1——录制回放要求
entry 序确定（executor 并行是 ProcessPool 进程级并发，进程内接缝只在
串行进程内生效）；并行路径判定语义由 test_default_parallel_see1413 等
专属用例覆盖，本模块三个场景的断言对象（判定面、skip-red marked、
增量/全量一致性）与并行度无关。
"""


from __future__ import annotations

import io
import json
import os
import shutil
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tests.support import replay_seam as rs
from tests.support.real_godot import (
    RealProjectTemplate,
    engine_import_project,
    gut_addon_src,
)

TESTS_DIR = Path(__file__).parents[1]

RECORDINGS_DIR = TESTS_DIR / "unit" / "recordings" / "c3r6"

# 与 test_c3r6_fakekill_see1631._MODULE_ENV_KEYS 同契约（本模块为录制
# 回放侧单一出处；原模块的子进程面继续使用其自己的拷贝）。执行路由
# 保持产品默认（常驻 worker 默认启用，R-DW6）：录制侧录真实常驻腿
# （WorkerSession.run_leg 接缝），回放侧逐腿喂回录制结果、会话状态机
# 由产品代码真实运行。
CASE_ENV_KEYS = {
    "GQT_MEASUREMENT_GHERKIN_DISABLED": "1",
    "GQT_MUTATION_BASELINE_SOURCE": "map",
    "GQT_ATTRIBUTION_MAP_MODE": "auto",
    "GQT_ATTRIBUTION_MAP": "",
}


class RegisteredGlobalsEnv:
    """W2（SEE-1695 §SPEC-017，CI order 门 G5 探针实证）：进程内
    cli.main 会改写**登记的产品模块全局**（runner._BASELINE_RED_MAP 等
    ——tests.ci.isolation_probe.GLOBALS_REGISTRY 登记面），已知键表
    env 还原挡不住。with 体内生效、退出按**原始对象引用**精确回填
    （同进程同对象，无需有损序列化；探针的 _canonical 只用于比对，
    对 set[tuple] 有 str() 有损形态，不可作还原源）。
    baseline：可选外部基线（如夹具 cli 前捕获）——给出时还原到它而非
    进入时快照（模块夹具在首个用例协议窗内弄脏全局时，必须还原到
    窗外基线才能闭合探针的 before/after 口径）。"""

    def __init__(self, baseline: "dict | None" = None):
        self._baseline = baseline
        self._snapshot: dict | None = None

    def __enter__(self):
        self._snapshot = self._baseline \
            if self._baseline is not None else _registered_globals_raw()
        return self

    def __exit__(self, *exc):
        if self._snapshot is None:
            return False
        import copy
        import importlib

        for (mod_name, attr), value in self._snapshot.items():
            # §SPEC-028（M5 hardener）：回填深拷贝——按原始对象引用回填
            # 挡不住「原地修改登记全局而不重新绑定」的产品路径（对象
            # 还是同一个，写回即写回脏态）；深拷贝让还原永远落到捕获
            # 时的干净内容。
            setattr(importlib.import_module(mod_name), attr,
                    copy.deepcopy(value))
        return False


def _registered_globals_raw() -> dict:
    from tests.ci.isolation_probe import GLOBALS_REGISTRY
    import copy
    import importlib

    out = {}
    for mod_name, attr in GLOBALS_REGISTRY:
        mod = importlib.import_module(mod_name)
        try:
            # 捕获即深拷贝：基线持有引用时，产品 cli 原地修改会连基线
            # 一起弄脏（还原恒写回脏态）——see1691 的 _G5_BASELINE 与
            # RegisteredGlobalsEnv 缺省基线同源，此处置一处两头生效。
            out[(mod_name, attr)] = copy.deepcopy(getattr(mod, attr))
        except AttributeError:
            out[(mod_name, attr)] = None  # 登记面缺席——回填 None 同态
    return out


class CaseEnv:
    """场景步进程内 env 面：CASE_ENV_KEYS + 隔离 HOME/XDG/TMPDIR，
    with 体内生效、退出**全量 environ 快照还原**（SEE-1695 §SPEC-017：
    进程内 cli.main 会写产品侧 GQT_* 开关且不止已知键——CI order 门
    G5 逐用例 env 探针实证 14 条泄漏；已知键表还原挡不住，必须快照）。
    快车道与驱动脚本共用同一保护。

    §SPEC-028（M5 hardener）：隔离目录建齐（home/tmp/xdg 三族）——
    此前只设 env 不建目录，隔离只在子进程层成立。
    SEE-1705 收口二（§SPEC-005④）：进程内 tempfile 跟随隔离的 TMPDIR
    （进入时把 tempfile 进程级缓存指到隔离 tmp，退出复原到进入前值）；
    录制与回放两侧同行为（原「已披露残留」的缓存回落差异随本轮重录
    闭合）。"""

    def __init__(self, home_root: Path, godot_bin: str | None):
        self._home = home_root
        self._godot = godot_bin
        self._snapshot: dict | None = None
        self._tempfile_prev = None

    def _set(self, key: str, value: str) -> None:
        os.environ[key] = value

    def __enter__(self):
        import tempfile as _tempfile

        # 全量快照（G5 探针口径）：退出时 os.environ 精确回到进入前
        self._snapshot = dict(os.environ)
        self._tempfile_prev = _tempfile.tempdir
        for key, value in CASE_ENV_KEYS.items():
            self._set(key, value)
        self._set("GQT_AUTO_IMPORT", "0")
        for sub in (("home",), ("tmp",), ("xdg", "data"), ("xdg", "config"),
                    ("xdg", "cache")):
            (self._home.joinpath(*sub)).mkdir(parents=True, exist_ok=True)
        self._set("HOME", str(self._home / "home"))
        self._set("XDG_DATA_HOME", str(self._home / "xdg" / "data"))
        self._set("XDG_CONFIG_HOME", str(self._home / "xdg" / "config"))
        self._set("XDG_CACHE_HOME", str(self._home / "xdg" / "cache"))
        self._set("TMPDIR", str(self._home / "tmp"))
        if self._godot:
            self._set("GQT_GODOT_BIN", self._godot)
        _tempfile.tempdir = str(self._home / "tmp")
        return self

    def __exit__(self, *exc):
        if self._snapshot is not None:
            os.environ.clear()
            os.environ.update(self._snapshot)
            self._snapshot = None
        import tempfile as _tempfile

        _tempfile.tempdir = self._tempfile_prev
        return False


def _cli_inproc(argv: list, project_root: Path) -> tuple:
    """进程内 CLI（c3r13 `_run_entry` 同形态）；接缝在进程内生效的前提。"""
    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.cli_preflight as cli_preflight_mod

    saved = cli_preflight_mod._bootstrap_import_or_contract
    cli_preflight_mod._bootstrap_import_or_contract = lambda *a, **k: None
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli_mod.main([*argv, "--project-root", str(project_root)])
    finally:
        cli_preflight_mod._bootstrap_import_or_contract = saved
    return rc, out.getvalue(), err.getvalue()


def _counts(out: str) -> dict:
    d = json.loads(out)
    s = d.get("summary") or {}
    return {k: s.get(k) for k in ("mutants", "killed", "survived", "suspect")}


def _marked_of(err: str) -> str:
    m = __import__("re").search(r"skip-red marked=(\d+)/(\d+)", err)
    return f"{m.group(1)}/{m.group(2)}" if m else "none"


# ────────────────────────── 项目小夹具（与 r6 模板同内容） ──────────────────────────

def build_case_project(proj: Path) -> None:
    """r6 Leader 式小夹具组装（单一出处：test_c3r6_fakekill_see1631 的
    模板夹具与本录制流共用；目录型白名单 src/ + data/，绿测 + 恒红 +
    填充脚本；引擎导入与基线 mutation 不在此，由模板流程单点执行）。"""
    gut = gut_addon_src()
    if gut is None:
        raise RuntimeError(
            "real GUT addon unavailable — 设 GQT_FORMS_GUT_DIR")
    (proj / "src").mkdir(parents=True)
    (proj / "data").mkdir()
    (proj / "tests").mkdir()
    (proj / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="r6"\n'
        'config/features=PackedStringArray("4.6")\n')
    (proj / "src" / "calc_sign.gd").write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n\tif x > 0:\n"
        "\t\treturn 1\n\tif x < 0:\n\t\treturn -1\n\treturn 0\n\n"
        "func gate(v: int) -> bool:\n\tif v >= 10:\n\t\treturn true\n"
        "\treturn false\n")
    (proj / "data" / "table.csv").write_text("k,v\n")
    (proj / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "dir", "value": "src"},
                                   {"kind": "dir", "value": "data"}]}}))
    (proj / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests"], "include_subdirs": True,
         "prefix": "test_"}))
    (proj / "tests" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://src/calc_sign.gd")\n'
        "func test_pos():\n\tassert_eq(C.new().sign(5), 1)\n"
        "func test_neg():\n\tassert_eq(C.new().sign(-3), -1)\n"
        "func test_zero():\n\tassert_eq(C.new().sign(0), 0)\n")
    (proj / "tests" / "test_red_always.gd").write_text(
        'extends GutTest\nconst C = preload("res://src/calc_sign.gd")\n'
        "func test_red_always():\n\tassert_eq(C.new().sign(7), 1)\n"
        '\tfail_test("always red")\n')
    for i in range(3):
        (proj / "tests" / f"test_fill_{i:02d}.gd").write_text(
            "extends GutTest\nfunc test_fill():\n\tassert_eq(1, 1)\n")
    shutil.copytree(gut, proj / "addons" / "gut")
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    install_recipe(proj)
    ensure_addon_metadata(proj)


def build_serial_template(workspace: Path, godot_bin: str,
                          env: dict) -> tuple[Path, dict]:
    """模板流程（真机）：组装 + 引擎导入 + 串行基线 mutation；返回
    （模板项目根, base_counts）。基线取串行 --jobs 1——场景步的
    mutation 同为串行，断言面（counts == base）同构对齐。
    冻结（RealProjectTemplate 工厂）不在此步——由调用方执行，S3 白名单
    要求工厂调用在消费夹具可见。"""
    proj = workspace / "proj"
    build_case_project(proj)
    engine_import_project(proj, godot_bin=godot_bin, env=env, timeout=600)
    rc, out, err = _cli_inproc(
        ["mutation", "src/calc_sign.gd", "--select", "full",
         "--auto-prepare", "--jobs", "1"], proj)
    assert rc in (0, 1), (rc, err[-500:], out)
    base = _counts(out)
    assert base["killed"] and base["survived"], (base, err[-300:], out)
    return proj, base


def retarget_map_root(proj: Path) -> None:
    """克隆落点迁移（SEE-1684 原子化同款）：map 的 project_root 改写为
    克隆路径——纯路径迁移，不改任何判定字段。"""
    p = proj / ".qa-cache" / "attribution-map.json"
    if not p.is_file():
        return
    doc = json.loads(p.read_text(encoding="utf-8"))
    if doc.get("project_root") != str(proj):
        doc["project_root"] = str(proj)
        p.write_text(json.dumps(doc, ensure_ascii=False),
                     encoding="utf-8")


# ────────────────────────── 场景步（断言数据采集面） ──────────────────────────

_GD_NOCOV = ('extends GutTest\nfunc test_new_red_nocov():\n'
             '\tfail_test("no production touch")\n')
_GD_COV = ('extends GutTest\nconst C = preload("res://src/calc_sign.gd")\n'
           "func test_new_red_cov():\n\tassert_eq(C.new().gate(11), true)\n"
           '\tfail_test("touches production")\n')
_GD_MIXED = ('extends GutTest\nconst C = preload("res://src/calc_sign.gd")\n'
             "func test_mixed_pass():\n\tassert_eq(C.new().gate(11), true)\n"
             'func test_mixed_fail():\n\tfail_test("mixed fail")\n')


def _renew(proj: Path, run_cli) -> None:
    """SEE-1771 r5：run/measure 侧零续新——续新唯一入口 refresh 阶梯
    （`measure map-update`），旧「coverage 自动续新」回放步随语义退役；
    显式刷新后 coverage 只读消费。"""
    rc, out, err = run_cli(["measure", "map-update"])
    assert rc == 0, (rc, err[-400:], out)
    rc, out, err = run_cli(
        ["measure", "coverage", "src/calc_sign.gd", "--min-percent", "10"])
    assert rc == 0, (rc, err[-400:], out[:200])


def _verdict_entry(proj: Path, needle: str) -> "dict | None":
    from godot_qa_toolkit.attrmap import ledger_entry as le
    for r in le.record_query(str(proj)).get("records") or []:
        if needle in str(r.get("identity")) and r.get("arm") == "gut_full" and r.get("lane") == "test":
            out = {"verdict": r.get("verdict"),
                   "script": r.get("verdict_script") or r.get("script")}
            if r.get("classification") is not None:
                out["classification"] = r.get("classification")
            return out
    return None


def _tv_get(tv: dict, basename_key: str) -> "dict | None":
    script, _, name = basename_key.partition("::")
    for k, v in tv.items():
        ks, _, kn = k.partition("::")
        if Path(ks).name == script and kn == name:
            return v
    return None


def _mutation_and_marked(proj: Path, run_cli) -> tuple[dict, str]:
    rc, out, err = run_cli(
        ["mutation", "src/calc_sign.gd", "--select", "full",
         "--auto-prepare", "--jobs", "1"])
    return _counts(out), _marked_of(err)


def steps_case_b(proj: Path, run_cli) -> dict:
    """情况 B（原 case_b 断言数据采集）：触达产品代码的新失败测试——
    补表条目 script 为完整 res:// 路径，判定数字与基线一致，marked=3/3。"""
    (proj / "tests" / "test_new_red_nocov.gd").write_text(_GD_NOCOV)
    (proj / "tests" / "test_new_red_cov.gd").write_text(_GD_COV)
    _renew(proj, run_cli)
    entry = _verdict_entry(proj, "test_new_red_cov")
    counts, marked = _mutation_and_marked(proj, run_cli)
    return {"entry": entry, "counts": counts, "marked": marked}


def steps_case_d(proj: Path, run_cli) -> dict:
    """C3-R8 退回2（原 case_d）：新增脚本通过与失败并存逐测试落表；
    增量 map 与全量重建 map 的 mutation 判定一致且 killed/survived 双侧
    在场。"""
    import shutil
    from godot_qa_toolkit.attrmap import ledger_entry as le
    
    (proj / "tests" / "test_r8_mixed.gd").write_text(_GD_MIXED)
    _renew(proj, run_cli)
    tv = {r["identity"]: {"verdict": r.get("verdict")}
          for r in le.record_query(str(proj)).get("records") or []
          if r.get("lane") == "test"}
    mixed_pass = _tv_get(tv, "test_r8_mixed.gd::test_mixed_pass")
    mixed_fail = _tv_get(tv, "test_r8_mixed.gd::test_mixed_fail") or {}
    
    
    def _run_counts() -> dict:
        rc, out, err = run_cli(
            ["mutation", "src/calc_sign.gd", "--select", "full",
             "--auto-prepare", "--mutate-all", "--budget", "60",
             "--timeout", "120", "--jobs", "1"])
        assert rc in (0, 1), err[-400:]
        return _counts(out)
    
    
    inc_counts = _run_counts()
    shutil.rmtree(proj / ".qa-cache" / "ledger-v1", ignore_errors=True)
    full_counts = _run_counts()
    return {"mixed_pass": mixed_pass, "mixed_fail": mixed_fail,
            "inc_counts": inc_counts, "full_counts": full_counts}


def steps_case_e(proj: Path, run_cli) -> dict:
    """C3-R9 退回2（原 case_e）：默认行选面无 baseline_map_mismatch 整批
    作废；可杀判定与 --select full 一致、killed > 0。"""
    def _run(extra: list) -> tuple:
        rc, out, err = run_cli(
            ["mutation", "src/calc_sign.gd", "--mutate-all", "--budget",
             "60", "--timeout", "120", "--jobs", "1", *extra])
        assert rc in (0, 1), (rc, err[-300:])
        assert "baseline_map_mismatch" not in err, err[-300:]
        return _counts(out), err
    line_counts, line_err = _run([])
    full_counts, full_err = _run(["--select", "full", "--auto-prepare"])
    return {"line_counts": line_counts, "full_counts": full_counts,
            "line_err_mismatch": "baseline_map_mismatch" in line_err,
            "full_err_mismatch": "baseline_map_mismatch" in full_err}


STEPS = {"case_b": steps_case_b, "case_d": steps_case_d,
         "case_e": steps_case_e}


# ────────────────────────── 录制 / 回放 / 重录比对 ──────────────────────────

def build_serial_template_files(workspace: Path, godot_bin: str,
                                env: dict) -> tuple:
    """模板文件态（未冻结）：组装 + 引擎导入 + 串行基线 mutation + 快照。
    返回 (模板项目根, base_counts, snapshot)；冻结由调用方以
    RealProjectTemplate 工厂执行（S3 白名单要求工厂调用可见）。"""
    with CaseEnv(workspace / "home-build", godot_bin):
        proj, base = build_serial_template(workspace, godot_bin, env)
        snapshot = rs.snapshot_template(proj)
        return proj, base, snapshot


def build_serial_template_state(workspace: Path, godot_bin: str,
                                env: dict) -> tuple:
    """模板态构建（R4/R5：模板流程一次、多条用例共享）：文件态 + 工厂
    冻结。返回 (冻结模板项目根, base_counts, snapshot,
    RealProjectTemplate)。"""
    proj, base, snapshot = build_serial_template_files(
        workspace, godot_bin, env)
    template = RealProjectTemplate(proj, godot_bin)
    return proj, base, snapshot, template


def build_template_manifest(snapshot: dict, clone_root: str,
                            workspace: str) -> dict:
    """模板件（R5：仓内只存一份快照）。`content_classes` 逐类写明该内容
    被回放的哪一步消费（§SPEC-008 R5）。"""
    return {
        "schema": rs.REPLAY_SCHEMA,
        "role": "template",
        "normalize_roots": {"root": clone_root, "home": workspace},
        "template_snapshot": snapshot,
        "snapshot_content_sha256": rs.snapshot_content_digest(snapshot),
        "template_fingerprint": rs.template_fingerprint(
            snapshot, clone_root, workspace),
        "content_classes": {
            ".godot/": "prewarm 证明 digest 比对的核对对象——回放 renew/"
                       "mutation 腿的 fresh_skip 判定消费",
            ".qa-cache/gqt-prewarm/proof.json":
                "prewarm fresh_skip 判据（与 .godot 树 digest 对账）",
            ".qa-cache/attribution-map.json":
                "map 新鲜判定（recipe/toolchain 哈希）、verdict 表、"
                "arms 行事实与增量台账——续新与 mutation 判定面消费",
            ".qa-cache/gqt-mutation-cost-priors.json":
                "自适应超时锚（mutation 腿 timeout 计划）",
            ".qa-cache/ledger-v1/":
                "账本本体（heads.json 指针/元数据与 objects/ 记录对象）——"
                "回放侧产品账本路径消费：写回归属（ingest_writeback）、"
                "写后新鲜读门（collect_ledger_record_mismatches）与旧图投影/"
                "导出（ledger_projection）；不在语义指纹内（D-017）",
            ".qa-cache/attr-durations-latest.json":
                "逐身份耗时摘要——回放侧账本写回消费（ledger_ingest 读时间窗"
                "摘要取 duration_s）；不在语义指纹内（D-017）",
            "src/ data/ tests/ project.godot .gutconfig.json "
            ".gqt-scope.json":
                "产品文件读取面（契约解析、faces、测试面列举）",
            "addons/gut/{plugin.cfg,version.cfg,gut.gd}":
                "recipe 工具链面哈希与直驱宿主可用性检查",
            ".gqt-attr-select/": "选择面目录（增量续新的归属选面复用）",
        },
    }


def record_case_on_template(case: str, workspace: Path, godot_bin: str,
                            template_proj: Path, snapshot: dict, base: dict,
                            template_obj, generated_by: str,
                            globals_baseline: "dict | None" = None) -> dict:
    """在共享模板的克隆上录制单条用例（R4：模板流程不重复）；用例件不
    携带快照（R5），语义摘要绑定模板语义指纹。指纹的归一根与模板件同组
    （模板构建的 proj/workspace）——快照内容归一是同一口径才能绑定。
    globals_baseline（W2/G5）：登记全局的还原基线——传夹具 cli 前捕获
    的快照时，协议窗结束的还原落在窗外干净态（CI 探针 before/after
    逐用例闭合）；缺省还原到进入时快照（本地直跑形态）。"""
    from godot_qa_toolkit.gutexec.engine import detect_binary_kind

    with CaseEnv(workspace / f"home-{case}", godot_bin), \
            RegisteredGlobalsEnv(globals_baseline):
        clone = template_obj.clone(workspace / f"rec-{case}")
        retarget_map_root(clone)
        entries: list = []
        with rs.record_seams(entries, str(clone), str(workspace)):
            data = STEPS[case](clone, lambda a: _cli_inproc(a, clone))
        return {
            "schema": rs.REPLAY_SCHEMA,
            "role": "case",
            "case": case,
            "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
            "provenance": {**rs.capture_provenance(
                godot_bin, gut_addon_src()),
                "binary_kind": detect_binary_kind(),
                "generated_by": generated_by},
            "base_counts": base,
            "template_fingerprint": rs.template_fingerprint(
                snapshot, str(template_proj), str(workspace)),
            "entries": entries,
            "case_data": data,
            "semantic_digest": None,
        }


def finalize_manifest(manifest: dict) -> dict:
    manifest["semantic_digest"] = rs.semantic_digest(manifest)
    return manifest


def finalize_template_manifest(template: dict) -> dict:
    """模板件落盘前自检（写入时即校验自洽，防坏件入库）。"""
    rs.verify_template_state(template, "template@write-time")
    return template


def _version_stub(home_root: Path, godot_version: str) -> str:
    """版本保真 stub：`--version` 回答录制时的引擎身份字符串——recipe
    工具链面哈希覆盖 godot --version 的首行输出，回放必须保真以维持
    fresh 判定语义。§SPEC-028（M5 hardener）：其余参数一律非零退出并
    在 stderr 具名——回放零引擎，stub 被以其它参数调用即漏接缝；原
    「exit 0 空输出」形态下，把 rc=0 空输出当成功的调用（如导入腿）
    会静默假绿。"""
    bin_dir = home_root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "godot"
    stub.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then\n'
        f'  echo "{godot_version}"\n'
        "  exit 0\n"
        "fi\n"
        'echo "replay-stub: unexpected engine invocation (missed seam):'
        ' $*" >&2\n'
        "exit 127\n", encoding="utf-8")
    stub.chmod(0o755)
    return str(stub)


TEMPLATE_PATH = RECORDINGS_DIR / "template.json"


def load_template_checked() -> dict:
    """模板件加载与自检（R3，§SPEC-008）：从快照全文重算内容摘要与语义
    指纹并逐项核对——只改指纹或只改快照任一文件都具名拒绝。"""
    template = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
    if template.get("role") != "template":
        raise RuntimeError(
            f"replay template: unexpected role {template.get('role')!r}")
    rs.verify_template_state(template, "shared-template")
    return template


def load_recording_checked(case: str) -> dict:
    """用例件加载与自检（§SPEC-008）：用例语义摘要自检 + 模板件自检 +
    case↔template 指纹绑定核对；返回合并了 template_snapshot 的视图
    （run_case_replay 消费面不变）。"""
    manifest = rs.load_recording(RECORDINGS_DIR / case)
    rs.verify_manifest(manifest, case)
    template = load_template_checked()
    if manifest.get("template_fingerprint") \
            != template.get("template_fingerprint"):
        raise RuntimeError(
            f"replay recording {case}: template_fingerprint does not "
            f"bind to the shared template — 用例与模板不配套（各自被改动"
            f"或跨版本携带）")
    return {**manifest, "template_snapshot": template["template_snapshot"]}


def run_case_replay(case: str, manifest: dict, proj: Path,
                    home_root: Path, godot_bin: str | None = None) -> dict:
    """快车道回放：物化模板快照 → 接缝 replay → 同一场景步函数。

    引擎身份两项保真（_probe_toolchain / detect_binary_kind 消费）：
    - `--version` 由版本 stub 回答录制时的引擎身份字符串；
    - binary_kind 预置录制值（engine 模块级缓存，全部导入点共用）——
      stub 脚本会被 `_kind_of_executable` 判成 win64 回落，平台分支
      语义（user:// / sink 路径处理）必须与录制侧同通道。"""
    rs.materialize_template(proj, manifest["template_snapshot"])
    retarget_map_root(proj)
    stub = _version_stub(home_root,
                         manifest["provenance"]["godot_version"])
    from godot_qa_toolkit.gutexec import engine as _engine

    saved_kind = _engine._BINARY_KIND_CACHE
    _engine._BINARY_KIND_CACHE = manifest["provenance"]["binary_kind"]
    try:
        with rs.replay_seams(manifest, str(proj), str(home_root)) as h, \
                CaseEnv(home_root, godot_bin or stub), \
                RegisteredGlobalsEnv():
            # SEE-1726 CI 修复：环境身份就位后（版本 stub = 录制值、gqt
            # 安装元数据 = 运行值）对齐嵌入 map 的工具链哈希——必须在此
            # 窗口内重算（物化期算会吃到 CaseEnv 之外的引擎身份）。
            rs.realign_template_map_toolchain(proj)
            # SEE-1813 §SPEC-018：账本与地图同哲学对齐（见函数说明）。
            realign_ledger_toolchain(proj)
            data = STEPS[case](proj, lambda a: _cli_inproc(a, proj))
        # 披露必须在 harness __exit__ 之后取（__exit__ 才写入
        # disclosure.runtime_entries / consumed_order；窗口内取恒为
        # None 回落空披露——HIGH-2 修复）。
        finalize_replay_disclosure(manifest, h)
        return data
    finally:
        _engine._BINARY_KIND_CACHE = saved_kind


def finalize_replay_disclosure(manifest: dict, harness) -> dict:
    """回放窗口内采集披露（SEE-1823 D-002）：sequence_diff /
    unconsumed_entries / order_changed 打印为可核查的 JUnit 行，并存
    最近一次披露。"""
    disclosure = replay_disclosure_of(manifest, harness)
    print("[replay disclosure] " + json.dumps(
        disclosure, ensure_ascii=False))
    return disclosure


REPLAY_DISCLOSURE_KEY = "replay_disclosure"


def replay_disclosure_of(manifest: dict, harness=None) -> dict:
    """回放披露块：录制序 vs 本次运行真实消费序的归一化 sequence_diff
    （HIGH-2 修复：不再自比恒空）+ 消费统计 + order_changed。非语义
    变化进披露不判红。"""
    summary = harness.disclosure.summary() \
        if getattr(harness, "disclosure", None) else {}
    stored_entries = rs._digest_normalized_entries(manifest)
    runtime_entries = rs._digest_normalized_entries(
        {"entries": getattr(harness.disclosure, "runtime_entries", [])}) \
        if getattr(harness, "disclosure", None) else stored_entries
    return {
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "sequence_diff": rs.sequence_diff(stored_entries, runtime_entries),
        "consumed_entries": summary.get("consumed_entries",
                                        len(stored_entries)),
        "runtime_entries": summary.get("runtime_entries",
                                       len(runtime_entries)),
        "total_entries": summary.get("total_entries", len(stored_entries)),
        "unconsumed_entries": summary.get("unconsumed_entries") or [],
        "order_changed": bool(summary.get("order_changed")),
    }


def _realign_ledger_record(root, table, ident, key) -> "str | None":
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap.ledger_key import compute_record_key

    obj = ls.read_object(str(root), key)
    if not isinstance(obj, dict):
        return None
    arm = str(obj.get("arm") or ls.arm_of_identity(ident))
    lane = str(obj.get("lane") or (
        "script" if table == "script_heads" else "test"))
    env = toolchain_face.env_subkeys(str(root), arm, lane)
    new = dict(obj, env_subkey=env)
    new["key"] = compute_record_key(
        obj.get("identity", ident), obj.get("command_shape"),
        obj.get("input_files") or {}, env_subkey=env)
    if new["key"] == key and obj.get("env_subkey") == env:
        return None
    ls.write_object(str(root), new)
    return new["key"]


def _realign_heads_meta(heads: dict, root: Path) -> dict:
    current = rs._current_toolchain_report_hash(root)
    if current and (heads.get("meta") or {}).get(
            "report_recipe_hash") != current:
        return {"report_recipe_hash": current}
    return {}


def _collect_realign_updates(heads: dict, root: Path) -> dict:
    updates = {"method_heads": {}, "script_heads": {}}
    for table in ("method_heads", "script_heads"):
        for ident, key in (heads.get(table) or {}).items():
            new_key = _realign_ledger_record(root, table, ident, key)
            if new_key is not None:
                updates[table][ident] = new_key
    return updates


def realign_ledger_toolchain(root: Path) -> None:
    """SEE-1806：回放时账本的环境子键对齐（三层子键版；与
    ``realign_template_map_toolchain`` 同一哲学，产品代码零改动）。

    回放环境与录制值不同（版本升级/换路径/换环境）时，账本记录的
    ``env_subkey`` 与重算 key 判定会失配 → 回放走未录制的引擎腿。这里按
    当前三层 provider 重写每条记录的 ``env_subkey`` 与重算 key，并同步
    更新 heads 两张指针表（``env_subkey`` 变化的记录指针一并更新），不
    依赖 ``meta.env_subkeys``；有当前工具链身份时对齐 heads meta 的
    ``report_recipe_hash``。无账本或记录对象缺席 → 保持原样不伪造。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    heads = ls.read_heads(str(root))
    if heads is None:
        return
    updates = _collect_realign_updates(heads, root)
    meta_update = _realign_heads_meta(heads, root)
    if meta_update or any(updates.values()):
        ls.merge_heads(str(root), {**{k: v for k, v in updates.items() if v},
                                   "meta": meta_update})



# SEE-1823 D-002：比对与差异账单源迁 replay_compare（本模块薄再导出）。
from tests.support.replay_compare import (  # noqa: E402,F401
    compare_or_disclose,
    compare_recordings,
    diff_account,
    last_disclosure as last_replay_disclosure,
)
