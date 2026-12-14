"""The server the Space runs (issue #14): the site exactly as built, with its own record of use in front."""

import contextlib
import html
import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from anzrc import usage

SITE = Path("site")
PORT = 7860  # the port a Gradio Space is reached on
ADDRESS = "https://www.anzrcdata.com"  # where the site is published, the address a preview names
TITLE = "<title>Player card</title>"  # player.html's own title, which a card's preview replaces


class CheckBack:
    """Tell browsers to check every file with the server before using a copy they kept. A copy
    used without asking is a load the record never sees, and data left stale after a deploy;
    checking costs a 304 with no body."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).append((b"cache-control", b"no-cache"))
            await send(message)

        await self.app(scope, receive, marked if scope["type"] == "http" else send)


def preview(card: dict) -> tuple[str, str]:
    """A Player card's link preview: its title, then its description."""
    summary, rating = card["summary"]["Global"], card["ratings"]["Global"]["rating"]
    rank = f"ANZ Rank {summary['rank']}" if summary["rank"] else "not ranked"
    rcs = f"{summary['rcs']} RC{'s' if summary['rcs'] != 1 else ''}"
    # A Player whose every RC left them out of its final standings has no Finish to name.
    finish = summary["best_finish"] and f", best Finish {summary['best_finish']}"
    return f"{card['name']}, {rank}", f"Rating {rating}, {rcs}, {summary['record']}{finish or ''}"


def preview_tags(title: str, description: str | None, path: str) -> str:
    """The head lines a chat app reads to preview a link: the page's title and its Open Graph tags."""
    tags = {"og:title": title, "og:description": description, "og:url": ADDRESS + path,
            "og:site_name": "ANZ Regional Championships", "twitter:card": "summary"}
    lines = [f"<title>{html.escape(title)}</title>"] + [
        f'<meta {"name" if key.startswith("twitter:") else "property"}="{key}" content="{html.escape(value)}">'
        for key, value in tags.items() if value is not None]
    return "\n".join(lines)


def create_app(site: Path, usage_dir: str | os.PathLike | None) -> Starlette:
    """The site at ``site``, recording its use into ``usage_dir`` when that names a folder."""
    players = frozenset(p["slug"] for p in json.loads((Path(site) / "data" / "players.json").read_text()))
    page = (Path(site) / "player.html").read_text()
    if TITLE not in page:
        # Without it every card would be served with no preview, and nothing would say so.
        raise ValueError(f"player.html no longer holds {TITLE}, which a card's preview replaces")

    async def card(request: Request) -> HTMLResponse:
        """A Player's card at /player/<slug>: player.html, previewed as that Player. The Players compared with
        them follow the # in the address, which never reaches here, so the preview always names the card's own."""
        slug = request.path_params["slug"]
        if slug in players:
            title, description = preview(json.loads((Path(site) / "data" / "players" / f"{slug}.json").read_text()))
        else:
            title, description = "Player card", None  # a dead link: the card says so, the preview is generic
        return HTMLResponse(page.replace(TITLE, preview_tags(title, description, request.url.path), 1))

    middleware = [Middleware(CheckBack)]
    recorder = None
    if usage_dir:
        if Path(usage_dir).is_dir():
            recorder = usage.Recorder(Path(usage_dir), players=players)
            # Written at the first flush whether or not anyone visits: proof the folder takes a
            # file, and a mark of each restart.
            recorder.note({"t": usage._now(), "kind": "start"})
            middleware.insert(0, Middleware(usage.RecordVisits, recorder=recorder))
        else:
            print(f"\n*** USAGE RECORD OFF: {usage.FOLDER_VARIABLE} names {usage_dir}, which is not a folder here. "
                  "The site is unaffected; visits are not being recorded. ***\n", flush=True)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        yield
        # The Space stopping writes what was noted since the last batch.
        if recorder:
            recorder.close()

    return Starlette(middleware=middleware, lifespan=lifespan, routes=[
        Route("/player/{slug}", card), Mount("/", StaticFiles(directory=site, html=True))])


@contextlib.contextmanager
def running(app: ASGIApp) -> Iterator[str]:
    """``app`` served on a free local port while the block runs, for a browser to load: yields its address."""
    import uvicorn

    listening = socket.socket()
    listening.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
    thread.start()
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("the local server did not start")
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{listening.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join()
        listening.close()


def main() -> None:
    import uvicorn

    uvicorn.run(create_app(SITE, os.environ.get(usage.FOLDER_VARIABLE)), host="0.0.0.0", port=PORT)
