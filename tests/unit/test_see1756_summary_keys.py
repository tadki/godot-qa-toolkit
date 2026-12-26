"""SEE-1756 R4：summary 等值键集钉的加法键感知（落地契约第 7 条 + 契约 13）。

既有键一个不能少、不能改名、不能变形；多出来的键必须落在契约列的加法
键集合里，集合之外的键照样判红。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tests.support.summary_keys import (  # noqa: E402
    SUMMARY_ADDITIVE_KEYS,
    summary_keys_verdict,
)


def test_additive_keys_are_exactly_the_contract_set():
    assert SUMMARY_ADDITIVE_KEYS == frozenset({
        "site_decisions",
        "registration_stubs",
        "equivalent_pruned",
        "equivalent_registered",
        "equivalent_ineffective",
        # SEE-1754 §SPEC-004/020：eta_actual（静态先验误差对照）与
        # eta_dynamic（在线动态 ETA 判据快照）
        "eta_actual",
        "eta_dynamic",
        # SEE-1796 Code 2A（§SPEC-008/011）：perf 披露块
        "perf",
    })


def test_clean_when_required_present_and_extras_are_additive():
    required = {"file", "mutants", "killed"}
    actual = required | {"site_decisions", "registration_stubs"}
    missing, unknown = summary_keys_verdict(actual, required)
    assert missing == set() and unknown == set()


def test_missing_required_key_is_reported():
    missing, unknown = summary_keys_verdict({"file"}, {"file", "mutants"})
    assert missing == {"mutants"} and unknown == set()


def test_key_outside_contract_additive_set_is_reported():
    missing, unknown = summary_keys_verdict(
        {"file", "mutants", "brand_new_key"}, {"file", "mutants"})
    assert missing == set() and unknown == {"brand_new_key"}


def test_renamed_key_shows_both_missing_and_unknown():
    missing, unknown = summary_keys_verdict(
        {"file", "mutants_total"}, {"file", "mutants"})
    assert missing == {"mutants"} and unknown == {"mutants_total"}
