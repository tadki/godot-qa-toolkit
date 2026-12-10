"""GUT 输出判定原语（原 ``mutation/gutrun.py`` 整体搬移，SEE-1679 M3
零行为抽取——函数体逐字节一致）。

kill 判定的机器判据面：godot 进程级失败识别 + 失败测试名解析。与
coverage/runner.py 的同族副本语义保持一致（两侧刻意不共享实现——契约
冻结面不同，历史 QA 判据分别锚定）。旧命名空间 ``mutation.gutrun``
经再导出继续可用。
"""



from __future__ import annotations

import re

# GUT 的命令行入口必须以 res:// 形式传给 `godot -s`：Godot 对绝对路径的 -s
# 一律报 "Attempt to open script ... File not found"（Revy QA FAIL 实证），
# 文件真实存在也一样——res:// 是唯一可靠形式。
GUT_SCRIPT_RES_PATH = "res://addons/gut/gut_cmdln.gd"

# godot 进程级失败的特征（与"测试跑过但失败"截然不同——绝不能计入 kill）。
_GODOT_LAUNCH_ERROR_MARKERS = (
    "attempt to open script",
    "file not found",
    "failed loading resource",
    "error: failed to load script",
)

# GUT 测试流证据：运行流 `* test_x` 行 / Run Summary 段 `- test_x` 行 / 逐测试
# 结果标记 [passed]/[Failed]/[Pending]/[Risky]。与 _parse_failing_tests 同族
# token——kill 判定能看到的流，本守卫必须承认"测试确实跑了"。
_GUT_RUN_EVIDENCE = re.compile(
    r"(?mi)^[*-]\s+test_\S+|\[(?:passed|failed|pending|risky)\]")


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text: str) -> str:
    """剥除 ANSI 颜色转义（GUT 运行流带色）——单源出口。

    四个解析面（失败名、脚本头、证据计数、Totals）此前各自编译一份同样
    的正则；此处抽成单函数，调用点只保留各自的 ``\r`` 归一与 strip
    （行为逐位不变）。"""
    return _ANSI_RE.sub("", text)


def has_run_evidence(text: str) -> bool:
    """GUT 运行证据（测试流在场）——与 ``parse_gut_totals`` 同源：**先剥
    ANSI 再匹配**（GUT 的测试行带颜色前缀，如 ``\x1b[0m* test_fast``，
    未剥色时行首匹配失效会把真实跑过的面误判成 ``not_run``）。

    ``_GUT_RUN_EVIDENCE`` 正则本体不变；mutation 等既有调用点不动。"""
    return _GUT_RUN_EVIDENCE.search(strip_ansi(text or "")) is not None


def _looks_like_godot_launch_failure(output: str) -> bool:
    """true 仅当：启动失败特征在场 ∧ 输出中无任何 GUT 测试流证据。

    SEE-1400 §SPEC-012（Revy 实测 CRITICAL）：整段输出子串匹配会被项目
    既有资源加载告警污染——变异轮 rc=1 且失败差集真实存在时被错杀成
    run_error。判定不得对 stdout/stderr 截断窗口形态敏感：测试流证据
    在场时，告警字样一律按背景噪声处理，继续走 kill/survive 分类。
    """
    low = output.lower()
    if not any(marker in low for marker in _GODOT_LAUNCH_ERROR_MARKERS):
        return False
    return _GUT_RUN_EVIDENCE.search(output) is None


def parse_failures_with_scripts(gut_output: str) -> set[tuple[str, str]]:
    """§SPEC-P2-R1-D2：脚本限定的失败集合 {(script, test_name)}。

    GUT 运行流中每个脚本先打印完整路径（`res://…/test_x.gd`，可选
    `.Inner` 后缀），其后的 `* test` / `[Failed]` 归属该脚本。回到
    Run Summary 段（`- test` 无脚本上下文）时归属降级为通配 `*`——
    通配仅用于「同名绿测豁免」的保守回退，绝不用于跨脚本误删。
    无任何脚本标题时返回空集（调用方回退裸名语义）。"""
    out: set[tuple[str, str]] = set()
    current_script = ""
    current_test = None
    in_summary = False
    for raw in gut_output.splitlines():
        line = strip_ansi(raw).replace("\r", "")
        stripped = line.strip()
        if stripped.startswith("res://") and ".gd" in stripped:
            current_script = stripped
            current_test = None
            continue
        if "Run Summary" in stripped or stripped.startswith("Totals"):
            in_summary = True
            current_test = None
            continue
        m = re.match(r"^[*-]\s+(test_\S+)", stripped)
        if m:
            current_test = m.group(1)
            continue
        if "[Failed]" in line and current_test:
            out.add((current_script if not in_summary else "*", current_test))
    return out


def _parse_failing_tests(gut_output: str) -> set[str]:
    """从 GUT 输出解析失败测试名集合。

    双格式兼容（硬化 实机实证）：
    - 运行流：'* test_xxx' 开启一个测试，其后 [Failed] 行归属它；
    - Run Summary 段（GUT 4.6 win64 实测）：'- test_xxx' 后跟 [Failed] 行，
      但输出被截断后往往只剩该段——单靠运行流正则会漏掉全部失败。
    用测试名集合做 kill 判定——exit code 只能说明"有没有失败"，无法区分
    pre-existing 失败与 mutant 引入的新失败（SEE-1268 Revy QA 实证）。
    """
    failing: set[str] = set()
    current = None
    for raw in gut_output.splitlines():
        line = strip_ansi(raw).replace("\r", "")
        m = re.match(r"^[*-]\s+(test_\S+)", line)
        if m:
            current = m.group(1)
            continue
        if "[Failed]" in line and current:
            failing.add(current)
    return failing


def executed_script_headers(gut_output: str) -> set[str]:
    """C3-R23（V1）：运行流里实际执行脚本的 `res://` 头集合（与
    parse_failures_with_scripts 同一识别规则）。执行账按脚本归因的
    「谁真的跑了」证据——同名碰撞下 `-gselect` 按 basename 可能选中
    多个物理脚本，只有头集能区分；无头（旧形态/截断只剩摘要）→ 空集
    （调用方按保守并集回退，不放宽既有方向）。"""
    out: set[str] = set()
    for raw in gut_output.splitlines():
        stripped = strip_ansi(raw).replace("\r", "").strip()
        if stripped.startswith("res://") and ".gd" in stripped:
            out.add(stripped)
    return out


def script_evidence(gut_output: str) -> dict:
    """C3-R24（N2/§SPEC-038⑥）：截断前一次性提取的脚本级执行证据——
    执行的脚本头集、(script, name) 失败对、失败名集（JSON 友好形态，
    随执行账保存）。增量重跑的执行账必须在**完整输出**上解析（部分
    截断会把前一脚本的头/失败切掉，同名前脚本被误判「未执行」继承旧
    判定 = 假 kill 方向）；out 允许截断只作披露。三个解析器单源复用，
    识别规则不另起一份。"""
    return {"executed": sorted(executed_script_headers(gut_output)),
            "pairs": sorted([s, n] for s, n in
                            parse_failures_with_scripts(gut_output)),
            "failing": sorted(_parse_failing_tests(gut_output))}


def parse_gut_totals(gut_output: str) -> dict:
    """GUT Run Summary ``Totals`` 块的权威计数（SEE-1679 M2）。

    真实 GUT 9.6 输出形态（M1 金样本 site1_cold_{pass,fail}.out 实测）：
    ``Totals`` 行 + ``------`` 分隔行 + ``Tests/N``、``Passing Tests/N``、
    ``Failing Tests/N``（0 失败时该行缺席）等键值行。返回
    ``{"tests_ran", "pass_count", "fail_count"}``：

    - ``Totals`` 块在场 → ``tests_ran``/``pass_count`` 取键值，``Failing
      Tests`` 行缺席 = 0 失败（GUT 只在有失败时打印该行）；
    - 块缺席（拉起失败/超时/输出截断/没跑）→ 三键 ``None``——无权威源，
      如实缺席（调用方在 evidence 里披露 ``summary_present``）。
    """
    lines = [strip_ansi(raw).replace("\r", "").strip()
             for raw in gut_output.splitlines()]
    out = {"tests_ran": None, "pass_count": None, "fail_count": None}
    start = None
    for i, ln in enumerate(lines):
        if (ln == "Totals" and i + 1 < len(lines)
                and lines[i + 1] and set(lines[i + 1]) == {"-"}):
            start = i + 2  # 最后一个 Totals 块权威（单次运行只有一个）
    if start is None:
        return out
    for ln in lines[start:]:
        if not ln:
            continue
        m = re.match(r"^(Tests|Passing Tests|Failing Tests)\s+(\d+)$", ln)
        if m:
            key = {"Tests": "tests_ran", "Passing Tests": "pass_count",
                   "Failing Tests": "fail_count"}[m.group(1)]
            out[key] = int(m.group(2))
        elif ln.startswith("---- "):
            break  # 终态横幅（All tests passed / N failing tests）
    if out["tests_ran"] is not None and out["fail_count"] is None:
        out["fail_count"] = 0
    return out


_DETAIL_CAP = 400
_ENGINE_BLOCK_CAP = 200


def extract_failure_details(stdout: str, stderr: str = "") -> dict[str, str]:
    """SEE-1717 §SPEC-015（GQT-001）：失败测试名 → 有界诊断 detail。

    组成：正文段该测试名下的 `[Failed]:` 断言消息（含 `at line N` 与
    `Unexpected Errors` 的 `[N] <engine…>` 续行）+ 引擎 stderr 中
    backtrace 首帧归属到该测试名的 `ERROR:` 块首行。总长截 400 字。
    stdout 为空 / 无归属 → 空表。"""
    details = _body_failure_lines(stdout)
    for name, err in _engine_error_lines(stderr or "").items():
        details.setdefault(name, []).append(err)
    return {k: _cap_detail("\n".join(v)) for k, v in details.items() if v}


def _body_failure_lines(stdout: str) -> dict[str, list[str]]:
    """正文段（Run Summary 前）逐测试名收集 `[Failed]` / `at line` /
    `[N] <engine…>` 明细行。"""
    details: dict[str, list[str]] = {}
    current: str | None = None
    for raw in (stdout or "").splitlines():
        line = strip_ansi(raw).replace("\r", "").rstrip()
        stripped = line.strip()
        if "Run Summary" in stripped:
            break
        if stripped.startswith("res://") and ".gd" in stripped:
            current = None
            continue
        if stripped.startswith("* ") and stripped[2:].strip():
            current = stripped[2:].strip()
            details.setdefault(current, [])
            continue
        if current is None or not stripped:
            continue
        low = stripped.lower()
        if low.startswith("[failed]") or stripped.startswith("at line") \
                or low.startswith("[") and "] <" in stripped:
            details[current].append(stripped)
    return details


def _cap_detail(text: str) -> str:
    return text if len(text) <= _DETAIL_CAP else text[:_DETAIL_CAP - 3] + "…"


def _engine_error_lines(stderr: str) -> dict[str, str]:
    """引擎 stderr 的 `ERROR:` 块 → {backtrace 首帧测试名: 块首行}（有界）。
    无 backtrace 归属的块丢弃（不归属的引擎噪声不强行挂在某个测试上）。"""
    import re as _re

    out: dict[str, list[str]] = {}
    current_line: str | None = None
    current_test: str | None = None
    for raw in stderr.splitlines():
        line = strip_ansi(raw).replace("\r", "").strip()
        if line.startswith("ERROR:"):
            if current_line is not None and current_test:
                out.setdefault(current_test, []).append(current_line)
            current_line = line
            current_test = None
            continue
        if current_line is not None and not current_test:
            m = _re.match(r"\[0\]\s+(\S+)\s+\(", line)
            if m:
                current_test = m.group(1)
    if current_line is not None and current_test:
        out.setdefault(current_test, []).append(current_line)
    return {k: _cap_detail(" | ".join(v)[:_ENGINE_BLOCK_CAP])
            for k, v in out.items()}


_DIAG_TEXT_CAP = 400


def _gut_diag(level: str, text: str,
              script: "str | None" = None) -> dict:
    entry = {"source": "GUT", "level": level, "text": text[:_DIAG_TEXT_CAP]}
    if script:
        entry["script"] = script
    return entry


def extract_gut_diagnostics(stdout: str, stderr: str = "") -> list[dict]:
    """§SPEC-027：GUT 侧诊断透传（Owner 口径：gqt 不自定级别、不擅自
    中断——级别跟 GUT 一致，`ok` 跟着 GUT 走）。

    三类行逐行入账（ANSI 剥除、原文保留、单行截 400 字）：
    - stdout 的 ``[WARNING]: Ignoring script <路径> because it does not
      extend GutTest``（GUT 对装载失败的自记法，自带 WARNING 标）；
    - stderr 的 ``ERROR: Failed to load script "<路径>" ...``（引擎装载
      失败行）；
    - stderr 的 ``SCRIPT ERROR: Parse Error: ...``（引擎解析错误行）。

    级别依据（S-18 暂缓 + 通用透传获批，Owner 2026-12-10 11:33）：
    - **GUT logger 行**（stdout，GUT 自带 ``[ERROR]:`` / ``[WARNING]:`` /
      ``[INFO]:`` 标签）：原样透传，级别用 GUT 自己的标签。测试结果类
      行（``Failed`` 等）不走此键（归 ``failures[]``）；其余标签
      （DEPRECATED/ExpectedError/Orphans/Risky/Pending/DEBUG）本轮不纳
      入。
    - **引擎 stderr 行**（``SCRIPT ERROR: Parse Error`` /
      ``ERROR: Failed to load script …``）：保持 c1860d1 现状（S-18
      暂缓——不删、不改级别、不再加工，最终形态待 Owner 确认）。
    ``ok`` 与退出码跟着 GUT 走：GUT 9.6.0 + Godot 4.6.2 最小项目实测
    取证（evidence/r13/）对装载失败不中断、rc=0，故 ``ok`` 不变；GUT
    自身中断/判错的形态走既有 failed/run_error 路径（测试失败逐条已在
    failures[] 透传）。壳侧（分片/槽位/拉起/超时/聚合）的失败不进本
    函数，由 gqt 具名 reason 走 failures[]，两类可区分。"""
    entries: list[dict] = []
    seen: set[str] = set()
    for raw in ((stdout or "") + "\n" + (stderr or "")).splitlines():
        line = strip_ansi(raw).replace("\r", "").rstrip()
        if not line.strip():
            continue
        entry = _gut_diag_match(line)
        if entry is not None:
            key = entry["text"]
            if key not in seen:
                seen.add(key)
                entries.append(entry)
    return entries


_GUT_LOGGER_LEVELS = (("ERROR", "error"), ("WARNING", "warning"),
                      ("INFO", "info"))


def _gut_diag_match(line: str) -> "dict | None":
    """单行 → 诊断条目：
    - GUT logger 行（``[ERROR]:`` / ``[WARNING]:`` / ``[INFO]:``）：
      级别用 GUT 自己的标签（通用透传，Owner 11:33 获批）；
    - 引擎 stderr 行（``SCRIPT ERROR: Parse Error`` /
      ``ERROR: Failed to load script …``）：保持 c1860d1 现状
      （warning，S-18 暂缓，见 extract_gut_diagnostics 说明）。
    未命中返回 None。"""
    if line.startswith("SCRIPT ERROR:") \
            or line.startswith("ERROR: Failed to load script "):
        m = re.search(r'"(res://[^"]+)"', line)
        if m is None:
            m = re.search(r"\((res://[^):]+)(?::\d+)?\)", line)
        return _gut_diag("warning", line, m.group(1) if m else None)
    for tag, level in _GUT_LOGGER_LEVELS:
        prefix = f"[{tag}]:"
        if prefix in line:
            script = None
            if "Ignoring script" in line and "does not extend GutTest" \
                    in line:
                script = line.split("Ignoring script", 1)[1].split(
                    "because", 1)[0].strip() or None
            return _gut_diag(level, line, script)
    return None
