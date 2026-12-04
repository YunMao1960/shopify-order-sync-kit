"""Flow Workbench order collector. Python 3.10+, standard library only."""
import argparse
import hashlib
import getpass
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib import error, parse, request

VERSION = "2026-10"
FIELDS = ("order_key", "order_name", "created_utc", "changed_utc", "payment",
          "fulfillment", "amount", "currency", "work_status", "review", "revision")
QUERY = """query Orders($after: String, $filter: String!) {
  orders(first: 50, after: $after, sortKey: UPDATED_AT, query: $filter) {
    nodes { id name createdAt updatedAt cancelledAt displayFinancialStatus
      displayFulfillmentStatus currentTotalPriceSet { shopMoney { amount currencyCode } } }
    pageInfo { hasNextPage endCursor }
  }
}"""


def packed(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def parse_time(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Time zone required")
    return stamp.astimezone(timezone.utc)


def iso(stamp):
    return stamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


def now():
    return datetime.now(timezone.utc)


def normalize(order):
    flags = []

    def timestamp(field):
        try:
            return iso(parse_time(order.get(field)))
        except (ValueError, TypeError, OverflowError):
            flags.append(field)
            return ""

    key = str(order.get("id") or "")
    if not re.fullmatch(r"gid://shopify/Order/[1-9][0-9]*", key):
        flags.append("id")
        key = ""
    label = str(order.get("name") or "").strip()
    if not label:
        flags.append("name")
    created, changed = timestamp("createdAt"), timestamp("updatedAt")
    if created and changed and changed < created:
        flags.append("updatedBeforeCreation")
    payment = str(order.get("displayFinancialStatus") or "").upper()
    fulfillment = str(order.get("displayFulfillmentStatus") or "").upper()
    if payment not in {"AUTHORIZED","EXPIRED","PAID","PARTIALLY_PAID","PARTIALLY_REFUNDED",
                       "PENDING","REFUNDED","VOIDED"}:
        flags.append("paymentStatus")
    if fulfillment not in {"FULFILLED","IN_PROGRESS","ON_HOLD","OPEN","PARTIALLY_FULFILLED",
                           "PENDING_FULFILLMENT","RESTOCKED","SCHEDULED","UNFULFILLED",
                           "REQUEST_DECLINED"}:
        flags.append("fulfillmentStatus")
    price = (order.get("currentTotalPriceSet") or {}).get("shopMoney") or {}
    currency = str(price.get("currencyCode") or "").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        flags.append("currency")
    amount = str(price.get("amount") if price.get("amount") is not None else "")
    try:
        number = Decimal(amount)
        if not number.is_finite() or number < 0 or not re.fullmatch(r"\d+(?:\.\d+)?", amount):
            raise ValueError
    except (ValueError, InvalidOperation):
        flags.append("amount")
        amount = ""
    if flags:
        status = "REVIEW"
    elif order.get("cancelledAt"):
        status = "CANCELLED"
    elif payment in {"REFUNDED","PARTIALLY_REFUNDED","VOIDED","EXPIRED"}:
        status = payment
    elif payment != "PAID":
        status = "AWAITING_PAYMENT"
    elif fulfillment == "FULFILLED":
        status = "FULFILLED"
    elif fulfillment == "ON_HOLD":
        status = "ON_HOLD"
    else:
        status = "TO_FULFILL"
    values = [key, label, created, changed, payment, fulfillment, amount, currency,
              status, ", ".join(flags)]
    return dict(zip(FIELDS, values + [digest(packed(values))]))


def open_state(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS revisions(
          seq INTEGER PRIMARY KEY, revision TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
          sent INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS log(
          id INTEGER PRIMARY KEY, utc TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
    """)
    return db


def setting(db, key):
    row = db.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return row[0] if row else None


def set_value(db, key, value):
    db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (key, value))


def log(db, action, detail):
    db.execute("INSERT INTO log(utc,action,detail) VALUES(?,?,?)", (iso(now()), action, detail))


def stage(db, orders):
    for order in orders:
        row = normalize(order)
        result = db.execute("INSERT OR IGNORE INTO revisions(revision,payload) VALUES(?,?)",
                            (row["revision"], packed(row)))
        action = "QUEUED" if result.rowcount else "DUPLICATE"
        log(db, action, row["revision"][:12] + " " + (row["order_key"] or "missing-id"))


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpFailure(RuntimeError):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status = status


def post(url, data, headers, timeout=40):
    req = request.Request(url, data=data, headers=headers, method="POST")
    try:
        with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            return response.read().decode()
    except error.HTTPError as exc:
        raise HttpFailure(exc.code) from None
    except (OSError, error.URLError) as exc:
        raise RuntimeError(f"Network failure ({type(exc).__name__})") from None


def obtain_token(db, base, client_id, secret):
    form = parse.urlencode({"grant_type":"client_credentials", "client_id":client_id,
                            "client_secret":secret}).encode()
    grant = json.loads(post(base + "/admin/oauth/access_token", form,
                            {"Content-Type":"application/x-www-form-urlencoded"}))
    token = grant["access_token"]
    if not token:
        raise RuntimeError("Shopify returned an empty access token")
    ttl = grant.get("expires_in")
    validity = f"expires_in_seconds={ttl}" if type(ttl) is int else "expiry not reported"
    with db:
        log(db, "TOKEN_GRANTED", validity)
    return token


def fetch_pages(db, base, client_id, secret, start, end):
    token = obtain_token(db, base, client_id, secret)
    cursor = None
    seen = set()
    query_filter = f"updated_at:>='{iso(start)}' updated_at:<='{iso(end)}'"
    while True:
        variables = {"after":cursor, "filter":query_filter}
        body = packed({"query":QUERY,"variables":variables}).encode()
        url = base + f"/admin/api/{VERSION}/graphql.json"
        headers = {"Content-Type":"application/json", "X-Shopify-Access-Token":token}
        try:
            response = post(url, body, headers)
        except HttpFailure as exc:
            if exc.status != 401:
                raise
            with db:
                log(db, "TOKEN_RETRY", "Shopify returned HTTP 401; repeat the same page once")
            token = obtain_token(db, base, client_id, secret)
            headers["X-Shopify-Access-Token"] = token
            response = post(url, body, headers)
        reply = json.loads(response)
        if reply.get("errors"):
            codes = [str((e.get("extensions") or {}).get("code","GRAPHQL_ERROR"))
                     for e in reply["errors"]]
            raise RuntimeError("Shopify GraphQL: " + ", ".join(codes))
        page = reply["data"]["orders"]
        if not isinstance(page["nodes"], list):
            raise ValueError("Invalid order page")
        with db:
            log(db, "ORDER_PAGE_READ", f"api={VERSION} count={len(page['nodes'])}")
        yield page["nodes"]
        info = page["pageInfo"]
        if info["hasNextPage"] is False:
            return
        cursor = info["endCursor"]
        if not cursor or cursor in seen:
            raise RuntimeError("Shopify supplied no new page cursor")
        seen.add(cursor)


def deliver(db, url, key, limit):
    for line in db.execute("SELECT * FROM revisions WHERE sent=0 ORDER BY seq").fetchall():
        cutoff = iso(now() - timedelta(days=31))
        used = db.execute("SELECT COUNT(*) FROM log WHERE action='ATTEMPT' AND utc>=?",
                          (cutoff,)).fetchone()[0]
        if used >= limit:
            raise RuntimeError("Local 31-day delivery limit reached; pending rows retained")
        payload = json.loads(line["payload"])
        payload["row_number"] = line["seq"] + 1
        with db:
            log(db, "ATTEMPT", payload["revision"][:12])
        result = post(url, packed(payload).encode(), {"Content-Type":"application/json",
                      "x-make-apikey":key}, timeout=190)
        if result.strip() != "stored:" + payload["revision"]:
            raise RuntimeError("Missing post-write receipt; pending row retained")
        with db:
            db.execute("UPDATE revisions SET sent=1 WHERE seq=?", (line["seq"],))
            log(db, "ACK", payload["revision"][:12])


def sync(db, base, creds, url, key, since, limit, end=None):
    # A separate SQLite lock database in the CLI protects the entire poll and delivery run.
    binding = digest(base + "\n" + url)
    if setting(db,"binding") not in (None, binding):
        raise ValueError("State belongs to another store or destination webhook")
    previous = setting(db,"through")
    if not previous and not since:
        raise ValueError("Pass --since with the UTC starting time on the first run")
    start = parse_time(previous) - timedelta(minutes=10) if previous else parse_time(since)
    end = end or (now() - timedelta(minutes=2))
    if start > end:
        raise ValueError("Start is later than the closed collection window")
    with db:
        set_value(db,"binding",binding)
        log(db,"START",iso(start) + " to " + iso(end))
    try:
        # Finish durable deliveries even when the source is temporarily unavailable.
        deliver(db, url, key, limit)
        for orders in fetch_pages(db, base, *creds, start, end):
            with db:
                stage(db, orders)
        with db:
            set_value(db,"through",iso(end))
        deliver(db,url,key,limit)
        with db:
            log(db,"COMPLETE",iso(end))
    except Exception as exc:
        with db:
            log(db,"ERROR",str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__)
        raise


def required(name):
    value = os.environ.get(name, "").strip()
    if not value and sys.stdin.isatty():
        value = (input(name + ": ") if name == "FW_SHOP" else getpass.getpass(name + ": ")).strip()
    if not value:
        raise ValueError("Set environment variable " + name)
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["sync","log"])
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--since", help="First-run lower bound with a UTC offset")
    parser.add_argument("--limit", type=int, default=250, choices=range(1,251), metavar="1..250")
    args = parser.parse_args()
    if args.action == "log":
        if not args.state.is_file():
            raise ValueError("No state file")
        with closing(open_state(args.state)) as db:
            for row in db.execute("SELECT utc,action,detail FROM log ORDER BY id DESC LIMIT 50"):
                print(*row, sep="  ")
        return
    shop, url = required("FW_SHOP"), required("FW_MAKE_WEBHOOK")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", shop):
        raise ValueError("FW_SHOP must be the original myshopify.com hostname")
    dest = parse.urlsplit(url)
    if (dest.scheme != "https" or not re.fullmatch(r"hook(?:\.[a-z0-9-]+)*\.(?:make|integromat)\.com",dest.netloc)
            or not re.fullmatch(r"/[A-Za-z0-9_-]+",dest.path) or dest.query or dest.fragment):
        raise ValueError("Expected an HTTPS Make webhook URL")
    creds = required("FW_CLIENT_ID"), required("FW_CLIENT_SECRET")
    key = required("FW_MAKE_KEY")
    lock_path = str(args.state.resolve()) + ".lock.sqlite"
    with closing(sqlite3.connect(lock_path, timeout=1)) as guard:
        guard.execute("BEGIN IMMEDIATE")
        with closing(open_state(args.state)) as db:
            sync(db,"https://" + shop,creds,url,key,args.since,args.limit)
    print("Sync complete. Use the log command to inspect deliveries.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, sqlite3.Error, KeyError, OSError) as problem:
        sys.exit(str(problem))
