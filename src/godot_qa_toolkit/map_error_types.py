"""地图契约错误类型（SEE-1771 r5：中立契约叶）。

MapContractError / MapLockWaitTimeoutError 是归属地图域的对外契约面：
measurement 的续新预算边界与 CLI 的 map-update 具名 JSON 出口都要兜住
这两个类型——放中立叶让 measurement 无需反向依赖地图域即可抛出同型
具名失败，避免 attrmap ↔ measurement 成环。零包内依赖（红线③）。

SEE-1821 CF1：从 map_errors.py 原样抽取（纯类型/helper 定义迁移，零
行为变化）；map_errors.py 保留为兼容再导出门面，公开导入路径不变。"""

from __future__ import annotations


class MapContractError(Exception):
    """map 契约违反（视图构造期断言失败 / refresh 失败不装半成品）。

    SEE-1805：不新鲜拒绝时随异常携带账本级结构化失配清单（``mismatches``
    每项含 identity/kind/file/reason）与过期记录摘要
    （``stale_records``）；无账本路径保持 None（旧消费方零感知）。"""

    mismatches = None
    stale_records = None


def carry_failure_attrs(target: Exception,
                        source: Exception) -> Exception:
    """异常包装时一并带上源异常的 ``mismatches`` / ``stale_records``
    （不得在改错类型时丢失结构化失配）。"""
    mismatches = getattr(source, "mismatches", None)
    stale = getattr(source, "stale_records", None)
    if mismatches is not None:
        target.mismatches = mismatches
    if stale is not None:
        target.stale_records = stale
    return target


class MapLockWaitTimeoutError(MapContractError):
    """地图锁等待超限（SEE-1720 §SPEC-003：地图锁等待有上限）。

    具名失败、绝不无锁继续（既有纪律：要么等，要么具名失败）；
    ``cap_s``/``source`` 随异常携带供披露。MapContractError 子类——
    CLI 的 map-update 既有具名 JSON 出口直接兜住。"""

    def __init__(self, message: str, cap_s: "float | None" = None,
                 source: str = ""):
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


class BaselineSourceError(Exception):
    """map 源基线不可用（缺失/过期/与当前树不一致）——具名 fail-loud。

    （SEE-1771 P3a：原定义在 attrmap/verdict_source.py，随断言门归位
    map_fresh 一并中立化为本叶具名错误；消费方直接 import 本叶。）
    """
