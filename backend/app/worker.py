import logging
from celery import Celery
from sqlalchemy import select
from .config import config
from .db import Session, Job
from .pipeline import ingest, process, settings
from .providers import SimulationProvider
from .telegram import notify, poll_callbacks
from .db import Listing
from .negotiation import start, approve
from .marketplace import SerpApiProvider, reserve_scan
from .delivery import scan_deliveries

logger = logging.getLogger(__name__)
celery = Celery("cards", broker=config.redis_url, backend=config.redis_url)
celery.conf.update(task_acks_late=True, task_reject_on_worker_lost=True,
                   broker_connection_retry_on_startup=True,
                   beat_schedule={"recover-jobs":{"task":"cards.scan","schedule":60.0},
                                  "discover":{"task":"cards.discover","schedule":60.0},
                                  "telegram":{"task":"cards.telegram","schedule":15.0},
                                  "delivery":{"task":"cards.delivery","schedule":15.0}})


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
                    if prefs.mode == "autonomous" and not prefs.emergency_stop and listing.provider == "simulation":
                        try:
                            with db.begin_nested():
                                conversation = start(db, listing)
                                if conversation.status == "proposed":
                                    approve(db, conversation)
                        except ValueError:
                            logger.info("Negotiation blocked by policy for listing %s", listing.id)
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
