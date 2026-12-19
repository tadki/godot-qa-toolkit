"""GET-1769 §SPEC-007：measure 排除路径语义单源。

`measure suite --exclude gut_dir:<entry>:<reason>` 的条目对等价路径形态
（`tests/old` / `res://tests/old` / `res://tests/old/` / `./tests/old` /
`/tests/old`）归一后匹配；命中的面目录整目录剔除，命中的子目录从其
父面目录的 GUT 面剔除（GUT 用 `-gdir=<父目录>` 时用 `-gtest=<精确脚本
清单>` 收窄，粒度为脚本清单而非跳过）。

未命中任何面目录的条目经 `unmatched_exclusions` 点名，由调用方在
`summary.unmatched_exclusions` 与 stderr 披露，不改变 `ok`。
"""

from __future__ import annotations

from pathlib import Path

from ..gutexec.face import collect_test_scripts, gutconfig_face, norm


def norm_exclusion_path(entry: str) -> str:
    """归一排除条目：剥 `res://`、前导 `./`/`/`、尾随 `/`，压 `.`。"""
    s = str(entry or "").strip().replace("\\", "/")
    if s.startswith("res://"):
        s = s[len("res://"):]
    elif s.startswith("./"):
        s = s[2:]
    s = s.strip("/")
    parts = [p for p in s.split("/") if p and p != "."]
    return "/".join(parts)


def _in_dir(path: str, directory: str) -> bool:
    return bool(directory) and (path == directory
                                or path.startswith(directory + "/"))


def _split_gut_exclusions(recipe: dict) -> list[str]:
    out: list[str] = []
    for x in (recipe.get("exclusions") or []):
        if x.get("scope") != "gut_dir":
            continue
        out.append(norm_exclusion_path(str(x.get("entry") or "")))
    return [x for x in out if x]


def gut_dirs_after_exclusions(recipe: dict) -> list[str]:
    """gut_face dirs 经 exclusions[gut_dir] 消费侧过滤（SEE-1769：等价
    形态归一 + 子目录排除保留父目录）。recipe JSON 与哈希不变。"""
    dirs = list((recipe.get("gut_face") or {}).get("dirs") or [])
    excluded = _split_gut_exclusions(recipe)
    if not excluded:
        return dirs
    kept: list[str] = []
    for d in dirs:
        nd = norm(d)
        if not nd:
            kept.append(d)
            continue
        # 整目录或祖先目录被排除 → 剔除；子目录排除保留父目录（由
        # plan_test_scripts / -gtest 精确脚本面收窄）。
        if any(nd == ex or nd.startswith(ex + "/") for ex in excluded):
            continue
        kept.append(d)
    return kept


def _recipe_root(project_or_recipe, recipe: dict) -> Path:
    if isinstance(project_or_recipe, (str, Path)):
        return Path(project_or_recipe)
    return Path(str(recipe.get("project_root") or "."))


def _excluded_subtrees(project_root: Path, recipe: dict,
                       face_dirs: list[str]) -> list[str]:
    """被排除、但落在保留的面目录之下的现存子目录（相对路径归一）。"""
    excluded = _split_gut_exclusions(recipe)
    out: list[str] = []
    for ex in excluded:
        if ex in face_dirs:
            continue
        if any(_in_dir(ex, fd) and ex != fd for fd in face_dirs):
            if (project_root / ex).is_dir():
                out.append(ex)
    return sorted(set(out))


def subdir_exclusions_for(project_root, recipe: dict,
                          face_dir: str) -> list[str]:
    """某保留面目录下、现存且生效的子目录排除（归一相对路径）。"""
    root = _recipe_root(project_root, recipe)
    d = norm(face_dir)
    return [e for e in _split_gut_exclusions(recipe)
            if e.startswith(d + "/") and (root / e).is_dir()]


def json_face_dirs(recipe: dict) -> list[str]:
    dirs = gut_dirs_after_exclusions(recipe)
    return [norm(d) for d in dirs]


def _faces_for_gutconfig(project_root: Path, recipe: dict) -> tuple[dict,
                                                                    list[str]]:
    gut_face = recipe.get("gut_face") or {}
    cfg = gutconfig_face(project_root)
    prefix = str(gut_face.get("prefix") or cfg.get("prefix") or "test_")
    include_subdirs = bool(gut_face.get("include_subdirs", False))
    if "include_subdirs" not in gut_face and not gut_face:
        include_subdirs = bool(cfg.get("include_subdirs"))
    return {"prefix": prefix, "include_subdirs": include_subdirs}, json_face_dirs(recipe)


def plan_test_scripts(project_root, recipe: dict) -> list[str]:
    """过滤后的 GUT 面脚本清单（res:// 形态）——子目录排除在这里生效。"""
    root = _recipe_root(project_root, recipe)
    face, dirs = _faces_for_gutconfig(root, recipe)
    subs = _excluded_subtrees(root, recipe, dirs)
    excluded_dirs = [{"value": s} for s in subs]
    scripts = collect_test_scripts(root, dirs, face, excluded_dirs)
    return sorted(scripts)


def scripts_for_dir(project_root, recipe: dict, face_dir: str) -> list[str]:
    """单个保留面目录内、应用子目录排除后的脚本清单。"""
    root = _recipe_root(project_root, recipe)
    face, _dirs = _faces_for_gutconfig(root, recipe)
    subs = subdir_exclusions_for(root, recipe, face_dir)
    return sorted(collect_test_scripts(
        root, [norm(face_dir)], face, [{"value": s} for s in subs]))


def gut_face_gut_args(project_root, recipe: dict) -> list[str]:
    """GUT 面参数：无子目录排除的目录走 -gdir（保留 recipe 原始字面形态
    ——res:// 形态身份不变）；存在子目录排除的目录用 `-gtest=<精确脚本
    清单>` 收窄（同时用 -gdir=<保留目录> 屏蔽配置面目录）。"""
    root = _recipe_root(project_root, recipe)
    kept = gut_dirs_after_exclusions(recipe)
    if not kept:
        return []
    plain: list[str] = []
    exact: list[str] = []
    for d in kept:
        subs = subdir_exclusions_for(root, recipe, d)
        if subs:
            exact.extend(scripts_for_dir(root, recipe, d))
        else:
            plain.append(d)
    if not exact:
        return ["-gdir=" + ",".join(kept)]
    args = ["-gdir=" + ",".join(plain)]
    args.append("-gtest=" + ",".join(sorted(set(exact))))
    return args


def unmatched_exclusions(project_root, recipe: dict) -> list[str]:
    """排除条目匹配不到任何面目录/面目录子树时返回归一后的原始条目。"""
    root = _recipe_root(project_root, recipe)
    raw_dirs = [norm(d) for d in
                ((recipe.get("gut_face") or {}).get("dirs") or [])]
    out: list[str] = []
    for ex in _split_gut_exclusions(recipe):
        hit = False
        for d in raw_dirs:
            if ex == d or d.startswith(ex + "/") or (
                    ex.startswith(d + "/") and (root / ex).is_dir()):
                hit = True
                break
        if not hit:
            out.append(ex)
    return sorted(set(out))
