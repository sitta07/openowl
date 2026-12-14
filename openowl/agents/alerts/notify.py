"""Tell the owner when the morning briefing failed, so a silent morning never goes unexplained.

python -m openowl.agents.alerts.notify failed    (run by openowl-failed.service, OnFailure= of openowl-briefing.service)
"""
import subprocess
import sys

from openowl.shared.telegram import Bot

if __name__ == "__main__" and sys.argv[1:] == ["failed"]:
    log = subprocess.run(["journalctl", "-u", "openowl-briefing.service", "-n", "3", "--no-pager", "-o", "cat"],
                         capture_output=True, text=True).stdout.strip()[-300:]
    Bot("TG_WORLD_TOKEN").send("<b>ข่าวเช้าวันนี้ส่งไม่สำเร็จ</b>\nระบบบน Pi หยุดกลางทาง จะส่งใหม่อัตโนมัติ\n<i>" + log.replace("<", "&lt;") + "</i>")
