"""Replay the packaged fixtures over loopback with the real collector and blueprint mappings."""
import argparse
import json
import tempfile
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import orders

ROOT = Path(__file__).resolve().parent


def check(condition, description):
    if not condition:
        raise AssertionError(description)
    print("PASS  " + description, flush=True)


def run(export=None):
    fixtures = json.loads((ROOT / "sample-orders.json").read_text(encoding="utf8"))
    blueprint = json.loads((ROOT / "shopify-orders.blueprint.json").read_text(encoding="utf8"))
    flow = blueprint["flow"]
    check(blueprint["metadata"]["scenario"]["sequential"] is False,
          "Sequential processing is off for the custom webhook response")
    hook, write, respond = flow
    check([node["module"] for node in flow] == ["gateway:CustomWebHook","google-sheets:updateRow",
                                                "gateway:WebhookRespond"], "Blueprint has three linked stages")
    mapper = write["mapper"]
    check(mapper["valueInputOption"] == "RAW" and mapper["rowNumber"] == "{{1.row_number}}"
          and set(mapper["values"]) == set(map(str,range(11))), "RAW Sheets mapping covers eleven columns")
    grid, seen = {}, []
    state = {"page_error":True,"lose_receipt":True,"pages":[], "grants":0, "expire_once":True}

    class Server(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, value, code=200):
            data = (value if isinstance(value,str) else json.dumps(value)).encode()
            self.send_response(code)
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"])).decode()
            if self.path == "/admin/oauth/access_token":
                assert parse_qs(data) == {"grant_type":["client_credentials"],"client_id":["demo"],"client_secret":["demo-secret"]}
                state["grants"] += 1
                return self.reply({"access_token":f"local-token-{state['grants']}", "expires_in":86399})
            msg = json.loads(data)
            if self.path == f"/admin/api/{orders.VERSION}/graphql.json":
                assert self.headers["X-Shopify-Access-Token"] == f"local-token-{state['grants']}"
                assert msg["query"] == orders.QUERY
                assert "updated_at:<=" in msg["variables"]["filter"]
                cursor = msg["variables"]["after"]
                state["pages"].append(cursor)
                if cursor and state["page_error"]:
                    return self.reply({"errors":[{"extensions":{"code":"THROTTLED"}}]})
                if cursor and state["expire_once"]:
                    state["expire_once"] = False
                    return self.reply("Expired fixture token",401)
                assert cursor in (None,"page2")
                page = fixtures[2:] if cursor else fixtures[:2]
                return self.reply({"data":{"orders":{"nodes":page,"pageInfo":{
                    "hasNextPage":not cursor, "endCursor":None if cursor else "page2"}}}})
            if self.path != "/make" or self.headers["x-make-apikey"] != "fixture-key":
                return self.reply("Denied",403)
            fields = [mapper["values"][str(i)].removeprefix("{{1.").removesuffix("}}") for i in range(11)]
            assert tuple(fields) == orders.FIELDS
            number = msg["row_number"]
            grid[number] = [msg[key] for key in fields]
            seen.append(number)
            if state["lose_receipt"]:
                state["lose_receipt"] = False
                return self.reply("Accepted")
            return self.reply(respond["mapper"]["body"].replace("{{1.revision}}",msg["revision"]))

    server = HTTPServer(("127.0.0.1",0),Server)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"demo.sqlite"
            def sync(limit=250):
                with closing(orders.open_state(path)) as db:
                    orders.sync(db,base,("demo","demo-secret"),base+"/make","fixture-key",
                                "2026-01-01T00:00:00Z",limit,orders.parse_time("2026-01-03T00:00:00Z"))
            def sql(query):
                with closing(orders.open_state(path)) as db:
                    return db.execute(query).fetchone()[0]
            def expect_error(fragment,call):
                try:
                    call()
                except RuntimeError as err:
                    assert fragment in str(err), str(err)
                else:
                    raise AssertionError("Expected error: "+fragment)
            expect_error("THROTTLED",sync)
            check(sql("SELECT COUNT(*) FROM settings WHERE k='through'")==0 and len(grid)==0,
                  "Page 2 throttled: first page durable, watermark held")
            state["page_error"]=False
            expect_error("Missing post-write receipt",sync)
            check(len(grid)==1 and sql("SELECT SUM(sent) FROM revisions")==0,
                  "Write succeeded but receipt was lost: row remains pending")
            sync()
            check(state["pages"][-2:] == ["page2","page2"] and
                  sql("SELECT COUNT(*) FROM log WHERE action='TOKEN_RETRY'")==1,
                  "Simulated HTTP 401: new grant read the same second page")
            check(seen[0]==seen[1] and len(grid)==len(set(seen)), "Retry reused the reserved row after a lost receipt")
            check(len(grid)==5 and sql("SELECT SUM(sent) FROM revisions")==5,
                  "Five distinct revisions written across two pages")
            check(sql("SELECT COUNT(*) FROM log WHERE action='DUPLICATE'")>0,
                  "Duplicate snapshot logged without another sheet row")
            check(any(r[8]=="TO_FULFILL" and r[6]=="0.00" for r in grid.values()),
                  "Zero-value paid order preserved")
            check(any(r[8]=="FULFILLED" for r in grid.values()),
                  "Fulfillment update retained as a new revision")
            check(any(r[8]=="REVIEW" and "amount" in r[9] and "currency" in r[9] for r in grid.values()),
                  "Invalid amount and currency flagged for review")
            check(any(not r[0] and "id" in r[9] for r in grid.values()), "Missing ID quarantined in Events")
            check(any(r[8]=="CANCELLED" for r in grid.values()), "Cancelled order classified")
            count = len(seen)
            sync()
            check(count==len(seen),"Restart with an overlapping window used no new webhook calls")
            with closing(orders.open_state(path)) as db, db:
                orders.stage(db,[dict(fixtures[0],id="gid://shopify/Order/999999999")])
            expect_error("31-day delivery limit",lambda:sync(1))
            check(len(seen)==count and sql("SELECT COUNT(*) FROM revisions WHERE sent=0")==1,
                  "Attempt cap stopped delivery and retained the waiting revision")
            check(sql("SELECT COUNT(*) FROM log WHERE action='ERROR'")==3,
                  "Three injected failure conditions recorded in the run log")
            if export:
                Path(export).write_text(json.dumps(list(grid.values()),indent=2),encoding="utf8")
            print(f"RESULT  {len(grid)} fixture revisions | {count} loopback delivery attempts | 0 external calls")
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--export",help="Save the simulated Events grid as JSON")
    run(parser.parse_args().export)
