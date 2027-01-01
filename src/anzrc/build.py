"""The build: the raw folder, the RC list and the curation file in, the site's data bundle out."""

import json
import math
import shutil
import statistics
from pathlib import Path

from anzrc import identity, mtgelo, ratings, rcs
from anzrc.melee import round_ids

BUNDLE = Path("site/data")
CURATION = Path("data/curation.toml")


def _rows(folder: Path, kind: str, round_id: str) -> list[dict]:
    return json.loads((folder / f"{kind}-{round_id}.json").read_text())["data"]


def _username(entry: dict) -> str:
    return entry["Team"]["Players"][0]["Username"]


def _finish(rank: int | None) -> str | None:
    """Rank in the final standings. Melee's order inside the Top 4 and the Top 8 is arbitrary, so those read as tiers."""
    if rank is None:
        return None
    if rank <= 8:
        return {1: "Winner", 2: "Runner-up", 3: "Top 4", 4: "Top 4"}.get(rank, "Top 8")
    suffix = "th" if rank % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(rank % 10, "th")
    return f"{rank}{suffix}"


def _finish_share(rank: int | None, field_size: int) -> float | None:
    """A Finish as a share of the Field Size, the Top 4 and Top 8 tiers counted at their midpoints 3.5 and 6.5."""
    if rank is None:
        return None
    return round(100 * _place(_finish(rank)) / field_size, 1)


def _place(finish: str) -> float:
    """A Finish as a place: the Top 8 tiers at 1, 2 and their midpoints 3.5 and 6.5, else its rank."""
    return {"Winner": 1, "Runner-up": 2, "Top 4": 3.5, "Top 8": 6.5}.get(finish) or int(finish[:-2])


def _whole(rating: float) -> int:
    """A Rating as the site shows it: rounded once from its exact value, so no shown Rating is off by a point."""
    return math.floor(rating + 0.5)


# W-L-D counts every draw, Intentional Draws included, and a Bye as a win (the owner's ruling, 2026-11-22); any other
# Match not played is in no record.
RECORD = {"Win": 0, "Loss": 1, "Draw": 2, "Intentional Draw": 2, "Bye": 0}
# Only a played Match moves a Rating: Intentional Draws and anything not played move nothing.
SCORE = {"Win": 1, "Loss": 0, "Draw": 0.5}


# A 0-0-3 is an Intentional Draw where Players still in the hunt for the Top 8 agree to one: the last two Swiss rounds
# at these tables. Anywhere else it is a played draw. mtgeloproject draws the line the same way (the owner's ruling).
LATE_ROUNDS, TOP_TABLES = 2, 8


def _sides(match: dict, where: str, late_round: bool, curated_draw: bool) -> list[tuple[dict, str, str | None]]:
    """Each side of a Match with its result and its game score (wins-losses-draws), as that Player sees it.

    Not played: a single side (a bye of either kind, the late-entry forfeit, "not reported"). A Match Melee left
    unconfirmed counts by its game score like any other (the owner's ruling: Cycle 13's 0-0-1 is a played draw), but a
    Match with no games recorded at all has no result to count and stops the build for a ruling. A 0-0-3 is an
    Intentional Draw at a top table in a late round, or where the curation names it; anywhere else a played draw.
    """
    sides = match["Competitors"]
    if match.get("Reconstructed"):  # winner first, and no game score
        return [(sides[0], "Win", None), (sides[1], "Loss", None)]
    if len(sides) == 1:
        if match["ByeReason"] is not None:
            result = "Bye"
        elif match["LossReason"] is not None:
            result = "Forfeit"
        else:
            result = "Not reported"
        return [(sides[0], result, None)]
    wins = [side["GameWins"] or 0 for side in sides]  # a loser's null game count reads as 0
    draws = match["GameDraws"] or 0
    if not any(wins) and not draws:
        raise ValueError(f"{where}: a Match with no games recorded needs a ruling in the curation file")
    agreed = curated_draw or (late_round and match["TableNumber"] <= TOP_TABLES)
    played = []
    for me, mine, theirs in ((sides[0], wins[0], wins[1]), (sides[1], wins[1], wins[0])):
        if mine == theirs:
            result = "Intentional Draw" if mine == 0 and draws == 3 and agreed else "Draw"
        else:
            result = "Win" if mine > theirs else "Loss"
        played.append((me, result, f"{mine}-{theirs}-{draws}"))
    return played


PLAYOFF_ROUNDS = ["Quarterfinal", "Semifinal", "Final"]
TIERS = ["Winner", "Runner-up", "Top 4", "Top 8"]  # the Top 8's Finishes, best first
TOP_8 = set(TIERS)


# Seeding from the end-of-Swiss standings, 1 v 8 and so on, the winners meeting in this order. Every complete bracket follows it.
QUARTERFINALS = [(1, 8), (4, 5), (2, 7), (3, 6)]


def _rebuild_playoffs(rc: dict, swiss_standings: list[dict]) -> None:
    """Fill the playoff rounds Melee holds no Matches for, a lost final or a whole lost bracket.

    The bracket is seeded from the end-of-Swiss standings, and each Match's winner is the Player whose final rank
    shows them going on: the Top 4 out of a quarterfinal, the Top 2 out of a semifinal, the Title out of the final.
    So a rebuilt final is always the rank 1 Player beating the rank 2 Player.
    """
    playoffs = [round_ for round_ in rc["rounds"] if round_["name"] in PLAYOFF_ROUNDS]
    if all(round_["matches"] for round_ in playoffs):
        return
    final_rows = {_username(row): row for row in rc["standings"]}
    seeds = {row["Rank"]: final_rows[_username(row)] for row in swiss_standings if row["Rank"] <= 8}
    pairs = [(seeds[a], seeds[b]) for a, b in QUARTERFINALS]
    for round_, going_on in zip(playoffs, (4, 2, 1), strict=True):
        matches = []
        for a, b in pairs:
            if (a["Rank"] <= going_on) == (b["Rank"] <= going_on):
                raise ValueError(f"Cycle {rc['cycle']}: the final standings do not fit a seeded bracket at {_username(a)} v {_username(b)}")
            matches.append({"Competitors": [a, b] if a["Rank"] <= going_on else [b, a], "Reconstructed": True})
        if not round_["matches"]:
            round_["matches"] = matches
        winners = [match["Competitors"][0] for match in matches]
        pairs = list(zip(winners[::2], winners[1::2]))


def _rebuilt_games(loaded: list[dict], oracle: Path | None) -> dict[tuple[int, str, str, str], str]:
    """The game scores of the playoff Matches Melee lost, from mtgeloproject's record of them (the owner's ruling,
    2026-12-01), as (Cycle, round, username, opponent's username) -> the Player's own W-L-D.

    A person there is known as a Melee account by a decided Swiss row: the side of the Match at that round and table
    whose game wins are the person's own. A Match mtgeloproject has not recorded keeps no score.
    """
    rebuilt = {rc["melee_id"]: rc for rc in loaded if any(m.get("Reconstructed") for r in rc["rounds"] for m in r["matches"])}
    if oracle is None or not rebuilt:
        return {}
    cycle_of = {code: rebuilt[melee_id]["cycle"] for code, melee_id in json.loads((oracle / "events.json").read_text()).items() if melee_id in rebuilt}
    tables = {(rc["cycle"], r["name"], m.get("TableNumber")): m["Competitors"] for rc in rebuilt.values() for r in rc["rounds"] for m in r["matches"]}
    account, playoff_rows = {}, []
    for path in oracle.glob("*.json"):
        if path.name == "events.json":
            continue
        for code, rows in json.loads(path.read_text()).items():
            for row in rows if code in cycle_of else []:
                result, *score = row["result"].split()
                if result not in ("Won", "Lost"):
                    continue
                own, other = score[0].split("-")
                if row["round"] in ("Q", "S", "F"):
                    playoff_rows.append((cycle_of[code], path.stem, row, f"{own}-{other}-0"))
                    continue
                sides = tables.get((cycle_of[code], f"Round {row['round']}", row["table"]), [])
                mine = [side for side in sides if (side["GameWins"] or 0) == int(own)]
                if len(sides) == 2 and len(mine) == 1:
                    account[cycle_of[code], path.stem] = _username(mine[0])
    games = {}
    for cycle, person, row, score in playoff_rows:
        me, them = account.get((cycle, person)), account.get((cycle, row["opp_data"]["id"]))
        if me and them:
            games[cycle, PLAYOFF_ROUNDS["QSF".index(row["round"])], me, them] = score
    return games


def _load(raw: Path, rc_list: Path) -> list[dict]:
    """Every RC with its rounds, Matches and final standings, as Melee shapes."""
    loaded = []
    for rc in rcs.load(rc_list):
        folder = Path(raw) / str(rc["melee_id"])
        ids = round_ids((folder / "event.html").read_text())
        # Swiss and playoff rounds are told apart by the standings' matching method; round names vary between events.
        playoff = [_rows(folder, "standings", r)[0]["MatchingMethodDescription"] == "Playoffs/Top Cut" for r in ids]
        names = [f"Round {n}" for n in range(1, playoff.count(False) + 1)] + PLAYOFF_ROUNDS[len(PLAYOFF_ROUNDS) - playoff.count(True):]
        rounds = [{"name": name, "matches": _rows(folder, "matches", r)} for name, r in zip(names, ids, strict=True)]
        swiss_standings = _rows(folder, "standings", ids[playoff.count(False) - 1])
        seeds = [_username(row) for row in sorted(swiss_standings, key=lambda row: row["Rank"]) if row["Rank"] <= 8]
        loaded.append(rc | {"rounds": rounds, "standings": _rows(folder, "standings", ids[-1]), "seeds": seeds})
        _rebuild_playoffs(loaded[-1], swiss_standings)
    return loaded


def _accounts(loaded: list[dict]) -> dict[str, dict]:
    """Every Melee account in any RC's standings or Matches, with the Cycles it played in order."""
    accounts = {}
    for rc in loaded:
        entries = rc["standings"] + [side for round_ in rc["rounds"] for match in round_["matches"] for side in match["Competitors"]]
        for entry in entries:
            player = entry["Team"]["Players"][0]
            account = accounts.setdefault(player["Username"], {"display_name": player["DisplayName"], "cycles": []})
            if rc["cycle"] not in account["cycles"]:
                account["cycles"].append(rc["cycle"])
    return accounts


def replayed(raw: Path, rc_list: Path, curation: Path, oracle: Path | None = None) -> tuple[list[dict], dict[str, dict], list[dict]]:
    """The RC table, every Player's card, and each RC's rated Matches round by round, as the Ratings replay them."""
    loaded = _load(raw, rc_list)
    rebuilt_games = _rebuilt_games(loaded, oracle)
    curated = identity.load_curation(curation)
    players = identity.players(_accounts(loaded), curated)
    # 0-0-3s the curation calls Intentional Draws outside the late top tables, each to be found among the Matches.
    agreed = {(draw["cycle"], f"Round {draw['round']}", draw["table"]) for draw in curated["intentional_draws"]}
    found = set()
    rc_rows, cards, history = [], {}, []
    # Global from every Match, and each Format from its own Matches only.
    views: dict[str, dict[str, float]] = {"Global": {}}
    after_rc: dict[str, dict[str, list[dict]]] = {}  # each view's Ratings after every RC a Player was in

    def card(entry: dict) -> dict:
        player = players[_username(entry)]
        return cards.setdefault(player["slug"], player | {"rcs": [], "matches": []})

    for rc in loaded:
        standings = rc["standings"]
        winner, runner_up = (
            {key: players[_username(row)][key] for key in ("slug", "name")} for row in sorted(standings, key=lambda row: row["Rank"])[:2]
        )
        rc_rows.append(
            {
                "cycle": rc["cycle"],
                "date": rc["start_date"],
                "city": rc["city"] or None,
                "format": rc["format"],
                "field_size": len(standings),
                "winner": winner,
                "runner_up": runner_up,
            }
        )
        # Every Player of the RC: the final standings, and anyone missing from them who kept their Matches.
        rc_players = {_username(row): {"entry": row, "rank": row["Rank"], "decklists": row["Decklists"]} for row in standings}
        records = {}
        format_view = ratings.rated_by(rc["format"])
        # The views this RC shows, Global and its Format, each read from the Ratings that Format shows.
        view_sources = (("Global", "Global"), (rc["format"], format_view))
        at_start = {source: dict(views.get(source, {})) for _, source in view_sources}
        history.append({"cycle": rc["cycle"], "format": rc["format"], "rounds": [], "seeds": [players[u]["slug"] for u in rc["seeds"]]})
        swiss = [round_["name"] for round_ in rc["rounds"] if round_["name"].startswith("Round")]
        for round_ in rc["rounds"]:
            rated = []
            history[-1]["rounds"].append(rated)
            for match in round_["matches"]:
                sides = match["Competitors"]
                where = (rc["cycle"], round_["name"], match.get("TableNumber"))
                late_round = round_["name"] in swiss[-LATE_ROUNDS:]
                for me, result, games in _sides(match, "Cycle {} {} table {}".format(*where), late_round, where in agreed):
                    if result == "Intentional Draw" and where in agreed:
                        found.add(where)
                    rc_players.setdefault(_username(me), {"entry": me, "rank": None, "decklists": me["Decklists"]})
                    them = next((side for side in sides if side is not me), None)
                    opponent = card(them) if them else None
                    if match.get("Reconstructed"):
                        games = rebuilt_games.get((rc["cycle"], round_["name"], _username(me), _username(them)))
                    # The opponent's Ratings as the round started, in Global and in the RC's Format as its card shows them.
                    opponent_rating = opponent and {
                        view: _whole(views.get(source, {}).get(opponent["slug"], ratings.START)) for view, source in view_sources
                    }
                    # A Player plays once a round and Ratings move at its end, so this is what the Match moves, and
                    # the Player's Rating after it. The change shown is the difference of the two whole Ratings, so a
                    # card always adds up (the owner's ruling); the two sides of a Match can then differ by a point.
                    change, rating_after = None, None
                    if result in SCORE:
                        before = {view: views.get(source, {}).get(card(me)["slug"], ratings.START) for view, source in view_sources}
                        moved = {
                            view: ratings.move(before[view], views.get(source, {}).get(opponent["slug"], ratings.START), SCORE[result])
                            for view, source in view_sources
                        }
                        rating_after = {view: _whole(before[view] + moved[view]) for view in moved}
                        change = {view: rating_after[view] - _whole(before[view]) for view in moved}
                    card(me)["matches"].append(
                        {
                            "cycle": rc["cycle"],
                            "round": round_["name"],
                            "playoff": round_["name"] in PLAYOFF_ROUNDS,
                            "opponent": opponent and {"slug": opponent["slug"], "name": opponent["name"]},
                            "result": result,
                            "games": games,
                            # Rebuilt from the standings with no record of its games anywhere.
                            "reconstructed": match.get("Reconstructed", False) and games is None,
                            "opponent_rating": opponent_rating,
                            "change": change,
                            "rating_after": rating_after,
                        }
                    )
                    if result in RECORD:
                        records.setdefault(_username(me), [0, 0, 0])[RECORD[result]] += 1
                    if result in SCORE and me is sides[0]:
                        rated.append((players[_username(me)]["slug"], opponent["slug"], SCORE[result]))
            for view in ("Global", rc["format"]):
                ratings.play_round(views.setdefault(view, {}), rated)
        history[-1]["players"] = list(dict.fromkeys(players[username]["slug"] for username in rc_players))
        # The field's Global Ratings after the RC: its typical Player, the Rating a tenth of it reached, and its highest.
        field_ratings = [views["Global"].get(slug, ratings.START) for slug in history[-1]["players"]]
        rc_rows[-1]["field_rating"] = {
            "median": _whole(statistics.median(field_ratings)),
            "top_10": _whole(statistics.quantiles(field_ratings, n=10, method="inclusive")[-1]),
            "highest": _whole(max(field_ratings)),
        }
        for view in ("Global", rc["format"]):
            for slug in history[-1]["players"]:
                rating = views[view].get(slug, ratings.START)
                after_rc.setdefault(view, {}).setdefault(slug, []).append({"cycle": rc["cycle"], "rating": rating})
        for username, rc_player in rc_players.items():
            deck = rc_player["decklists"][0] if rc_player["decklists"] else None
            slug = card(rc_player["entry"])["slug"]
            wins, losses, _ = records.get(username, [0, 0, 0])
            card(rc_player["entry"])["rcs"].append(
                {
                    "cycle": rc["cycle"],
                    "date": rc["start_date"],
                    "format": rc["format"],
                    "finish": _finish(rc_player["rank"]),
                    "top_8": _finish(rc_player["rank"]) in TOP_8,
                    "field_size": len(standings),
                    "finish_share": _finish_share(rc_player["rank"], len(standings)),
                    "record": "-".join(map(str, records.get(username, [0, 0, 0]))),
                    "win_rate": _win_rate(wins, losses),
                    "rating_start": {view: _whole(at_start[source].get(slug, ratings.START)) for view, source in view_sources},
                    "rating_end": {view: _whole(views[source].get(slug, ratings.START)) for view, source in view_sources},
                    "deck": deck and deck["DecklistName"],
                    "decklist": deck and f"https://melee.gg/Decklist/View/{deck['DecklistId']}",
                }
            )

    if agreed - found:
        named = ", ".join("Cycle {} {} table {}".format(*draw) for draw in sorted(agreed - found))
        raise ValueError(f"The curation's intentional draws name no 0-0-3: {named}")
    exact = {}  # every Player's exact Rating in each view, which ranks them
    for player in cards.values():
        def view_rating(view):
            points = after_rc[view][player["slug"]]
            return {
                "rating": _whole(points[-1]["rating"]),
                "peak": _whole(max(point["rating"] for point in points)),
                "after_rc": [point | {"rating": _whole(point["rating"])} for point in points],
            }

        player["ratings"] = {"Global": view_rating("Global")}
        exact[player["slug"], "Global"] = after_rc["Global"][player["slug"]][-1]["rating"]
        for format_ in dict.fromkeys(rc["format"] for rc in player["rcs"]):
            player["ratings"][format_] = view_rating(ratings.rated_by(format_)) | {"rated_by": ratings.rated_by(format_)}
            exact[player["slug"], format_] = after_rc[ratings.rated_by(format_)][player["slug"]][-1]["rating"]
        player["summary"] = {view: _summary(player, view) for view in player["ratings"]}
        player["head_to_head"] = _head_to_head(player)
    _rank(cards, exact)
    return rc_rows, cards, history


def _win_rate(wins: int, losses: int) -> dict:
    """Wins over wins plus losses, a Bye counted as a win, with that count as the sample: draws are in neither."""
    return {"rate": round(100 * wins / (wins + losses), 1) if wins + losses else None, "matches": wins + losses}


def _summary(player: dict, view: str) -> dict:
    """A Player's results in one view: Global, or one Format's RCs and Matches only."""
    rcs_ = [rc for rc in player["rcs"] if view in ("Global", rc["format"])]
    cycles = {rc["cycle"] for rc in rcs_}
    record = [0, 0, 0]
    for match in player["matches"]:
        if match["cycle"] in cycles and match["result"] in RECORD:
            record[RECORD[match["result"]]] += 1
    wins, losses = record[0], record[1]
    finished = [rc for rc in rcs_ if rc["finish"] is not None]
    # Best Finish: the lowest place, so the Top 8 tiers in order come first (the owner's ruling).
    best = min(finished, key=lambda rc: _place(rc["finish"]), default=None)
    # Typical Finish from exact shares, rounded once.
    shares = [100 * _place(rc["finish"]) / rc["field_size"] for rc in finished]
    return {
        "record": "-".join(map(str, record)),
        "win_rate": _win_rate(wins, losses),
        "rcs": len(rcs_),
        "top_8s": sum(rc["finish"] in TOP_8 for rc in rcs_),
        "finals": sum(rc["finish"] in TIERS[:2] for rc in rcs_),
        "best_finish": best and best["finish"],
        # Typical Finish read as the share of the field it finishes above.
        "typical_finish_above": round(100 - statistics.median(shares), 1) if finished else None,
    }


def _head_to_head(player: dict) -> dict[str, str]:
    """The Player's W-L-D against every opponent they met, across every Format. A Bye has no opponent."""
    records: dict[str, list[int]] = {}
    for match in player["matches"]:
        if match["result"] in RECORD and match["opponent"]:
            records.setdefault(match["opponent"]["slug"], [0, 0, 0])[RECORD[match["result"]]] += 1
    return {slug: "-".join(map(str, record)) for slug, record in records.items()}


def _rank(cards: dict[str, dict], exact: dict[tuple[str, str], float]) -> None:
    """Each Player's rank in every view they are eligible in (the cutoff's RCs or more), else none, by exact Rating."""
    for view in {view for player in cards.values() for view in player["summary"]}:
        in_view = [player for player in cards.values() if view in player["summary"]]
        eligible = [exact[player["slug"], view] for player in in_view if player["summary"][view]["rcs"] >= ratings.CUTOFF]
        for player in in_view:
            summary = player["summary"][view]
            mine = exact[player["slug"], view]
            summary["rank"] = 1 + sum(other > mine for other in eligible) if summary["rcs"] >= ratings.CUTOFF else None


def build(raw: Path, rc_list: Path, curation: Path, out: Path, oracle: Path | None = None) -> None:
    rc_rows, cards, history = replayed(raw, rc_list, curation, oracle)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "rcs.json").write_text(json.dumps(rc_rows, indent=1) + "\n")
    shutil.rmtree(out / "players", ignore_errors=True)
    (out / "players").mkdir()
    for player in cards.values():
        (out / "players" / f"{player['slug']}.json").write_text(json.dumps(player, indent=1) + "\n")
    index = [{key: player[key] for key in ("slug", "name", "usernames")} for player in cards.values()]
    (out / "players.json").write_text(json.dumps(index, indent=1) + "\n")
    (out / "community.json").write_text(json.dumps(_community(rc_rows, cards), indent=1) + "\n")
    (out / "leaderboard.json").write_text(json.dumps(_leaderboard(cards), indent=1) + "\n")
    melee_ids = {rc["cycle"]: rc["melee_id"] for rc in rcs.load(rc_list)}
    (out / "top8.json").write_text(json.dumps(_top_8(rc_rows, cards, history, melee_ids), indent=1) + "\n")


def _top_8(rc_rows: list[dict], cards: dict[str, dict], history: list[dict], melee_ids: dict[int, int]) -> list[dict]:
    """Each RC's Top 8 as a bracket, for its page: an RC with a full bracket (4, 2 and 1 playoff Matches) only.

    The Quarterfinals follow the end-of-Swiss seeding (1 v 8, 4 v 5, 2 v 7, 3 v 6, the higher seed on top), and each
    later Match puts the Player from the Match above it on top, so a line from each Match runs into the slot its winner
    took. Each side carries the Player's record and Global Rating once that Match was over. A full bracket that does
    not follow the seeding stops the build, since its lines would join the wrong Matches.
    """
    brackets = []
    for rc, replay in zip(rc_rows, history, strict=True):
        cycle = rc["cycle"]
        played = {(slug, m["round"]): m for slug, card in cards.items() for m in card["matches"] if m["cycle"] == cycle and m["playoff"]}
        counts = [sum(1 for (_, name), m in played.items() if name == round_ and m["result"] == "Win") for round_ in PLAYOFF_ROUNDS]
        if counts != [4, 2, 1] or len(replay["seeds"]) < 8:
            continue
        seeds = replay["seeds"]

        def side(slug: str, round_: str) -> dict:
            card = cards[slug]
            record = [0, 0, 0]
            done = PLAYOFF_ROUNDS[: PLAYOFF_ROUNDS.index(round_) + 1]
            for m in card["matches"]:
                if m["cycle"] == cycle and m["result"] in RECORD and (not m["playoff"] or m["round"] in done):
                    record[RECORD[m["result"]]] += 1
            entry = next(entry for entry in card["rcs"] if entry["cycle"] == cycle)
            match = played[slug, round_]
            return {
                "slug": slug, "name": card["name"], "deck": entry["deck"], "decklist": entry["decklist"],
                "rating": match["rating_after"]["Global"], "record": "-".join(map(str, record)),
                "games": int(match["games"].split("-")[0]) if match["games"] else None, "won": match["result"] == "Win",
            }

        rounds, pairs = [], [(seeds[a - 1], seeds[b - 1]) for a, b in QUARTERFINALS]
        for round_ in PLAYOFF_ROUNDS:
            for top, bottom in pairs:
                if (top, round_) not in played or (played[top, round_]["opponent"] or {}).get("slug") != bottom:
                    raise ValueError(f"Cycle {cycle}: the {round_} does not follow the end-of-Swiss seeding at {top} v {bottom}")
            rounds.append([[side(top, round_), side(bottom, round_)] for top, bottom in pairs])
            winners = [top if played[top, round_]["result"] == "Win" else bottom for top, bottom in pairs]
            pairs = list(zip(winners[::2], winners[1::2]))
        brackets.append({key: rc[key] for key in ("cycle", "city", "date", "format", "field_size")}
                        | {"standings": f"https://melee.gg/Tournament/View/{melee_ids[cycle]}#standings", "rounds": rounds})
    return brackets


def _leaderboard(cards: dict[str, dict]) -> dict[str, dict]:
    """In Global and each shipped Format anyone played: every ranked Player by Rating, ties in name order, with their
    Rating change at the view's latest RC (none for a Player who missed it). The page shows the top 50, and the rest
    only around a Player looked up, so every row ships."""
    played = {view for player in cards.values() for view in player["summary"]}
    boards = {}
    for view in ["Global", *sorted(ratings.FORMAT_RATINGS & played)]:
        def in_view(rc: dict) -> bool:
            return view in ("Global", rc["format"])

        latest = max(rc["cycle"] for player in cards.values() for rc in player["rcs"] if in_view(rc))
        ranked = [player for player in cards.values() if player["summary"].get(view, {}).get("rank")]
        ranked.sort(key=lambda player: (player["summary"][view]["rank"], player["name"]))
        boards[view] = {"ranked": len(ranked), "latest": latest, "players": []}
        for player in ranked:
            summary, rating = player["summary"][view], player["ratings"][view]
            there = next((rc for rc in player["rcs"] if rc["cycle"] == latest), None)
            boards[view]["players"].append(
                {"rank": summary["rank"], "slug": player["slug"], "name": player["name"], "rating": rating["rating"], "peak": rating["peak"]}
                | {key: summary[key] for key in ("record", "win_rate", "rcs", "top_8s", "finals", "best_finish")}
                | {"last_rc": max(rc["cycle"] for rc in player["rcs"] if in_view(rc)),
                   "change": there and there["rating_end"][view] - there["rating_start"][view]}
            )
    return boards


# Experience: how many RCs an RC is for a Player, across every Format. Each RC's field reads it in these levels, the
# Top 8 rate RC by RC to the 9th, then from the 10th on.
LEVELS = ["1st", "2nd-3rd", "4th-7th", "8th+"]
EXPERIENCE_ROWS = [str(n) for n in range(1, 10)] + ["10+"]


def _level(nth: int) -> int:
    return 0 if nth == 1 else 1 if nth <= 3 else 2 if nth <= 7 else 3


def _swiss_records(cards: dict[str, dict], cycle: int) -> list[tuple[list[int], bool]]:
    """Every Player's Swiss record at an RC (a Bye counted as a win) and whether they made its Top 8."""
    field = []
    for player in cards.values():
        rc = next((rc for rc in player["rcs"] if rc["cycle"] == cycle), None)
        if rc is None:
            continue
        record = [0, 0, 0]
        for match in player["matches"]:
            if match["cycle"] == cycle and not match["playoff"] and match["result"] in RECORD:
                record[RECORD[match["result"]]] += 1
        field.append((record, rc["top_8"]))
    return field


def _made(made: int, of: int) -> dict:
    """How many of some Players made Top 8, and that share as a whole percent."""
    return {"made": made, "of": of, "rate": round(100 * made / of) if of else None}


# What it takes to make Top 8: each row's name, and the losses and draws of the Final records it counts.
FINAL_RECORDS = [
    ("No losses", lambda losses, draws: losses == 0),
    ("One loss", lambda losses, draws: (losses, draws) == (1, 0)),
    ("One loss and a draw", lambda losses, draws: (losses, draws) == (1, 1)),
    ("Two losses", lambda losses, draws: (losses, draws) == (2, 0)),
]


def _top_8_by_record(cards: dict[str, dict], swiss_rounds: dict[int, int]) -> list[dict]:
    """What it takes to make Top 8: across every RC, how many of the Players who finished the Swiss with no losses,
    one loss, one loss and a draw, or two losses made it.

    Only a Player who played every Swiss round has a final record: one who dropped early is in none.
    """
    counts = [[0, 0] for _ in FINAL_RECORDS]
    for cycle, rounds in swiss_rounds.items():
        for record, made in _swiss_records(cards, cycle):
            if sum(record) == rounds:
                for count, (_, counted) in zip(counts, FINAL_RECORDS):
                    if counted(record[1], record[2]):
                        count[0] += made
                        count[1] += 1
    return [{"record": name} | _made(*count) for (name, _), count in zip(FINAL_RECORDS, counts)]


def _top_8_chances_by_round(cards: dict[str, dict], swiss_rounds: dict[int, int]) -> list[dict]:
    """After each Swiss round before the last of the shortest RC, across every RC: how many of the unbeaten Players
    and of those on one loss went on to make Top 8.

    A Player counts after a round if they played every round so far with no draw (a Bye a win) and played the next
    round too, so one who dropped is not counted as still in the running.
    """
    rounds = range(1, min(swiss_rounds.values()))
    counts = {n: [[0, 0], [0, 0]] for n in rounds}  # by losses so far: [made, of]
    for player in cards.values():
        for rc in player["rcs"]:
            results = {
                int(m["round"].split()[1]): m["result"]
                for m in player["matches"] if m["cycle"] == rc["cycle"] and not m["playoff"]
            }
            for n in rounds:
                so_far = [results.get(r) for r in range(1, n + 1)]
                losses = so_far.count("Loss")
                if n + 1 in results and losses <= 1 and all(result in ("Win", "Bye", "Loss") for result in so_far):
                    counts[n][losses][0] += rc["top_8"]
                    counts[n][losses][1] += 1
    return [{"round": n, "unbeaten": _made(*counts[n][0]), "one_loss": _made(*counts[n][1])} for n in rounds]


def _community(rc_rows: list[dict], cards: dict[str, dict]) -> dict:
    """The scene across every RC: each field by Experience, what it takes to make Top 8 and the chances of it after
    each round, the Top 8 rate and the Win rate at each RC played, and the Players at every RC.

    Both rates leave out the first RC, where everyone is at their first by construction, established Players too.
    """
    fields = {rc["cycle"]: [0] * len(LEVELS) for rc in rc_rows}
    entries, top_8s = [0] * len(EXPERIENCE_ROWS), [0] * len(EXPERIENCE_ROWS)  # an entry is one Player at one RC
    wins, losses = [0] * len(EXPERIENCE_ROWS), [0] * len(EXPERIENCE_ROWS)
    for player in cards.values():
        for nth, rc in enumerate(player["rcs"], start=1):
            fields[rc["cycle"]][_level(nth)] += 1
            if rc["cycle"] != rc_rows[0]["cycle"]:
                entries[min(nth, 10) - 1] += 1
                top_8s[min(nth, 10) - 1] += rc["top_8"]
                won, lost, _ = map(int, rc["record"].split("-"))
                wins[min(nth, 10) - 1] += won
                losses[min(nth, 10) - 1] += lost

    swiss_rounds = {
        rc["cycle"]: len({m["round"] for p in cards.values() for m in p["matches"] if m["cycle"] == rc["cycle"] and not m["playoff"]})
        for rc in rc_rows
    }

    every_rc = [player for player in cards.values() if len(player["rcs"]) == len(rc_rows)]
    every_rc.sort(key=lambda player: (-player["ratings"]["Global"]["rating"], player["name"]))
    return {
        "levels": LEVELS,
        "field_by_experience": [
            {"cycle": cycle, "players": counts, "shares": [round(100 * n / sum(counts), 1) for n in counts]}
            for cycle, counts in fields.items()
        ],
        "top_8_by_record": _top_8_by_record(cards, swiss_rounds),
        "top_8_chances_by_round": _top_8_chances_by_round(cards, swiss_rounds),
        "top_8_rate_by_experience": [
            {"rcs": rcs_, "top_8s": top, "entries": n, "rate": round(100 * top / n, 1) if n else None, "win_rate": _win_rate(won, lost)["rate"]}
            for rcs_, top, n, won, lost in zip(EXPERIENCE_ROWS, top_8s, entries, wins, losses)
        ],
        "played_every_rc": [
            {"slug": player["slug"], "name": player["name"], "rank": player["summary"]["Global"]["rank"],
             "rating": player["ratings"]["Global"]["rating"]}
            | {key: player["summary"]["Global"][key] for key in ("record", "win_rate", "top_8s", "best_finish")}
            for player in every_rc
        ],
    }


def main() -> None:
    build(rcs.RAW, rcs.RC_LIST, CURATION, BUNDLE, mtgelo.ORACLE)
