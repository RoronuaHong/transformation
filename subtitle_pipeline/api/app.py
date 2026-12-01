"""FastAPI ops server: schedule + admin APIs + workbench Try. Public frontend is transform/."""

from __future__ import annotations

# Windows: hide ffmpeg/python child console flashes (must patch before workers run).
import win_no_console  # noqa: F401

import json
import os
import subprocess
import sys
import time
import urllib.request
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from api.mongo import MongoStore
from api.runner import current_status, run_locked, sync_links_from_queue
from api.security import require_admin
from api.settings import Settings, get_settings

_store: MongoStore | None = None
_scheduler = None
# Runs started before this instant belong to a prior process; on boot they can
# never still be in flight, so any left `running` are orphans and get sealed.
_PROCESS_BOOT_TS = time.time()

# Try 上传大小门禁：尽早按声明长度拒绝，并在分块读取时兜底；完整流式落盘仍需后续重构。
_TRY_UPLOAD_MAX_BYTES = 500 * 1024 * 1024
_TRY_BATCH_MAX_BYTES = 1024 * 1024 * 1024
_TRY_FORM_OVERHEAD_BYTES = 8 * 1024 * 1024


def reject_oversized_upload(request: Request, limit: int) -> None:
    raw = request.headers.get("content-length", "")
    try:
        declared = int(raw)
    except (TypeError, ValueError):
        return
    if declared > limit + _TRY_FORM_OVERHEAD_BYTES:
        raise HTTPException(status_code=413, detail="upload too large")


async def read_upload_limited(upload: UploadFile, limit: int) -> bytes:
    buf = bytearray()
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit:
            raise HTTPException(status_code=413, detail="upload too large")
    return bytes(buf)


def store() -> MongoStore:
    if _store is None:
        raise HTTPException(status_code=503, detail="mongo not ready")
    return _store


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _store, _scheduler
    import os

    from pipeline import find_ffmpeg

    try:
        os.environ.setdefault("FFMPEG_PATH", find_ffmpeg())
    except FileNotFoundError:
        pass

    settings = get_settings()
    mongo_ready = False
    try:
        candidate = MongoStore(settings)
        candidate.ping()
        _store = candidate
        mongo_ready = True
        _store.write_log("info", "api", "ops api started (mongo)")
    except Exception as e:
        # Workbench /api/try/* does not need Mongo; keep API up for local try.
        from api.memory_store import MemoryStore

        print(
            f"WARNING: MongoDB not reachable at {settings.mongo_uri} ({e}). "
            "Using in-memory store; admin persistence disabled until mongod :27018 is up."
        )
        _store = MemoryStore()
        _store.write_log("info", "api", "ops api started (memory fallback)")

    # Seal runs orphaned by a hard restart of a previous process. Runs started
    # after our boot ts are untouched (none exist at startup), so a live job can
    # never be mislabeled.
    try:
        sealed = _store.reconcile_stale_runs(_PROCESS_BOOT_TS)
        if sealed:
            _store.write_log(
                "warning", "api", f"sealed {sealed} orphaned run(s) from prior process"
            )
    except Exception as e:
        print(f"WARNING: run reconciliation failed: {e}")

    if settings.schedule_enabled and mongo_ready:
        from apscheduler.schedulers.background import BackgroundScheduler
        from apscheduler.triggers.cron import CronTrigger

        _scheduler = BackgroundScheduler(timezone="Asia/Shanghai")

        def _cron_parts(expr: str) -> dict[str, str]:
            minute, hour, day, month, dow = expr.split()
            return {
                "minute": minute,
                "hour": hour,
                "day": day,
                "month": month,
                "day_of_week": dow,
            }

        _scheduler.add_job(
            lambda: _job_discover(settings),
            CronTrigger(**_cron_parts(settings.schedule_discover)),
            id="daily_discover",
            replace_existing=True,
        )
        _scheduler.add_job(
            lambda: _job_batch(settings, fast=False),
            CronTrigger(**_cron_parts(settings.schedule_batch)),
            id="daily_batch",
            replace_existing=True,
        )
        if settings.game_claim_enabled:
            _scheduler.add_job(
                lambda: _job_game_claim(settings),
                CronTrigger(**_cron_parts(settings.schedule_game_claim)),
                id="weekly_game_claim",
                replace_existing=True,
            )
        _scheduler.start()
        _store.write_log(
            "info",
            "scheduler",
            (
                f"discover={settings.schedule_discover} "
                f"batch={settings.schedule_batch} "
                f"game_claim={settings.schedule_game_claim if settings.game_claim_enabled else 'disabled'}"
            ),
        )
    yield
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
    if _store is not None:
        _store.write_log("info", "api", "ops api stopping")
        _store.close()
        _store = None


app = FastAPI(
    title="Vitual ops (backend)",
    description="Admin/ops API + workbench Try. Public frontend is Next.js `transform/` (port 3000). "
    "This service is the management backend (port 8901) + scheduler.",
    lifespan=lifespan,
    docs_url="/admin/docs",
    redoc_url=None,
)

_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class InboxBody(BaseModel):
    url: str = Field(..., min_length=8, description="original pasted URL")
    topic: str = "inbox"
    title: str | None = None


class DiscoverBody(BaseModel):
    topic: str | None = None
    dry_run: bool = False
    mock: bool = False


class CrawlerCrawlBody(BaseModel):
    keyword: str = Field(..., min_length=1, description="搜索关键词 / 创作者 sec_user_id")
    platforms: str = Field(
        default="bilibili,douyin,youtube,telegram",
        description="逗号分隔：bilibili,douyin,youtube,telegram（抖音为内置 X-Bogus 直连，需 cookies.douyin.txt；telegram 需配 telegram_channels）",
    )
    quota: int = Field(default=10, ge=1, le=50, description="每平台抓取条数上限")
    telegram_channels: str = Field(
        default="",
        description="telegram 平台专用：逗号分隔的频道 @handle（无免费关键词搜索，按频道扫最近帖子并匹配关键词）",
    )


class CrawlerSearchBody(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=200, description="搜索关键词")
    platforms: list[str] = Field(
        default_factory=lambda: ["bilibili", "douyin", "youtube", "telegram"]
    )
    quota: int = Field(default=12, ge=1, le=30, description="每平台返回的候选条数")
    telegram_channels: str = Field(default="", description="Telegram 公开频道 @handle，逗号分隔")
    youtube_token: str = Field(default="", description="YouTube Data API Key（选填，随请求带上）")
    douyin_token: str = Field(default="", description="抖音登录态 Token（sessionid 或整段 Cookie，等价登录态）")


class CrawlerImportItem(BaseModel):
    platform: str
    video_id: str
    url: str
    original_url: str | None = None
    title: str | None = None
    author: str | None = None
    author_id: str | None = None
    thumb_url: str | None = None
    views: int | None = None
    published_at: float | None = None


class CrawlerImportBody(BaseModel):
    items: list[CrawlerImportItem] = Field(default_factory=list)
    keyword: str = ""


class CrawlerLinkRef(BaseModel):
    platform: str = Field(..., min_length=1, max_length=40)
    video_id: str = Field(..., min_length=1, max_length=200)


class CrawlerLinkActionBody(BaseModel):
    action: Literal["pause", "resume", "reprocess", "delete"]
    items: list[CrawlerLinkRef] = Field(default_factory=list, max_length=50)
    limit: int = Field(default=100, ge=1, le=200)


class DouyinCookiesBody(BaseModel):
    cookies: str = Field(..., min_length=1, description="Netscape cookies.txt 内容（登录抖音后从浏览器扩展导出）")


class BatchBody(BaseModel):
    fast: bool = True
    limit: int = 1
    requeue_failed: bool = True


class GameClaimBody(BaseModel):
    dry_run: bool = False
    headless: bool | None = None
    stores: list[str] = Field(default_factory=lambda: ["epic", "steam"])
    epic_urls: list[str] = Field(default_factory=list)
    steam_urls: list[str] = Field(default_factory=list)


def _job_discover(settings: Settings, body: DiscoverBody | None = None) -> dict:
    from discover.run_discover import main as discover_main

    b = body or DiscoverBody()
    argv: list[str] = []
    if b.topic:
        argv += ["--topic", b.topic]
    if b.dry_run:
        argv.append("--dry-run")
    if b.mock:
        argv.append("--mock")
    return run_locked(
        store(),
        settings,
        "discover",
        lambda: discover_main(argv),
    )


def _job_crawler(settings: Settings, argv: list[str]) -> dict:
    from discover.run_discover import main as discover_main

    return run_locked(store(), settings, "crawler", lambda: discover_main(argv))


def _set_discover_schedule(enabled: bool) -> bool:
    """Runtime pause/resume of the daily_discover cron job (optional scheduling)."""
    if _scheduler is None:
        return False
    job = _scheduler.get_job("daily_discover")
    if job is None:
        return False
    if enabled:
        _scheduler.resume_job("daily_discover")
    else:
        _scheduler.pause_job("daily_discover")
    return True


def _discover_enabled() -> bool:
    if _scheduler is None:
        return False
    job = _scheduler.get_job("daily_discover")
    return job is not None and job.next_run_time is not None


def _job_batch(settings: Settings, *, fast: bool, limit: int = 1, requeue: bool = True) -> dict:
    from discover.run_batch import main as batch_main
    from langs import DEFAULT_PACK

    argv = ["--langs", DEFAULT_PACK, "--limit", str(limit)]
    if fast:
        argv += ["--no-multipass", "--device", "cpu"]
    if requeue:
        argv.append("--requeue-failed")
    return run_locked(store(), settings, "batch", lambda: batch_main(argv))


def _job_export(settings: Settings) -> dict:
    from discover.export_site import main as export_main

    return run_locked(store(), settings, "export", lambda: export_main([]))


def _job_game_claim(settings: Settings, body: GameClaimBody | None = None) -> dict:
    from game_claim.runner import run_from_settings

    b = body or GameClaimBody()
    return run_locked(
        store(),
        settings,
        "game_claim",
        lambda: run_from_settings(
            settings,
            stores=b.stores,
            headless=b.headless,
            dry_run=b.dry_run,
            epic_urls=b.epic_urls,
            steam_urls=b.steam_urls,
        ),
    )


def _job_inbox(settings: Settings, body: InboxBody) -> dict:
    from discover.run_inbox import main as inbox_main

    argv = ["--url", body.url, "--topic", body.topic]
    if body.title:
        argv += ["--title", body.title]
    result = run_locked(store(), settings, "inbox", lambda: inbox_main(argv))
    sync_links_from_queue(store(), source="inbox")
    return result


@app.get("/health")
def health() -> dict[str, Any]:
    mongo_ok = False
    store_kind = "none"
    try:
        s = store()
        s.ping()
        mongo_ok = getattr(s, "client", None) is not None
        store_kind = "mongo" if mongo_ok else "memory"
    except Exception:
        mongo_ok = False
    return {
        "ok": True,
        "role": "backend-ops",
        "frontend": "transform/ Next.js :3000",
        "admin": "materials_hub /crawler (gateway -> /ops-api/admin/*)",
        "mongo": mongo_ok,
        "store": store_kind,
        "scheduler": current_status(),
    }


@app.get("/admin/status", dependencies=[Depends(require_admin)])
def admin_status() -> dict[str, Any]:
    from discover.queue_db import QueueDB

    q = QueueDB()
    try:
        queue = q.count_by_status()
    finally:
        q.close()
    jobs = []
    if _scheduler is not None:
        for j in _scheduler.get_jobs():
            jobs.append({"id": j.id, "next_run": str(j.next_run_time)})
    return {
        "queue": queue,
        "run": current_status(),
        "schedule": jobs,
        "unacked_alerts": len(store().list_alerts(unacked_only=True, limit=50)),
    }


@app.post("/admin/inbox", dependencies=[Depends(require_admin)])
def admin_inbox(
    body: InboxBody, background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    background.add_task(_job_inbox, settings, body)
    return {"accepted": True, "action": "inbox", "original_url": body.url}


@app.post("/admin/discover", dependencies=[Depends(require_admin)])
def admin_discover(
    body: DiscoverBody, background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    background.add_task(_job_discover, settings, body)
    return {"accepted": True, "action": "discover"}


@app.post("/admin/batch", dependencies=[Depends(require_admin)])
def admin_batch(
    body: BatchBody, background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    background.add_task(
        _job_batch, settings, fast=body.fast, limit=body.limit, requeue=body.requeue_failed
    )
    return {"accepted": True, "action": "batch"}


@app.post("/admin/export", dependencies=[Depends(require_admin)])
def admin_export(
    background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    background.add_task(_job_export, settings)
    return {"accepted": True, "action": "export"}


@app.post("/admin/game-claim", dependencies=[Depends(require_admin)])
def admin_game_claim(
    body: GameClaimBody, background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    background.add_task(_job_game_claim, settings, body)
    return {"accepted": True, "action": "game_claim", "stores": body.stores, "dry_run": body.dry_run}


@app.get("/admin/links", dependencies=[Depends(require_admin)])
def admin_links(limit: int = 100) -> dict:
    sync_links_from_queue(store(), source="sync")
    return {"items": store().list_links(limit=limit)}


@app.get("/admin/crawler/capabilities", dependencies=[Depends(require_admin)])
def admin_crawler_capabilities() -> dict:
    """Per-platform readiness for the crawler console (login / channel needs)."""
    from discover.preview import capabilities

    return capabilities()


@app.post("/admin/crawler/search", dependencies=[Depends(require_admin)])
def admin_crawler_search(body: CrawlerSearchBody) -> dict:
    """Keyword preview across the four platforms. Candidates only, no DB writes."""
    from discover.preview import PLATFORMS, normalize_keyword, preview_search

    plats = [p for p in PLATFORMS if p in body.platforms]
    if not plats:
        raise HTTPException(status_code=400, detail="请至少选择一个平台")
    keyword = normalize_keyword(body.keyword)
    if not keyword:
        raise HTTPException(status_code=400, detail="关键词不能为空")
    return preview_search(
        keyword,
        plats,
        quota=body.quota,
        telegram_channels=body.telegram_channels,
        youtube_token=body.youtube_token,
        douyin_token=body.douyin_token,
    )


@app.post("/admin/crawler/import", dependencies=[Depends(require_admin)])
def admin_crawler_import(body: CrawlerImportBody) -> dict:
    """Enqueue exactly the items the operator selected in the console."""
    from discover.models import Candidate
    from discover.preview import PLATFORMS
    from discover.queue_db import QueueDB

    db = QueueDB()
    added = existing = 0
    failed: list[dict] = []
    succeeded: list[str] = []
    try:
        for it in body.items:
            ident = f"{it.platform}:{it.video_id}"
            if (
                it.platform not in PLATFORMS
                or not it.video_id.strip()
                or not it.url.startswith(("http://", "https://"))
            ):
                failed.append({"id": ident, "error": "invalid item"})
                continue
            c = Candidate(
                platform=it.platform,
                video_id=it.video_id.strip(),
                url=it.url,
                original_url=it.original_url or it.url,
                title=it.title or it.video_id,
                topic_id="crawler:manual",
                author=it.author,
                author_id=it.author_id,
                thumb_url=it.thumb_url,
                views=it.views,
                published_at=it.published_at,
                query=body.keyword or None,
                score=9999.0,
            )
            try:
                result = db.enqueue(c, priority="high")
            except Exception as e:  # noqa: BLE001 - report per-item failure
                failed.append({"id": ident, "error": f"{type(e).__name__}: {e}"})
                continue
            if result == "inserted":
                added += 1
            else:
                existing += 1
            succeeded.append(ident)
    finally:
        db.close()

    synced = 0
    sync_error = ""
    try:
        synced = sync_links_from_queue(store(), source="crawler")
    except Exception as e:  # noqa: BLE001 - queue is still written even if mirror fails
        sync_error = f"{type(e).__name__}: {e}"
    return {
        "added": added,
        "existing": existing,
        "failed": failed,
        "succeeded": succeeded,
        "synced": synced,
        "sync_error": sync_error,
    }


@app.post("/admin/crawler/crawl", dependencies=[Depends(require_admin)])
def admin_crawler_crawl(
    body: CrawlerCrawlBody, background: BackgroundTasks, settings: Settings = Depends(get_settings)
) -> dict:
    """Adhoc raw-material crawl: keyword + platforms → discover queue → source_links."""
    argv = [
        "--query", body.keyword,
        "--platforms", body.platforms,
        "--no-enrich",
        "--quota", str(body.quota),
    ]
    if body.telegram_channels.strip():
        argv += ["--telegram-channels", body.telegram_channels.strip()]
    background.add_task(_job_crawler, settings, argv)
    return {"accepted": True, "action": "crawler", "keyword": body.keyword, "platforms": body.platforms}


@app.get("/admin/crawler/links", dependencies=[Depends(require_admin)])
def admin_crawler_links(limit: int = 100, platform: str | None = None) -> dict:
    sync_links_from_queue(store(), source="sync")
    return {"items": store().list_links(limit=limit, platform=platform)}


def _rollup_video_status(rows: list) -> str:
    """One video can have several workflow rows; show the most active status."""
    sts = {str(r["status"] or "") for r in rows}
    for s in ("processing", "pending", "cancelled", "failed", "dead", "done", "published"):
        if s in sts:
            return s
    return "unknown"


@app.post("/admin/crawler/links/action", dependencies=[Depends(require_admin)])
def admin_crawler_links_action(body: CrawlerLinkActionBody) -> dict:
    """Pause / resume / reprocess / delete entries shown in the crawler drawer.

    SQLite ``jobs`` is the source of truth and Mongo ``source_links`` only mirrors
    it. Both are written here, otherwise the next sync would resurrect a deleted
    item or revert a status change. Each item is independent: one failure does not
    roll back the rest.
    """
    from discover.queue_db import QueueDB

    st = store()
    db = QueueDB()
    succeeded: list[str] = []
    skipped: list[dict[str, str]] = []
    failed: list[dict[str, str]] = []
    allowed_by_action = {
        "pause": ("pending",),
        "resume": ("cancelled", "failed", "dead"),
        "reprocess": ("done", "published"),
    }
    try:
        for ref in body.items:
            ident = f"{ref.platform}:{ref.video_id}"
            try:
                rows = db.list_video_jobs(ref.platform, ref.video_id)
                if body.action == "delete":
                    n = db.delete_video_jobs(ref.platform, ref.video_id)
                    removed = st.delete_source_link(ref.platform, ref.video_id)
                    if not n and not removed:
                        skipped.append({"id": ident, "reason": "条目不存在"})
                        continue
                    succeeded.append(ident)
                    continue

                if not rows:
                    skipped.append({"id": ident, "reason": "队列中已无该条目"})
                    continue
                allowed = allowed_by_action[body.action]
                targets = [r for r in rows if str(r["status"] or "") in allowed]
                if not targets:
                    skipped.append({"id": ident, "reason": "当前状态不支持该操作"})
                    continue
                for row in targets:
                    jid = int(row["id"])
                    if body.action == "pause":
                        db.cancel_job(jid, reason="采集台暂停")
                    else:
                        db.requeue_job(jid, allow_done=body.action == "reprocess")
                status = _rollup_video_status(db.list_video_jobs(ref.platform, ref.video_id))
                st.set_source_link_status(ref.platform, ref.video_id, status)
                succeeded.append(ident)
            except Exception as e:  # noqa: BLE001 - keep the remaining items going
                failed.append({"id": ident, "error": f"{type(e).__name__}: {e}"})
    finally:
        db.close()
    return {
        "ok": not failed,
        "action": body.action,
        "succeeded": succeeded,
        "skipped": skipped,
        "failed": failed,
        "items": st.list_links(limit=body.limit),
    }


@app.get("/admin/crawler/schedule", dependencies=[Depends(require_admin)])
def admin_crawler_schedule(settings: Settings = Depends(get_settings)) -> dict:
    jobs = []
    if _scheduler is not None:
        for j in _scheduler.get_jobs():
            jobs.append({"id": j.id, "next_run": str(j.next_run_time)})
    return {
        "schedule_enabled": settings.schedule_enabled,
        "cron": settings.schedule_discover,
        "discover_running": _discover_enabled(),
        "jobs": jobs,
    }


@app.post("/admin/crawler/schedule", dependencies=[Depends(require_admin)])
def admin_crawler_schedule_set(enabled: bool = True) -> dict:
    ok = _set_discover_schedule(enabled)
    return {"ok": ok, "discover_running": _discover_enabled()}


@app.post("/admin/crawler/douyin_cookies", dependencies=[Depends(require_admin)])
def admin_crawler_douyin_cookies(body: DouyinCookiesBody) -> dict:
    """Save pasted Netscape cookies (from a logged-in Douyin session) to cookies.douyin.txt.

    The in-house Douyin crawler (X-Bogus signed) reads this file; without it Douyin
    returns a risk-control payload and yields nothing.
    """
    text = body.cookies.replace("\r\n", "\n").strip()
    if not text:
        return {"ok": False, "error": "empty"}
    # Netscape format is tab-separated lines or starts with a # comment; require a
    # douyin domain reference so we don't overwrite with an unrelated paste.
    if "douyin" not in text.lower() and not text.lstrip().startswith("#"):
        return {
            "ok": False,
            "error": "cookies 内容不含 douyin 域名，请导出抖音的 Netscape cookies.txt",
        }
    path = Path(__file__).resolve().parents[1] / "cookies.douyin.txt"
    try:
        path.write_text(text + "\n", encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "path": str(path), "bytes": len(text.encode("utf-8"))}


@app.post("/admin/crawler/douyin_cookies_from_browser", dependencies=[Depends(require_admin)])
def admin_crawler_douyin_cookies_from_browser() -> dict:
    """One-click: pull douyin.com cookies (incl. HttpOnly) from the dedicated CDP Chrome.

    The browser is launched with ``--remote-debugging-port`` so the user can log in to
    Douyin normally in a visible window; this endpoint reads cookies over CDP and writes
    the Netscape file the in-house signed crawler consumes — no manual export needed.
    """
    from websockets.sync.client import connect

    from discover.adapters.douyin import cdp_cookies_to_netscape

    base = (os.environ.get("VITUAL_DOUYIN_CDP") or "http://127.0.0.1:9223").rstrip("/")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/json/version", timeout=6) as resp:
            ws_url = json.load(resp)["webSocketDebuggerUrl"]
        with connect(ws_url, open_timeout=6, close_timeout=2) as ws:
            ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
            while True:
                msg = json.loads(ws.recv(timeout=10))
                if msg.get("id") == 1:
                    break
    except Exception as e:
        return {
            "ok": False,
            "error": f"无法连接 CDP 浏览器({base})：{type(e).__name__}: {e}。请确认已用 --remote-debugging-port=9223 打开抖音登录窗口。",
        }
    if "error" in msg:
        return {"ok": False, "error": f"CDP Storage.getCookies 失败: {msg['error']}"}
    cookies = (msg.get("result") or {}).get("cookies") or []
    text, info = cdp_cookies_to_netscape(cookies)
    if not info["count"]:
        return {"ok": False, "error": "浏览器里没有 douyin.com 的 Cookie，请先在抖音窗口打开网页。"}
    path = Path(__file__).resolve().parents[1] / "cookies.douyin.txt"
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "path": str(path),
        **info,
        "hint": (
            ""
            if info["logged_in"]
            else "抓到的是匿名 cookie（ttwid/odin_tt 等），尚未检测到 sessionid_ss/sid_tt/uid_tt。"
            "请先在已打开的抖音窗口完成登录，再点一次本按钮覆盖写入。"
        ),
    }


@app.get("/admin/crawler/cookies", dependencies=[Depends(require_admin)])
def admin_crawler_cookies() -> dict:
    """List every known cookie store so the console can surface "all cookies".

    Returns metadata only (paths, platform, domains, login state) — never the
    secret cookie values. The in-house crawlers consume these Netscape files:
    ``douyin`` (X-Bogus signed path) and ``generic`` (yt-dlp / bilibili SESSDATA).
    """
    import time

    root = Path(__file__).resolve().parents[1]
    stores = []
    for key, fname, platform in (
        ("douyin", "cookies.douyin.txt", "douyin (X-Bogus)"),
        ("generic", "cookies.txt", "yt-dlp / bilibili"),
    ):
        path = root / fname
        info: dict = {"key": key, "file": fname, "platform": platform, "path": str(path)}
        if not path.exists():
            info["exists"] = False
            stores.append(info)
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
        domains = sorted({ln.split("\t")[0].lstrip(".") for ln in lines if "\t" in ln})
        info.update(
            {
                "exists": True,
                "bytes": path.stat().st_size,
                "mtime": time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime)
                ),
                "line_count": len(lines),
                "domains": domains,
            }
        )
        if key == "douyin":
            low = text.lower()
            info["logged_in"] = any(
                t in low for t in ("sessionid_ss", "sid_tt", "uid_tt")
            )
        stores.append(info)
    return {"stores": stores}


@app.get("/admin/logs", dependencies=[Depends(require_admin)])
def admin_logs(limit: int = 200) -> dict:
    return {"items": store().list_logs(limit=limit)}


@app.get("/admin/alerts", dependencies=[Depends(require_admin)])
def admin_alerts(unacked: bool = False) -> dict:
    return {"items": store().list_alerts(unacked_only=unacked)}


@app.post("/admin/alerts/{alert_id}/ack", dependencies=[Depends(require_admin)])
def admin_ack(alert_id: str) -> dict:
    ok = store().ack_alert(alert_id)
    if not ok:
        raise HTTPException(status_code=404, detail="alert not found")
    return {"ok": True}


@app.get("/admin/runs", dependencies=[Depends(require_admin)])
def admin_runs(limit: int = 50) -> dict:
    return {"items": store().list_runs(limit=limit)}


# --- Public try: single URL or upload (C-end preview) ---


class TryClip(BaseModel):
    start: float = Field(..., ge=0)
    end: float = Field(..., gt=0)


class TryUrlBody(BaseModel):
    url: str = Field(..., min_length=8)
    topic: str = "general"
    frames: str = Field(
        default="auto",
        description="auto | none | gif | jpg — user frame preference",
    )
    gif_sec: float = Field(default=4.0, ge=1.0, le=20.0)
    gif_ranges: list[TryClip] = Field(default_factory=list)
    clips: list[TryClip] = Field(default_factory=list)
    sessionid: str | None = Field(
        default=None,
        description="Optional cookies: session token or Netscape dump for the source site",
    )
    stages: str | None = Field(
        default=None,
        description="On already-done jobs: all|media|clips|frames (default auto)",
    )
    langs: list[str] | str | None = Field(
        default=None,
        description="Target locales. Omit or empty = default fununion20 pack (20 langs); \"site\" = legacy 16.",
    )
    want_translate: bool = Field(default=True, description="Run subtitle translation")
    want_notes: bool = Field(default=True, description="Run structured notes")
    want_clips: bool = Field(default=False, description="WF-03 cut MP4 ranges (independent of notes)")
    want_dehardsub: bool = Field(default=False, description="Strip burned-in captions when detected")
    want_deblur: bool = Field(
        default=False,
        description="Demosaic + ONNX deblur / super-res (needs models/realesrgan_x4.onnx)",
    )
    want_enhance: bool = Field(default=False, description="WF-04 sharpen / mild upscale")
    want_compress: bool = Field(default=False, description="WF-05 shrink file size")
    want_concat: bool = Field(default=False, description="WF-06 concat clip ranges")
    want_remix: bool = Field(default=False, description="WF-07 9:16 vertical_notes remix")
    want_publish: bool = Field(default=False, description="WF-08 publish to bound accounts")
    media_opts: dict | None = Field(default=None, description="enhance_strength / compress_height / compress_crf")


class TryProbeBody(BaseModel):
    urls: list[str] = Field(default_factory=list)
    sessionid: str | None = Field(default=None, description="Cookie paste not yet saved locally")


class TryUrlEntry(BaseModel):
    url: str = Field(..., min_length=8)
    override: bool = False
    frames: str | None = None
    gif_sec: float | None = Field(default=None, ge=1.0, le=20.0)
    gif_ranges: list[TryClip] = Field(default_factory=list)
    clips: list[TryClip] = Field(default_factory=list)


class TryUrlsBody(BaseModel):
    urls: list[str] = Field(..., min_length=1)
    entries: list[TryUrlEntry] = Field(default_factory=list)
    topic: str = "general"
    frames: str = Field(default="auto")
    gif_sec: float = Field(default=4.0, ge=1.0, le=20.0)
    gif_ranges: list[TryClip] = Field(default_factory=list)
    clips: list[TryClip] = Field(default_factory=list)
    sessionid: str | None = None
    stages: str | None = None
    langs: list[str] | str | None = None
    want_translate: bool = True
    want_notes: bool = True
    want_clips: bool = False
    want_dehardsub: bool = False
    want_deblur: bool = False
    want_enhance: bool = False
    want_compress: bool = False
    want_concat: bool = False
    want_remix: bool = False
    want_publish: bool = False
    media_opts: dict | None = None


class TryGroupActionBody(BaseModel):
    job_ids: list[int] = Field(default_factory=list, max_length=100)
    action: Literal["delete", "retry"]


@app.post("/api/try/probe")
def try_probe(body: TryProbeBody) -> dict:
    from api.try_service import probe_urls

    urls = [u.strip() for u in body.urls if (u or "").strip()]
    return probe_urls(urls, pasted_cookies=body.sessionid)


class EvalBody(BaseModel):
    gold: str = "eval/gold/subtitle_gold_zh.jsonl"
    langs: list[str] = Field(default_factory=list)
    model: str = "translategemma:4b"
    judge: str = "gemma4:e2b"
    baseline: str = ""


@app.post("/api/try/eval", dependencies=[Depends(require_admin)])
def api_eval(body: EvalBody, background: BackgroundTasks) -> dict:
    """触发字幕翻译评测（COMET/XCOMET + chrF + LLM-judge），结果写 eval_report.json。"""
    import subprocess

    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = root / "eval" / "run_eval.py"
    cmd = [sys.executable, str(script), "--gold", body.gold, "--model", body.model, "--judge", body.judge]
    if body.langs:
        # langs 允许传字符串;直接 *str 会把 "site" 拆成 s,i,t,e 四个参数。
        langs = [body.langs] if isinstance(body.langs, str) else list(body.langs)
        cmd += ["--langs", *langs]
    if body.baseline:
        cmd += ["--baseline", body.baseline]
    background.add_task(subprocess.run, cmd, cwd=str(root), check=False, timeout=3600)
    return {"accepted": True, "action": "eval", "cmd": " ".join(cmd)}


@app.get("/api/try/eval", dependencies=[Depends(require_admin)])
def api_eval_get() -> dict:
    """取最近一次评测报告。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    path = root / "eval_report.json"
    if not path.exists():
        return {"ready": False}
    return {"ready": True, "report": json.loads(path.read_text(encoding="utf-8"))}


class PublishBindBody(BaseModel):
    platform: str
    secret: str = Field(..., min_length=8)
    label: str = ""
    account_id: str = ""


@app.get("/api/try/accounts")
def try_accounts() -> dict:
    from publish_accounts import list_slots, valid_bound

    slots = list_slots()
    return {"ok": True, "accounts": slots, "valid": valid_bound()}


@app.post("/api/try/accounts")
def try_accounts_bind(body: PublishBindBody) -> dict:
    from publish_accounts import PublishAccountError, bind_account, list_slots

    try:
        rec = bind_account(
            body.platform,
            body.secret,
            label=body.label,
            account_id=body.account_id,
        )
    except PublishAccountError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "account": rec, "accounts": list_slots()}


@app.delete("/api/try/accounts/{platform}")
def try_accounts_unbind(platform: str) -> dict:
    from publish_accounts import PublishAccountError, list_slots, unbind_account

    try:
        rec = unbind_account(platform)
    except PublishAccountError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"ok": True, "account": rec, "accounts": list_slots()}


@app.post("/api/try/urls")
def try_urls(body: TryUrlsBody, background: BackgroundTasks) -> dict:
    from api.try_service import job_snapshot, kick_try_scheduler, submit_urls

    clip_dicts = [{"start": c.start, "end": c.end} for c in body.clips]
    gif_dicts = [{"start": c.start, "end": c.end} for c in body.gif_ranges]
    urls = [u.strip() for u in body.urls if (u or "").strip()]
    entry_dicts = [
        {
            "url": e.url.strip(),
            "override": e.override,
            **({"frames": e.frames} if e.frames is not None else {}),
            **({"gif_sec": e.gif_sec} if e.gif_sec is not None else {}),
            "gif_ranges": [{"start": c.start, "end": c.end} for c in e.gif_ranges],
            "clips": [{"start": c.start, "end": c.end} for c in e.clips],
        }
        for e in body.entries
        if (e.url or "").strip()
    ]
    out = submit_urls(
        urls,
        entries=entry_dicts,
        topic=body.topic,
        frames=body.frames,
        gif_sec=body.gif_sec,
        clips=clip_dicts,
        gif_ranges=gif_dicts,
        sessionid=body.sessionid,
        langs=body.langs,
        want_translate=body.want_translate,
        want_notes=body.want_notes,
        want_clips=body.want_clips,
        stages=body.stages,
        want_dehardsub=body.want_dehardsub,
        want_deblur=body.want_deblur,
        want_enhance=body.want_enhance,
        want_compress=body.want_compress,
        want_concat=body.want_concat,
        want_remix=body.want_remix,
        want_publish=body.want_publish,
        media_opts=body.media_opts,
    )
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("error") or "submit failed")

    starter = out.get("started_job_id")
    # Dual-lane: fill content + media slots (not only the starter job).
    kick_try_scheduler()

    enriched = []
    for row in out.get("jobs") or []:
        item = dict(row)
        jid = item.get("job_id")
        if jid:
            snap = job_snapshot(int(jid))
            if snap.get("ok"):
                for key in (
                    "status",
                    "path",
                    "title",
                    "error",
                    "progress",
                    "busy",
                    "lane",
                    "workflow",
                ):
                    if key in snap:
                        item[key] = snap[key]
        enriched.append(item)

    snap = job_snapshot(int(starter)) if starter else {"ok": False}
    return {
        "accepted": True,
        "batch": True,
        "queued": out.get("queued", 0),
        "failed_enqueue": out.get("failed", 0),
        "jobs": enriched,
        "job_id": starter,
        **(snap if snap.get("ok") else {}),
        "status": snap.get("status") or ("pending" if starter else "done"),
    }


@app.post("/api/try/url")
def try_url(body: TryUrlBody, background: BackgroundTasks) -> dict:
    from api.try_service import (
        job_snapshot,
        kick_try_scheduler,
        refresh_try_frames,
        resolve_try_intent,
        submit_url,
    )

    clip_dicts = [{"start": c.start, "end": c.end} for c in body.clips]
    gif_dicts = [{"start": c.start, "end": c.end} for c in body.gif_ranges]
    out = submit_url(
        body.url,
        topic=body.topic,
        frames=body.frames,
        gif_sec=body.gif_sec,
        clips=clip_dicts,
        gif_ranges=gif_dicts,
        sessionid=body.sessionid,
        langs=body.langs,
        want_translate=body.want_translate,
        want_notes=body.want_notes,
        want_clips=body.want_clips,
        stages=body.stages,
        want_dehardsub=body.want_dehardsub,
        want_deblur=body.want_deblur,
        want_enhance=body.want_enhance,
        want_compress=body.want_compress,
        want_concat=body.want_concat,
        want_remix=body.want_remix,
        want_publish=body.want_publish,
        media_opts=body.media_opts,
    )
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("error") or "submit failed")
    job_id = int(out["job_id"])
    enqueue = out.get("enqueue")

    if enqueue in ("inserted", "requeued", "already_pending"):
        intent = {
            "intent": "full",
            "stages": "all",
            "langs": out.get("langs"),
            "reason": "new_or_retry",
        }
    elif enqueue == "already_done":
        intent = resolve_try_intent(
            job_status="done",
            stages=body.stages,
            frames=body.frames,
            has_clips=bool(clip_dicts),
            has_gif_ranges=bool(gif_dicts),
            new_langs=out.get("langs"),
            prev_langs=out.get("prev_langs"),
            new_frame_opts=out.get("frame_opts"),
            prev_frame_opts=out.get("prev_frame_opts"),
        )
    else:
        intent = resolve_try_intent(
            job_status=out.get("job_status"),
            stages=body.stages,
            frames=body.frames,
            has_clips=bool(clip_dicts),
            has_gif_ranges=bool(gif_dicts),
            new_langs=out.get("langs"),
            prev_langs=out.get("prev_langs"),
            new_frame_opts=out.get("frame_opts"),
            prev_frame_opts=out.get("prev_frame_opts"),
        )

    if enqueue == "already_done":
        from discover.queue_db import QueueDB
        from functools import partial

        if intent["intent"] == "noop":
            snap = job_snapshot(job_id)
            return {
                "accepted": True,
                "noop": True,
                "intent": intent,
                "frame_opts": out.get("frame_opts"),
                "langs": out.get("langs"),
                **snap,
                "status": snap.get("status") or "done",
            }

        if intent["intent"] in ("clips", "frames", "media"):
            background.add_task(
                partial(refresh_try_frames, job_id, stages=intent["stages"])
            )
            snap = job_snapshot(job_id)
            return {
                "accepted": True,
                "frames_only": True,
                "clips_only": intent["intent"] == "clips",
                "intent": intent,
                "stages": intent["stages"],
                "frame_opts": out.get("frame_opts"),
                "langs": out.get("langs"),
                **snap,
                "status": "processing",
            }

        # langs changed → post (reuse ASR)
        queue = QueueDB()
        try:
            queue.set_meta(
                job_id, {"stages": intent["stages"], "langs": intent["langs"]}
            )
            if not queue.requeue_job(job_id, allow_done=True):
                raise HTTPException(
                    status_code=409, detail="could not requeue finished job"
                )
        finally:
            queue.close()
        kick_try_scheduler()
        snap = job_snapshot(job_id)
        return {
            "accepted": True,
            "frames_only": False,
            "requeued": True,
            "intent": intent,
            "stages": intent["stages"],
            "frame_opts": out.get("frame_opts"),
            "langs": out.get("langs"),
            **snap,
            "status": "pending",
        }

    if enqueue == "already_processing":
        # This pack workflow is already running — kick other free lanes, then 409.
        kick_try_scheduler()
        raise HTTPException(
            status_code=409,
            detail="this workflow is already processing",
        )
    kick_try_scheduler()
    snap = job_snapshot(job_id)
    return {
        "accepted": True,
        "intent": intent,
        "frame_opts": out.get("frame_opts"),
        "langs": out.get("langs"),
        **snap,
    }


@app.post("/api/try/uploads")
async def try_uploads(
    request: Request,
    background: BackgroundTasks,
    files: list[UploadFile] = File(...),
    entries: str = Form("[]"),
    topic: str = Form("general"),
    frames: str = Form("auto"),
    gif_sec: float = Form(4.0),
    gif_ranges: str = Form("[]"),
    clips: str = Form("[]"),
    langs: str = Form(""),
    want_translate: str = Form("true"),
    want_notes: str = Form("true"),
    want_clips: str = Form("false"),
    want_dehardsub: str = Form("false"),
    want_deblur: str = Form("false"),
    want_enhance: str = Form("false"),
    want_compress: str = Form("false"),
    want_concat: str = Form("false"),
    want_remix: str = Form("false"),
    want_publish: str = Form("false"),
    media_opts: str = Form("{}"),
    stages: str = Form(""),
) -> dict:
    from api.try_service import job_snapshot, kick_try_scheduler, submit_uploads

    if not files:
        raise HTTPException(status_code=400, detail="no files")
    reject_oversized_upload(request, _TRY_BATCH_MAX_BYTES)
    try:
        clip_raw = json.loads(clips or "[]")
    except json.JSONDecodeError:
        clip_raw = []
    try:
        gif_raw = json.loads(gif_ranges or "[]")
    except json.JSONDecodeError:
        gif_raw = []
    try:
        entry_raw = json.loads(entries or "[]")
    except json.JSONDecodeError:
        entry_raw = []
    entry_by_name: dict[str, dict] = {}
    if isinstance(entry_raw, list):
        for row in entry_raw:
            if isinstance(row, dict):
                name = str(row.get("filename") or "").strip()
                if name:
                    entry_by_name[name] = row

    lang_list: list[str] | str | None = None
    raw_langs = (langs or "").strip()
    if raw_langs:
        try:
            parsed = json.loads(raw_langs)
            lang_list = parsed if isinstance(parsed, list) else raw_langs
        except json.JSONDecodeError:
            lang_list = raw_langs

    clip_dicts = clip_raw if isinstance(clip_raw, list) else []
    gif_dicts = gif_raw if isinstance(gif_raw, list) else []
    items: list[dict] = []
    total_bytes = 0
    for f in files:
        name = f.filename or "upload.mp4"
        data = await read_upload_limited(f, _TRY_UPLOAD_MAX_BYTES)
        total_bytes += len(data)
        if total_bytes > _TRY_BATCH_MAX_BYTES:
            raise HTTPException(status_code=413, detail="upload too large")
        entry = entry_by_name.get(name)
        dur = None
        if isinstance(entry, dict) and entry.get("duration_sec") is not None:
            try:
                dur = float(entry["duration_sec"])
            except (TypeError, ValueError):
                dur = None
        items.append(
            {
                "filename": name,
                "bytes": data,
                "duration_sec": dur,
                "entry": entry,
            }
        )

    wt = str(want_translate or "true").strip().lower() not in ("0", "false", "no", "off")
    wn = str(want_notes or "true").strip().lower() not in ("0", "false", "no", "off")
    wcl = str(want_clips or "false").strip().lower() not in ("0", "false", "no", "off")
    wdh = str(want_dehardsub or "false").strip().lower() not in ("0", "false", "no", "off")
    wdb = str(want_deblur or "false").strip().lower() not in ("0", "false", "no", "off")
    we = str(want_enhance or "false").strip().lower() not in ("0", "false", "no", "off")
    wc = str(want_compress or "false").strip().lower() not in ("0", "false", "no", "off")
    wcat = str(want_concat or "false").strip().lower() not in ("0", "false", "no", "off")
    wrx = str(want_remix or "false").strip().lower() not in ("0", "false", "no", "off")
    wp = str(want_publish or "false").strip().lower() not in ("0", "false", "no", "off")
    try:
        media_opts_dict = json.loads(media_opts or "{}")
        if not isinstance(media_opts_dict, dict):
            media_opts_dict = {}
    except json.JSONDecodeError:
        media_opts_dict = {}
    stage_s = (stages or "").strip() or None

    out = submit_uploads(
        items,
        topic=topic,
        frames=frames,
        gif_sec=gif_sec,
        clips=clip_dicts,
        gif_ranges=gif_dicts,
        langs=lang_list,
        want_translate=wt,
        want_notes=wn,
        want_clips=wcl,
        stages=stage_s,
        want_dehardsub=wdh,
        want_deblur=wdb,
        want_enhance=we,
        want_compress=wc,
        want_concat=wcat,
        want_remix=wrx,
        want_publish=wp,
        media_opts=media_opts_dict,
    )
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("error") or "submit failed")

    starter = out.get("started_job_id")
    kick_try_scheduler()

    enriched = []
    for row in out.get("jobs") or []:
        item = dict(row)
        jid = item.get("job_id")
        if jid:
            snap = job_snapshot(int(jid))
            if snap.get("ok"):
                for key in (
                    "status",
                    "path",
                    "title",
                    "error",
                    "progress",
                    "busy",
                    "lane",
                    "workflow",
                ):
                    if key in snap:
                        item[key] = snap[key]
        enriched.append(item)

    snap = job_snapshot(int(starter)) if starter else {"ok": False}
    return {
        "accepted": True,
        "batch": True,
        "queued": out.get("queued", 0),
        "failed_enqueue": out.get("failed", 0),
        "jobs": enriched,
        "job_id": starter,
        **(snap if snap.get("ok") else {}),
        "status": snap.get("status") or ("pending" if starter else "done"),
    }


@app.post("/api/try/upload")
async def try_upload(
    request: Request,
    background: BackgroundTasks,
    file: UploadFile = File(...),
    topic: str = Form("general"),
    frames: str = Form("auto"),
    gif_sec: float = Form(4.0),
    gif_ranges: str = Form("[]"),
    clips: str = Form("[]"),
    langs: str = Form(""),
    want_translate: str = Form("true"),
    want_notes: str = Form("true"),
    want_clips: str = Form("false"),
    want_dehardsub: str = Form("false"),
    want_deblur: str = Form("false"),
    want_enhance: str = Form("false"),
    want_compress: str = Form("false"),
    want_concat: str = Form("false"),
    want_remix: str = Form("false"),
    want_publish: str = Form("false"),
    media_opts: str = Form("{}"),
    stages: str = Form(""),
) -> dict:
    from api.try_service import job_snapshot, kick_try_scheduler, submit_upload

    try:
        clip_raw = json.loads(clips or "[]")
    except json.JSONDecodeError:
        clip_raw = []
    try:
        gif_raw = json.loads(gif_ranges or "[]")
    except json.JSONDecodeError:
        gif_raw = []
    lang_list: list[str] | str | None = None
    raw_langs = (langs or "").strip()
    if raw_langs:
        try:
            parsed = json.loads(raw_langs)
            lang_list = parsed if isinstance(parsed, list) else raw_langs
        except json.JSONDecodeError:
            lang_list = raw_langs
    # want_* 开关解析(与 /api/try/uploads 批量端点保持同一契约,缺省即旧默认)
    wt = str(want_translate or "true").strip().lower() not in ("0", "false", "no", "off")
    wn = str(want_notes or "true").strip().lower() not in ("0", "false", "no", "off")
    wcl = str(want_clips or "false").strip().lower() not in ("0", "false", "no", "off")
    wdh = str(want_dehardsub or "false").strip().lower() not in ("0", "false", "no", "off")
    wdb = str(want_deblur or "false").strip().lower() not in ("0", "false", "no", "off")
    we = str(want_enhance or "false").strip().lower() not in ("0", "false", "no", "off")
    wc = str(want_compress or "false").strip().lower() not in ("0", "false", "no", "off")
    wcat = str(want_concat or "false").strip().lower() not in ("0", "false", "no", "off")
    wrx = str(want_remix or "false").strip().lower() not in ("0", "false", "no", "off")
    wp = str(want_publish or "false").strip().lower() not in ("0", "false", "no", "off")
    try:
        media_opts_dict = json.loads(media_opts or "{}")
        if not isinstance(media_opts_dict, dict):
            media_opts_dict = {}
    except json.JSONDecodeError:
        media_opts_dict = {}
    stage_s = (stages or "").strip() or None
    reject_oversized_upload(request, _TRY_UPLOAD_MAX_BYTES)
    data = await read_upload_limited(file, _TRY_UPLOAD_MAX_BYTES)
    out = submit_upload(
        data,
        file.filename or "upload.mp4",
        topic=topic,
        frames=frames,
        gif_sec=gif_sec,
        clips=clip_raw if isinstance(clip_raw, list) else [],
        gif_ranges=gif_raw if isinstance(gif_raw, list) else [],
        langs=lang_list,
        want_translate=wt,
        want_notes=wn,
        want_clips=wcl,
        stages=stage_s,
        want_dehardsub=wdh,
        want_deblur=wdb,
        want_enhance=we,
        want_compress=wc,
        want_concat=wcat,
        want_remix=wrx,
        want_publish=wp,
        media_opts=media_opts_dict,
    )
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("error") or "upload failed")
    job_id = int(out["job_id"])
    kick_try_scheduler()
    snap = job_snapshot(job_id)
    return {"accepted": True, "frame_opts": out.get("frame_opts"), **snap}


@app.get("/api/try/duration")
def try_duration(url: str) -> dict:
    """Probe source length + cookie requirement for try form (always JSON)."""
    from api.try_service import probe_url_duration

    return probe_url_duration(url)

@app.get("/api/try/active")
def try_active(limit: int = 10) -> dict:
    from api.try_service import list_active_try_jobs

    return list_active_try_jobs(limit=limit)


@app.get("/api/try/history")
def try_history(limit: int = 30) -> dict:
    """Recent try jobs across all statuses (read-only, no stale reaping)."""
    from api.try_service import list_try_job_history

    return list_try_job_history(limit=limit)


@app.post("/api/try/group/action")
def try_group_action(body: TryGroupActionBody) -> dict:
    """Delete or re-run the finished jobs of one history group."""
    from api.try_service import group_action_try_jobs

    out = group_action_try_jobs(body.job_ids, body.action)
    if not out.get("ok"):
        raise HTTPException(status_code=409, detail=str(out.get("error") or "operation failed"))
    return out


@app.post("/api/try/queue/pause")
def try_queue_pause() -> dict:
    from api.try_service import pause_try_queue

    return pause_try_queue()


@app.post("/api/try/queue/resume")
def try_queue_resume() -> dict:
    from api.try_service import resume_try_queue

    return resume_try_queue()


@app.post("/api/try/{job_id}/cancel")
def try_cancel(job_id: int) -> dict:
    from api.try_service import cancel_try_job

    out = cancel_try_job(job_id)
    if not out.get("ok"):
        raise HTTPException(status_code=409, detail=out.get("error") or "cancel failed")
    return out


@app.post("/api/try/{job_id}/retry")
def try_retry(job_id: int, background: BackgroundTasks) -> dict:
    from api.try_service import job_snapshot, kick_try_scheduler, retry_try_job

    out = retry_try_job(job_id)
    if not out.get("ok"):
        raise HTTPException(status_code=409, detail=out.get("error") or "retry failed")
    if out.get("status") == "pending":
        kick_try_scheduler()
        snap = job_snapshot(job_id)
        if snap.get("ok"):
            out.update(snap)
    return out


@app.get("/api/try/{job_id}/keypoint-clips")
def try_keypoint_clips(job_id: int, max_points: int = 12) -> dict:
    """Bridge WF-02 → WF-03: notes key_points → MP4 clip ranges."""
    from api.try_service import keypoint_clips_for_job

    out = keypoint_clips_for_job(job_id, max_points=max(1, min(24, int(max_points or 12))))
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail=out.get("error") or "not found")
    return out


@app.get("/api/try/{job_id}/steps")
def try_job_steps(job_id: int) -> dict:
    """P2: per-language job_steps for a translate/notes job."""
    from api.try_service import list_try_job_steps

    out = list_try_job_steps(job_id)
    if not out.get("ok"):
        raise HTTPException(status_code=404, detail=out.get("error") or "not found")
    return out


@app.post("/api/try/{job_id}/steps/{step_key}/retry")
def try_job_step_retry(job_id: int, step_key: str) -> dict:
    """P2: retry one language step (parent must not be processing)."""
    from urllib.parse import unquote

    from api.try_service import retry_try_job_step

    key = unquote(step_key or "").strip()
    out = retry_try_job_step(job_id, key)
    if not out.get("ok"):
        raise HTTPException(status_code=409, detail=out.get("error") or "retry failed")
    return out


@app.get("/api/try/{job_id}/artifacts")
def try_artifacts(job_id: int) -> dict:
    """List pack handoff artifacts (REQ-A03)."""
    from api.try_service import job_snapshot

    snap = job_snapshot(job_id)
    if not snap.get("ok"):
        raise HTTPException(status_code=404, detail=snap.get("error") or "not found")
    return {
        "ok": True,
        "job_id": job_id,
        "pack_id": snap.get("pack_id"),
        "artifacts": snap.get("artifacts") or [],
        "input_from": snap.get("input_from"),
        "depends_on": snap.get("depends_on") or [],
        "pack_zip_url": f"/api/try/{job_id}/pack.zip",
    }


@app.get("/api/try/{job_id}/file")
def try_pack_file(job_id: int, rel: str = ""):
    """Download one file from the pack work_dir (path-safe)."""
    from fastapi.responses import FileResponse

    from api.try_service import resolve_try_pack_file

    try:
        path, media_type, filename = resolve_try_pack_file(job_id, rel)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="file not found") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return FileResponse(path, media_type=media_type, filename=filename)


@app.get("/api/try/{job_id}/pack.zip")
def try_pack_zip(job_id: int):
    """Download Job Pack zip (subs + notes + media products + meta.json)."""
    from fastapi.responses import Response

    from api.try_service import build_try_pack_zip

    try:
        data, filename = build_try_pack_zip(job_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="pack not found") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def require_loopback(request: Request) -> None:
    """Only allow OS shell/file-manager actions from the local Next proxy."""
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1"}:
        raise HTTPException(status_code=403, detail="local requests only")


@app.post("/api/try/{job_id}/reveal", dependencies=[Depends(require_loopback)])
def try_reveal(job_id: int, rel: str = "") -> dict:
    """Open the job's work folder (or select a product file) in the OS file manager."""
    from api.try_service import resolve_job_work_dir, resolve_try_pack_file

    try:
        if rel:
            target, _, _ = resolve_try_pack_file(job_id, rel)
            select = True
        else:
            target = resolve_job_work_dir(job_id)
            select = False
            if not target.is_dir():
                raise FileNotFoundError(str(target))
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="file or folder not found") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        if sys.platform == "win32":
            subprocess.Popen(
                ["explorer.exe", (f"/select,{target}" if select else str(target))],
                shell=False,
            )
        elif sys.platform == "darwin":
            subprocess.Popen(
                ["open", "-R", str(target)] if select else ["open", str(target)],
                shell=False,
            )
        else:
            subprocess.Popen(
                ["xdg-open", str(target.parent if select else target)], shell=False
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"cannot open folder: {e}") from e
    return {"ok": True, "path": str(target)}


@app.post("/api/try/{job_id}/open-primary", dependencies=[Depends(require_loopback)])
def try_open_primary(job_id: int) -> dict:
    """Open the job's primary product file with the OS default application."""
    from api.try_service import primary_product_rel, resolve_try_pack_file

    rel = primary_product_rel(job_id)
    if not rel:
        raise HTTPException(status_code=404, detail="no product file yet")
    try:
        path, _, _ = resolve_try_pack_file(job_id, rel)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(path)], shell=False)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"cannot open file: {e}") from e
    return {"ok": True, "path": str(path)}


@app.post("/api/try/{job_id}/open-file", dependencies=[Depends(require_loopback)])
def try_open_file(job_id: int, rel: str) -> dict:
    """Open one pack file with the OS default application."""
    from api.try_service import resolve_try_pack_file

    try:
        path, _, _ = resolve_try_pack_file(job_id, rel)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="file not found") from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], shell=False)
        else:
            subprocess.Popen(["xdg-open", str(path)], shell=False)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"cannot open file: {e}") from e
    return {"ok": True, "path": str(path)}


@app.get("/api/try/{job_id}")
def try_poll(job_id: int) -> dict:
    from api.try_service import job_snapshot

    snap = job_snapshot(job_id)
    if not snap.get("ok"):
        raise HTTPException(status_code=404, detail=snap.get("error") or "not found")
    return snap


# ---------------------------------------------------------------------------
# Dehardsub detect → human confirm → process (decoupled from the main pipeline)
#
# Flow: POST /api/try/dehardsub/detect  → boxes + preview (base64)
#       human reviews/edits boxes in the frontend modal
#       POST /api/try/dehardsub/confirm  → background strip_hardsubs(boxes_override)
#       GET  /api/try/dehardsub/status/{task_id} → poll result
#       GET  /api/try/dehardsub/file?work_dir=..&rel=.. → serve clean.mp4
# ---------------------------------------------------------------------------
import base64 as _b64mod
import threading as _threading
import uuid as _uuidmod

_DEHARDSUB_TASKS: dict[str, dict[str, Any]] = {}
_DEHARDSUB_LOCK = _threading.Lock()


class DehardsubDetectBody(BaseModel):
    url: str | None = Field(
        default=None, description="source video URL (fetched idempotently)"
    )
    work_dir: str | None = Field(
        default=None, description="existing work dir (platform_videoid); if given, skip fetch"
    )


class DehardsubConfirmBody(BaseModel):
    work_dir: str = Field(..., description="work dir relative to downloads/batch")
    boxes: list[dict[str, Any]]
    engine: str = "ocr_telea"
    dynamic: list[dict[str, Any]] = Field(
        default_factory=list,
        description="opt-in moving-watermark items (each with trajectory/fps/width/height)",
    )
    repair: bool = Field(
        default=True,
        description="re-scan output and inpaint only frames the self-check flags as residual",
    )


def _dehardsub_resolve_work_dir(work_dir_rel: str) -> Path:
    """Resolve a work dir under WORK_ROOT, refusing path traversal."""
    from api.try_service import WORK_ROOT

    base = WORK_ROOT.resolve()
    p = (base / str(work_dir_rel)).resolve()
    if p != base and base not in p.parents:
        raise HTTPException(status_code=400, detail="invalid work_dir")
    return p


@app.post("/api/try/dehardsub/detect")
def dehardsub_detect(body: DehardsubDetectBody) -> dict:
    from api.try_service import WORK_ROOT
    from media_ops import detect_dehardsub_regions, job_dehardsub_dir

    if body.work_dir:
        work_dir = _dehardsub_resolve_work_dir(body.work_dir)
        work_dir_rel = body.work_dir
    elif body.url:
        from discover.run_inbox import parse_url
        from fetch_media import ensure_source_video

        try:
            platform, video_id = parse_url(body.url)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"cannot parse url: {e}") from None
        work_dir_rel = f"{platform}_{video_id}"
        work_dir = WORK_ROOT / work_dir_rel
        try:
            ensure_source_video(body.url, work_dir, cookies_from_browser=None)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"fetch failed: {e}") from None
    else:
        raise HTTPException(status_code=400, detail="provide url or work_dir")

    try:
        payload = detect_dehardsub_regions(work_dir)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"detect failed: {e}") from None

    # Opt-in dynamic (moving) watermark suggestion. Returned SEPARATELY and never
    # auto-merged into boxes: the heuristic detector can over-report on busy real
    # content (risk of removing real imagery), so the user must explicitly opt in
    # per item in the UI. Static boxes are excluded from the moving-blob search.
    dynamic_wms: list[dict[str, Any]] = []
    try:
        from note_frames import existing_source_video
        from dynamic_watermark import detect_moving_watermark

        src = existing_source_video(work_dir)
        if src is not None:
            dyn = detect_moving_watermark(src, ignore_boxes=payload.get("boxes") or [])
            if dyn:
                dynamic_wms.append(dyn)
    except Exception:  # noqa: BLE001 — detection is best-effort, never fatal
        dynamic_wms = []

    preview = job_dehardsub_dir(work_dir) / "dehardsub_regions_preview.jpg"
    b64 = ""
    if preview.is_file():
        b64 = _b64mod.b64encode(preview.read_bytes()).decode("ascii")
    return {
        "ok": True,
        "work_dir": work_dir_rel,
        "width": payload.get("width"),
        "height": payload.get("height"),
        "boxes": payload.get("boxes") or [],
        "wipe_plan": payload.get("wipe_plan") or [],
        "gates": payload.get("gates") or {},
        "dynamic_watermarks": dynamic_wms,
        "preview_b64": b64,
        "preview_mime": "image/jpeg",
    }


@app.post("/api/try/dehardsub/confirm")
def dehardsub_confirm(body: DehardsubConfirmBody, background: BackgroundTasks) -> dict:
    work_dir = _dehardsub_resolve_work_dir(body.work_dir)
    boxes: list[dict[str, Any]] = []
    explicit_action: list[bool] = []
    for b in body.boxes or []:
        try:
            row = {
                "x": int(b["x"]),
                "y": int(b["y"]),
                "w": int(b["w"]),
                "h": int(b["h"]),
                "role": str(b.get("role") or "dialogue"),
            }
            has_act = "action" in b and b.get("action") is not None
            if has_act:
                act = str(b.get("action") or "remove").strip().lower()
                if act in ("remove", "keep"):
                    row["action"] = act
            boxes.append(row)
            explicit_action.append(bool(has_act and row.get("action") in ("remove", "keep")))
        except (KeyError, TypeError, ValueError):
            continue
    # Merge wipe_plan keep only when client omitted action (UI re-enable must win).
    try:
        from media_ops import job_dehardsub_dir

        rj = job_dehardsub_dir(work_dir) / "dehardsub_regions.json"
        if rj.is_file():
            plan = json.loads(rj.read_text(encoding="utf-8")).get("wipe_plan") or []
            by_id = {str(t.get("id")): t for t in plan if t.get("id")}
            for i, b in enumerate(boxes):
                if i < len(explicit_action) and explicit_action[i]:
                    continue
                tid = f"{b.get('role') or 'dialogue'}_{i}"
                prev = by_id.get(tid)
                if prev and str(prev.get("action") or "").lower() == "keep":
                    b["action"] = "keep"
    except Exception:
        pass
    if not boxes and not body.dynamic:
        raise HTTPException(status_code=400, detail="no valid boxes or dynamic watermarks")

    task_id = _uuidmod.uuid4().hex[:12]
    with _DEHARDSUB_LOCK:
        _DEHARDSUB_TASKS[task_id] = {
            "status": "processing",
            "work_dir": body.work_dir,
            "result_rel": None,
            "result_url": None,
            "error": None,
            "report": None,
        }

    def _run() -> None:
        try:
            from media_ops import strip_hardsubs, job_dehardsub_dir

            # Static regions first (hybrid ocr_telea), then opt-in moving
            # watermarks chained per-frame on the result.
            from note_frames import existing_source_video

            src_path = Path(existing_source_video(work_dir))
            if boxes:
                cur, rep = strip_hardsubs(
                    work_dir, mode="auto", boxes_override=boxes, engine=body.engine
                )
            else:
                cur = src_path
                rep = {"action": "dynamic_only"}
            cur = Path(cur)
            action_s = str(rep.get("action") or "")

            dyn_report: list[dict[str, Any]] = []
            # gates_blocked / all-keep: do not chain dyn/repair on a non-clean.
            if action_s not in ("gates_blocked", "wipe_plan_all_keep", "copy_no_regions"):
                for i, dyn in enumerate(body.dynamic or []):
                    traj = dyn.get("trajectory") or []
                    if not traj:
                        continue
                    fps = float(dyn.get("fps") or 25.0) or 25.0
                    dw_w = int(dyn.get("width") or 0)
                    dw_h = int(dyn.get("height") or 0)
                    if not dw_w or not dw_h:
                        from media_ops import probe_video_wh

                        dw_w, dw_h = probe_video_wh(cur)
                    from dynamic_watermark import strip_moving_watermark

                    nxt = job_dehardsub_dir(work_dir) / f"_dyn_{i}.mp4"
                    strip_moving_watermark(
                        cur, nxt, traj, fps=fps, width=dw_w, height=dw_h
                    )
                    cur = nxt
                    dyn_report.append(
                        {"motion_px": dyn.get("motion_px"), "frames": len(traj)}
                    )

                # Extra residual pass only on dialogue tracks still marked remove.
                # Hybrid already ran scan_and_repair; skip keep / filtered dialogue.
                if body.repair:
                    dlg_box = next(
                        (
                            b
                            for b in boxes
                            if b.get("role") == "dialogue"
                            and str(b.get("action") or "remove").lower() != "keep"
                        ),
                        None,
                    )
                    if dlg_box and src_path.is_file():
                        from residual_repair import scan_and_repair

                        cur, repaired, _rmeta = scan_and_repair(
                            src_path, cur, dlg_box
                        )
                        if repaired:
                            dyn_report.append(
                                {"residual_repaired": len(repaired)}
                            )
                            print(
                                f"[dehardsub] residual repair: "
                                f"{len(repaired)} frame(s)",
                                flush=True,
                            )

            rel = cur.resolve().relative_to(work_dir.resolve()).as_posix()
            from urllib.parse import quote as _quote

            url = f"/api/try/dehardsub/asset?work_dir={_quote(body.work_dir)}&rel={_quote(rel)}"
            report = {
                k: rep.get(k)
                for k in (
                    "action",
                    "box_roles",
                    "box_source",
                    "pass_stats",
                    "quality",
                    "quality_note",
                    "wipe_plan",
                    "gates",
                    "qa_flags",
                    "active_windows",
                    "postfix",
                    "review",
                )
            }
            if dyn_report:
                report["dynamic"] = dyn_report
            task_status = (
                "blocked" if action_s == "gates_blocked" else "done"
            )
            with _DEHARDSUB_LOCK:
                _DEHARDSUB_TASKS[task_id].update(
                    {
                        "status": task_status,
                        "result_rel": rel,
                        "result_url": url if task_status == "done" else None,
                        "report": report,
                    }
                )
        except Exception as e:  # noqa: BLE001
            with _DEHARDSUB_LOCK:
                _DEHARDSUB_TASKS[task_id].update(
                    {"status": "error", "error": str(e)[:2000]}
                )

    background.add_task(_run)
    return {"ok": True, "task_id": task_id}


class BatchDehardsubConfirmBody(BaseModel):
    boxes: list[dict[str, Any]] | None = Field(
        default=None,
        description="optional edited boxes; omitted = accept detected boxes as-is",
    )


@app.post("/api/jobs/{job_id}/dehardsub/confirm")
def batch_dehardsub_confirm(job_id: int, body: BatchDehardsubConfirmBody) -> dict:
    """Confirm a batch job parked in ``awaiting_confirm`` and requeue it."""
    import time as _time

    from api.try_service import WORK_ROOT
    from discover.queue_db import QueueDB
    from discover.run_batch import _job_work_dir
    from media_ops import job_dehardsub_dir

    db = QueueDB()
    try:
        job = db.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"job {job_id} not found")
        work_dir = _job_work_dir(
            Path(WORK_ROOT), str(job["platform"]), str(job["video_id"])
        )
        regions = job_dehardsub_dir(work_dir) / "dehardsub_regions.json"
        if not regions.is_file():
            raise HTTPException(
                status_code=409, detail="no dehardsub_regions.json; detect did not run"
            )
        try:
            payload = json.loads(regions.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail=f"bad regions json: {exc}") from None
        from media_ops import build_dehardsub_gates, build_wipe_plan, probe_duration_sec
        from note_frames import existing_source_video

        if body.boxes is not None:
            cleaned: list[dict[str, Any]] = []
            for b in body.boxes:
                try:
                    row = {
                        "x": int(b["x"]),
                        "y": int(b["y"]),
                        "w": int(b["w"]),
                        "h": int(b["h"]),
                        "role": str(b.get("role") or "dialogue"),
                    }
                    if "action" in b and b.get("action") is not None:
                        act = str(b.get("action") or "remove").strip().lower()
                        if act in ("remove", "keep"):
                            row["action"] = act
                    cleaned.append(row)
                except (KeyError, TypeError, ValueError):
                    continue
            if not cleaned:
                raise HTTPException(status_code=400, detail="no valid boxes")
            payload["boxes"] = cleaned
        boxes = list(payload.get("boxes") or [])
        src = existing_source_video(work_dir)
        if src is not None and src.is_file() and boxes:
            gates = build_dehardsub_gates(src, boxes)
            payload["gates"] = {
                "ok": bool(gates.get("ok")),
                "top_min_h_ok": bool(gates.get("top_min_h_ok")),
                "outside_box_bright_blobs": int(
                    gates.get("outside_box_bright_blobs") or 0
                ),
                "reasons": list(gates.get("reasons") or []),
                "spill_warnings": gates.get("spill_warnings") or [],
            }
            if gates.get("boxes_normalized"):
                boxes = list(gates["boxes_normalized"])
                # Preserve actions by index when possible.
                for i, b in enumerate(boxes):
                    if i < len(payload["boxes"]) and payload["boxes"][i].get("action"):
                        b["action"] = payload["boxes"][i]["action"]
                payload["boxes"] = boxes
            if not gates.get("ok"):
                payload["confirmed"] = False
                regions.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "gates_blocked",
                        "reasons": gates.get("reasons") or [],
                    },
                )
            dur = float(probe_duration_sec(src) or 0.0)
            prev_plan = {
                str(t.get("id")): t
                for t in (payload.get("wipe_plan") or [])
                if t.get("id")
            }
            wipe_plan = build_wipe_plan(boxes, duration_sec=dur)
            for t in wipe_plan:
                prev = prev_plan.get(str(t.get("id")))
                if prev and str(prev.get("action") or "").lower() in (
                    "remove",
                    "keep",
                ):
                    t["action"] = str(prev.get("action")).lower()
                if t["action"] == "keep":
                    try:
                        idx = int(str(t["id"]).rsplit("_", 1)[-1])
                        if 0 <= idx < len(boxes):
                            boxes[idx]["action"] = "keep"
                    except ValueError:
                        pass
            payload["wipe_plan"] = wipe_plan
            payload["boxes"] = boxes
        payload["confirmed"] = True
        payload["confirmed_at"] = _time.strftime("%Y-%m-%dT%H:%M:%S")
        regions.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        requeued = db.requeue_job(job_id)
        return {
            "ok": bool(requeued),
            "job_id": job_id,
            "status": "pending" if requeued else str(job["status"]),
            "boxes": payload["boxes"],
        }
    finally:
        db.close()


@app.get("/api/try/dehardsub/status/{task_id}")
def dehardsub_status(task_id: str) -> dict:
    with _DEHARDSUB_LOCK:
        task = _DEHARDSUB_TASKS.get(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="task not found")
        return dict(task)


@app.get("/api/try/dehardsub/asset")
def dehardsub_asset(work_dir: str, rel: str):
    from fastapi.responses import FileResponse

    base = _dehardsub_resolve_work_dir(work_dir)
    target = (base / rel).resolve()
    if base not in target.parents:
        raise HTTPException(status_code=400, detail="invalid rel")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(target, media_type="video/mp4", filename=target.name)
