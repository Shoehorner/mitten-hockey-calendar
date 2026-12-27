import json
import re
import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import build_feeds as b

PAGE = json.loads((Path(__file__).parent / "fixtures/page-2026-12-26.json").read_text())
MARKUP = PAGE["content"]["rendered"]
TOURNAMENTS = json.loads((Path(__file__).parent / "fixtures/page-2026-12-26-tournaments.json").read_text())["content"]["rendered"]
NEAR = date(2026, 12, 26)
NOW = datetime(2026, 12, 26, 18, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)


def run(markup=MARKUP, saved=None, now=NOW):
    return b.merge(saved or {}, *b.read_page(markup, NEAR), now)


def unfolded(ics):
    return ics.replace("\r\n ", "")


class ReadPage(unittest.TestCase):
    def setUp(self):
        self.first, self.last, self.games = b.read_page(MARKUP, NEAR)

    def test_every_game_and_the_dates(self):
        self.assertEqual((self.first, self.last), (date(2026, 12, 21), date(2027, 1, 3)))
        self.assertEqual(len(self.games), 42)
        self.assertEqual({g["date"][:4] for g in self.games if g["date"][5:7] == "01"}, {"2027"})

    def test_card_details(self):
        final = next(g for g in self.games if g["title"] == "Red Wings vs. Maple Leafs")
        self.assertEqual((final["when"], final["result"], final["cta"]), ("Final", "W 6–3", "Recap"))
        gli = next(g for g in self.games if g["title"].startswith("Championship"))
        self.assertEqual((gli["note"], gli["result"]), ("Great Lakes Invitational", ""))

    def test_a_missing_card_stops_the_run(self):
        broken = MARKUP.replace("gap:8px 24px", "gap:9px 24px", 1)
        with self.assertRaises(b.PageError):
            b.read_page(broken, NEAR)

    def test_an_empty_page_stops_the_run(self):
        with self.assertRaises(b.PageError):
            b.read_page("<p>Down for maintenance</p>", NEAR)


class ClassMarkup(unittest.TestCase):
    """The page since Dec. 27, 2026: repeated card styles are classes in the site's Additional CSS."""

    def setUp(self):
        page = json.loads((Path(__file__).parent / "fixtures/page-2026-12-27-classes.json").read_text())
        self.first, self.last, self.games = b.read_page(page["content"]["rendered"], date(2026, 12, 27))

    def test_every_game(self):
        self.assertEqual(len(self.games), 64)
        self.assertTrue(all(g["title"] and g["level"] and g["when"] for g in self.games))

    def test_the_dates_link_is_not_a_game_link(self):
        self.assertFalse([g for g in self.games if "Back to dates" in g["cta"]])


class Steady(unittest.TestCase):
    def test_same_page_changes_nothing(self):
        first = run()
        self.assertEqual(run(saved=first, now=LATER), first)

    def test_new_time_updates_the_same_event(self):
        first = run()
        second = run(MARKUP.replace("3:30 PM", "4:30 PM"), first, LATER)
        self.assertEqual(set(first), set(second))
        uid = "2027-01-02-red-wings"
        self.assertEqual((second[uid]["start"], second[uid]["sequence"]), ("4:30 PM", 1))

    def test_opponent_named_later_keeps_the_event(self):
        first = run()
        second = run(MARKUP.replace("Northern Michigan vs. opponent TBD", "Northern Michigan vs. Boston College"), first, LATER)
        self.assertEqual(set(first), set(second))

    def test_final_keeps_its_start_time(self):
        first = run()
        page = re.sub(r"7:00 PM(</strong>.{0,900}?Red Wings at Predators)", r"Final\1", MARKUP, count=1, flags=re.S)
        g = run(page, first, LATER)["2026-12-26-red-wings"]
        self.assertEqual((g["when"], g["start"]), ("Final", "7:00 PM"))

    def test_dropped_game_goes_and_last_week_stays(self):
        saved = run()
        extra = dict(saved["2026-12-28-red-wings"])
        saved["2026-12-30-red-wings"] = {**extra, "date": "2026-12-30"}
        saved["2026-12-19-red-wings"] = {**extra, "date": "2026-12-19"}
        saved["2026-10-19-red-wings"] = {**extra, "date": "2026-10-19"}
        after = run(saved=saved)
        self.assertNotIn("2026-12-30-red-wings", after)
        self.assertIn("2026-12-19-red-wings", after)
        self.assertNotIn("2026-10-19-red-wings", after)

    def test_two_games_on_one_day_get_two_ids(self):
        g = b.read_page(MARKUP, NEAR)[2][0]
        self.assertEqual(b.game_id(g, {b.game_id(g, {}): g}), b.game_id(g, {}) + "-2")


class Calendars(unittest.TestCase):
    def ics(self, name):
        return next(b.calendar(t, g) for n, t, g in b.feeds(run()) if n == name)

    def test_eastern_time_becomes_utc_in_winter_and_summer(self):
        g = next(iter(run().values()))
        winter = b.event("x", {**g, "date": "2027-01-02", "start": "7:00 PM"})
        spring = b.event("x", {**g, "date": "2027-04-02", "start": "7:00 PM"})
        self.assertIn("DTSTART:20270103T000000Z", winter)
        self.assertIn("DTSTART:20270402T230000Z", spring)

    def test_unknown_time_is_all_day(self):
        ics = unfolded(self.ics("ferris-state"))
        self.assertIn("SUMMARY:Ferris State vs. opponent TBD (time TBD)", ics)
        self.assertIn("DTSTART;VALUE=DATE:20261229\r\nDTEND;VALUE=DATE:20261230", ics)

    def test_michigan_feed_is_only_michigan(self):
        titles = re.findall(r"SUMMARY:(.*)\r", unfolded(self.ics("michigan")))
        self.assertEqual(titles, ["Michigan at NTDP U18"])

    def test_mitten_matchup_is_in_both_feeds(self):
        for name in ("firebirds", "spirit"):
            self.assertIn("SUMMARY:Saginaw Spirit at Flint Firebirds", unfolded(self.ics(name)))

    def test_file_names_never_change_and_teams_use_full_names(self):
        names = {n: t for n, t, _ in b.feeds({})}
        self.assertEqual(" ".join(names), "all pro college juniors international red-wings clutch griffins walleye "
                         "michigan michigan-state western-michigan michigan-tech northern-michigan ferris-state "
                         "lake-superior-state lumberjacks ntdp firebirds spirit")
        self.assertEqual(names["michigan"], "Mitten Hockey: Michigan Wolverines")
        self.assertIn(">Michigan Wolverines</option>", b.subscribe_page())

    def test_lines_are_short_and_events_are_free(self):
        ics = self.ics("all")
        self.assertTrue(all(len(line.encode()) <= 75 for line in ics.split("\r\n")))
        self.assertNotIn("\n", ics.replace("\r\n", ""))
        self.assertEqual(ics.count("BEGIN:VEVENT"), ics.count("TRANSP:TRANSPARENT"))


class Tournaments(unittest.TestCase):
    def setUp(self):
        self.games = run(TOURNAMENTS)

    def test_they_go_in_the_international_feed(self):
        chosen = next(g for n, _, g in b.feeds(self.games) if n == "international")
        self.assertEqual((len(self.games), len(chosen)), (63, 21))

    def test_prospects_are_in_the_notes(self):
        ics = unfolded(b.calendar("x", self.games))
        self.assertIn("Group A\\nRed Wings prospects: Victor Plante (USA)\\, Eddie Genborg (Sweden)\\nWatch: NHL Network", ics)

    def test_games_with_the_same_title_stay_apart(self):
        starts = [g["start"] for g in self.games.values() if g["title"] == "Quarterfinal: opponents TBD"]
        self.assertEqual(starts, ["1:00 PM", "3:30 PM", "6:00 PM", "8:30 PM"])

    def test_adding_tournaments_leaves_other_games_alone(self):
        before = run()
        after = run(TOURNAMENTS, before, LATER)
        self.assertEqual({u: after[u]["start"] for u in before}, {u: g["start"] for u, g in before.items()})
        # One Red Wings preview was published in between, so only that event changed.
        self.assertEqual([u for u in before if after[u]["sequence"]], ["2026-12-26-red-wings"])

    def finish(self, before, slot, final):
        """The page after `slot` (time, venue) has become a finished game."""
        first, last, games = b.read_page(TOURNAMENTS, NEAR)
        for g in games:
            if (g["title"], g["when"], g["venue"]) == ("Quarterfinal: opponents TBD", *slot):
                g.update(title=final, when="Final", result="Sweden 4–2")
        return next(g for g in b.merge(before, first, last, games, LATER).values() if g["title"] == final)

    def test_a_game_named_and_finished_between_runs_keeps_its_time(self):
        slot = ("6:00 PM", "Marchant Crane Centrium, Red Deer, Alta.")
        self.assertEqual(self.finish(self.games, slot, "Sweden vs. Czechia")["start"], "6:00 PM")

    def test_every_game_on_the_page_keeps_its_time_after_the_final(self):
        first, last, games = b.read_page(TOURNAMENTS, NEAR)
        done = [{**g, "when": "Final" if g["when"] != "TBD" else "TBD"} for g in games]
        after = b.merge(self.games, first, last, done, LATER)
        self.assertEqual({u: g["start"] for u, g in after.items()}, {u: g["start"] for u, g in self.games.items()})


if __name__ == "__main__":
    unittest.main()
