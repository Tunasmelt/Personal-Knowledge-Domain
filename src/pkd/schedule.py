"""SCHEDULE: write OS scheduler files for the two jobs.

  daily   `pkd daily`  Hacker News digest, every day
  weekly  `pkd run`    full update cycle onto a run/<date> branch, once a week

Files are written, not installed: each file's header says the one command that installs it, so
nothing on the machine changes until Harris runs that command. Both jobs run with the current
Python (`python -m pkd`), so the scheduler uses the same environment pkd was installed into.
Missed runs (machine asleep) start at next wake: StartWhenAvailable on Windows, Persistent=true
on systemd; launchd does this by default."""
from __future__ import annotations

import platform
import sys
from pathlib import Path
from xml.sax.saxutils import escape

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WIN_DAYS = dict(zip(DAYS, ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]))
LABEL = "com.pkd"


def _hm(s: str) -> tuple[int, int]:
    h, m = s.split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"bad time {s!r}, want HH:MM")
    return h, m


def _jobs(daily_at: str, weekly_on: str, weekly_at: str):
    if weekly_on not in DAYS:
        raise ValueError(f"weekly_on must be one of {DAYS}")
    return [("daily", ["daily"], _hm(daily_at), None), ("weekly", ["run"], _hm(weekly_at), weekly_on)]


def windows_xml(name: str, python: str, root: Path, args: list[str], hm: tuple[int, int], day: str | None) -> str:
    trigger = (
        f"<CalendarTrigger><StartBoundary>2026-01-01T{hm[0]:02d}:{hm[1]:02d}:00</StartBoundary>"
        + ("<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>" if day is None else
           f"<ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><{WIN_DAYS[day]} /></DaysOfWeek>"
           "</ScheduleByWeek>")
        + "</CalendarTrigger>"
    )
    arguments = escape(f'-m pkd --root "{root}" ' + " ".join(args))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<!-- Install: schtasks /Create /TN "pkd-{name}" /XML "pkd-{name}.xml" -->
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Personal Knowledge Domain: {name} job</Description></RegistrationInfo>
  <Triggers>{trigger}</Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>true</StopIfGoingOnBatteries>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <ExecutionTimeLimit>PT3H</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(python)}</Command><Arguments>{arguments}</Arguments><WorkingDirectory>{escape(str(root))}</WorkingDirectory></Exec>
  </Actions>
</Task>
"""


def launchd_plist(name: str, python: str, root: Path, args: list[str], hm: tuple[int, int], day: str | None) -> str:
    argv = "".join(f"<string>{escape(a)}</string>" for a in [python, "-m", "pkd", "--root", str(root), *args])
    weekday = "" if day is None else f"<key>Weekday</key><integer>{(DAYS.index(day) + 1) % 7}</integer>"
    log = escape(str(root / "data" / "logs" / f"{name}.log"))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!-- Install: mkdir -p "{escape(str(root / 'data' / 'logs'))}" && cp {LABEL}.{name}.plist ~/Library/LaunchAgents/ && launchctl load ~/Library/LaunchAgents/{LABEL}.{name}.plist -->
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}.{name}</string>
  <key>ProgramArguments</key><array>{argv}</array>
  <key>WorkingDirectory</key><string>{escape(str(root))}</string>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hm[0]}</integer><key>Minute</key><integer>{hm[1]}</integer>{weekday}</dict>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""


def systemd_units(name: str, python: str, root: Path, args: list[str], hm: tuple[int, int], day: str | None) -> tuple[str, str]:
    cmd = " ".join(f'"{a}"' if " " in a else a for a in [python, "-m", "pkd", "--root", str(root), *args])
    when = f"*-*-* {hm[0]:02d}:{hm[1]:02d}:00" if day is None else f"{day.capitalize()} *-*-* {hm[0]:02d}:{hm[1]:02d}:00"
    service = f"""# Install: cp pkd-{name}.service pkd-{name}.timer ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now pkd-{name}.timer
[Unit]
Description=Personal Knowledge Domain: {name} job
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory={root}
ExecStart={cmd}
TimeoutStartSec=3h
"""
    timer = f"""[Unit]
Description=Personal Knowledge Domain: {name} timer

[Timer]
OnCalendar={when}
Persistent=true

[Install]
WantedBy=timers.target
"""
    return service, timer


def detect_os() -> str:
    return {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")


def write_schedule(root: Path, os_name: str | None = None, out: Path | None = None, daily_at: str = "07:30",
                   weekly_on: str = "sun", weekly_at: str = "09:00", python: str | None = None) -> list[Path]:
    os_name = os_name or detect_os()
    out = out or root / "scheduler"
    python = python or sys.executable
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, args, hm, day in _jobs(daily_at, weekly_on, weekly_at):
        if os_name == "windows":
            p = out / f"pkd-{name}.xml"
            p.write_text(windows_xml(name, python, root, args, hm, day), encoding="utf-16")
            written.append(p)
        elif os_name == "macos":
            p = out / f"{LABEL}.{name}.plist"
            p.write_text(launchd_plist(name, python, root, args, hm, day))
            written.append(p)
        elif os_name == "linux":
            service, timer = systemd_units(name, python, root, args, hm, day)
            for p, body in ((out / f"pkd-{name}.service", service), (out / f"pkd-{name}.timer", timer)):
                p.write_text(body)
                written.append(p)
        else:
            raise ValueError(f"unknown os {os_name}")
    return written
