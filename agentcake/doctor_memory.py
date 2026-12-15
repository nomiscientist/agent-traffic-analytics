"""doctor's Memory line on a server: the memory serve holds, against the most it may hold, and the restarts its watch
made (/api/health's memory: liveness.status).

    lines(health, c) -> list   [] when the server did not answer, is an AgentCake before 0.6.6, or runs where its
                               memory is not measured (off Linux); else one line: a WARN while its background work
                               waits after restarts in a row (memory's hold, restart_loop.py: until when), when its
                               watch restarted it in the last recent_days days, or when it holds warn_share of its
                               limit (data/liveness.json); else a pass
"""
import datetime

from agentcake import timezone
from agentcake.datafiles import load
from agentcake.doctor_lines import WARN
from agentcake.storage_config import now_ms
from agentcake.units import BYTES_PER_MB, MS_PER_DAY, MS_PER_S
from agentcake.wording import text


def lines(health, c):
    facts = (health or {}).get("memory")
    if not isinstance(facts, dict) or not facts.get("used_bytes") or not facts.get("limit_bytes"):
        return []
    cfg = load("data/liveness.json")
    used, most = facts["used_bytes"], facts["limit_bytes"]
    info = text("doctor_memory_info", used=_mb(used), limit=_mb(most))
    hold = facts.get("hold")
    if isinstance(hold, dict) and type(hold.get("until_ms")) is int:
        return [(text("doctor_memory"), WARN, text("doctor_memory_held", count=hold.get("restarts"),
                                                   when=_clock(hold["until_ms"], c), info=info))]
    since = now_ms() - cfg["recent_days"] * MS_PER_DAY
    recent = [entry for entry in facts.get("restarts") or [] if (entry.get("at_ms") or 0) >= since]
    if recent:
        last = recent[-1]
        why = text("doctor_memory_why_" + last.get("why", ""), used=_mb(last.get("used_bytes") or 0),
                   limit=_mb(last.get("limit_bytes") or 0), address=last.get("address", ""))
        said = text("doctor_memory_restarted", count=len(recent), days=cfg["recent_days"],
                    when=_clock(last["at_ms"], c), why=why, info=info)
        return [(text("doctor_memory"), WARN, said)]
    if used >= cfg["warn_share"] * most:
        return [(text("doctor_memory"), WARN, text("doctor_memory_high", info=info,
                                                   restart=_mb(cfg["restart_share"] * most)))]
    return [(text("doctor_memory"), True, info)]


def _mb(n):
    return round(n / BYTES_PER_MB)


def _clock(ms, c):
    """A restart's time in AgentCake's time zone, as the log import's line writes its time."""
    zone = timezone.chosen(c)
    shown = datetime.datetime.fromtimestamp(ms / MS_PER_S, zone)
    return shown.strftime(text("doctor_logs_time", zone=timezone.short(zone, ms)))
