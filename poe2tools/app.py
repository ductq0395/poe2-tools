"""PoE2 local tools – web app on 127.0.0.1 only."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import config as cfgmod
from . import flip, ground
from .db import DB
from .gamelog import LogReader, candidates, filter_status, find_log
from .prices import Prices, pick_league

HOST = "127.0.0.1"
PORT = int(os.environ.get("POE2_TOOLS_PORT", "8788"))
STATIC = Path(__file__).parent / "static"
log = logging.getLogger("poe2tools")
state: dict = {}


def cfg() -> cfgmod.Config:
    return state["cfg"]


def run_bg(coro) -> None:
    t = asyncio.create_task(coro)
    state.setdefault("tasks", set()).add(t)
    t.add_done_callback(state["tasks"].discard)


async def scan_log() -> dict:
    lr: LogReader = state["log"]
    path = find_log(cfg().client_log_path, cfg().patch_game_path)
    if not path:
        lr.status = "Không tìm thấy Client.txt của PoE2 – nhập đường dẫn trong Cài đặt"
        return {"found": False}
    try:
        st = await asyncio.to_thread(lr.scan, path, set())
        lr.status = ""
        return {"found": True, **st}
    except Exception as e:  # noqa: BLE001
        log.exception("đọc Client.txt lỗi")
        lr.status = f"Lỗi đọc log: {e}"
        return {"found": True, "error": str(e)}


async def log_loop():
    while True:
        await scan_log()
        await asyncio.sleep(20)


def setup_logging() -> Path:
    from logging.handlers import RotatingFileHandler
    cfgmod.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path = cfgmod.CONFIG_DIR / "poe2-tools.log"
    h = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.setLevel(logging.DEBUG if os.environ.get("POE2_TOOLS_DEBUG") else logging.INFO)
    log.addHandler(h)
    return path


async def check_league() -> dict:
    """Xem league đang chọn còn chạy không; league_auto bật thì chuyển sang league thử thách mới nhất."""
    c = cfg()
    info = state.setdefault("league_info", {})
    try:
        ls = await state["prices"].leagues()
    except Exception as e:  # noqa: BLE001
        info.update(checked=time.time(), error=str(e))
        return info
    current = [l for l in ls if not l["old"]]
    newest = pick_league(current)
    msg = ""
    if c.league_auto and newest and newest != c.league:
        old = c.league
        c.league = newest
        cfgmod.save(c)
        msg = f"Đã tự chuyển league: {old or '(trống)'} → {newest}"
        log.info(msg)
    me = next((l for l in ls if l["name"] == c.league), None)
    info.update(checked=time.time(), error="", newest=newest, msg=msg or info.get("msg", ""),
                ended=bool(me and me["old"]), unknown=bool(c.league and not me),
                indexed=bool(me and me.get("indexed")))
    return info


async def league_loop():
    while True:
        await check_league()
        # chưa có league thử thách (vd trước giờ mở league) → hỏi lại sau 10 phút, có rồi thì 1 giờ
        await asyncio.sleep(600 if not state["league_info"].get("newest") else 3600)


async def flip_auto_loop():
    """Tự quét tab Flip theo cfg.flip_auto_minutes (xem flip.auto_step)."""
    await asyncio.sleep(20)
    while True:
        try:
            delay = await flip.auto_step(state["flip"], cfg())
        except Exception:  # noqa: BLE001
            logging.getLogger("poe2tools").exception("flip auto lỗi")
            delay = 600
        await asyncio.sleep(max(10.0, delay))


@asynccontextmanager
async def lifespan(app: FastAPI):
    state["cfg"] = cfgmod.load()
    state["db"] = DB(cfgmod.DB_FILE)
    state["log"] = LogReader(state["db"])
    state["prices"] = Prices()
    state["flip"] = flip.FlipScanner()
    state["ground"] = ground.GroundScanner()
    task = asyncio.create_task(log_loop())
    flip_task = asyncio.create_task(flip_auto_loop())
    league_task = asyncio.create_task(league_loop())
    yield
    task.cancel()
    flip_task.cancel()
    league_task.cancel()
    state["ground"].close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host", "")
    if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        return JSONResponse({"detail": "bad host"}, status_code=403)   # DNS-rebinding guard
    if request.method != "GET" and request.headers.get("x-local-app") != "1":
        return JSONResponse({"detail": "missing header"}, status_code=403)  # CSRF guard
    return await call_next(request)


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


def _need_league():
    if not cfg().league:
        raise HTTPException(400, "Chưa chọn league trong Cài đặt")


# ---------------- config ----------------
@app.get("/api/config")
async def get_config():
    return cfg().public()


@app.post("/api/config")
async def set_config(body: dict):
    c = cfg()
    for k, v in body.items():
        if hasattr(c, k):
            setattr(c, k, v)
    cfgmod.save(c)
    return c.public()


@app.get("/api/league/status")
async def league_status(refresh: bool = False):
    if refresh or not state.get("league_info", {}).get("checked"):
        await check_league()
    return {"league": cfg().league, "auto": cfg().league_auto, **state.get("league_info", {})}


@app.get("/api/leagues")
async def leagues():
    try:
        return await state["prices"].leagues()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"poe.ninja: {e}")


# ---------------- prices ----------------
@app.get("/api/prices")
async def prices_api(force: bool = False):
    _need_league()
    p: Prices = state["prices"]
    await p.refresh(cfg().league, 0 if force else 1800)
    return {"items": p.items, "rates": p.rates, "age": time.time() - p.loaded_at, "errors": p.errors, "league": p.league}


def to_div(amount: float | None, currency: str | None) -> float | None:
    """Whisper prices: "5 exalted", "1 divine", "20 chaos", or full names."""
    if amount is None or not currency:
        return None
    p: Prices = state["prices"]
    c = currency.lower().strip()
    if c in ("divine", "divine orb", "div"):
        return amount
    for short, full in (("exalted", "Exalted Orb"), ("exa", "Exalted Orb"), ("chaos", "Chaos Orb")):
        if c in (short, full.lower()):
            rate = p.rates.get("exalted" if "Exalted" in full else "chaos")
            return amount / rate if rate else None
    v = p.div.get(currency) or next((x for n, x in p.div.items() if n.lower() == c), None)
    return amount * v if v else None


# ---------------- flip ----------------
@app.get("/api/flip")
async def flip_get():
    f = state["flip"]
    return {"state": f.state, "data": f.data, "wait": f.can_scan(cfg().league), "types": flip.FLIP_TYPES,
            "auto": f.auto}


@app.post("/api/flip/scan")
async def flip_scan():
    f, c = state["flip"], cfg()
    _need_league()
    if f.state["running"]:
        raise HTTPException(409, "Đang quét")
    wait = f.can_scan(c.league)
    if wait > 0:
        raise HTTPException(429, f"poe.ninja chỉ làm mới mỗi 30 phút – chờ thêm {wait / 60:.0f} phút rồi quét lại")
    run_bg(f.scan(c.league, c.flip_types, int(c.flip_max_items), float(c.flip_min_volume)))
    return {"ok": True}


# ---------------- giá đồ rớt trên map (OCR + overlay) ----------------
@app.get("/api/ground")
async def ground_get(check: bool = False):
    g = state["ground"]
    out = {"running": g.running, "last": g.last, "command": shutil.which("poe2-scan") or str(Path(sys.executable).with_name("poe2-scan"))}
    if check:
        out["problems"] = await asyncio.to_thread(ground.problems)
    return out


@app.post("/api/ground/scan")
async def ground_scan():
    """Gọi từ lệnh poe2-scan (phím tắt) hoặc nút Quét thử."""
    g, c = state["ground"], cfg()
    if not c.league:
        await check_league()            # vừa bật bằng phím tắt: league_loop có thể chưa chạy xong
    _need_league()
    if g.running:
        return {"ok": True}
    if not state.get("ground_ok"):
        bad = await asyncio.to_thread(ground.problems)
        if bad:
            raise HTTPException(503, "; ".join(bad))
        state["ground_ok"] = True
    p: Prices = state["prices"]
    run_bg(g.scan(c, p))
    return {"ok": True}


# ---------------- game log: map tracker + trades ----------------
@app.get("/api/log/status")
async def log_status():
    lr = state["log"]
    return {"path": find_log(cfg().client_log_path, cfg().patch_game_path), "status": lr.status,
            "last_scan": lr.last_scan, "tried": candidates(cfg().patch_game_path)}


@app.post("/api/log/scan")
async def log_scan():
    return await scan_log()


@app.get("/api/maps")
async def maps_api(days: float = 1):
    db = state["db"]
    since = time.time() - days * 86400 if days > 0 else 0
    runs = db.q("SELECT * FROM map_runs WHERE started>=? ORDER BY started DESC LIMIT 2000", (since,))
    sess = db.q("SELECT id, name, tag, started, COALESCE(ended, ?) ended FROM sessions", (time.time(),))
    for r in runs:
        s = next((x for x in sess if x["started"] <= r["started"] <= x["ended"]), None)
        r["session"] = (s["name"] + (f" [{s['tag']}]" if s["tag"] else "")) if s else ""
    n = len(runs)
    act = sum(r["active"] for r in runs)
    span = (max(r["ended"] for r in runs) - min(r["started"] for r in runs)) if runs else 0
    by_name: dict[str, dict] = {}
    for r in runs:
        b = by_name.setdefault(r["name"], {"name": r["name"], "n": 0, "active": 0.0, "deaths": 0})
        b["n"] += 1
        b["active"] += r["active"]
        b["deaths"] += r["deaths"]
    return {"runs": runs, "count": n, "active": act, "avg": act / n if n else 0, "deaths": sum(r["deaths"] for r in runs),
            "per_hour": n / (span / 3600) if span > 600 else None, "by_name": sorted(by_name.values(), key=lambda x: -x["n"])[:30]}


@app.get("/api/trades")
async def trades_api(days: float = 7):
    db = state["db"]
    if cfg().league:
        try:
            await state["prices"].refresh(cfg().league)
        except Exception:  # noqa: BLE001
            pass
    since = time.time() - days * 86400 if days > 0 else 0
    rows = db.q("SELECT * FROM trades WHERE ts>=? ORDER BY ts DESC LIMIT 3000", (since,))
    for r in rows:
        r["div"] = to_div(r["price"], r["currency"])
    done_in = [r for r in rows if r["dir"] == "in" and r["status"] == "đã giao dịch"]
    done_out = [r for r in rows if r["dir"] == "out" and r["status"] == "đã giao dịch"]
    return {"rows": rows, "asked": sum(1 for r in rows if r["dir"] == "in"), "sold": len(done_in),
            "income": sum(r["div"] or 0 for r in done_in), "bought": len(done_out),
            "spent": sum(r["div"] or 0 for r in done_out)}


# ---------------- farm sessions (time + maps; income typed in by hand until GGG opens a stash API) ----------------
@app.get("/api/sessions")
async def sessions():
    db = state["db"]
    rows = db.q("SELECT * FROM sessions ORDER BY id DESC")
    now = time.time()
    for r in rows:
        end = r["ended"] or now
        r["maps"] = db.one("SELECT COUNT(*) n FROM map_runs WHERE started>=? AND started<=?", (r["started"], end))["n"]
        r["hours"] = max((end - r["started"]) / 3600, 1e-6)
        r["profit"] = (r["income"] or 0) - (r["cost"] or 0)
        r["per_hour"] = r["profit"] / r["hours"] if r["income"] else None
        r["per_map"] = r["profit"] / r["maps"] if r["income"] and r["maps"] else None
        r["maps_per_hour"] = r["maps"] / r["hours"] if r["hours"] > 0.05 else None
    return rows


@app.post("/api/session/start")
async def session_start(body: dict | None = None):
    db = state["db"]
    if db.one("SELECT id FROM sessions WHERE ended IS NULL"):
        raise HTTPException(400, "Đang có phiên chưa dừng")
    name = (body or {}).get("name") or time.strftime("Phiên %d/%m %H:%M")
    tag = str((body or {}).get("tag") or "").strip()[:40]
    with db.conn:
        db.conn.execute("INSERT INTO sessions(name, tag, started) VALUES (?,?,?)", (name, tag, time.time()))
    return {"ok": True}


@app.post("/api/session/stop")
async def session_stop():
    db = state["db"]
    s = db.one("SELECT id FROM sessions WHERE ended IS NULL")
    if not s:
        raise HTTPException(400, "Không có phiên đang chạy")
    await scan_log()               # count the last map too
    with db.conn:
        db.conn.execute("UPDATE sessions SET ended=? WHERE id=?", (time.time(), s["id"]))
    return {"ok": True}


@app.post("/api/session/{sid}")
async def session_update(sid: int, body: dict):
    sets, args = [], []
    for k in ("name", "tag", "note"):
        if k in body:
            sets.append(f"{k}=?")
            args.append(str(body[k] or "").strip()[:200])
    for k in ("income", "cost"):
        if k in body:
            sets.append(f"{k}=?")
            args.append(float(body[k] or 0))
    if sets:
        with state["db"].conn:
            state["db"].conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE id=?", (*args, sid))
    return {"ok": True}


@app.delete("/api/session/{sid}")
async def session_delete(sid: int):
    with state["db"].conn:
        state["db"].conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
    return {"ok": True}


# ---------------- top bar ----------------
@app.get("/api/topbar")
async def topbar():
    return {"filter": await asyncio.to_thread(filter_status, cfg().poe_docs_path), "warn_days": cfg().filter_warn_days}


# ---------------- game patch (PoeRedux port) ----------------
patch_job: dict = {"running": False, "log": [], "result": None, "error": ""}


def _mod_choices(c: cfgmod.Config) -> dict:
    from .gamepatch import MOD_LINES
    return {k: (c.mod_choices.get(k, g) or None) for k, _t, _cat, g in MOD_LINES}


def _group_colors(c: cfgmod.Config) -> dict:
    from .gamepatch import GROUP_COLORS
    return {**GROUP_COLORS, **c.group_colors}


@app.get("/api/patch")
async def patch_info():
    from . import gamepatch as gp
    c = cfg()
    return {"path": c.patch_game_path, "minimap": c.patch_minimap, "colormods": c.patch_colormods,
            "atlasfog": c.patch_atlasfog, "delirium": c.patch_delirium, "reveal": c.minimap_reveal,
            "lines": [{"key": k, "text": t, "cat": cat, "default": g} for k, t, cat, g in gp.MOD_LINES],
            "choices": _mod_choices(c), "colors": _group_colors(c), "groups": list(gp.GROUP_COLORS),
            "ooz": gp.ooz is not None, "game_running": gp.game_running(),
            "status": gp.status(c.patch_game_path), "job": patch_job}


@app.post("/api/patch/settings")
async def patch_settings(body: dict):
    c = cfg()
    for k in ("patch_game_path", "patch_minimap", "patch_colormods", "patch_atlasfog", "patch_delirium", "minimap_reveal",
              "mod_choices", "group_colors"):
        if k in body:
            setattr(c, k, body[k])
    cfgmod.save(c)
    return {"ok": True}


@app.post("/api/patch/run")
async def patch_run(body: dict):
    """mode: dry | apply | restore"""
    from . import gamepatch as gp
    if patch_job["running"]:
        raise HTTPException(409, "Đang patch")
    c = cfg()
    mode = body.get("mode", "dry")
    patch_job.update(running=True, log=[], result=None, error="")
    plog = logging.getLogger("poe2tools.patch")

    def say(msg: str):
        patch_job["log"].append(msg)
        plog.info(msg)

    def work():
        return gp.run(c.patch_game_path, minimap=c.patch_minimap, reveal=float(c.minimap_reveal),
                      colormods=c.patch_colormods, mod_choices=_mod_choices(c), group_colors=_group_colors(c),
                      atlasfog=c.patch_atlasfog, delirium=c.patch_delirium, dry_run=mode == "dry", restore_all=mode == "restore", log=say)

    async def job():
        try:
            patch_job["result"] = await asyncio.to_thread(work)
        except Exception as e:  # noqa: BLE001
            plog.exception("patch lỗi")
            patch_job["error"] = str(e)
        finally:
            patch_job["running"] = False
    run_bg(job())
    return {"ok": True}


def main():
    import uvicorn
    print(f"PoE2 tools (local) → http://{HOST}:{PORT}")
    print(f"Code đang chạy từ: {Path(__file__).parent}")
    print(f"Log: {setup_logging()}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
