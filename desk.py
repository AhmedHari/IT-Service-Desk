"""Local service-desk and asset management training prototype."""
import argparse
import csv
import html
import io
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PRIORITIES = {"P1": 1, "P2": 4, "P3": 24, "P4": 72}
TRANSITIONS = {"Open": {"In Progress"}, "In Progress": {"Resolved", "Escalated"},
               "Escalated": {"In Progress", "Resolved"}, "Resolved": {"Closed", "In Progress"},
               "Closed": set()}
CATEGORIES = ["Network", "Hardware", "Software", "Identity", "Other"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS assets(
 id INTEGER PRIMARY KEY, tag TEXT NOT NULL UNIQUE, device_type TEXT NOT NULL,
 assigned_to TEXT NOT NULL, location TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, requester TEXT NOT NULL, category TEXT NOT NULL,
 description TEXT NOT NULL, asset_id INTEGER REFERENCES assets(id),
 impact INTEGER NOT NULL, urgency INTEGER NOT NULL, priority TEXT NOT NULL,
 status TEXT NOT NULL, assignee TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
 due_at TEXT NOT NULL, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id),
 ts TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
"""
def now():
    return datetime.now(timezone.utc)
def iso(dt):
    return dt.isoformat(timespec="seconds")
def connect(path):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=10); db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON"); db.executescript(SCHEMA); return db
def required(value, label, limit=120):
    value=str(value).strip()
    if not value or len(value)>limit: raise ValueError(f"{label} must be 1–{limit} characters.")
    return value
def priority(impact, urgency):
    if impact not in [1,2,3] or urgency not in [1,2,3]: raise ValueError("Impact and urgency must be 1–3.")
    return {6:"P1",5:"P2",4:"P3",3:"P4",2:"P4"}[impact+urgency]
def add_asset(db,tag,device_type,assigned_to,location,status="In Service"):
    values=[required(tag,"Asset tag"),required(device_type,"Type"),required(assigned_to,"Assigned to"),
            required(location,"Location")]
    if status not in ["In Service","Spare","Maintenance","Retired"]: raise ValueError("Invalid asset status.")
    with db:
        try: return db.execute("INSERT INTO assets(tag,device_type,assigned_to,location,status) VALUES (?,?,?,?,?)",(*values,status)).lastrowid
        except sqlite3.IntegrityError as exc: raise ValueError("Asset tag already exists.") from exc
def event(db,ticket_id,action,detail,at=None):
    db.execute("INSERT INTO events(ticket_id,ts,action,detail) VALUES(?,?,?,?)",
               (ticket_id,iso(at or now()),action,detail))
def create_ticket(db,title,requester,category,description,impact,urgency,asset_id=None,at=None):
    if category not in CATEGORIES: raise ValueError("Invalid category.")
    fields=(required(title,"Title"),required(requester,"Requester"),category,required(description,"Description",2000))
    pr=priority(impact,urgency); ts=at or now()
    if asset_id is not None and not db.execute("SELECT id FROM assets WHERE id=?",(asset_id,)).fetchone():
        raise ValueError("Unknown asset.")
    with db:
        tid=db.execute("""INSERT INTO tickets(title,requester,category,description,asset_id,impact,urgency,
          priority,status,created_at,due_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
          (*fields,asset_id,impact,urgency,pr,"Open",iso(ts),iso(ts+timedelta(hours=PRIORITIES[pr])))).lastrowid
        event(db,tid,"Created",f"{pr} / {PRIORITIES[pr]} elapsed-hour target",ts)
        return tid
def ticket(db,tid):
    row=db.execute("SELECT * FROM tickets WHERE id=?",(tid,)).fetchone()
    if row is None: raise ValueError("Ticket not found.")
    return row
def update_ticket(db,tid,action,value,note="",at=None):
    with db:
        t=ticket(db,tid); ts=at or now()
        if t["status"]=="Closed": raise ValueError("Closed tickets cannot be modified.")
        if action=="assign":
            who=required(value,"Assignee")
            db.execute("UPDATE tickets SET assignee=? WHERE id=?",(who,tid)); event(db,tid,"Assigned",who,ts)
        elif action=="note":
            event(db,tid,"Note",required(value,"Note",2000),ts)
        elif action=="status":
            if value not in TRANSITIONS[t["status"]]: raise ValueError("Invalid status transition.")
            if value in ("Resolved","Escalated","Closed"): note=required(note,"Reason / resolution note",2000)
            if value in ("In Progress","Escalated","Resolved") and not t["assignee"]: raise ValueError("Assign an owner first.")
            resolved=iso(ts) if value=="Resolved" else (t["resolved_at"] if value=="Closed" else None)
            db.execute("UPDATE tickets SET status=?,resolved_at=? WHERE id=?",(value,resolved,tid))
            event(db,tid,"Status",f"{t['status']} → {value}"+(f": {note}" if note else ""),ts)
        else: raise ValueError("Unknown action.")
def sla(t,at=None):
    deadline=datetime.fromisoformat(t["due_at"])
    end=datetime.fromisoformat(t["resolved_at"]) if t["resolved_at"] else (at or now())
    if end>deadline: return "Breached"
    return "Met" if t["resolved_at"] else "Within target"
def csv_report(db):
    out=io.StringIO(); writer=csv.writer(out)
    writer.writerow(["id","title","requester","priority","status","assignee","created_at","due_at","SLA"])
    for t in db.execute("SELECT * FROM tickets ORDER BY id"):
        vals=[t[k] for k in ("id","title","requester","priority","status","assignee","created_at","due_at")]+[sla(t)]
        writer.writerow(["'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v for v in vals])
    return out.getvalue()
def e(value): return html.escape(str(value if value is not None else "—"),quote=True)
def options(values): return "".join(f'<option value="{e(v)}">{e(v)}</option>' for v in values)
def inp(name,label,placeholder="",type_="text"):
    return f'<label>{e(label)}<input name="{name}" type="{type_}" placeholder="{e(placeholder)}" required></label>'
def hidden(name,value): return f'<input type="hidden" name="{e(name)}" value="{e(value)}">'
def form(token,action,contents,button):
    return f'<form method="post" action="/action">{hidden("csrf",token)}{hidden("action",action)}{contents}<button>{e(button)}</button></form>'
def page(db,token,selected=None,error=None):
    tickets=db.execute("SELECT * FROM tickets ORDER BY id DESC").fetchall()
    assets=db.execute("SELECT * FROM assets ORDER BY tag").fetchall()
    active=[t for t in tickets if t["status"] not in ("Resolved","Closed")]
    count=sum(sla(t)=="Breached" for t in active)
    rows="".join(f'<tr><td><a href="/?ticket={t["id"]}">#{t["id"]} {e(t["title"])}</a></td><td>{e(t["category"])}</td><td><span class="p {t["priority"]}">{t["priority"]}</span></td><td>{e(t["status"])}</td><td>{e(t["assignee"] or "Unassigned")}</td><td>{e(sla(t))}</td></tr>' for t in tickets) or '<tr><td colspan="6">No tickets recorded.</td></tr>'
    asset_rows="".join(f'<tr><td>{e(a["tag"])}</td><td>{e(a["device_type"])}</td><td>{e(a["assigned_to"])}</td><td>{e(a["location"])}</td><td>{e(a["status"])}</td></tr>' for a in assets) or '<tr><td colspan="5">No assets recorded.</td></tr>'
    asset_opts='<option value="">No linked asset</option>'+''.join(f'<option value="{a["id"]}">{e(a["tag"])} — {e(a["device_type"])}</option>' for a in assets)
    newticket=form(token,"create",inp("title","Subject","Unable to access shared folder")+inp("requester","Requester","Lab user")+f'<label>Category<select name="category">{options(CATEGORIES)}</select></label><label>Linked asset<select name="asset_id">{asset_opts}</select></label><label>Description<textarea name="description" required></textarea></label><div class="two"><label>Impact<select name="impact">{options([1,2,3])}</select></label><label>Urgency<select name="urgency">{options([1,2,3])}</select></label></div><small>1 = low, 3 = high. Priority and due time are calculated automatically.</small>',"Create ticket")
    newasset=form(token,"asset",inp("tag","Asset tag","PC-001")+inp("device_type","Device type","Laptop")+inp("assigned_to","Assigned to","Lab user")+inp("location","Location","IT Office")+'<label>Status<select name="status">'+options(["In Service","Spare","Maintenance","Retired"])+'</select></label>',"Add asset")
    detail=""
    if selected is not None:
        t=ticket(db,selected); events=db.execute("SELECT * FROM events WHERE ticket_id=? ORDER BY id", (selected,)).fetchall()
        history="".join(f'<li><b>{e(v["action"])}</b> {e(v["detail"])}<small>{e(v["ts"])}</small></li>' for v in events)
        controls=""
        if t["status"]!="Closed":
            controls=form(token,"assign",hidden("id",selected)+inp("value","Owner"),"Assign")+form(token,"note",hidden("id",selected)+inp("value","Investigation note"),"Add note")
            controls+=form(token,"status",hidden("id",selected)+f'<label>Next status<select name="value">{options(sorted(TRANSITIONS[t["status"]]))}</select></label><label>Reason / resolution<textarea name="note"></textarea></label>',"Update status")
        detail=f'<section><h2>Ticket #{t["id"]} — {e(t["title"])}</h2><p>{e(t["description"])}</p><p>Requester: {e(t["requester"])} · Due (UTC): {e(t["due_at"])} · {e(sla(t))}</p><div class="forms">{controls}</div><h3>Activity history</h3><ul class="activity">{history}</ul></section>'
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>IT Service Desk</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f4f6fa;color:#233247;font:14px/1.5 system-ui,sans-serif}}
header{{padding:24px 5%;background:#193047;color:white}} header h1{{font-size:24px;margin:0}}header p{{margin:4px 0;color:#bfccd7}}
main{{max-width:1240px;margin:auto;padding:20px 4%}}.stats,.forms{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px}}
.stat,section{{background:white;border:1px solid #dbe2ea;border-radius:12px;padding:18px}}.stat b{{font-size:30px;display:block}}
section{{margin-top:18px}}h2{{font-size:18px;margin:0 0 12px}}h3{{font-size:15px}}.scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse;text-align:left;font-size:13px}}td,th{{padding:10px 9px;border-bottom:1px solid #e4e9f0;white-space:nowrap}}th{{background:#f0f4f8}}
a{{color:#1d62a7}}.p{{padding:3px 9px;background:#e7edf3;border-radius:20px;font-weight:700}}.P1{{background:#fee2e2;color:#9a2222}}.P2{{background:#ffedd5;color:#8a4810}}
label{{display:block;font-weight:600;margin:9px 0}}input,select,textarea{{display:block;width:100%;border:1px solid #bdc8d6;padding:8px;border-radius:6px;background:white;font:inherit}}textarea{{min-height:80px}}button{{border:0;border-radius:7px;background:#245d99;color:white;padding:10px 15px;font:inherit;font-weight:600;cursor:pointer}}small{{display:block;color:#64758b}}.two{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.activity{{padding-left:20px}}.activity li{{margin:8px 0}}.error{{background:#fee2e2;padding:12px;border-radius:7px}}
</style><header><h1>IT Service Desk</h1><p>Local training workspace</p></header><main>
{f'<p class="error">{e(error)}</p>' if error else ''}
<div class="stats"><div class="stat">Active tickets<b>{len(active)}</b></div><div class="stat">Open breaches<b>{count}</b></div><div class="stat">Resolved / closed<b>{len(tickets)-len(active)}</b></div><div class="stat">Assets<b>{len(assets)}</b></div></div>
{detail}
<section><h2>Ticket queue</h2><p><a href="/tickets.csv">Export ticket report (CSV)</a></p><div class="scroll"><table><tr><th>Ticket</th><th>Category</th><th>Priority</th><th>Status</th><th>Assignee</th><th>SLA</th></tr>{rows}</table></div></section>
<section><div class="forms"><div><h2>Log a ticket</h2>{newticket}</div><div><h2>Register an asset</h2>{newasset}</div></div></section>
<section><h2>Asset inventory</h2><div class="scroll"><table><tr><th>Tag</th><th>Type</th><th>Assigned to</th><th>Location</th><th>Status</th></tr>{asset_rows}</table></div></section>
<p><small>Fictional lab data only. SLA uses elapsed hours, not business calendars. Single operator, local-only.</small></p></main></html>"""
def handler(path,token):
    class Handler(BaseHTTPRequestHandler):
        def response(self,code,body,ctype="text/html; charset=utf-8"):
            content=body.encode();self.send_response(code);self.send_header("Content-Type",ctype)
            self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Length",str(len(content)));self.end_headers();self.wfile.write(content)
        def do_GET(self):
            db=connect(path)
            try:
                parsed=urlsplit(self.path)
                if parsed.path=="/tickets.csv": self.response(200,csv_report(db),"text/csv; charset=utf-8");return
                if parsed.path!="/": self.send_error(404);return
                selected=parse_qs(parsed.query).get("ticket",[None])[0]
                try: self.response(200,page(db,token,int(selected) if selected else None))
                except ValueError as exc: self.response(404,page(db,token,error=str(exc)))
            finally: db.close()
        def do_POST(self):
            if self.path!="/action": self.send_error(404);return
            try: length=int(self.headers.get("Content-Length","0"))
            except ValueError: self.send_error(400);return
            if not 0<length<=65536 or self.headers.get_content_type()!="application/x-www-form-urlencoded":
                self.send_error(400);return
            try:
                fields={k:v[0] for k,v in parse_qs(self.rfile.read(length).decode("utf-8","replace"),keep_blank_values=True,max_num_fields=30).items()}
            except ValueError: self.send_error(400);return
            if not secrets.compare_digest(fields.get("csrf","").encode(),token.encode()): self.send_error(403);return
            db=connect(path)
            try:
                act=fields.get("action"); tid=None
                try:
                    if act=="asset": add_asset(db,*[fields.get(k,"") for k in ("tag","device_type","assigned_to","location","status")])
                    elif act=="create": tid=create_ticket(db,*[fields.get(k,"") for k in ("title","requester","category","description")],int(fields["impact"]),int(fields["urgency"]),int(fields["asset_id"]) if fields.get("asset_id") else None)
                    else: tid=int(fields["id"]);update_ticket(db,tid,act,fields.get("value",""),fields.get("note",""))
                except (ValueError,KeyError) as exc: self.response(400,page(db,token,error=str(exc)));return
                self.send_response(303);self.send_header("Location",f"/?ticket={tid}" if tid else "/");self.end_headers()
            finally: db.close()
        def log_message(self,*args): pass
    return Handler
def demo(db):
    if db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] or db.execute("SELECT COUNT(*) FROM assets").fetchone()[0]:
        raise ValueError("Demo requires an empty database; choose a new DB path.")
    asset=add_asset(db,"LAB-PC-001","Laptop","Demo Employee","Training Office")
    tid=create_ticket(db,"Cannot reach shared folder","Demo Employee","Network","Lab scenario: user reports a connectivity issue.",2,2,asset)
    update_ticket(db,tid,"assign","Demo Technician")
    update_ticket(db,tid,"status","In Progress")
    update_ticket(db,tid,"note","Training scenario: check IP configuration and DNS; no real company incident.")
    update_ticket(db,tid,"status","Escalated","Escalate to lab network engineer for controlled investigation.")
    update_ticket(db,tid,"status","Resolved","Simulated recovery: test succeeds in fictional ticket scenario.")
    update_ticket(db,tid,"status","Closed","Fictional requester confirms recovery.")
    print(f"DEMO: Ticket #{tid} {ticket(db,tid)['status']}; {db.execute('SELECT COUNT(*) FROM events').fetchone()[0]} events; SLA {sla(ticket(db,tid))}")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--db",default="data/service-desk.sqlite3");p.add_argument("--port",type=int,default=8070);p.add_argument("--demo",action="store_true");p.add_argument("--export",type=Path);p.add_argument("--snapshot",type=Path);p.add_argument("--no-serve",action="store_true");a=p.parse_args()
    db=connect(a.db);token=secrets.token_urlsafe(24)
    try:
        if a.demo: demo(db)
        if a.export: a.export.parent.mkdir(parents=True,exist_ok=True);a.export.write_text(csv_report(db))
        if a.snapshot: a.snapshot.parent.mkdir(parents=True,exist_ok=True);a.snapshot.write_text(page(db,"offline-snapshot"))
    finally: db.close()
    if not a.no_serve:
        with ThreadingHTTPServer(("127.0.0.1",a.port),handler(a.db,token)) as server:
            print(f"Local service desk: http://127.0.0.1:{a.port}",flush=True)
            try: server.serve_forever()
            except KeyboardInterrupt: pass
if __name__=="__main__": main()
