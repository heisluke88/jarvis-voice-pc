"""1.6 裝起來不可以動到 1.5。"""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_bridge_from_exe_entry_keeps_15_untouched(tmp_path: Path) -> None:
    old = tmp_path / ".archie_voice_pc"
    (old / "data").mkdir(parents=True)
    env_file = old / ".env"
    env_file.write_text(f"GEMINI_API_KEY=dummy_key_for_test\nJARVIS_DATA_DIR={(old / 'data').as_posix()}\n", encoding="utf-8")
    before = {p: p.read_bytes() for p in old.rglob("*") if p.is_file()}

    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PYTHONUTF8": "1"}
    env.pop("ARCHIE16_DATA_DIR", None)
    msgs = "".join(json.dumps({"v": 1, "type": t, "seq": i, "ts": 0}) + "\n" for i, t in enumerate(["ping", "shutdown"], 1))
    cmd = [sys.executable, str(root / "archie_exe_entry.py"), "--mode", "bridge", "--dry-run", "--env", str(env_file)]
    out = subprocess.run(cmd, input=msgs.encode(), capture_output=True, timeout=60, env=env, cwd=root)

    types = [json.loads(line)["type"] for line in out.stdout.decode("utf-8").splitlines() if line.strip()]
    assert "ready" in types and "pong" in types, out.stderr.decode("utf-8", "replace")[-800:]
    assert {p: p.read_bytes() for p in old.rglob("*") if p.is_file()} == before
    assert (tmp_path / ".archie_voice_pc_1.6" / "data").is_dir()
