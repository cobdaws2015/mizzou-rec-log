"""python3 -m unittest discover tests"""
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import fetch_hours as fh  # noqa: E402
import summarize as sm  # noqa: E402

T = date(2026, 12, 10)
WEEK = [("Monday", "5:30 a.m.-11 p.m."), ("Tuesday", "5:30 a.m.-11 p.m."),
        ("Wednesday", "5:30 a.m.-11 p.m."), ("Thursday", "5:30 a.m.-11 p.m."),
        ("Friday", "5:30 a.m.-8 p.m."), ("Saturday", "8 a.m.-8 p.m."), ("Sunday", "8 a.m.-11 p.m.")]


def table(rows):
    return "<table><tbody>" + "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>"


def page(closures=(("There are no holidays or closures at this time.",),), weeks=(("Hours for the Week", WEEK),)):
    return ("<h2 class='x'>MizzouRec</h2>"
            + "".join(f"<p><strong>{h}</strong></p>{table(w)}" for h, w in weeks)
            + f"<p>Holidays and Closures</p>{table(closures)}<p>Events</p>{table([('No events at this time.',)])}"
            + "<section class='wp-block-mizzou-accordion'>" + table([("Monday", "Closed")]))


class Hours(unittest.TestCase):
    def span(self, *cells):
        h = fh.parse_hours(list(cells))
        return h and (h.get("open"), h.get("close"))

    def test_hours(self):
        self.assertEqual(self.span("5:30 a.m.–11 p.m."), None)  # dashes are normalised by clean()
        self.assertEqual(self.span(fh.clean("5:30 a.m.–11 p.m.")), ("05:30", "23:00"))
        self.assertEqual(self.span("4-10 p.m."), ("16:00", "22:00"))
        self.assertEqual(self.span("11-1 p.m."), ("11:00", "13:00"))
        self.assertEqual(self.span("12-7:30 p.m."), ("12:00", "19:30"))
        self.assertEqual(self.span("8 a.m.-noon"), ("08:00", "12:00"))
        self.assertEqual(self.span("5 p.m.-midnight"), ("17:00", "24:00"))
        self.assertEqual(self.span("6-9 a.m. (NROTC)", "11 a.m.-1 p.m."), ("06:00", "13:00"))
        self.assertEqual(fh.parse_hours(["Closed"]), {"closed": True})
        for junk in ("Closing at 5 p.m.", "", "closed until further notice", "25-26 p.m."):
            self.assertIsNone(fh.parse_hours([junk]), junk)

    def test_dates(self):
        iso = lambda s: [d.isoformat() for d in fh.parse_dates(s, T) or []]  # noqa: E731
        self.assertEqual(iso("Dec. 13"), ["2026-12-13"])
        self.assertEqual(iso("Friday, Jan. 1"), ["2027-01-01"])
        self.assertEqual(iso("Nov. 26 and 27"), ["2026-11-26", "2026-11-27"])
        self.assertEqual(iso("Dec. 24, 25 & 31"), ["2026-12-24", "2026-12-25", "2026-12-31"])
        r = iso("Dec. 30-Jan. 2")
        self.assertEqual((r[0], r[-1], len(r)), ("2026-12-30", "2027-01-02", 4))
        for junk in ("Winter Break", "until further notice", "Dec. 40", "13"):
            self.assertEqual(iso(junk), [], junk)

    def test_page(self):
        p = fh.parse_page(page(), T)
        self.assertEqual(p["week"]["Fri"], {"open": "05:30", "close": "20:00"})
        self.assertEqual((p["dates"], p["unparsed"]), ({}, []))

    def test_closures(self):
        p = fh.parse_page(page([("Dec. 24-25", "Closed"), ("Dec. 26", "10 a.m.-4 p.m."),
                                ("Winter Break", "Reduced hours")]), T)
        self.assertEqual(p["dates"]["2026-12-25"], {"closed": True})
        self.assertEqual(p["dates"]["2026-12-26"], {"open": "10:00", "close": "16:00"})
        self.assertEqual(p["unparsed"], ["Winter Break: Reduced hours"])

    def test_dated_weeks(self):
        short = [(d, "8 a.m.-5 p.m.") for d, _ in WEEK]
        p = fh.parse_page(page(weeks=(("Week of Dec. 7-13", WEEK), ("Week of Dec. 14-20", short))), T)
        self.assertEqual(p["week"]["Mon"]["close"], "23:00")
        self.assertEqual(p["dates"]["2026-12-14"]["close"], "17:00")

    def test_layout_change_raises(self):
        for bad in ("", "<h2>MizzouRec</h2>", page(weeks=()), page(weeks=(("Hours", WEEK[:5]),)),
                    page(weeks=(("Hours", WEEK[:6] + [("Sunday", "see front desk")]),))):
            with self.assertRaises(fh.LayoutError):
                fh.parse_page(bad, T)

    def test_update(self):
        now = datetime(2026, 12, 10, 18, tzinfo=timezone.utc)
        parsed = fh.parse_page(page(), T)
        first = fh.update({}, parsed, now)
        self.assertIsNone(fh.update(first, parsed, now + timedelta(hours=3)))
        later = fh.update(first, parsed, now + timedelta(hours=21))
        self.assertEqual(later["changed_at"], first["changed_at"])
        self.assertNotEqual(later["checked_at"], first["checked_at"])
        shut = {"closed": True}
        old = {**first, "dates": {"2026-12-06": shut, "2026-12-20": shut}}
        self.assertEqual(fh.update(old, parsed, now)["dates"], {"2026-12-06": shut})


class Calendar(unittest.TestCase):
    def test_periods(self):
        p = sm.read_periods()
        kind = lambda d: (sm.period_on(d, p) or {}).get("kind", "term")  # noqa: E731
        for d, k in {"2026-11-21": "term", "2026-11-22": "break", "2026-11-30": "term",
                     "2026-12-11": "term", "2026-12-14": "finals", "2026-12-18": "finals",
                     "2026-12-19": "break", "2027-01-18": "break", "2027-01-19": "term",
                     "2027-05-06": "term", "2027-05-10": "finals"}.items():
            self.assertEqual(kind(d), k, d)
        for a, b in zip(p, p[1:]):
            self.assertLess(a["end"], b["start"])


if __name__ == "__main__":
    unittest.main()
