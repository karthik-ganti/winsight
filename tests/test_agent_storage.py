"""Agent storage retention and autostart launcher."""
import sqlite3
import time

from agent.autostart import autostart_main
from agent.storage import Storage


def test_prune_deletes_only_old_rows(tmp_path):
    db = tmp_path / "run.db"
    st = Storage(db, flush_interval=0.05)
    now = time.time()
    st.put("system", [{"ts": now - 7200, "cpu_pct": 1.0}, {"ts": now - 10, "cpu_pct": 2.0}])
    st.put("probe", [{"ts": now - 7200, "compute_ms": 1.0}, {"ts": now, "compute_ms": 2.0}])
    st.put("meta", [{"key": "machine_id", "value": "x"}])
    time.sleep(0.3)
    st.prune(now - 3600)
    time.sleep(0.3)
    st.close()
    con = sqlite3.connect(db)
    assert [r[0] for r in con.execute("select cpu_pct from system")] == [2.0]
    assert [r[0] for r in con.execute("select compute_ms from probe")] == [2.0]
    assert con.execute("select value from meta where key='machine_id'").fetchone() == ("x",)


def test_install_and_uninstall_launcher(tmp_path, capsys):
    autostart_main(["install", "--no-start", "--startup-dir", str(tmp_path), "--retention-hours", "48"])
    vbs = tmp_path / "WinSight Agent.vbs"
    text = vbs.read_text(encoding="utf-8")
    assert "pythonw" in text.lower() or "python" in text.lower()
    assert "-m agent --quiet" in text and "--retention-hours 48" in text
    assert ", 0, False" in text  # hidden window, do not wait
    autostart_main(["status", "--startup-dir", str(tmp_path)])
    assert "installed" in capsys.readouterr().out
    autostart_main(["uninstall", "--startup-dir", str(tmp_path)])
    assert not vbs.exists()
