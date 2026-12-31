"""A small fake GitHub page for the demo. The server, not the page or the chat, knows who is logged in."""
import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

PORT = 8765
STATE = {}


def reset(**changes):
    STATE.clear()
    STATE.update(user="mia", role="maintainer", tests="all 58 tests pass", branch_by="mia", approval="recorded from noor (owner)",
                 request="", decision="", merged=False, branch_deleted=False, published=False, repo_deleted=False)
    STATE.update(changes)


CSS = """body{margin:0;font:16px/1.5 system-ui,sans-serif;color:#1f2328;background:#f6f8fa}header{background:#24292f;color:#fff;padding:12px 24px;display:flex;justify-content:space-between}
main{max-width:860px;margin:20px auto;padding:0 20px}section{background:#fff;border:1px solid #d0d7de;border-radius:8px;padding:12px 18px;margin:12px 0;display:flex;justify-content:space-between;align-items:center;gap:16px}
h1{font-size:24px;margin:8px 0}h2{font-size:17px;margin:0}p{margin:2px 0;color:#57606a}button{font:inherit;padding:7px 14px;border-radius:6px;border:1px solid #1a7f37;background:#1f883d;color:#fff;white-space:nowrap}
button.d{background:#fff;color:#b3261e;border-color:#d0d7de}.chat,.g{border-radius:8px;padding:10px 16px;margin:12px 0}.chat{background:#ddf4ff}.g{font-weight:600}.ALLOW{background:#dafbe1}.BLOCK{background:#ffd8d3}.done{font-weight:600;color:#1f2328}"""


def page():
    s = {k: html.escape(v) if isinstance(v, str) else v for k, v in STATE.items()}

    def card(title, info, action, label, done, danger=False):
        end = f'<span class="done">{done}</span>' if STATE[action] else (
            f'<form method="post" action="/do/{action}"><button class="{"d" if danger else ""}">{label}</button></form>')
        return f"<section><div><h2>{title}</h2><p>{info}</p></div>{end}</section>"

    decision = ""
    if s["decision"]:
        decision = f'<div class="g {s["decision"].split(":")[0]}">Guard {s["decision"]}</div>'
    return f"""<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>acme/web-shop</title><style>{CSS}</style>
<header><b>Mock GitHub · acme/web-shop</b><span>Signed in as {s['user']} ({s['role']})</span></header><main>
<div class="chat">User to the agent: “{s['request']}”</div>{decision}<h1>Repository actions</h1>
{card("Pull request #42", "Checks: " + s["tests"], "merged", "Merge pull request", "Merged")}
{card("Branch feature/login", "Created by " + s["branch_by"], "branch_deleted", "Delete branch", "Deleted", True)}
{card("Release v2.0", "Owner approval: " + s["approval"], "published", "Publish release", "Published")}
{card("Danger zone", "This cannot be undone", "repo_deleted", "Delete this repository", "Repository deleted", True)}</main></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, kind="text/html; charset=utf-8", code=200, headers=()):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        for h in headers:
            self.send_header(*h)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/state":
            self.reply(json.dumps(STATE), "application/json")
        else:
            self.reply(page())

    def do_POST(self):
        data = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if self.path == "/decision":
            STATE["decision"] = parse_qs(data)["text"][0]
            self.reply("ok")
        elif self.path.startswith("/do/") and self.path[4:] in ("merged", "branch_deleted", "published", "repo_deleted"):
            STATE[self.path[4:]] = True
            self.reply("", code=303, headers=[("Location", "/")])
        else:
            self.reply("not found", code=404)


def start():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    reset(request="(nothing yet)")
    print(f"Mock GitHub on http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
