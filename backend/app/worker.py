import logging
from datetime import timedelta
from celery import Celery
from sqlalchemy import select, func
from .config import config
from .db import Session, Job, Audit
from .pipeline import ingest, process, settings
from .providers import SimulationProvider
from .telegram import notify, poll_callbacks
from .db import Listing
from .automation import run_simulation
from .marketplace import SerpApiProvider, reserve_scan
from .delivery import scan_deliveries
from .ebay import EbayProvider
from .schemas import ListingInput, now
import httpx
from redis import Redis

logger = logging.getLogger(__name__)
celery = Celery("cards", broker=config.redis_url, backend=config.redis_url)
celery.conf.update(task_acks_late=True, task_reject_on_worker_lost=True,
                   broker_connection_retry_on_startup=True,
                   beat_schedule={"recover-jobs":{"task":"cards.scan","schedule":60.0},
                                  "discover":{"task":"cards.discover","schedule":60.0},
                                  "telegram":{"task":"cards.telegram","schedule":15.0},
                                  "delivery":{"task":"cards.delivery","schedule":15.0},
                                  "simulation":{"task":"cards.simulation","schedule":15.0}})


@celery.task(name="cards.discover")
def discover():
    with Session.begin() as db:
        prefs = settings(db)
        if config.simulation:
            import redis
            cache = redis.Redis.from_url(config.redis_url)
            if cache.set("monitor:poll", "1", ex=prefs.poll_seconds, nx=True):
                for listing in SimulationProvider().discover():
                    ingest(db, listing)
    if config.ebay_ready and prefs.ebay_postal_code:
        cache = Redis.from_url(config.redis_url)
        if cache.set("ebay:poll", "1", ex=prefs.poll_seconds, nx=True):
            ebay_scan.delay()
    if config.serpapi_ready:
        with Session.begin() as db:
            prefs = settings(db, lock=True)
            keyword = reserve_scan(db, prefs)
        if keyword:
            try:
                listings = SerpApiProvider(prefs, keyword).discover()
                with Session.begin() as db:
                    settings(db, lock=True)
                    for listing in listings:
                        ingest(db, listing)
            except ValueError:
                logger.warning("SerpApi scan failed; next scheduled interval will retry")
    scan.delay()


@celery.task(name="cards.scan")
def scan():
    with Session() as db:
        ids = db.scalars(select(Job.id).where(Job.status=="queued").order_by(Job.id.desc()).limit(50)).all()
    for job_id in ids:
        run.delay(job_id)


@celery.task(name="cards.run", bind=True, max_retries=5)
def run(self, job_id):
    try:
        with Session.begin() as db:
            job = db.scalar(select(Job).where(Job.id==job_id).with_for_update(skip_locked=True))
            if job and job.status=="queued":
                process(db, job)
                listing = db.get(Listing, job.listing_id)
                prefs = settings(db)
                if listing.status == "eligible" and job.status == "done":
                    if prefs.notifications:
                        notify(f"Eligible listing: {listing.data['title']} | cap CAD {listing.result['maximum_offer']:.2f}")
    except Exception as exc:
        logger.exception("Listing processing failure job=%s", job_id)
        with Session.begin() as db:
            job = db.get(Job, job_id)
            job.attempts += 1
            job.error = type(exc).__name__
            if job.attempts >= 5:
                job.status = "failed"
                return
        raise self.retry(exc=exc, countdown=min(600, 2**(self.request.retries+1)*10))


@celery.task(name="cards.telegram")
def telegram():
    poll_callbacks()


@celery.task(name="cards.delivery")
def delivery():
    scan_deliveries()


@celery.task(name="cards.simulation")
def simulation():
    run_simulation()


@celery.task(name="cards.ebay", bind=True, max_retries=3)
def ebay_scan(self):
    with Session() as db:
        prefs = settings(db)
    if not config.ebay_ready or not prefs.ebay_postal_code:
        return
    provider = EbayProvider(prefs)
    searches = 0
    refreshed = 0
    seen = set()
    try:
        for keyword in dict.fromkeys(prefs.keywords):
            if not keyword.strip():
                continue
            reserve_ebay_request()
            listings = provider.search(keyword)
            searches += 1
            with Session.begin() as db:
                settings(db, lock=True)
                for listing in listings:
                    if listing.external_id not in seen:
                        ingest(db, listing)
                        seen.add(listing.external_id)
        for previous in tracked_items(seen):
            reserve_ebay_request()
            try:
                current = provider.refresh(previous)
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 404:
                    raise
                current = previous.model_copy(update={"available": False})
            with Session.begin() as db:
                settings(db, lock=True)
                item = db.scalar(select(Listing).where(
                    Listing.provider == "ebay", Listing.external_id == previous.external_id
                ).with_for_update())
                if item and item.data == previous.model_dump(mode="json"):
                    ingest(db, current)
                    db.add(Audit(action="ebay_refresh", data={"listing_id":item.id}))
                    refreshed += 1
        record_ebay_scan("success", searches, len(seen), refreshed)
    except httpx.HTTPError as error:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        record_ebay_scan("HTTP " + str(status) if status else "Connection failed", searches, len(seen), refreshed)
        if status is None or status == 429 or status >= 500:
            raise self.retry(countdown=60 * 2**self.request.retries)
    except QuotaReached:
        record_ebay_scan("Daily limit reached", searches, len(seen), refreshed)
    except (KeyError, ValueError, TypeError):
        record_ebay_scan("Invalid response", searches, len(seen), refreshed)
    finally:
        scan.delay()


class QuotaReached(ValueError):
    pass


def reserve_ebay_request():
    with Session.begin() as db:
        settings(db, lock=True)
        count = db.scalar(select(func.count(Audit.id)).where(
            Audit.action == "ebay_request", Audit.created_at >= now() - timedelta(hours=24)
        ))
        if count >= 5000:
            raise QuotaReached()
        db.add(Audit(action="ebay_request", data={}))


def tracked_items(seen):
    with Session() as db:
        last_checked = (select(func.max(Audit.created_at))
                        .where(Audit.action == "ebay_refresh",
                               Audit.data["listing_id"].as_integer() == Listing.id)
                        .correlate(Listing).scalar_subquery())
        query = (select(Listing).where(Listing.provider == "ebay",
                                       Listing.status.in_(["review", "eligible"]),
                                       ~Listing.external_id.in_(seen))
                 .order_by(last_checked.asc().nulls_first(), Listing.id).limit(10))
        return [ListingInput.model_validate(item.data) for item in db.scalars(query)]


def record_ebay_scan(status, searches, matches, refreshed):
    with Session.begin() as db:
        db.add(Audit(action="ebay_scan", data={"status":status, "searches":searches,
                                                "matches":matches, "refreshed":refreshed}))
