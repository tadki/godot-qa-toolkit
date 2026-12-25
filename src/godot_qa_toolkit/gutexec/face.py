"""GUT 选面判据（单源；SEE-1706 M8 code-a 返修——自
``measurement.classify`` 零行为搬移下沉到叶包）。

- ``gutconfig_face(root)``：读项目 ``.gutconfig.json`` → 面判据
  ``{dirs, include_subdirs, prefix}``（键与 GUT ``gut_config.gd`` 同名；
  ``prefix`` 缺省 ``test_``，与引擎 ``-gprefix`` 缺省同源）；
- ``judge_in_face_dir(rel, d, face, excluded_dirs)``：单个面目录内的判定
  （前缀匹配 + 递归规则（``include_subdirs`` 或直属子级）+ ``tests.exclude``
  排除目录——排除即最终判定，与 recipe ``gut_face`` 的减除同语义）；
- ``classify_in_gut_dir(rel, face, excluded_dirs)``：项目级四类分类用的
  多面目录判定（``measurement.classify`` 的原实现，搬移后由其委托本层，
  行为逐位不变）；
- ``collect_test_scripts(root, dirs, face, excluded_dirs)``：给定面目录，
  返回 GUT 对同一面会收集的测试脚本清单（``res://`` 形态，排序去重）——
  ``gqt gut run`` 的分片枚举单源（前缀判据缺失曾把 mock/helper 排进
  分片，§SPEC-002 ①）。引擎侧实际收集以真机对拍为准（§SPEC-003）。

叶包纪律：仅标准库，不 import 任何业务包。
"""

from __future__ import annotations

import json
from pathlib import Path


def norm(rel: str) -> str:
    """路径归一（``res://`` 前缀与首尾斜杠剥除，反斜杠转正斜杠）。"""
    rel = str(rel).strip().replace("\\", "/")
    if rel.startswith("res://"):
        rel = rel[len("res://"):]
    return rel.strip("/")


def gutconfig_face(root: Path) -> dict:
    """`.gutconfig.json` → 测试面判据 {dirs, include_subdirs, prefix}。"""
    cfg = Path(root) / ".gutconfig.json"
    data: dict = {}
    if cfg.is_file():
        try:
            loaded = json.loads(cfg.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (ValueError, OSError):
            pass
    dirs = [norm(d) for d in data.get("dirs") or []
            if isinstance(d, str) and d.strip()]
    return {
        "dirs": dirs,
        "include_subdirs": bool(data.get("include_subdirs")),
        "prefix": str(data.get("prefix") or "test_"),
    }


def _excluded_hit(rel: str, d: str, entry) -> bool:
    ex = norm(str(entry.get("value") or ""))
    if not ex:
        return False
    if ex == d or d.startswith(ex + "/"):
        return True
    return ex.startswith(d + "/") and (rel == ex or rel.startswith(ex + "/"))


def judge_in_face_dir(rel: str, d: str, face: dict,
                      excluded_dirs: list) -> str | None:
    """``rel`` 在单个面目录 ``d`` 内的判定 → "test" | "non_test" | None。

    - 面目录 ``d`` 被 ``tests.exclude`` 排除 → "non_test"（排除即最终判定，
      与顺序无关）；
    - 直属子级或 ``include_subdirs`` 递归命中 → 文件名前缀匹配即 "test"，
      否则 "non_test"（mock/helper 不进面）;
    - 本目录前缀但非直属且不递归 → None（交下一个面目录判定，GUT 语义与
      目录列举顺序无关）。
    """
    # SEE-1769 §SPEC-007：排除条目按目录边界归一——条目等于面目录或其
    # 祖先（整面排除），或条目落在面目录之内且 rel 处于该子树（子目录
    # 排除）均判 non_test。
    if any(_excluded_hit(rel, d, e) for e in excluded_dirs):
        return "non_test"
    matches = rel.rsplit("/", 1)[-1].startswith(face["prefix"])
    remainder = rel[len(d) + 1:] if rel.startswith(d + "/") else ""
    direct_child = remainder != "" and "/" not in remainder
    if face["include_subdirs"] or direct_child:
        return "test" if matches else "non_test"
    return None


def classify_in_gut_dir(rel: str, face: dict,
                        excluded_dirs: list) -> str | None:
    """GUT 目录内判定（prefix/include_subdirs；被排除目录归非测试）。
    不在任何 gut dir → None。（``measurement.classify`` 零行为搬移：
    原实现逐位保留，目录内单判据委托 ``judge_in_face_dir``。）"""
    matched_gut = False
    for d in face["dirs"]:
        if rel != d and not rel.startswith(d + "/"):
            continue
        matched_gut = True
        verdict = judge_in_face_dir(rel, d, face, excluded_dirs)
        if verdict is not None:
            return verdict
        # C3-R2 项4：是本目录前缀但非直属（include_subdirs=false）→
        # 继续看下一个 gut 目录（GUT 语义与 gutconfig 列举顺序无关）
    if matched_gut:
        # 在某 gut 目录树内但不在任何"直属/递归命中"的目录 → 非测试侧
        # 文件（mock/辅助）——不落生产（测试侧目录内的文件保持测试侧）
        return "non_test"
    return None


def is_gut_executed(rel: str, face: dict, excluded_dirs: list) -> bool:
    """``rel`` 是否 GUT 会当测试执行的脚本（SEE-1804 自
    ``map_decision._is_gut_executed`` 零行为搬移为公开函数，作 gdself
    闭包终端判据——helper/mock 可穿透，可执行测试是终端）。
    未配 gutconfig（dirs 空）→ 沿用既有零配置默认判据（``tests/`` 树
    ``test_`` 前缀；决策 9 零配置默认行为不变）。"""
    # 只收 `.gd` 脚本——gut 目录下 `test_` 开头的非脚本文件（如
    # `test_x.tscn`）不是 GUT 会执行的测试。
    if rel.rsplit(".", 1)[-1] != "gd":
        return False
    if not face.get("dirs"):
        return rel.startswith("tests/") and Path(rel).name.startswith(
            face.get("prefix") or "test_")
    return classify_in_gut_dir(rel, face, excluded_dirs) == "test"


def collect_test_scripts(root, dirs, face: dict,
                         excluded_dirs: list) -> list[str]:
    """给定面目录（``res://`` 或相对形态，可多个），返回 GUT 对同一面
    会收集的测试脚本清单（``res://`` 形态，排序去重）。

    判据与 ``judge_in_face_dir`` 同源：前缀匹配 + 递归（``include_subdirs``
    或直属子级）+ ``tests.exclude`` 排除目录。非 ``.gd`` 与不匹配前缀的
    mock/helper 不进入面。"""
    base_root = Path(root)
    found: set[str] = set()
    for raw in dirs:
        d = norm(str(raw))
        if not d:
            continue
        base = base_root / d
        if not base.is_dir():
            continue
        it = (base.rglob("*.gd") if face["include_subdirs"]
              else base.glob("*.gd"))
        for path in it:
            if not path.is_file():
                continue
            rel = path.relative_to(base_root).as_posix()
            if judge_in_face_dir(rel, d, face, excluded_dirs) == "test":
                found.add("res://" + rel)
    return sorted(found)
