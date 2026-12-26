import csv
import io
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode
from desk import add_asset, connect, create_ticket, csv_report, handler, page, priority, sla, ticket, update_ticket

class DeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db";self.db=connect(self.path);self.addCleanup(self.db.close)
        self.ts=datetime(2026,1,1,tzinfo=timezone.utc)
    def create(self,title="Network fault",asset=None):
        return create_ticket(self.db,title,"Lab Employee","Network","Cannot reach shared printer",3,2,asset,self.ts)
    def test_priority(self):
        self.assertEqual([priority(3,3),priority(3,2),priority(2,2),priority(1,1)],["P1","P2","P3","P4"])
        with self.assertRaises(ValueError):priority(4,1)
    def test_asset_uniqueness(self):
        aid=add_asset(self.db,"PC01","PC","Lab Employee","Lab")
        self.assertEqual(ticket(self.db,self.create(asset=aid))["asset_id"],aid)
        with self.assertRaises(ValueError):add_asset(self.db,"PC01","PC","Lab","Lab")
    def test_invalid_asset(self):
        with self.assertRaises(ValueError):self.create(asset=999)
    def test_ticket_lifecycle(self):
        tid=self.create()
        with self.assertRaises(ValueError):update_ticket(self.db,tid,"status","In Progress")
        update_ticket(self.db,tid,"assign","Technician",at=self.ts)
        update_ticket(self.db,tid,"status","In Progress",at=self.ts)
        update_ticket(self.db,tid,"status","Escalated","Need L2 support",self.ts)
        update_ticket(self.db,tid,"status","Resolved","Recovered",self.ts+timedelta(hours=1))
        self.assertEqual(sla(ticket(self.db,tid)),"Met")
        update_ticket(self.db,tid,"status","Closed","Confirmed",self.ts)
        self.assertEqual(ticket(self.db,tid)["status"],"Closed")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0],6)
        with self.assertRaises(ValueError):update_ticket(self.db,tid,"note","no")
    def test_breach(self):
        tid=self.create();self.assertEqual(sla(ticket(self.db,tid),self.ts+timedelta(hours=5)),"Breached")
    def test_render_escape_and_csv(self):
        tid=self.create("<script>alert(1)</script>")
        self.assertNotIn("<script>alert(1)</script>",page(self.db,"abc",tid))
        self.create("=FORMULA()")
        self.assertTrue(any(r[1]=="'=FORMULA()" for r in csv.reader(io.StringIO(csv_report(self.db)))))
    def test_real_http(self):
        with ThreadingHTTPServer(("127.0.0.1",0),handler(self.path,"test-token")) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                c=HTTPConnection("127.0.0.1",server.server_port,timeout=5)
                c.request("GET","/");r=c.getresponse()
                self.assertEqual(r.status,200);self.assertIn(b"IT Service Desk",r.read())
                body=urlencode({"csrf":"test-token","action":"create","title":"HTTP lab incident","requester":"Lab","category":"Network","description":"Test","impact":"2","urgency":"2"})
                c.request("POST","/action",body,{"Content-Type":"application/x-www-form-urlencoded"})
                r=c.getresponse();self.assertEqual(r.status,303);r.read()
                c.request("GET","/tickets.csv");r=c.getresponse();self.assertIn(b"HTTP lab incident",r.read())
                c.request("POST","/action","csrf=wrong&action=asset",{"Content-Type":"application/x-www-form-urlencoded"})
                r=c.getresponse();self.assertEqual(r.status,403);r.read();c.close()
            finally:server.shutdown();thread.join()
if __name__=="__main__":unittest.main()
