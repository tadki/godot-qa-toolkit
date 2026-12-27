"""canonical 报告 fake-GUT（自 test_canonical_report_see1546 迁出，
S4：测试模块不得互相 import）。"""


from __future__ import annotations

import json
import re
import subprocess as sp
from pathlib import Path


class FakeGodot:
    """记录调用参数；按臂写命中 sink：config 面（无 -gdir）全量 ids，
    -gdir（acceptance 私有目录臂）写前半 ids——union=|∪C| 端到端可断言。"""

    def __init__(self, project_root: Path, mode: str = "half_on_gdir"):
        self.real_run = sp.run  # 构造时的真实 subprocess.run（shadow cp 等需真执行）
        self.calls: list[list[str]] = []
        self.root = project_root
        self.returncode = 0
        self.stderr_text = ""
        self.mode = mode
        # §SPEC-040 注入审计：每次 GUT 调用瞬间的 project.godot 内容与
        # flusher autoload 文件在场性（注入窗口审计 + 恢复零残留对照）
        self.pg_at_gut: list[str] = []
        self.flusher_at_gut: list[bool] = []

    def __call__(self, *a, **k):
        argv = a[0]
        self.calls.append(list(argv))
        cmd = " ".join(argv)
        # SEE-1624：入口预检的 validator 拉起回正例 verdict（不真执行）
        if "validator.gd" in cmd:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        # 非测试执行类子进程（compile 探针/cp 建 shadow 等）真实执行
        if "gut_cmdln.gd" not in cmd:
            return self.real_run(*a, **k)
        # SEE-1810 保真度（DEF-4）：槽化后插桩文本与钩子只在执行根
        # （`--path` 槽）内——取证按执行根，缺省回落构造根
        from tests.support.execroot import exec_root_of

        exec_root = exec_root_of(cmd, self.root)
        on_gdir = ".gqt-run-" in cmd  # acceptance 私有套件臂
        # §SPEC-063b：合成 GUT 运行流输出（脚本头 + `* test_name` 行），
        # 使 acceptance 对账五项可按 manifest 判定（R2/R3 流程对账非空转）
        flow = ""
        if on_gdir:
            m = re.search(r"-gdir=res://(\S+)/generated", cmd)
            if m:
                gen = exec_root / m.group(1) / "generated"
                parts = []
                for man_path in sorted(gen.glob("*.manifest.json")):
                    man = json.loads(man_path.read_text(encoding="utf-8"))
                    parts.append("res://" + m.group(1) + "/generated/test_"
                                 + man_path.name.replace(
                                     ".manifest.json", ".gd"))
                    for att in man.get("attribution", []):
                        parts.append("* " + att["test_name"])
                flow = "\n".join(parts)
        else:
            # SEE-1623 M10：gutconfig 面（gut_full 臂）仿真真实 GUT 运行流
            # （脚本头 + `* test_name` 行）——空输出会触发零执行证据门，
            # 而真实引擎恒打印测试流。
            parts = []
            for gd in sorted((exec_root / "tests").rglob("test_*.gd")):
                rel = gd.relative_to(exec_root).as_posix()
                parts.append("res://" + rel)
                for name in re.findall(r"^func\s+(test_\w+)",
                                       gd.read_text(encoding="utf-8"),
                                       re.M):
                    parts.append("* " + name)
            flow = "\n".join(parts)
        pg = exec_root / "project.godot"
        self.pg_at_gut.append(pg.read_text(encoding="utf-8")
                              if pg.is_file() else "")
        self.flusher_at_gut.append(
            (exec_root / "addons" / "gqt_cov_flusher.gd").is_file())
        env = k.get("env") or {}
        xdg = env.get("XDG_DATA_HOME")
        if xdg:
            proj = re.search(r'config/name\s*=\s*"([^"]+)"',
                             pg.read_text(encoding="utf-8")).group(1)
            dest = Path(xdg) / "godot" / "app_userdata" / proj
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest = exec_root
        for gd in exec_root.glob("src_game/*.gd"):
            src = gd.read_text(encoding="utf-8")
            # runtime-pid sink 形态：`qa-coverage-hits-<uuid>-` +
            # str(OS.get_process_id()) + `-<key8>.txt`
            pid_pairs = re.findall(
                r'qa-coverage-hits-([0-9a-f-]{8,36})-" \+ '
                r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                src)
            pairs = [(u, k, True) for u, k in pid_pairs]
            for m2 in re.finditer(
                    r'qa-coverage-hits-([0-9a-f-]{8,36})-([0-9a-f]{8})\.txt',
                    src):
                if (m2.group(1), m2.group(2)) not in pid_pairs:
                    pairs.append((m2.group(1), m2.group(2), False))
            for uuid, key8, _pid in pairs:
                sink = (f"qa-coverage-hits-{uuid}-99999-{key8}.txt"
                        if _pid else f"qa-coverage-hits-{uuid}-{key8}.txt")
                # 三种传输形态的探针点数：direct 逐 id 函数 / R3 store_string /
                # R4 内存 flag 标记
                probe_ids = set(re.findall(r"__qa_cov_probe_(\d+)\(\)", src)) | set(
                    re.findall(r"__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1", src))
                count = len(probe_ids)
                ids = list(range(count))
                if on_gdir and self.mode == "half_on_gdir":
                    ids = ids[: max(1, count // 2)]
                (dest / sink).write_text(
                    "".join(f"{i}\n" for i in ids), encoding="utf-8")
        class R:
            def __init__(self, rc, err, out=""):
                self.returncode = rc
                self.stdout = out
                self.stderr = err
        return R(self.returncode, self.stderr_text, flow)
