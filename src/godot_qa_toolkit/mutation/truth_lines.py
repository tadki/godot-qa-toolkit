"""SEE-1594 BTIDY（零行为拆分）：truth-select 行级/物化/运行时归属支撑——
行规格解析、行→脚本集、脚本路径解析、选择目录物化与 RuntimeOwnership。
自 truth_select.py 原行段物理迁移；truth_select 侧以导入绑定保持既有
引用面（CLI 才是公开接口，内部路径迁移不构成契约变更）。"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

# SELECT_ROOT 真源迁至本模块（低层）：truth_select 反向导入本模块，形成
# 单向依赖——truth_lines ↔ truth_select 的顶层互导在任一模块作为「首个
# 加载入口」时爆环（SEE-1623 QA FAIL：CLI 启动先加载 truth_lines →
# truth_select → truth_lines 部分初始化 → ImportError）。
SELECT_ROOT = ".gqt-attr-select"   # 根级点目录：影子树会携带（.qa-cache 被排除）

def _ts():
    """运行时经 truth_select 模块属性解析（避免循环导入）。"""
    import godot_qa_toolkit.mutation.truth_select as _m

    return _m


def parse_lines_spec(spec: str) -> list[int]:
    """`--lines` 规格解析：单行 / 连续区间 / 多段区间（逗号分隔）。

    `"42"` / `"10-20"` / `"10-20,30,35-40"` → 去重升序行号列表。
    非法形态（非整数 / 倒序区间 / 非正行号 / 空规格）→ ValueError
    （CLI 按参数错误契约转 ok=false，不与"无位点"混淆）。"""
    lines: set[int] = set()
    for seg in str(spec).split(","):
        seg = seg.strip()
        if not seg:
            raise ValueError(f"invalid --lines segment (empty): {spec!r}")
        if "-" in seg:
            lo_s, _, hi_s = seg.partition("-")
            # SEE-1623 M4：裸 int() 转换把 Python 异常文本（invalid
            # literal...）泄漏给用户——转换失败转可读用法提示。
            try:
                lo, hi = int(lo_s), int(hi_s)
            except ValueError:
                raise ValueError(
                    f"invalid --lines range {seg!r} (need integer "
                    f"endpoints lo-hi)") from None
            if lo <= 0 or hi < lo:
                raise ValueError(
                    f"invalid --lines range {seg!r} (need 1<=lo<=hi)")
            lines.update(range(lo, hi + 1))
        else:
            try:
                n = int(seg)
            except ValueError:
                raise ValueError(
                    f"invalid --lines value {seg!r} (need a positive "
                    f"integer line number)") from None
            if n <= 0:
                raise ValueError(f"invalid --lines value {seg!r} (need >=1)")
            lines.add(n)
    if not lines:
        raise ValueError(f"empty --lines spec: {spec!r}")
    return sorted(lines)

def _line_script_sets(pack: dict, lines: set[int]) -> dict[int, set[str]]:
    """行 → 触达它的测试脚本 basename 集合（B08-1：入参改账本覆盖包）。

    test 车道（pack.line_scripts）∪ script 车道（pack.script_rows，
    before_all 等脚本级执行同样是该脚本的测试面）。行不在任何行事实 =
    空集 = no_mapped_tests。身份两侧统一 basename。"""
    out: dict[int, set[str]] = {}
    for ln_s, scripts in (pack.get("line_scripts") or {}).items():
        ln = int(ln_s)
        if ln not in lines:
            continue
        out.setdefault(ln, set()).update(Path(s).name for s in scripts)
    for script, lns in (pack.get("script_rows") or {}).items():
        for ln in (lns or []):
            if int(ln) in lines:
                out.setdefault(int(ln), set()).add(Path(script).name)
    return out

def line_identity_sets(pack: dict,
                       lines: set[int]) -> "tuple[dict[int, list[str]], set[str]]":
    """行 → test 身份列表（test 车道，身份级）∪ 组内 script 车道脚本集。

    B08-1：入参改账本覆盖包（pack.test_rows = `{identity: [行]}`，先反
    转为行键再按请求行过滤）。SEE-1610 §SPEC-IMPL：test 级 allowlist
    数据源——identities 供 [script, name] 保留对；script 车道脚本
    （before_all 等脚本级触达）以整脚本保留（"*"），不可 test 级收窄
    （lane 侧归一 basename，与组签名 basename 同口径——消费端再归一）。"""
    out: dict[int, list[str]] = {}
    lane: set[str] = set()
    by_line: dict[int, list[str]] = {}
    for ident, lns in (pack.get("test_rows") or {}).items():
        for ln in (lns or []):
            slot = by_line.setdefault(int(ln), [])
            if ident not in slot:
                slot.append(ident)
    for ln in sorted(lines):
        for ident in by_line.get(ln, ()):
            slot = out.setdefault(ln, [])
            if ident not in slot:
                slot.append(ident)
    for script, lns in (pack.get("script_rows") or {}).items():
        for ln in (lns or []):
            if int(ln) in lines:
                lane.add(Path(script).name)
    return out, lane


def _resolve_script_paths(by_name: dict,
                          names) -> "tuple[list[str], list[str]]":
    """basename → tests 树路径解析（缺失名跳过、多路径记歧义）。

    返回 (scripts, ambiguous)，歧义由调用方 fail-loud。行级选面的两个
    消费点（resolve_line_group_selection / executor._line_group_chunks）
    单源共用；scripts 顺序为 sorted(names)，materialize_selection 内部
    再排序，物化产物与传入顺序无关。"""
    scripts: list[str] = []
    ambiguous: list[str] = []
    for name in sorted(names):
        paths = by_name.get(name)
        if not paths:
            continue
        if len(paths) > 1:
            ambiguous.append(name)
        scripts.extend(paths)
    return scripts, ambiguous

def materialize_selection(project_root: str, scripts: list[str]) -> str:
    """选择目录：每个脚本一个同名 extends 包装（GUT 继承收集，身份=原名）。

    目录按脚本集内容哈希命名，已存在即复用（幂等）；返回 res:// 目录。"""
    sel_id = hashlib.sha1(
        "\n".join(sorted(scripts)).encode("utf-8")).hexdigest()[:12]
    root = Path(project_root)
    sel_fs = root / SELECT_ROOT / sel_id
    if not sel_fs.is_dir():
        sel_fs.mkdir(parents=True, exist_ok=True)
        for res_path in sorted(scripts):
            if not res_path.startswith("res://"):
                continue
            name = res_path.rsplit("/", 1)[-1]
            wrapper = sel_fs / name
            if wrapper.exists():
                continue
            wrapper.write_text(
                f'extends "{res_path}"\n', encoding="utf-8")
    return f"res://{SELECT_ROOT}/{sel_id}/"

class RuntimeOwnership:
    """kill 证书归属：测试名 → 脚本（来自新鲜账本身份；歧义/缺失 → None）。

    B08-1：构造改 `(project_root, identities)`——identities 为账本当前
    GUT 身份集（调用方经 `ledger_entry.record_query` 取；含 `::` 的身份
    参与按名归属，整脚本/gherkin 形态不参与，与旧图口径一致）。
    无映射或过期时由调用方传 None —— 证书不产出（fail-safe 只偏向重跑），
    不与静态归属索引混用（A09 后静态索引已退役）。"""

    __test__ = False

    def __init__(self, project_root: str, identities):
        self.project_root = str(Path(project_root).resolve())
        self._by_name: dict[str, set[str]] = {}
        for identity in (identities or ()):
            identity = str(identity)
            if "::" not in identity:
                continue
            script, _, name = identity.partition("::")
            self._by_name.setdefault(name, set()).add(script)
        self._name_to_path = _ts()._test_scripts_by_name(self.project_root)

    def owner_of(self, test_name: str) -> str | None:
        owners = self._by_name.get(test_name)
        if not owners or len(owners) != 1:
            return None
        script = next(iter(owners))
        # SEE-1667 R-BUG-3：真建图身份的脚本段是 res:// 全路径
        # （attribution._ATTRIBUTION_IDENTITY），basename 索引按文件名
        # 反查两形态归一（function_tests 的 C3-R21 D2 同型先例）——
        # 修前真图形态整串查空，证书恒不签发，差分复用静默失效。
        paths = self._name_to_path.get(Path(script).name, ())
        if len(paths) != 1:
            return None
        return paths[0]

def ownership_for(project_root: str, target_file: str):
    """新鲜账本 → RuntimeOwnership；无新鲜账本/解析异常 → None（A09）。

    None = 不产出 kill 证书 → killed 保守重跑（fail-safe 只偏向重跑）。
    解析异常具名披露到 stderr（不吞错）；绝不回退静态归属索引
    （结构性兜底已退役——静态归属会给 stale 索引签发 kill 证书）。
    B08-1（窄修 F2）：身份源 = `ledger_entry.verdict_facts().identities`
    （口径 = `arm="gut_full"`、`lane="test"`、`source="probe"` 契约，见
    ledger-interface.md §11.3）——Gherkin 身份（`gherkin://…`，可能含
    与 GUT 测试同名场景）不进归属表，零旧图读取。"""
    import sys
    try:
        # §SPEC-032/D1：证书归属路径只读（run 侧零续新）
        sel = _ts().resolve_selection(project_root, target_file)
        # §SPEC-029 谓词单一实现：新鲜判定 = resolve 判 fresh（账本 R+M+T
        # 读门；source=runtime_mapping 仅在新鲜且绑定路径赋值）。
        if sel.get("source") == "runtime_mapping":
            identities = [
                str(i) for i in
                (_le().verdict_facts(project_root).get("identities") or ())]
            owner = RuntimeOwnership(project_root, identities)
            owner.source = "runtime_mapping"
            return owner
        print(f"ownership: no fresh runtime mapping for {target_file} "
              "(no kill certificate — conservative rerun)", file=sys.stderr)
        return None
    except Exception as e:  # noqa: BLE001 — 具名披露后按无新鲜映射处理
        print(f"ownership: resolution failed ({type(e).__name__}: {e}) — "
              "no kill certificate (conservative rerun)", file=sys.stderr)
        return None


def _le():
    """账本公开门面（惰性 importlib 适配形态）。"""
    return __import__('importlib').import_module(
        'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation
