"""地图事实中立契约叶（SEE-1771 r5 返修：断 measurement↔attrmap 文件环）。

承载地图域与 measurement 域共用的**纯事实函数**（零业务域依赖，仅
标准库 + digest）：

- `current_tests_face`：tests/ 树 rel→sha256 指纹（A11 单一实现）；
- `features_disk_sha256` / `feature_disk_key`：盘上 gherkin feature 指纹
  与盘键口径（key 归一化与 sha256 唯一实现）；
- `gherkin_feature_of`：规范 gherkin 身份 → feature key（纯字符串解析）；
- `arms_valid`：产物臂可用性谓词（执行完整性证据优先）。

消费方：attrmap（schema/freshness 断言）、measurement（increment 臂面 /
attribution 身份解析 / run_exit 中央校验）。双向都只依赖本叶，环断。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.digest import sha256_file

# 归属地图产物 schema 词汇（SEE-1771 H2 中立化）：地图域（verdict_source
# 校验）、measurement（attribution/increment 产物写入）与 coverage 投影
# 校验（coverlink）三方共用的同一常量——唯一定义点在本中立叶，防多处
# 字面量漂移。
ATTRIBUTION_SCHEMA = "test-attribution/7"

GHERKIN_IDENTITY_PREFIX = "gherkin://feature/"
FEATURES_REL_PREFIX = "addons/gqt_gherkin/features/"

# 账本标识字符串（SEE-1840 P3 报告口径，B08-1 中立化）：选面/规划信封
# `mapping.path` 填的非空账本标识（与 attrmap.ledger_store.LEDGER_DIR_REL
# 同值）。任何代码不得把它当文件路径 open。
LEDGER_IDENTITY_REL = ".qa-cache/ledger-v1"


def current_tests_face(project_root) -> dict[str, str]:
    """tests/ 树全部 .gd 的 rel→sha256 现算（A11 单一实现）。"""
    root = Path(project_root)
    out: dict[str, str] = {}
    tests = root / "tests"
    if tests.is_dir():
        for p in sorted(tests.rglob("*.gd")):
            try:
                out[str(p.relative_to(root))] = sha256_file(p)
            except OSError:
                continue
    return out


def feature_disk_key(stem: str) -> str:
    """feature_sha256 的盘键口径（连字符 → 下划线）。注意与
    `gherkin.addon.normalize_feature_key`（全非 [A-Za-z0-9_]）是两套既有
    键规则，本仓维持并行（同登记项）。"""
    return str(stem).replace("-", "_")


def features_disk_sha256(root: Path) -> "dict[str, tuple[str, str]]":
    """盘上 feature 内容指纹（key 归一化与 sha256 与失效面对账的唯一
    实现）：key → (盘上 rel, hexdigest)；features 目录缺失 → 空表。"""
    import hashlib as _hl

    features_dir = root / "addons" / "gqt_gherkin" / "features"
    disk_sha: "dict[str, tuple[str, str]]" = {}
    if not features_dir.is_dir():
        return disk_sha
    for path in sorted(features_dir.glob("*.feature")):
        key = feature_disk_key(path.stem)
        rel = path.relative_to(root).as_posix()
        h = _hl.sha256()
        h.update(path.read_bytes())
        disk_sha[key] = (rel, h.hexdigest())
    return disk_sha


def gherkin_feature_of(ident: str) -> "str | None":
    """规范 gherkin 身份 → feature key；非规范形态返回 None。"""
    if not str(ident).startswith(GHERKIN_IDENTITY_PREFIX):
        return None
    return str(ident)[len(GHERKIN_IDENTITY_PREFIX):].split("::", 1)[0]


def arms_valid(states: dict) -> bool:
    """产物臂可用性：必须是**真执行过的测量**，空映射/零测试不是真值。

    SEE-1587 D3（QA 回归）：`state=="valid"` 不再直接放行——缺导入缓存等
    工具链失效会让 GUT 零测试退出 0，旧逻辑据此把 `state=valid/pairs=0`
    的产物当真值（后果：零引用短路输出假绿 `ok:true, mutants:0`）。
    判定（执行完整性证据优先）：
    - 无 bundle → False（没有测量产物）；
    - `probes_fired==0` 且非 vacuous → False（零测试/探针未点火 = 工具链
      ／接线失效，fail-loud；不得静默当作"空映射"）；
    - `pairs>0` → True（含 KOL 常态 run_error + 有边：既有失败面不影响
      归属观测）；
    - `pairs==0` 但探针确已点火/vacuous → True（**合法空面**：测试确已
      执行但无归属边/无可执行行）；
    - 旧产物（无 probes_fired 字段）→ 仅 `pairs>0` 可用，否则 False
      （无法证明测过 → fail-loud，重生成方向安全）。"""
    gut = (states or {}).get("gut_full") or {}
    bundles = int(gut.get("bundles") or 0)
    pairs = int(gut.get("pairs") or 0)
    if bundles <= 0:
        return False
    if pairs > 0:
        return True      # 有归属边 = 确已执行（含旧产物与 KOL run_error 常态）
    probes = int(gut.get("probes_fired") or 0)
    vacuous = bool(gut.get("vacuous"))
    # 无边场景：仅"探针确已点火"或 vacuous（零可执行行）可视为合法空面；
    # 零测试/无执行证据（含缺字段旧产物）→ False（fail-loud）
    return bool(vacuous or probes > 0)


def in_selection_face(s, face) -> bool:
    """选面边界匹配（SEE-1623 M9 口径单源，F7 下沉中立叶）：目录以
    `face/` 为前缀或单文件精确相等。原 `coverage.mapping.filter_selection_face`
    内嵌闭包与账本查询层同名内部函数的唯一定义点。"""
    s = str(s)
    prefix = face if face.endswith("/") else face + "/"
    return s == face or s.startswith(prefix)


def empty_selection_face_message(tests_glob) -> str:
    """空选择面具名哨兵文案单源（F7）：mapping 的具名拒绝与 map_measure
    的 `projection_failed` 具名 run_error 共用，杜绝第二份字面量。"""
    return (f"empty selection face: tests_glob {tests_glob!r} matched no "
            "test scripts in the mapping selection — refusing "
            "authoritative 0.0% (named sentinel; check the glob or "
            "omit --tests to cover the mapped face)")
