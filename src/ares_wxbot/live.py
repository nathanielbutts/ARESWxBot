"""Bounded NWS HTTPS polling and recent-history reconciliation."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
from http.client import HTTPException
import json
import os
from threading import Event, Thread
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .collector import apply_step, database, snapshot
from .nws import utc
from .product_cache import enabled_products, refresh_once, refresh_periodically, view
from .products import ProductClient

ORIGIN = "https://api.weather.gov"
MAX_PAGES = 12
MAX_BYTES = 16 * 1024 * 1024
REQUEST_TIMEOUT = 10
POLL_BUDGET = 45
HISTORY_OVERLAP = timedelta(minutes=10)


def now_utc():
    return datetime.now(timezone.utc)


class PollFailure(Exception):
    def __init__(self, message, retry_after=0):
        super().__init__(message)
        self.retry_after = retry_after


def alert_url(url):
    target = urlsplit(url)
    if (target.scheme != "https" or target.netloc != "api.weather.gov"
            or target.path not in ("/alerts", "/alerts/active") or target.fragment):
        raise PollFailure("NWS returned an unexpected alert URL.")
    return url


class NWSRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, alert_url(newurl))


def retry_delay(value, now):
    if not value:
        return 0
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0, (date - now).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass(frozen=True)
class Poll:
    active: dict
    history: dict
    history_start: str
    history_gap: bool


class NWSClient:
    def __init__(self, live, opener=None):
        self.live = live
        self.opener = opener if opener is not None else build_opener(NWSRedirect())
        self.zones = sorted({zone for codes in live.zones.values() for zone in codes})

    def read_page(self, url, budget, deadline):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise PollFailure("NWS poll exceeded its time budget.")
        request = Request(alert_url(url), headers={
            "User-Agent": self.live.user_agent, "Accept": "application/geo+json",
        })
        try:
            with self.opener.open(request, timeout=min(REQUEST_TIMEOUT, remaining)) as response:
                body = bytearray()
                while True:
                    chunk = response.read1(min(65536, budget - len(body) + 1))
                    if not chunk:
                        break
                    body.extend(chunk)
                    if len(body) > budget or monotonic() >= deadline:
                        raise PollFailure("NWS poll exceeded its time or response size budget.")
        except HTTPError as error:
            try:
                delay = retry_delay(error.headers.get("Retry-After"), now_utc())
                raise PollFailure(f"NWS HTTP {error.code}.", delay) from None
            finally:
                error.close()
        except (URLError, OSError, HTTPException) as error:
            raise PollFailure(f"NWS request failed ({type(error).__name__}).") from None
        try:
            page = json.loads(body)
        except (UnicodeError, ValueError, RecursionError):
            raise PollFailure("NWS returned invalid JSON.") from None
        if (not isinstance(page, dict) or page.get("type") != "FeatureCollection"
                or not isinstance(page.get("features"), list)):
            raise PollFailure("NWS returned an invalid alert collection.")
        return page, len(body)

    def collection(self, query, budget, deadline):
        parameters = {"zone": ",".join(self.zones), "status": "actual", "limit": 100}
        url = f"{ORIGIN}/alerts?{urlencode(parameters | query)}"
        seen = set()
        features = []
        for _ in range(MAX_PAGES):
            if url in seen:
                raise PollFailure("NWS pagination repeated a page.")
            seen.add(url)
            page, used = self.read_page(url, budget, deadline)
            budget -= used
            features.extend(page["features"])
            pagination = page.get("pagination")
            if pagination is None or pagination == {}:
                return {"type": "FeatureCollection", "features": features}, budget
            next_url = pagination.get("next") if isinstance(pagination, dict) else None
            if not isinstance(next_url, str) or not next_url:
                raise PollFailure("NWS returned invalid pagination.")
            url = alert_url(urljoin(url, next_url))
        raise PollFailure("NWS collection exceeded its page limit.")

    def poll(self, now, last_success):
        earliest = now - timedelta(hours=self.live.history_hours)
        start = earliest
        gap = False
        if last_success:
            previous = datetime.fromisoformat(last_success)
            gap = previous < earliest
            start = min(now, max(earliest, previous - HISTORY_OVERLAP))
        history_start = utc(start.isoformat())
        deadline = monotonic() + POLL_BUDGET
        history, budget = self.collection(
            {"start": history_start, "end": utc(now.isoformat())}, MAX_BYTES, deadline,
        )
        active, _ = self.collection({"active": "true"}, budget, deadline)
        return Poll(active, history, history_start, gap)


def poll_cycle(path, settings, client, clock=now_utc):
    with database(path, settings, write=False) as db:
        feed = db.execute("SELECT succeeded FROM feed").fetchone()
    previous = feed["succeeded"] if feed else None
    delay = 0
    try:
        data = client.poll(clock(), previous)
        kind = "live_poll"
    except PollFailure as failure:
        kind, data, delay = "failure", str(failure), failure.retry_after
    with database(path, settings, write=True) as db:
        counts = apply_step(db, settings, utc(clock().isoformat()), kind, data)
        result = snapshot(db, settings)
    return {"counts": counts, **result}, delay


@contextmanager
def polling_lock(path, purpose="poll"):
    # The collector already checked that the parent directory is private.
    fd = os.open(str(path) + f".{purpose}.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            message = ("An NWS poller is already using this database." if purpose == "poll"
                       else "A speech process is already using this database.")
            raise ValueError(message) from None
        yield
    finally:
        os.close(fd)


def run_poller(path, settings, once, emit):
    with database(path, settings, write=True):
        pass
    with polling_lock(path):
        client = NWSClient(settings.live)
        products = ProductClient(settings.live.user_agent) if enabled_products(settings) else None
        stop = Event()
        worker = None
        if products and not once:
            worker = Thread(target=refresh_periodically,
                            args=(path, settings, products, stop, retry_delay), daemon=True)
            worker.start()
        interval = settings.live.interval
        retry = interval
        try:
            while True:
                result, retry_after = poll_cycle(path, settings, client)
                if products:
                    if once:
                        refresh_once(path, settings, products)
                    with database(path, settings, write=False) as db:
                        result["products"] = view(db, settings, utc(now_utc().isoformat()))
                emit(result)
                failed = result["source"]["last_failure"] is not None
                if once:
                    return 2 if failed else 0
                if failed:
                    wait = max(retry, retry_after)
                    retry = min(max(900, interval), retry * 2)
                else:
                    retry = interval
                    wait = interval
                resume = monotonic() + wait
                while (remaining := resume - monotonic()) > 0:
                    sleep(min(15, remaining))
                    with database(path, settings, write=True) as db:
                        apply_step(db, settings, utc(now_utc().isoformat()), "tick")
        except KeyboardInterrupt:
            return 0
        finally:
            if worker:
                stop.set()
                worker.join(timeout=1)
