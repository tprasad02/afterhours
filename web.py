"""Serves the tenant and staff pages, and passes calls from the tenant page to main.py.

The tenant page only ever receives open times and, once the caller is identified, that
tenant's own visits. Everyone's details go to the staff page alone. There is no staff
login yet, so this only listens on this computer.
"""
import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import websockets

import database
import main
import memory

PORT = 8010
URL = f"http://localhost:{PORT}"
FOLDER = Path(__file__).parent


async def show(browser_ws, event, call):
    """Let the tenant page follow the call, without the actions or anyone else's details."""
    if event["type"] in ("ConversationText", "Error"):
        await browser_ws.send(json.dumps({"event": "log", "data": event}))
    elif event["type"] == "FunctionCallRequest":
        await browser_ws.send(json.dumps({"event": "view", "data": call.view()}))


async def answer(browser_ws):
    await main.handle_call(browser_ws, show)


def serve_page(connection, request):
    url = urlsplit(request.path)
    if url.path == "/ws":
        return None  # carry on with the WebSocket handshake
    json_type, html_type = "application/json", "text/html; charset=utf-8"
    if url.path == "/":
        body, content_type = (FOLDER / "index.html").read_text(), html_type
    elif url.path == "/open":
        trade = parse_qs(url.query).get("trade", [""])[0]
        body, content_type = json.dumps(database.open_times(trade)), json_type
    elif url.path == "/staff":
        body, content_type = (FOLDER / "staff.html").read_text(), html_type
    elif url.path == "/staff/data":
        body, content_type = json.dumps({**database.calendar(), **memory.for_staff()}), json_type
    else:
        return connection.respond(404, "Not found\n")
    response = connection.respond(200, body)
    del response.headers["Content-Type"]
    response.headers["Content-Type"] = content_type
    return response


async def run():
    database.setup()
    # origins: stop other websites you visit from using your agent and its credit.
    async with websockets.serve(answer, "localhost", PORT,
                                process_request=serve_page, origins=[URL]):
        print(f"Tenant page: {URL}\nStaff page:  {URL}/staff\nPress Control+C to stop.")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(run())
