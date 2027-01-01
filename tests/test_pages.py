"""The site's pages as a browser renders them from the shipped bundle (issue #12): headless Chrome loads each page from
a local server and the test reads the finished DOM. Skipped where Chrome is not installed."""

import functools
import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from starlette.responses import HTMLResponse
from starlette.routing import Route

from anzrc.serve import create_app, running

SITE = Path(__file__).parent.parent / "site"
BUNDLE = json.loads((SITE / "data" / "leaderboard.json").read_text())
COMMUNITY = json.loads((SITE / "data" / "community.json").read_text())
RCS = json.loads((SITE / "data" / "rcs.json").read_text())
TOP_8 = json.loads((SITE / "data" / "top8.json").read_text())
PLAYERS = json.loads((SITE / "data" / "players.json").read_text())
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or next(
    (path for path in ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"] if Path(path).exists()), None
)
pytestmark = pytest.mark.skipif(CHROME is None, reason="needs Chrome to render the pages")

FOOTER = "Contact: alejandrofuentepinero@gmail.com · Discord: alejandrofp92 · Ratings follow the MTG Elo Project · Also by me: 7PH Graph"


@pytest.fixture(scope="module")
def served():
    """The site served as the Space serves it, by its own app, with room for the pages `measured` loads it in."""
    harnesses = {}

    async def harness(request):
        return HTMLResponse(harnesses[request.url.path])

    app = create_app(SITE, None)
    app.router.routes.insert(0, Route("/__measure/{n}", harness))
    with running(app) as address:
        yield address, harnesses


@pytest.fixture(scope="module")
def rendered(served):
    address, _ = served

    @functools.cache
    def dom(page: str) -> str:
        url = f"{address}/{page}"
        args = [CHROME, "--headless=new", "--disable-gpu", "--window-size=1500,1000", "--virtual-time-budget=10000", "--dump-dom", url]
        return subprocess.run(args, capture_output=True, text=True, timeout=60, check=True).stdout

    return dom


@pytest.fixture(scope="module")
def measured(served):
    """Sizes a browser lays out, which the DOM alone never shows: the page loads in a frame of the given width, and
    `measure(doc)`, a JavaScript function body, runs on its document until it returns something, which comes back as
    JSON."""
    address, harnesses = served

    def measure(page: str, width: int, js: str):
        path = f"/__measure/{len(harnesses)}"
        harnesses[path] = f"""<!doctype html><body style="margin:0">
<iframe id="frame" src="/{page}" style="width:{width}px;height:1000px;border:0"></iframe>
<script>
const frame = document.getElementById("frame");
const measure = (doc) => {{ {js} }};
function poll() {{
  let out = null;
  try {{ out = measure(frame.contentDocument); }} catch (error) {{}}
  if (out == null) return setTimeout(poll, 100);
  const pre = document.createElement("pre");
  pre.id = "measured";
  pre.textContent = JSON.stringify(out);
  document.body.append(pre);
}}
frame.onload = () => setTimeout(poll, 100);
</script>"""
        url = f"{address}{path}"
        args = [CHROME, "--headless=new", "--disable-gpu", "--window-size=1500,1100", "--virtual-time-budget=10000", "--dump-dom", url]
        dom = subprocess.run(args, capture_output=True, text=True, timeout=60, check=True).stdout
        return json.loads(html.unescape(re.search(r'<pre id="measured">(.*?)</pre>', dom, flags=re.S).group(1)))

    return measure


def text(dom: str) -> str:
    """What a reader sees: the DOM without scripts and tags, its whitespace collapsed."""
    dom = re.sub(r"<(script|style)\b.*?</\1>", " ", dom, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", dom))).strip()


def section(dom: str, id_: str) -> str:
    """One of the page's sections, by its id."""
    return re.search(rf'<section[^>]*id="{id_}".*?</section>', dom, flags=re.S).group(0)


def headers(dom: str, table: str) -> list[str]:
    """The column headings of the table whose opening tag carries `table`."""
    head = re.search(rf"<table[^>]*{table}.*?</thead>", dom, flags=re.S).group(0)
    return [text(cell) for cell in re.findall(r"<th\b.*?</th>", head, flags=re.S)]


PAGES = {"index.html": "Overview", "leaderboard.html": "Leaderboard", "player/alejandrofp": None, "top8.html": "Top 8", "stories.html": "Stories"}


@pytest.mark.parametrize("page", PAGES)
def test_every_page_links_its_stylesheet_and_font_and_carries_the_header_and_footer(rendered, page):
    dom = rendered(page)

    assert 'href="site.css"' in dom
    assert "fonts.googleapis.com/css2?family=Inter" in dom
    assert "prototype" not in dom
    header = text(re.search(r"<header.*?</header>", dom, flags=re.S).group(0))
    assert header.startswith("ANZ Regional Championships Overview Leaderboard Top 8 Stories")
    current = re.findall(r'<a [^>]*aria-current="page"[^>]*>([^<]*)</a>', dom)
    assert current == ([PAGES[page]] if PAGES[page] else [])
    footer = re.search(r"<footer.*?</footer>", dom, flags=re.S).group(0)
    assert text(footer) == FOOTER
    assert 'href="mailto:alejandrofuentepinero@gmail.com"' in footer
    assert 'href="https://mtgeloproject.net/"' in footer
    assert 'href="https://www.7phgraph.com/"' in footer


def rows(dom: str, body: str) -> list[str]:
    """The text of each row of the table body with id `body`."""
    tbody = re.search(rf'<tbody id="{body}">.*?</tbody>', dom, flags=re.S).group(0)
    return [text(row) for row in re.findall(r"<tr\b.*?</tr>", tbody, flags=re.S)]


def test_the_overview_reads_its_four_tables_and_its_one_plot_to_the_pick(rendered):
    dom = rendered("index.html")
    seen = text(dom)

    assert re.findall(r"<h2>([^<]*)</h2>", dom) == [
        "RC history", "Win rate and Top 8 rate by Experience", "What it takes to make Top 8", "Top 8 chances by round", "Played every RC"]
    assert re.findall(r"<button[^>]*>([^<]*)</button>", dom) == ["All", "Pioneer", "Standard", "Modern"]
    assert "Global" not in seen
    assert "Cycle" not in seen.replace("RC Cycle", "")

    assert headers(dom, 'id="rc-history"') == ["RC Cycle", "City and year", "Format", "Winner", "Runner-up", "Field Size", "Field by Experience"]
    assert text(re.search(r'<p class="legend"[^>]*>.*?</p>', dom, flags=re.S).group(0)) == (
        "At their 1st RC At their 2nd-3rd RC At their 4th-7th RC At their 8th+ RC")
    history = rows(dom, "rcs")
    assert len(history) == len(RCS)
    assert history[0].startswith("1 Sydney 2022 Pioneer ")
    # Field Size: the number, its bar to scale with the largest RC's filling the column.
    biggest = max(rc["field_size"] for rc in RCS)
    assert re.search(rf'<span>{biggest}</span><i style="width: 100%;">', dom)
    # Each colour of a field's bar names itself under the pointer, from the bundle.
    last = COMMUNITY["field_by_experience"][-1]
    assert f'data-tip="At their 2nd-3rd RC: {last["players"][1]} Players ({last["shares"][1]:g}%)"' in dom

    # Each RC Cycle opens that RC's Top 8.
    assert re.findall(r'<td class="num"><a href="top8\.html#(\d+)">\1</a></td>', dom) == [str(rc["cycle"]) for rc in RCS]
    # What it takes, by final Swiss record across every RC, and the chances after each round before the last.
    assert headers(dom, 'id="top-8-records"') == ["Final record", "Made Top 8"]
    assert rows(dom, "records") == ["No losses 100%", "One loss 100%", "One loss and a draw 74%", "Two losses 1%"]
    assert headers(dom, 'id="top-8-chances"') == ["After round", "Unbeaten", "One loss"]
    chances = rows(dom, "chances")
    assert [row.split()[0] for row in chances] == ["1", "2", "3", "4", "5", "6", "7"]
    assert chances[0] == "1 8% 1%" and chances[-1] == "7 100% 64%"
    assert " of " not in " ".join(rows(dom, "records") + chances)

    # Win rate over Top 8 rate at each RC played, as one plot of two rows on one axis; the table it replaced is gone.
    assert 'id="experience-rates"' not in dom
    plot = text(re.search(r'<div id="by-experience".*?</section>', dom, flags=re.S).group(0))
    assert "Win rate (%)" in plot and "Top 8 rate (%)" in plot and plot.count("RCs played") == 1
    assert "10+" in plot

    assert headers(dom, 'id="every-rc"') == ["Player", "ANZ Rank", "Rating", "W-L-D", "Win rate", "Top 8s", "Best Finish"]
    every = rows(dom, "every-rc-rows")
    assert len(every) == 10
    assert every[0] == "Brennan Crawford 4 1828 70-34-4 67.3% 4 Winner"
    assert '<span class="whole">70-34-4</span>' in dom


def test_every_table_row_on_the_site_tints_under_the_pointer_from_one_rule_in_the_stylesheet():
    css = (SITE / "site.css").read_text()

    # Any table's body rows, bar the row that holds a card row's open rounds (its own rows tint).
    assert re.search(r"^:where\(tbody tr:not\(\.rounds\)\):hover > td \{ background: var\(--hover\); \}", css, flags=re.M)
    assert "tr.rc:hover > td" not in css
    for page in SITE.glob("*.html"):
        assert "<style" not in page.read_text(), page.name


def test_the_stylesheet_never_styles_a_bare_lines_class_since_plotly_wraps_every_chart_line_in_one():
    css = (SITE / "site.css").read_text()

    assert not re.search(r"(?<![\w-])\.lines(?![\w-])", css)


def drawn(paths: str) -> str:
    """How many of the paths `paths` selects show on screen, once the page has drawn any."""
    return f"""
  const paths = [...doc.querySelectorAll("{paths}")];
  return paths.length ? paths.filter((path) => path.getBoundingClientRect().width > 0).length : null;
"""


@pytest.mark.parametrize("width", [390, 1100, 1400])
def test_the_rating_chart_draws_the_players_line_and_the_three_reference_lines_at_every_width(measured, width):
    assert measured("player/alejandrofp", width, drawn("#against-field path.js-line")) == 4


def test_the_top_8_draws_its_connectors_above_1200px_and_drops_them_at_1200px_and_below(measured):
    # Six joins, each an elbow and an arrowhead.
    assert measured("top8.html", 1300, drawn("#bracket > svg path")) == 12
    assert measured("top8.html", 1200, drawn("#bracket > svg path")) == 0


# RC history as laid out: each row's Field Size and its bar's length.
RC_HISTORY = """
  const rows = [...doc.querySelectorAll("#rcs tr")];
  if (!rows.length) return null;
  return {
    bars: rows.map((row) => [Number(row.querySelector(".size span").textContent), row.querySelector(".size i").getBoundingClientRect().width]),
  };
"""


@pytest.mark.parametrize("width", [390, 1100, 1400])
def test_the_field_size_bars_scale_with_the_field_the_largest_rc_filling_the_column(measured, width):
    laid_out = measured("index.html", width, RC_HISTORY)
    biggest = max(rc["field_size"] for rc in RCS)
    longest = max(bar for _, bar in laid_out["bars"])

    assert sorted(size for size, _ in laid_out["bars"]) == sorted(rc["field_size"] for rc in RCS)
    # Every bar to scale: at 233 the largest, 188 is about 81% of its length and 132 about 57%.
    for size, bar in laid_out["bars"]:
        assert bar / longest == pytest.approx(size / biggest, abs=0.02), size
    if width == 1400:
        assert longest >= 60


# How far each of the Overview's tables runs past its box, sideways.
OVERFLOW = """
  const boxes = [...doc.querySelectorAll("main .scroll")];
  if (!doc.querySelectorAll("#every-rc-rows tr").length) return null;
  return Object.fromEntries(boxes.map((box) => [box.querySelector("table").id, box.scrollWidth - box.clientWidth]));
"""


@pytest.mark.parametrize("width", [1101, 1200, 1300, 1400])
def test_no_overview_table_scrolls_sideways_on_a_laptop_or_desktop_screen(measured, width):
    assert measured("index.html", width, OVERFLOW) == {"rc-history": 0, "top-8-records": 0, "top-8-chances": 0, "every-rc": 0}


# The top and bottom of the plot's sheet and of each table's box under RC history, once the plot has drawn its points.
UNDER_RC_HISTORY = """
  const points = doc.querySelectorAll("#by-experience .point").length;
  if (!doc.querySelectorAll("#every-rc-rows tr").length || !points) return null;
  const span = (box) => [box.getBoundingClientRect().top, box.getBoundingClientRect().bottom];
  const table = (id) => span(doc.getElementById(id).closest(".scroll"));
  return { points, plot: span(doc.getElementById("by-experience").parentElement), records: table("top-8-records"),
    chances: table("top-8-chances"), every: table("every-rc") };
"""


def test_the_plot_fills_the_height_of_the_two_tables_beside_it_and_played_every_rc_runs_below(measured):
    laid_out = measured("index.html", 1400, UNDER_RC_HISTORY)

    assert laid_out["points"] == 20  # ten RCs played, in each of the two rows
    assert laid_out["plot"][0] == laid_out["records"][0]
    assert laid_out["records"][1] < laid_out["chances"][0]
    assert laid_out["plot"][1] == pytest.approx(laid_out["chances"][1], abs=1)
    assert laid_out["every"][0] > laid_out["chances"][1]


# What the plot shows under the pointer, held over the fifth RC played in the Top 8 rate's row: the label's lines,
# and how many spike lines are drawn.
PLOT_HOVER = """
  const plot = doc.getElementById("by-experience");
  const point = plot.querySelectorAll(".point")[14];
  if (!point) return null;
  const label = doc.querySelector(".tip.rates:not([hidden])");
  if (label) return { label: [...label.children].map((part) => part.textContent), spikes: plot.querySelectorAll(".hoverlayer .spikeline").length,
    own: plot.querySelectorAll(".hoverlayer .hovertext, .hoverlayer .legend").length };
  point.scrollIntoView({ block: "center" });
  const at = point.getBoundingClientRect();
  const where = { clientX: at.left + at.width / 2, clientY: at.top + at.height / 2 + 30, bubbles: true, view: doc.defaultView };
  doc.elementFromPoint(where.clientX, where.clientY).dispatchEvent(new (doc.defaultView.MouseEvent)("mousemove", where));
  return null;
"""


def test_the_plot_reads_both_rates_of_an_rc_played_in_one_label_under_the_pointer(measured):
    fifth = COMMUNITY["top_8_rate_by_experience"][4]

    shown = measured("index.html", 1400, PLOT_HOVER)

    assert shown["label"] == ["5th RC", "Win rate", f"{fifth['win_rate']:g}%", "Top 8 rate", f"{fifth['rate']:g}%"]
    assert shown["spikes"] > 0
    assert shown["own"] == 0  # the plot draws no label of its own, with its line-and-dot swatches


def test_the_plot_and_the_tables_under_rc_history_stack_on_a_narrow_screen(measured):
    laid_out = measured("index.html", 1000, UNDER_RC_HISTORY)

    assert laid_out["plot"][1] < laid_out["records"][0] < laid_out["chances"][0] < laid_out["every"][0]
    assert laid_out["plot"][1] - laid_out["plot"][0] == pytest.approx(440, abs=4)


def test_the_leaderboard_shows_the_top_50_of_its_view(rendered):
    everyone, standard = rendered("leaderboard.html"), rendered("leaderboard.html#Standard")

    assert "You must have played at least 3 RCs to be ranked, and 3 in a Format to be ranked in it." in text(everyone)
    assert "Players are ranked in" not in text(everyone) + text(standard)
    assert re.findall(r'<div class="formats"[^>]*>(.*?)</div>', everyone, flags=re.S)[0].count("Global") == 0
    # The top row as the bundle holds it, its whole Ratings shown as they are.
    top = BUNDLE["Global"]["players"][0]
    first = text(re.search(r'<tbody id="rows">\s*<tr>.*?</tr>', everyone, flags=re.S).group(0))
    assert first.startswith(f"1 {top['name']} {top['rating']} {top['peak']} {top['record']} ")
    assert f'<span class="whole">{top["record"]}</span>' in everyone
    # The top 50 of every ranked Player, Last RC beside the change at the view's latest RC.
    assert len(rows(everyone, "rows")) == 50 < BUNDLE["Global"]["ranked"]
    assert headers(everyone, 'class="sortable')[-2:] == ["Last RC", f"Change at RC {BUNDLE['Global']['latest']}"]
    assert headers(standard, 'class="sortable')[-1] == f"Change at RC {BUNDLE['Standard']['latest']}"
    # Each row ends on its Last RC and its change, signed, or - for a Player who missed the latest RC.
    def said(change):
        return "-" if change is None else f"{'+' if change > 0 else '−' if change < 0 else ''}{abs(change)}"

    assert [row.split()[-2:] for row in rows(everyone, "rows")] == [
        [str(row["last_rc"]), said(row["change"])] for row in BUNDLE["Global"]["players"][:50]]


def test_find_your_place_shows_a_player_with_the_five_above_and_below_them_and_no_more(rendered):
    board = BUNDLE["Global"]["players"]
    at = next(n for n, row in enumerate(board) if row["slug"] == "mtgbentcard")
    dom = rendered("leaderboard.html#Global/mtgbentcard")

    shown = rows(dom, "rows")
    assert [row.split()[0] for row in shown] == [str(row["rank"]) for row in board[at - 5:at + 6]]
    assert re.findall(r'<tr class="found">.*?<a href="player/([^"]+)"', dom, flags=re.S) == ["mtgbentcard"]
    assert re.search(r'<a id="back" href="#">Back to the top 50</a>', dom)
    assert re.search(r'<a id="back"[^>]*hidden', rendered("leaderboard.html"))
    # The top of the board: no Players above, five below.
    assert len(rows(rendered(f"leaderboard.html#Global/{board[0]['slug']}"), "rows")) == 6


def test_the_player_card_heads_its_name_with_the_anz_rank_and_reads_its_tables_to_the_pick(rendered):
    dom = rendered("player/alejandrofp")
    seen = text(dom)

    card = json.loads((SITE / "data" / "players" / "alejandrofp.json").read_text())
    every = card["summary"]["Global"]

    assert text(re.search(r'<h1 id="name">.*?</h1>', dom, flags=re.S).group(0)) == f"Alejandro de la Fuente (#{every['rank']})"
    assert headers(dom, 'id="card-summary"')[-1] == "Typically finishes top"
    summary = re.search(r'<tbody id="summary">.*?</tbody>', dom, flags=re.S).group(0)
    rows = [text(row) for row in re.findall(r"<tr\b.*?</tr>", summary, flags=re.S)]
    assert [row.split()[0] for row in rows] == ["All", "Pioneer", "Standard", "Modern"]
    # The Typical Finish read from the top: finishing above 85.2% of the field is finishing in its top 14.8%.
    top = f"{100 - every['typical_finish_above']:.1f}".removesuffix(".0")
    assert rows[0].startswith(f"All {every['rank']} {every['rcs']} ")
    assert rows[0].endswith(f"{every['record']} {every['win_rate']['rate']:g}% {every['top_8s']} {every['best_finish']} {top}%")
    # Finals has no column: Best Finish already reads Winner or Runner-up for every Player with one.
    assert "Finals" not in headers(dom, 'id="card-summary"')
    assert headers(dom, 'id="rc-history"') == ["RC Cycle", "City and year", "Format", "Finish", "Deck", "W-L-D", "Win rate", "Rating"]
    history = re.search(r'<tbody id="rcs">.*?</tbody>', dom, flags=re.S).group(0)
    assert re.search(r"<td[^>]*>1500 → \d+</td>", history)  # the first RC starts at 1500
    assert re.findall(r'<td class="num"><a href="top8\.html#(\d+)">\1</a></td>', history) == [str(rc["cycle"]) for rc in card["rcs"]]
    assert "Win rate is" not in text(dom)
    assert f'<span class="whole">{every["record"]}</span>' in dom


def test_a_player_below_the_cutoff_reads_not_ranked(rendered):
    dom = rendered("player/nkt")

    assert text(re.search(r'<h1 id="name">.*?</h1>', dom, flags=re.S).group(0)) == "Logan Boyd (Not ranked)"


def test_compare_players_heads_each_match_table_against_its_player_with_the_record_or_never_met(rendered):
    # James Drake drew Christopher Tong intentionally in Round 8 of Cycle 10 and beat him in its Final, a Match Melee
    # lost whose score mtgeloproject recorded; he never met Logan Boyd.
    dom = rendered("player/jamesdrake#christong0203/nkt")
    compare = section(dom, "compare-panel")
    against = re.search(r'<div class="matches" id="against">.*', compare, flags=re.S).group(0)
    seen = text(against)

    assert [text(h) for h in re.findall(r"<h3\b.*?</h3>", against, flags=re.S)] == [
        "Against Christopher Tong 1-0-1", "Against Logan Boyd Never met"]
    assert headers(against, "") == ["RC Cycle", "Format", "Round", "James Drake's deck", "Christopher Tong's deck", "Result"]
    assert "10 Modern 8 Ruby Storm Esper Goryo's Vengeance ID (0-0-3)" in seen
    assert "10 Modern Final Ruby Storm Esper Goryo's Vengeance Won (2-0-0)" in seen
    assert "playoff" not in seen
    assert "Each row's W-L-D against each column" not in text(dom)  # no matrix
    assert headers(compare, 'id="compared-summary-table"')[0] == "Player"
    box = re.search(r'<input[^>]*id="compare"[^>]*>', compare).group(0)
    assert 'placeholder="Compare with a Player"' in box and 'aria-label="Compare with a Player"' in box
    assert re.search(r'<label class="icon" for="compare"><svg aria-hidden="true"', compare)


# Where the card's sheets and Compare sit, and how Compare is drawn, once the card and anyone compared have loaded.
CARD_LAYOUT = """
  const view = doc.defaultView, box = (s) => doc.querySelector(s).getBoundingClientRect();
  if (!doc.querySelectorAll("#rcs tr").length || !doc.querySelector("#against-field .js-line")) return null;
  if (view.location.hash && doc.getElementById("compared").hidden) return null;
  const main = doc.querySelector("main"), pad = view.getComputedStyle(main);
  const panel = view.getComputedStyle(doc.getElementById("compare-panel"));
  const look = (id) => { const s = view.getComputedStyle(doc.getElementById(id)); return [s.borderTopColor, s.boxShadow]; };
  return { page: main.clientWidth - parseFloat(pad.paddingLeft) - parseFloat(pad.paddingRight),
    widths: ["#summary-panel .scroll", "#compare-panel", ".rating-plot", "#history-panel .scroll"].map((s) => box(s).width),
    tops: ["#summary-panel", "#compare", ".rating-plot"].map((s) => box(s).top),
    boxed: panel.backgroundColor !== "rgba(0, 0, 0, 0)", compare: look("compare"), search: look("search"),
    spills: doc.documentElement.scrollWidth - doc.documentElement.clientWidth };
"""


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("comparing", ["", "#christong0203/nkt"])
def test_compare_sits_under_the_summary_in_a_box_once_a_player_is_compared_and_the_card_keeps_the_pages_width(measured, width, comparing):
    card = measured(f"player/jamesdrake{comparing}", width, CARD_LAYOUT)

    assert card["widths"] == [pytest.approx(card["page"], abs=1)] * 4
    assert card["tops"] == sorted(card["tops"])  # the summary, then the compare box, then the Rating plot
    assert card["boxed"] == bool(comparing)
    assert card["compare"] == card["search"]  # drawn as the header's search is
    assert card["spills"] == 0


def test_the_compare_results_close_on_a_click_elsewhere_and_on_escape(measured):
    opened, after_click, after_escape = measured("player/jamesdrake", 1440, """
      const view = doc.defaultView, input = doc.getElementById("compare"), list = doc.getElementById("compare-results");
      const search = () => { input.value = "chr"; input.dispatchEvent(new Event("input")); };
      if (!view.step) {
        if (!list.children.length) { search(); return null; }  // again until the search has its Players
        view.opened = list.children.length;
        doc.getElementById("name").click();
        view.step = 1;
      } else if (view.step === 1) {
        view.afterClick = list.children.length;
        search();
        view.step = 2;
      } else {
        if (!list.children.length) return null;
        doc.dispatchEvent(new view.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        return [view.opened, view.afterClick, list.children.length];
      }
      return null;
    """)
    assert opened > 0 and after_click == 0 and after_escape == 0


def test_with_three_players_compared_the_compare_search_goes_whole_its_icon_with_it(measured):
    chips, shown = measured("player/jamesdrake#christong0203/nkt/alejandrofp", 1440, """
      const chips = doc.querySelectorAll("#chips .chip").length;
      if (chips < 3) return null;
      return [chips, [...doc.querySelectorAll(".compare-search, .compare-search *")].filter((part) => part.getClientRects().length).length];
    """)
    assert (chips, shown) == (3, 0)


# How far the highest finish label starts below the top of the plot's drawing area, which cuts what is above it.
LABEL_HEADROOM = """
  const labels = [...doc.querySelectorAll("#against-field .textpoint text")];
  if (!labels.length) return null;
  return Math.min(...labels.map((label) => label.getBoundingClientRect().top)) - doc.querySelector("#against-field .nsewdrag").getBoundingClientRect().top;
"""


# assembledalphas held the field's highest Rating after Cycle 7, conradus the series' highest after Cycle 13.
@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("card", ["assembledalphas", "conradus", "conradus#assembledalphas"])
def test_a_finish_label_at_the_top_of_the_rating_chart_is_drawn_whole(measured, card, width):
    assert measured(f"player/{card}", width, LABEL_HEADROOM) >= 0


# The room left between the reference lines' labels, at the plot's right, and the plot's right edge.
LABEL_ROOM = """
  const labels = [...doc.querySelectorAll("#against-field .annotation-text")];
  if (labels.length < 3) return null;
  return doc.getElementById("against-field").getBoundingClientRect().right - Math.max(...labels.map((label) => label.getBoundingClientRect().right));
"""


@pytest.mark.parametrize("width", [390, 1100, 1440])
def test_the_rating_chart_fills_its_sheet_its_labels_ending_at_the_right_edge(measured, width):
    assert 0 <= measured("player/alejandrofp", width, LABEL_ROOM) <= 30


@pytest.mark.parametrize("page", ["index.html", "leaderboard.html", "top8.html", "stories.html", "player/jamesdrake#christong0203"])
def test_every_card_link_points_at_the_cards_own_address(rendered, page):
    dom = rendered(page)
    slugs = {player["slug"] for player in PLAYERS}

    linked = re.findall(r'href="player/([^"#]+)"', dom)
    assert linked and set(linked) <= slugs
    assert 'href="player.html' not in dom


def test_the_player_search_opens_a_card_at_its_own_address(measured):
    found = measured("index.html", 1500, """
      const input = doc.getElementById("search");
      if (!doc.defaultView.searched) {
        input.value = "Logan Boyd";
        input.dispatchEvent(new Event("input"));
        doc.defaultView.searched = true;
      }
      return doc.querySelector("#search-results a")?.getAttribute("href");
    """)
    assert found == "player/nkt"


@pytest.mark.parametrize("page", PAGES)
def test_every_page_has_one_header_search_named_find_a_player_with_an_icon_that_focuses_it(rendered, page):
    header = re.search(r"<header.*?</header>", rendered(page), flags=re.S).group(0)

    (box,) = re.findall(r"<input[^>]*>", header)
    assert 'id="search"' in box and 'placeholder="Find a Player"' in box and 'aria-label="Find a Player"' in box
    # The icon is a label for the box, so a click on it focuses the box; a screen reader never meets the drawing.
    assert re.search(r'<label class="icon" for="search"><svg aria-hidden="true"', header)


# How the header's search is drawn beside the selected page button, and how the Leaderboard's own search is.
SEARCH_LOOK = """
  const look = (el) => { const s = getComputedStyle(el); return [s.borderTopColor, s.boxShadow === "none" ? "thin" : "thick"]; };
  const input = doc.getElementById("search"), place = doc.getElementById("place");
  if (!place) return null;
  const header = doc.querySelector("header.site").getBoundingClientRect();
  return { search: look(input), place: look(place), selected: getComputedStyle(doc.querySelector('nav a[aria-current="page"]')).backgroundColor,
    gap: input.getBoundingClientRect().left - doc.querySelector("header.site nav").getBoundingClientRect().right,
    spills: doc.documentElement.scrollWidth - doc.documentElement.clientWidth, height: header.height };
"""


def test_the_header_search_is_outlined_in_the_selected_buttons_black_and_stands_apart_from_the_menu(measured):
    desktop, phone = measured("leaderboard.html", 1440, SEARCH_LOOK), measured("leaderboard.html", 390, SEARCH_LOOK)

    for look in (desktop, phone):
        assert look["search"] == [look["selected"], "thick"]
        assert look["place"][1] == "thin" and look["place"][0] != look["selected"]  # Find your place keeps its own look
        assert look["spills"] == 0
    assert desktop["gap"] > 24  # further from the menu than the buttons are from each other
    assert desktop["height"] < 70  # still one row


@pytest.mark.parametrize("width, rows", [(830, 2), (1280, 1)])
def test_the_header_takes_no_more_rows_for_its_wider_search_on_a_laptop_or_a_tablet(measured, width, rows):
    """Its name, menu and search fit one row from 1240px and two (the name, then the menu and search) from 821px."""
    height = measured("index.html", width, 'return doc.fonts.status === "loaded" ? doc.querySelector("header.site").offsetHeight : null;')
    assert height < 20 + 52 * rows


def test_taking_out_the_last_compared_player_stays_in_the_page_and_back_brings_them_back(measured):
    """The window keeps what is set on it only while the page stays loaded, so a reload never returns."""
    steps = measured("player/jamesdrake#christong0203", 1500, """
      const view = doc.defaultView, chips = doc.querySelectorAll("#chips .chip").length;
      const at = () => view.location.pathname + view.location.hash;
      if (!view.steps) {
        if (!chips) return null;
        view.steps = [at()];
        doc.querySelector("#chips .chip a").click();
      } else if (view.steps.length === 1) {
        if (chips) return null;
        view.steps.push(at());
        view.history.back();
      } else {
        return chips ? [...view.steps, at()] : null;
      }
      return null;
    """)
    assert steps == ["/player/jamesdrake#christong0203", "/player/jamesdrake", "/player/jamesdrake#christong0203"]


@pytest.mark.parametrize("old", ["player.html#nkt", "player.html#jamesdrake/christong0203/nkt"])
def test_a_link_from_before_cards_had_their_own_address_opens_the_card_there(measured, old):
    slug, *others = old.split("#")[1].split("/")
    opened = measured(old, 1500, """
      const name = doc.getElementById("name")?.textContent;
      if (!name || doc.querySelectorAll("#chips .chip").length !== %d) return null;
      const loaded = new URL(doc.defaultView.performance.getEntriesByType("navigation")[0].name);
      return [doc.defaultView.location.pathname + doc.defaultView.location.hash, name, loaded.pathname];
    """ % len(others))
    names = {player["slug"]: player["name"] for player in PLAYERS}
    assert opened[0] == f"/player/{slug}" + (f"#{'/'.join(others)}" if others else "")
    assert opened[1].startswith(names[slug])
    # Moved in place, so the card is one page served and one visit counted, not two.
    assert opened[2] == "/player.html"


def test_every_story_tile_names_its_episode_and_points_at_a_video_a_cover_and_the_cards_of_its_players(rendered):
    dom = rendered("stories.html")
    tiles = re.findall(r"<li>\s*<button[^>]*class=\"story\".*?</li>", dom, flags=re.S)
    names = {player["slug"]: player["name"] for player in PLAYERS}

    assert [text(tile) for tile in tiles] == ["Episode 1 The Line Joel McAndrew", "Episode 2 Round One", "Episode 3 Every Match a Thread"]
    for tile in tiles:
        assert (SITE / re.search(r'data-video="([^"]+)"', tile).group(1)).is_file()
        assert (SITE / re.search(r'<img [^>]*src="([^"]+)"', tile).group(1)).is_file()
        who = re.search(r'<p class="who">.*?</p>', tile, flags=re.S)
        if who:  # Players under a tile are optional
            links = re.findall(r'<a href="player/([^"]+)">([^<]+)</a>', who.group(0))
            assert links and all(names.get(slug) == name for slug, name in links)


@pytest.mark.parametrize("page", sorted(path.name for path in SITE.glob("*.html")))
def test_every_page_carries_the_site_icon_and_every_icon_it_names_is_there(page):
    source = (SITE / page).read_text()
    icons = re.findall(r'<link rel="(?:icon|apple-touch-icon)" href="([^"]+)"', source)

    assert icons == ["favicon.ico", "favicon.svg", "apple-touch-icon.png"]
    assert all((SITE / icon).is_file() for icon in icons)


def test_every_rc_has_its_top_8_as_a_bracket():
    assert [rc["cycle"] for rc in TOP_8] == [rc["cycle"] for rc in RCS]


def bracket_sides(dom: str) -> list[str]:
    """The text of each side of the bracket, round by round, top to bottom."""
    return [text(side) for side in re.findall(r'<div class="side[^"]*">.*?<div class="games">[^<]*</div>', dom, flags=re.S)]


def test_the_top_8_opens_on_the_latest_rc_and_draws_its_bracket_from_the_bundle(rendered):
    dom = rendered("top8.html")
    rc = TOP_8[-1]

    assert text(re.search(r'<h1 id="rc-name">.*?</h1>', dom, flags=re.S).group(0)) == f"RC Cycle {rc['cycle']}: {rc['city']} {rc['date'][:4]}"
    facts = re.search(r'<p class="rc-facts" id="rc-facts">.*?</p>', dom, flags=re.S).group(0)
    assert text(facts) == f"{rc['format']} · {rc['field_size']} Players · Full standings on Melee"
    assert f'href="{rc["standings"]}"' in facts
    cycles = re.search(r'<div class="formats" id="cycles">.*?</div>', dom, flags=re.S).group(0)
    assert re.findall(r">(\d+)</a>", cycles) == [str(r["cycle"]) for r in TOP_8]
    assert re.findall(r'aria-current="true"[^>]*>(\d+)<', cycles) == [str(rc["cycle"])]
    assert re.findall(r"<h3>([^<]*)</h3>", dom) == ["Quarterfinals", "Semifinals", "Final"]
    # Each side: the Player and their Rating, their deck, their record and the games they won, all after that Match.
    sides = [side for round_ in rc["rounds"] for match in round_ for side in match]
    assert bracket_sides(dom) == [f"{s['name']} ({s['rating']}) {s['deck']} {s['record']} {s['games']}" for s in sides]
    assert dom.count('<div class="side won">') == 7
    # The trophy once, beside the Winner in the Final.
    assert dom.count('class="trophy"') == 1
    final = re.search(r'<h3>Final</h3>.*', dom, flags=re.S).group(0)
    assert re.search(r'<div class="side won"><div class="body"><div class="who"><span class="trophy"', final)
    # A line and its arrowhead into each slot of the Semifinals and the Final.
    lines = re.search(r'<svg class="bracket-lines">.*?</svg>', dom, flags=re.S).group(0)
    assert len(re.findall(r'<path d="M', lines)) == 6 and lines.count('<path class="head"') == 6
    assert re.search(r'<p class="note" id="reconstructed-note" hidden="">', dom)


def test_a_top_8_melee_lost_reads_the_game_scores_mtgeloproject_recorded(rendered):
    dom = rendered("top8.html#3")
    rc = next(rc for rc in TOP_8 if rc["cycle"] == 3)

    assert text(re.search(r'<h1 id="rc-name">.*?</h1>', dom, flags=re.S).group(0)) == "RC Cycle 3: Sydney 2023"
    games = [side["games"] for round_ in rc["rounds"] for match in round_ for side in match]
    assert None not in games
    assert [side.rsplit(" ", 1)[1] for side in bracket_sides(dom)] == [str(n) for n in games]
    assert re.search(r'<p class="note" id="reconstructed-note" hidden="">', dom)
