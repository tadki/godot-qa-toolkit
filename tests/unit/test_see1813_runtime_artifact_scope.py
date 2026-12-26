"""SEE-1813 §SPEC-017：D-017 裁决的运行期产物快照/指纹口径。

Owner D-017：隔离槽目录（``.qa-cache/gqt-exec-slots``）与插桩备份目录
（``.qa-cache/gqt-canonical-backups-*``）不进模板快照（``PRUNE_GLOBS``）；
账本目录（``.qa-cache/ledger-v1/``）进快照但不进语义指纹
（``_FINGERPRINT_SKIP_PREFIXES``）；耗时缓存
（``.qa-cache/attr-durations-latest.json``）进快照但不进语义指纹
（``_FINGERPRINT_SKIP_FILES``）；模板件 ``content_classes`` 补账本目录
与耗时缓存两类。对一棵同时含隔离槽、备份目录、账本、耗时缓存的临时树
断言快照与指纹各自的进出——去掉任一新规则即红。
"""


from __future__ import annotations

from tests.support import replay_seam as rs
from tests.support import r6_replay_flow as flow

SLOT_TEXT = ".qa-cache/gqt-exec-slots/map-gut_full/slot-0/src/prod.gd"
SLOT_BIN = (".qa-cache/gqt-exec-slots/map-gut_full/slot-0/.godot/"
            "imported/x.ctex")
BACKUP = ".qa-cache/gqt-canonical-backups-1000/src/prod.gd"
LEDGER_HEAD = ".qa-cache/ledger-v1/heads.json"
LEDGER_OBJ = ".qa-cache/ledger-v1/objects/abcdef0123.json"
DURATIONS = ".qa-cache/attr-durations-latest.json"
MAP = ".qa-cache/attribution-map.json"


def _tree(tmp_path):
    files = {
        "project.godot": ("config_version=5\n", "text"),
        "src/prod.gd": ("extends Node\n", "text"),
        SLOT_TEXT: ("extends Node\n# slot copy\n", "text"),
        SLOT_BIN: (b"\x00\x01binary\xff", "bytes"),
        BACKUP: ("extends Node\n# backup copy\n", "text"),
        LEDGER_HEAD: ('{"schema_version": "gqt-ledger-heads/1"}\n', "text"),
        LEDGER_OBJ: ('{"key": "abcdef0123"}\n', "text"),
        DURATIONS: ('{"runs": {"u": {"durations": {}, "wall_ts": 1}}}\n',
                    "text"),
        MAP: ('{"schema_version": "test-attribution/7"}\n', "text"),
    }
    for rel, (content, kind) in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if kind == "bytes":
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return tmp_path


def test_snapshot_prunes_exec_slots_and_canonical_backups(tmp_path):
    """隔离槽与插桩备份不进快照；账本与耗时缓存留在快照（D-017 其余
    两类留在基准件里），普通文件与归属地图在场。"""
    snap = rs.snapshot_template(_tree(tmp_path))
    assert SLOT_TEXT not in snap and SLOT_BIN not in snap, \
        "隔离槽目录必须被快照剪除（D-017）"
    assert BACKUP not in snap, "插桩备份目录必须被快照剪除（D-017）"
    assert LEDGER_HEAD in snap and LEDGER_OBJ in snap, \
        "账本目录留在快照（回放走账本路径所需）"
    assert DURATIONS in snap, "耗时缓存留在快照"
    assert "src/prod.gd" in snap and MAP in snap


def test_fingerprint_skips_ledger_and_duration_cache(tmp_path):
    """账本与耗时缓存不进语义指纹（含逐 run duration_s / wall_ts 挥发
    面）；真实持久产物仍在指纹面（不放宽）。"""
    snap = rs.snapshot_template(_tree(tmp_path))
    fp = rs.template_fingerprint(snap, str(tmp_path), "/home")
    assert LEDGER_HEAD not in fp and LEDGER_OBJ not in fp, \
        "账本目录不进语义指纹（D-017）"
    assert DURATIONS not in fp, "耗时缓存不进语义指纹（D-017）"
    assert "src/prod.gd" in fp
    assert MAP in fp


def test_content_classes_declare_ledger_and_duration_classes(tmp_path):
    """模板件 content_classes 补账本目录与耗时缓存两类，并写明回放消费
    步骤（非空说明）。"""
    snap = rs.snapshot_template(_tree(tmp_path))
    tpl = flow.build_template_manifest(snap, str(tmp_path), "/home")
    classes = tpl["content_classes"]
    assert ".qa-cache/ledger-v1/" in classes
    assert classes[".qa-cache/ledger-v1/"].strip()
    assert ".qa-cache/attr-durations-latest.json" in classes
    assert classes[".qa-cache/attr-durations-latest.json"].strip()
