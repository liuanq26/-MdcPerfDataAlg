"""查 run 库取 BPR/BER/events/起止时间（仅显示，不落库；查不到不阻断）。"""

from typing import Dict, List

from ..context import Context
from ..utils import proc

SQL = (
    "use run; select run_number,numberOfEvents,startTime,endTime,BPR_PRB,BER_PRB "
    "from RunParams where run_number in ({ids});"
)

CHUNK = 500


def _query(host, ids, cfg, log):
    sql = SQL.format(ids=",".join(str(i) for i in ids))
    cmd = [
        "mysql",
        f"--connect-timeout={int(cfg.get('db.timeout', 10))}",
        "-h", host,
        "-u", str(cfg.get("db.user", "")),
        f"-p{cfg.get('db.password', '')}",
        "-N", "-B", "-e", sql,
    ]
    res = proc.run(cmd, timeout=int(cfg.get("db.timeout", 10)) + 20)
    if not res.ok:
        log.warn(f"{host}: {res.tail(200)}")
        return None

    rows = {}
    for line in res.out.splitlines():
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 6:
            continue
        run_no, nevents, estart, eend, bpr, ber = parts[:6]
        try:
            rows[int(run_no)] = {
                "nevents": int(float(nevents)) if nevents not in ("", "NULL") else None,
                "estart": "" if estart == "NULL" else estart,
                "eend": "" if eend == "NULL" else eend,
                "bpr": float(bpr) if bpr not in ("", "NULL") else None,
                "ber": float(ber) if ber not in ("", "NULL") else None,
            }
        except ValueError:
            continue
    return rows


def fetch(ctx: Context, run_ids: List[int]) -> Dict[int, dict]:
    """查库取元信息，返回 {run: {...}}；全部失败返回空 dict。"""
    if not run_ids:
        return {}

    hosts = list(ctx.cfg.get("db.hosts") or [])
    retries = int(ctx.cfg.get("db.retries", 2))
    data = {}
    for host in hosts:
        for _ in range(retries):
            got = None
            for start in range(0, len(run_ids), CHUNK):
                part = _query(host, run_ids[start:start + CHUNK], ctx.cfg, ctx.log)
                if part is None:
                    got = None
                    break
                got = got or {}
                got.update(part)
            if got is not None:
                data = got
                break
        if data:
            ctx.log.info(f"meta via {host} {len(data)}/{len(run_ids)}")
            break

    if not data:
        ctx.log.warn("all db hosts failed, continue without meta")
    return data
