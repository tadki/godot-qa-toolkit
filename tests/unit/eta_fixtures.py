"""SEE-1831② test_mutation_eta_* 拆分共享 helper（逐字搬移）。"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import json  # gazelle:include_dep //:cat_tests_all_info
from pathlib import Path

import pytest

import tests.unit.attribution_fixtures as fx  # noqa: F401

from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.gutexec.engine import detect_binary_kind
from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.mutation.identity import identity_pack

import json
import pytest


IDENT = "test_x.gd::t1"


SRC = ("extends Node\n"
       "\n"
       "func damage(amount: int = 5 - 1) -> int:\n"
       "\treturn amount - 2 * 3\n")


def _ident(proj):
    return identity_pack(str(proj), detect_binary_kind())


def _write_project(tmp_path, src):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    fx.install_recipe(proj)
    (proj / "tests" / "test_x.gd").write_text("extends GutTest\n")
    from godot_qa_toolkit.mutation import truth_select
    ams._fresh_recipe_hash.cache_clear()
    return proj, target


@pytest.fixture
def dry_proj(tmp_path):
    proj, target = _write_project(tmp_path, SRC)
    fx.seed_projection(
        proj, target, {IDENT: {"calc.gd": [3]}},
        scripts=["res://tests/test_x.gd"],
        instrumentable={"calc.gd": [3]}, identity=_ident(proj),
        legacy_compat=True)
    return proj, target


def _dry_run(proj, target, **kw):
    return runner_batch.run_mutation(str(target), str(proj), budget=50,
                                dry_run=True, **kw)


def _load_holdout():
    assert HOLDOUT_FIXTURE.is_file(), f"缺 hold-out fixture：{HOLDOUT_FIXTURE}"
    return json.loads(HOLDOUT_FIXTURE.read_text(encoding="utf-8"))


HOLDOUT_FIXTURE = Path(__file__).parent / "fixtures" / \
    "eta_holdout_see1736.json"
