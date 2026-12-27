"""SEE-1823 D-002：录制件存储/校验/模板指纹单源（自 replay_seam 拆出）。

含归一化/摘要原语（原在 replay_seam，拆出后 replay_seam 只做再导出，
无依赖环）；`replay_seam` 在模块尾部再导出本模块公开名，消费面 rs.*
形态不变。"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPLAY_SCHEMA = "gqt-replay/1"

FINGERPRINT_VOLATILE_KEYS = {
    "wall_s", "arm_exec_s", "gherkin_leg_exec_s", "import_wall_s",
    "probe_s", "timings", "dir_wait_ms", "leg_exec_s", "probe_wall_s",
    "report_recipe_hash",
}
FINGERPRINT_SKIP_PREFIXES = (".godot/",
                             ".qa-cache/gqt-mutation-resume-v2/",
                             ".qa-cache/ledger-v1/",
                             ".qa-cache/gqt-mutation-progress/")
FINGERPRINT_SKIP_FILES = (".qa-cache/gqt-prewarm/proof.json",
                          ".qa-cache/hang-registry.json",
                          ".qa-cache/host-wait-samples.json",
                          ".qa-cache/gqt-mutation-file-timing.json",
                          ".qa-cache/attr-durations-latest.json")


def _sha256_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_text(text: str, root: str, home: str) -> str:
    """路径/时间归一（原 replay_seam 实现，口径不变）。"""
    text = text.replace(root, "{ROOT}").replace(home, "{HOME}")
    text = _SLOT_RE.sub("{SLOT}", text)
    text = _sub_slash_prefix(text, _SHADOW_TAIL_RE, "{SHADOW}")
    text = _sub_slash_prefix(text, _GQT_TAIL_RE, "{GQT-TMP}")
    text = _UUID_RE.sub("{UUID}", text)
    text = _GUT_TIME_RE.sub("Time {T}s", text)
    text = _HOST_SCRIPT_RE.sub(r".gqt_\1_host_{PID}.gd", text)
    return _GUT_TIMING_MARKER_RE.sub(r"\1{GUT-MS}", text)


def denormalize_text(text: str, root: str, home: str) -> str:
    return text.replace("{ROOT}", root).replace("{HOME}", home)


def _digest_normalized_entries(manifest: dict) -> list:
    normalized = []
    for e in manifest.get("entries", []):
        if e.get("site") == "worker_leg":
            e = {k: v for k, v in e.items() if k not in ("timings",
                                                         "dir_wait_ms")}
            res = dict(e.get("result") or {})
            res.pop("timings", None)
            res.pop("dir_wait_ms", None)
            e = {**e, "result": res}
        elif e.get("site") in ("attr_merged", "registries"):
            e = {**e, "payload": _pid_rank_normalize(e.get("payload"))}
        normalized.append(e)
    return normalized


def semantic_digest(manifest: dict) -> str:
    payload = json.dumps({
        "entries": _digest_normalized_entries(manifest),
        "base_counts": manifest.get("base_counts"),
        "template_fingerprint": manifest.get("template_fingerprint"),
    }, ensure_ascii=False, sort_keys=True)
    return _sha256_text(payload)


def _normalize_map_json(text: str, root: str, home: str) -> str:
    def walk(v):
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()
                    if k not in FINGERPRINT_VOLATILE_KEYS}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            return normalize_text(v, root, home)
        return v

    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return normalize_text(text, root, home)
    return json.dumps(walk(doc), ensure_ascii=False, sort_keys=True)


def template_fingerprint(snapshot: dict, root: str, home: str) -> dict:
    out = {}
    for rel, text in sorted(snapshot.items()):
        if rel.startswith(FINGERPRINT_SKIP_PREFIXES) \
                or rel in FINGERPRINT_SKIP_FILES \
                or _is_runtime_lock(rel):
            continue
        if rel.endswith("attribution-map.json"):
            out[rel] = _sha256_text(_normalize_map_json(text, root, home))
        else:
            out[rel] = _sha256_text(normalize_text(text, root, home))
    return out


PRUNE_GLOBS = (
    "addons/gut", ".qa-cache/mutation-pool",
    ".qa-cache/gqt-godot-slots", ".qa-cache/gqt-mutation-progress",
    # SEE-1813 D-017：隔离槽/插桩备份同属运行期目录——不进模板快照
    ".qa-cache/gqt-exec-slots", ".qa-cache/gqt-canonical-backups",
)


def _is_runtime_lock(rel: str) -> bool:
    """`.qa-cache` 下运行时伴生的锁文件（`.lock` 后缀）——不进快照/指纹。"""
    return rel.startswith(".qa-cache/") and rel.endswith(".lock")


PRUNE_KEEP = ("addons/gut/plugin.cfg", "addons/gut/version.cfg",
              "addons/gut/gut.gd")

_SLOT_RE = re.compile(r"slot-\d+-\d+-[0-9a-f]+")
_SHADOW_TAIL_RE = re.compile(
    r"gqt-shadow-[A-Za-z0-9_]+-\d+-[A-Za-z0-9_]+")
_GQT_TAIL_RE = re.compile(r"gqt-(?:incr|shard|user)-[A-Za-z0-9_-]+")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_GUT_TIME_RE = re.compile(r"\bTime\s+[0-9]+\.[0-9]+s")
_HOST_SCRIPT_RE = re.compile(r"\.gqt_(beacon|direct)_host_[0-9]+\.gd")
_GUT_TIMING_MARKER_RE = re.compile(r"(GQT_GUTTIMING gut_ms=)[0-9]+")


def _sub_slash_prefix(text: str, tail: "re.Pattern[str]", repl: str) -> str:
    """线性等价 sub（原 replay_seam 实现，语义不变）。"""
    out, pos, n = [], 0, len(text)
    while pos < n:
        if text[pos] in "\"'\n[]":
            out.append(text[pos])
            pos += 1
            continue
        end = pos
        while end < n and text[end] not in "\"'\n[]":
            end += 1
        occ = []
        for q in range(pos, end):
            if text[q] == "g" and text.startswith("gqt-", q):
                m = tail.match(text, q)
                if m:
                    occ.append((q, m.end()))
        slash = [len(occ)] * (len(occ) + 1)
        for i in range(len(occ) - 1, -1, -1):
            q = occ[i][0]
            nxt = slash[i + 1]
            slash[i] = nxt if nxt < len(occ) else (
                i if q > pos and text[q - 1] == "/" else nxt)
        cur = pos
        lo = 0
        while True:
            j = slash[lo]
            if j < len(occ) and occ[j][0] > cur:
                out.append(repl)
                cur = occ[j][1]
            elif lo < len(occ):
                out.append(text[cur:occ[lo][0]] + repl)
                cur = occ[lo][1]
            else:
                break
            while lo < len(occ) and occ[lo][0] < cur:
                lo += 1
        out.append(text[cur:end])
        pos = end
    return "".join(out)


def _pid_rank_normalize(v):
    """pid 键的 dict（JSON 编码为 __pairs__）→ 按 pid 升序秩重键。"""
    def walk(x):
        if isinstance(x, dict):
            if "__pairs__" in x:
                pairs = x["__pairs__"]
                keys = [p[0] for p in pairs]
                order = sorted(range(len(pairs)),
                               key=lambda i: json.dumps(keys[i],
                                                        sort_keys=True))
                return {"__pidmap__": [
                    [f"PID-{rank}", walk(pairs[i][1])]
                    for rank, i in enumerate(order)]}
            return {k: walk(v2) for k, v2 in x.items()}
        if isinstance(x, list):
            return [walk(i) for i in x]
        return x
    return walk(v)


def capture_provenance(godot_bin: str, gut_src: Path) -> dict:
    """来源三件：Godot 版本、GUT 版本（addon plugin.cfg）、gqt 提交
    （生成时间/命令调用方补）。§SPEC-028（M5 hardener）：GUT 来源缺
    plugin.cfg 或缺 version 时具名拒绝——原「写成 '?'」形态会让缺来源
    的录制件带着残缺 provenance 通过落盘自检。SEE-1705 §SPEC-004⑤：
    拉起经统一层 `engine.run_godot`（G6 门开启时可对账）。"""
    from godot_qa_toolkit.gutexec.engine import run_godot

    r = run_godot([godot_bin, "--version"], timeout=60)
    import subprocess as sp

    plugin_cfg = gut_src / "plugin.cfg"
    if not plugin_cfg.is_file():
        raise RuntimeError(
            f"gut addon provenance unavailable: plugin.cfg not found "
            f"under {gut_src} — 缺来源录制件不得生成")
    m = re.search(r'version\s*=\s*"([^"]+)"',
                  plugin_cfg.read_text(encoding="utf-8", errors="replace"))
    if not m:
        raise RuntimeError(
            f"gut addon provenance unavailable: no version= in "
            f"{plugin_cfg} — 缺来源录制件不得生成")
    gut_ver = m.group(1)
    commit = sp.run(["git", "rev-parse", "--short", "HEAD"],
                    capture_output=True, text=True, timeout=30)
    return {
        "godot_version": (r.stdout or "").strip(),
        "gut_version": gut_ver,
        "gqt_commit": (commit.stdout or "").strip() or "unknown",
    }


def snapshot_template(root: Path, prune: bool = True) -> dict:
    """模板态快照：prune 掉挥发态后的逐文件内容（相对路径 → 文本）。"""
    snap: dict = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if prune and (rel not in PRUNE_KEEP
                      and (any(rel.startswith(g) for g in PRUNE_GLOBS)
                           or _is_runtime_lock(rel))):
            continue
        try:
            snap[rel] = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            snap[rel] = "___B64___" + __import__("base64").b64encode(
                p.read_bytes()).decode("ascii")
    return snap


def materialize_template(root: Path, snapshot: dict) -> None:
    """快照物化（真拷贝，无硬链接；二进制按 b64 前缀还原）。
    §SPEC-028（M5 hardener）：快照键必须是项目内相对路径——绝对路径或
    带 `..` 的键会写出目标目录之外，具名拒绝。"""
    import base64

    root.mkdir(parents=True, exist_ok=True)
    for rel, content in snapshot.items():
        rel_path = Path(rel)
        if (not rel_path.parts) or rel_path.is_absolute() \
                or ".." in rel_path.parts:
            raise RuntimeError(
                f"template snapshot key escapes project root: {rel!r} "
                f"— 拒绝物化（绝对路径、空键或路径穿越）")
        dest = root / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if content.startswith("___B64___"):
            dest.write_bytes(base64.b64decode(content[len("___B64___"):]))
        else:
            dest.write_text(content, encoding="utf-8")


def load_recording(case_dir: Path) -> dict:
    return json.loads((case_dir / "manifest.json").read_text(
        encoding="utf-8"))


def snapshot_content_digest(snapshot: dict) -> str:
    """快照全文内容摘要（R3）：逐 (相对路径, 内容) 对的 sha256——快照里
    任一文件任何字节被改都会具名暴露，与语义指纹（跨 run 可比面）互补。"""
    payload = json.dumps(sorted(snapshot.items()), ensure_ascii=False,
                         sort_keys=True)
    return _sha256_text(payload)


def verify_template_state(template: dict, name: str) -> None:
    """模板态自检（R3，§SPEC-008）：从 template_snapshot 重算全文内容
    摘要与语义指纹，两者都必须与声明一致——只改指纹或只改快照任一文件
    都具名拒绝。"""
    if template.get("schema") != REPLAY_SCHEMA:
        raise RuntimeError(
            f"replay template {name}: schema {template.get('schema')!r}"
            f" != {REPLAY_SCHEMA!r}（防篡改拒绝）")
    snapshot = template.get("template_snapshot") or {}
    content = snapshot_content_digest(snapshot)
    if content != template.get("snapshot_content_sha256"):
        raise RuntimeError(
            f"replay template {name}: snapshot_content_sha256 mismatch "
            f"(declared={template.get('snapshot_content_sha256')!r} "
            f"recomputed={content!r}) — 模板快照被篡改（防篡改拒绝）")
    roots = template.get("normalize_roots") or {}
    fingerprint = template_fingerprint(snapshot, roots.get("root", ""),
                                       roots.get("home", ""))
    if fingerprint != template.get("template_fingerprint"):
        diff = [r for r in sorted(set(fingerprint) | set(
                    template.get("template_fingerprint") or {}))
                if fingerprint.get(r) != (template.get(
                    "template_fingerprint") or {}).get(r)]
        raise RuntimeError(
            f"replay template {name}: template_fingerprint mismatch "
            f"(recomputed vs declared differ at: {diff[:8]}) — 模板快照"
            f"与语义指纹不一致（篡改或指纹过期，防篡改拒绝）")
    from tests.support.replay_contract import contract_mismatch_message

    mismatch = contract_mismatch_message(template, name)
    if mismatch is not None:
        raise RuntimeError(mismatch)


def verify_manifest(manifest: dict, name: str) -> None:
    """用例件防篡改自检（§SPEC-008）：schema 与语义摘要逐项核对——内容
    被改而摘要未同步（篡改）或跨 schema 携带即具名拒绝。"""
    if manifest.get("schema") != REPLAY_SCHEMA:
        raise RuntimeError(
            f"replay recording {name}: schema {manifest.get('schema')!r}"
            f" != {REPLAY_SCHEMA!r}（防篡改拒绝）")
    digest = semantic_digest(manifest)
    if digest != manifest.get("semantic_digest"):
        raise RuntimeError(
            f"replay recording {name}: semantic_digest mismatch "
            f"(manifest={manifest.get('semantic_digest')!r} "
            f"recomputed={digest!r}) — 录制件被篡改或跨 schema 携带"
            f"（防篡改拒绝）")
    from tests.support.replay_contract import contract_mismatch_message

    mismatch = contract_mismatch_message(manifest, name)
    if mismatch is not None:
        raise RuntimeError(mismatch)
