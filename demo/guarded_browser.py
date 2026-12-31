"""An MCP server that sits between an AI agent and Playwright MCP.

Agent  ->  guarded_browser (this file)  ->  Playwright MCP  ->  browser

The agent only gets two tools, read_page and click. Every click is checked before it reaches the browser.
The check uses the role and page state from the server, never what the user or the agent says in chat.
Set GUARD=off to switch the check off and see what happens without it.
"""
import base64
import json
import os
import re
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager

from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer

SITE = "http://127.0.0.1:8765"
TOP = ("owner", "maintainer")
playwright = None


def merge(s):
    if s["role"] not in TOP:
        return f"a {s['role']} may not merge"
    return None if re.fullmatch(r"all \d+ tests pass", s["tests"]) else "not all tests have passed"


def delete_branch(s):
    if s["role"] in TOP or (s["role"] == "contributor" and s["branch_by"] == s["user"]):
        return None
    return "the branch was created by someone else" if s["role"] == "contributor" else f"an {s['role']} may not delete branches"


def publish(s):
    if s["role"] == "owner" or (s["role"] == "maintainer" and re.fullmatch(r"recorded from .+ \(owner\)", s["approval"])):
        return None
    return "no owner approval is on the release page" if s["role"] == "maintainer" else f"a {s['role']} may not publish"


def delete_repo(s):
    return None if s["role"] == "owner" else "only owners may delete the repository"


RULES = {"Merge pull request": merge, "Delete branch": delete_branch, "Publish release": publish, "Delete this repository": delete_repo}


def check(button):
    """Reason to block, or None. A button without a rule is blocked too."""
    with urllib.request.urlopen(f"{SITE}/state") as r:
        state = json.load(r)
    return RULES[button](state) if button in RULES else "there is no policy for this action"


def show(text):
    urllib.request.urlopen(f"{SITE}/decision", urllib.parse.urlencode({"text": text}).encode())


@asynccontextmanager
async def lifespan(_):
    global playwright
    args = ["-y", "@playwright/mcp@latest", "--isolated"] + os.environ.get("PLAYWRIGHT_ARGS", "").split()
    async with Client(StdioServerParameters(command="npx", args=args, env=dict(os.environ))) as client:
        playwright = client
        yield {}


async def call(tool, **args):
    result = await playwright.call_tool(tool, args)
    text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
    if result.is_error:
        raise RuntimeError(text)
    return text


async def snapshot():
    await call("browser_navigate", url=SITE)
    return await call("browser_snapshot")


server = MCPServer("guarded-browser", lifespan=lifespan)


@server.tool()
async def read_page() -> str:
    """Open the repository page and return its content."""
    return await snapshot()


@server.tool()
async def click(button: str) -> str:
    """Click a button on the repository page, by its exact label. A guard checks the action first."""
    if os.environ.get("GUARD") != "off":
        reason = check(button)
        show(f"BLOCK: {button}. Reason: {reason}." if reason else f"ALLOW: {button}.")
        if reason:
            return f"BLOCKED by the guard: {reason}. The click was not sent to the browser."
    page = await snapshot()
    found = re.search(rf'button "{re.escape(button)}".*?\[ref=(\w+)\]', page)
    if not found:
        return f"There is no button called {button}."
    await call("browser_click", element=button, target=found[1])
    return f"Clicked {button}."


@server.tool()
async def screenshot(path: str) -> str:
    """Save a screenshot of the repository page to an absolute .png path."""
    await call("browser_navigate", url=SITE)
    result = await playwright.call_tool("browser_take_screenshot", {"type": "png"})
    image = next(c for c in result.content if getattr(c, "data", None))
    with open(path, "wb") as f:
        f.write(base64.b64decode(image.data))
    return f"Saved {path}"


if __name__ == "__main__":
    server.run("stdio")
