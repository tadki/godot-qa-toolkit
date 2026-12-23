"""SEE-1756 落地契约第 7 条 + 契约 13：summary 只加不改的合法加法键集合。

既有键一个不能少、不能改名、不能变形；多出来的键必须落在
SUMMARY_ADDITIVE_KEYS 里，集合之外的键照样判红。所有「等值键集」钉
（bdd + unit）共用这一份集合，避免两处漂移。
"""

SUMMARY_ADDITIVE_KEYS = frozenset({
    # 逐位点判定披露（契约 7）
    "site_decisions",
    # 项目条目登记桩（契约 13）
    "registration_stubs",
    # 等价账本命中时（契约 7）
    "equivalent_pruned",
    "equivalent_registered",
    "equivalent_ineffective",
    # SEE-1754 §SPEC-004/020：正式 run 回填的静态先验误差对照与在线动态
    # ETA 判据快照（只增键，既有键不删不改）
    "eta_actual",
    "eta_dynamic",
    # SEE-1796 Code 2A（§SPEC-008/011）：perf 披露块（h.disclosure() 形状，
    # 含计划与实际批准/峰值在飞/等待毫秒/升降档次数）
    "perf",
})


def summary_keys_verdict(actual_keys, required) -> tuple[set, set]:
    """返回 (missing, unknown)：missing = 既有键里缺的（改名/丢键）；
    unknown = 多出来且不在契约加法键集合里的键。两者都空才算钉通过。"""
    keys = set(actual_keys)
    missing = set(required) - keys
    unknown = keys - set(required) - SUMMARY_ADDITIVE_KEYS
    return missing, unknown
