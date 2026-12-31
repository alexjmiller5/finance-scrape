#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Run: uv run --script test_settleup.py. Settle Up export -> shares, parent tags and settlement legs."""
import importlib.machinery
from pathlib import Path

import test_support

su = test_support.load("settleup", "settleup")

HEADER = '"Who paid","Amount","Currency","For whom","Split amounts","Purpose","Category","Date & time","Timezone","Exchange rate","Converted amount","Type","Receipt"'


def export(*lines, encoding="utf-16"):
    return ("\n".join([HEADER, *lines]) + "\n").encode(encoding)


def line(payer, amount, cur, whom, splits, purpose, when, rate="", conv="", kind="expense"):
    return f'"{payer}","{amount}","{cur}","{whom}","{splits}","{purpose}"," ","{when}","","{rate}","{conv}","{kind}",""'


def txn(source_id, date, amount, name="CARD PURCHASE", source="card", category=None, group=None, excluded=0):
    return {"source": source, "source_id": source_id, "date": date, "amount": amount, "name": name,
            "category": category, "group": group, "excluded": excluded}


# parsing: UTF-16 with BOM and UTF-8 both decode; names are stripped; multi-payer lines split
raw = export(
    line("Me", "30", "EUR", "Me;F1 ;F2", "10;10;10", "Dinner", "2030-04-22 21:00:00", "USD:0.9", "33.33"),
    line("F1;Me", "8;2", "USD", "Me;F1", "5;5", "Lunch", "2030-04-23 12:00:00", "", "10"),
    line("F2", "20", "USD", "Me", "20", "Settle", "2030-04-30 09:00:00", "", "20", kind="transfer"),
)
for enc in ("utf-16", "utf-8-sig"):
    ls = su.parse(raw.decode("utf-16").encode(enc))
    assert [x["n"] for x in ls] == [2, 3, 4], enc
    assert ls[0]["splits"] == {"Me": 10.0, "F1": 10.0, "F2": 10.0}, "names are stripped"
    assert ls[1]["payers"] == {"F1": 8.0, "Me": 2.0}, "multi-payer amounts pair with payers"
    assert ls[2]["type"] == "transfer"

# an expense line that is really a settle-up (one payer, one other person) is a transfer
st = su.parse(export(line("F1", "52.40", "USD", "Me", "52.40", "Debt settlement", "2032-04-01 10:00:00", "", "52.40"),
                     line("F1", "200", "USD", "Me", "200", "Settled up", "2032-07-20 10:00:00", "", "200"),
                     line("F1", "20", "USD", "Me;F1", "10;10", "Settle up dinner", "2032-07-20 11:00:00", "", "20")))
assert [x["type"] for x in st] == ["transfer", "transfer", "expense"], "a shared line is never a settlement"

# USD: a USD line is itself, a USD group gives the converted amount, a foreign group needs a stated rate
assert su.line_usd(ls[0], {}) == 33.33
assert su.line_usd(ls[1], {}) == 10.0
eur_group = su.parse(export(line("Me", "41.2", "USD", "F1", "41.2", "Train", "2030-05-15 00:05:46", "EUR:1.0621", "38.79"),
                            line("F1", "10", "EUR", "Me", "10", "Lunch", "2030-05-16 12:00:00", "", "10")))
assert su.line_usd(eur_group[0], {}) == 41.2, "the USD original wins in a EUR group"
assert su.line_usd(eur_group[1], {}) is None, "no invented FX"
assert su.line_usd(eur_group[1], {"EUR": 1.08}) == 10.8

# categories come from the purpose text and are real category names
assert su.category("Uber to the airport") == "Rideshare"
assert su.category("Ryanair flight") == "Airfare"
assert su.category("Airbnb beach house") == "Accommodation"
assert su.category("Spectrum bill") == "Internet"
assert su.category("Bag storage at central hostel") == "Travel"
assert su.category("Dinner at the taverna") == "Dining"
assert su.category("Museum tickets") == "Entertainment"
assert su.category("Groceries") == "Groceries"
assert su.category("xyzzy") == "Unsure"
for purpose, cat in [("Dish Rack", "Department Stores"), ("lysol spray", "Department Stores"), ("olive oil", "Groceries"),
                     ("Vietnam evisa", "Travel"), ("Loca to airport", "Transit"), ("ATM fee", "Other"), ("Espresso martini", "Dining"),
                     ("Pasteles de Belem", "Dining"), ("Coat check lux", "Entertainment"), ("Uber to Airbnb", "Rideshare"),
                     ("Beer at park", "Dining"), ("Wine tour", "Entertainment"), ("Pub crawl", "Entertainment"), ("Boat party", "Entertainment"),
                     ("Electric + Gas Bill 9/1-9/23", "Utilities"), ("gas for the car", "Gas"), ("Car rental day 1", "Travel")]:
    assert su.category(purpose) == cat, (purpose, su.category(purpose))

# matching: one charge per line, nearest amount/date, consecutive lines can share one charge
lines = su.parse(export(
    line("Me", "30", "EUR", "Me;F1;F2", "10;10;10", "Dinner", "2030-04-22 21:00:00", "USD:0.9", "33.33"),
    line("Me", "9", "EUR", "F1", "9", "F1 drinks", "2030-04-22 22:00:00", "USD:0.9", "10"),
    line("Me", "4.5", "EUR", "F2", "4.5", "F2 drinks", "2030-04-22 22:01:00", "USD:0.9", "5"),
    line("F1", "18", "USD", "Me;F1", "9;9", "Taxi", "2030-04-23 10:00:00", "", "18"),
    line("Me", "50", "USD", "Me;F1", "25;25", "Cash for hostel", "2030-04-23 11:00:00", "", "50"),
    line("F1", "15", "USD", "Me", "15", "Settle", "2030-04-30 09:00:00", "", "15", kind="transfer"),
    line("Me", "4", "USD", "F2", "4", "Settle", "2030-04-30 10:00:00", "", "4", kind="transfer"),
))
txns = [txn("a", "2030-04-23", -34.25, "RESTAURANT 30.00 EUR"), txn("b", "2030-04-24", -15.35, "BAR 13.50 EUR"),
        txn("c", "2030-04-22", -34.00, "OTHER"), txn("z", "2030-04-23", -33.9, "ATM WITHDRAWAL")]
m = su.match(lines, txns, me={"Me"})
assert m[2] == ("card", "a"), "nearest amount, native amount in the name wins the tie"
assert m[3] == m[4] == ("card", "b"), "two same-day lines paid by one charge"
assert 6 not in m, "nothing in range: unmatched (cash)"

people = {"F1": "p-f1", "F2": "p-f2", "Me": "p-me"}
pl = su.plan(lines, m, txns, overlays={}, people=people, me={"Me"}, group="trip-1", rates={},
             settlements=[], payments=[txn("v1", "2030-04-30", 15.0, "Received from F1", source="venmo"),
                                       txn("v2", "2030-05-01", -4.0, "Sent to F2", source="venmo")],
             payment_people={("venmo", "v1"): "p-f1", ("venmo", "v2"): "p-f2"})
by_line = {s["line"]: s for s in pl["shares"]}
assert by_line[2]["amount"] == -12.03 and by_line[2]["source_id"] == "a", "share = charge minus friends' portions (34.25 - 2*11.11)"
assert 3 not in by_line and 4 not in by_line, "lines paid only for friends carry no share"
assert by_line[5]["counterparty_id"] == "p-f1" and by_line[5]["amount"] == -9.0 and "source" not in by_line[5]
assert by_line[6]["counterparty_id"] == "p-me" and by_line[6]["amount"] == -25.0, "unmatched self-paid stays standalone"
ov = {o["id"]: o for o in pl["overlays"]}
assert ov["card:a"]["category"] is None and ov["card:a"]["group"] == "trip-1", "the category moves to the shares"
assert ov["card:b"]["excluded"] == 1 and ov["card:b"]["category"] == "Dining", "a charge fronted for friends is excluded in the group"
assert ov["venmo:v1"]["category"] == "Trip Settlement" and ov["venmo:v1"]["excluded"] == 1
assert ov["venmo:v2"]["group"] == "trip-1", "my payment to a friend is a settlement leg too"
assert all(e["to_ref"] in {s["id"] for s in pl["shares"]} | set(ov) for e in pl["edges"]), "every edge points at a written row"
assert {s["id"] for s in pl["shares"]} | set(ov) <= {e["to_ref"] for e in pl["edges"]}, "every written row carries an edge"

# the group nets: parents paid, minus shares, plus settlements; only the cash line (50) is outside the ledger
assert round(pl["net"], 2) == round(-34.25 - 15.35 + 12.03 + 9.0 + 25.0 + 15.0 - 4.0, 2)

# stable ids: the same export gives the same ids; a duplicate line gets its own id
again = su.plan(lines, m, txns, overlays={}, people=people, me={"Me"}, group="trip-1", rates={},
                settlements=[], payments=[], payment_people={})
assert [s["id"] for s in again["shares"]] == [s["id"] for s in pl["shares"]]
dup = su.parse(export(line("F1", "4", "USD", "Me", "4", "Coffee", "2030-04-23 10:00:00", "", "4"),
                      line("F1", "4", "USD", "Me", "4", "Coffee", "2030-04-23 10:00:00", "", "4")))
ids = [s["id"] for s in su.plan(dup, {}, [], {}, people, {"Me"}, "g", {}, [], [], {})["shares"]]
assert len(set(ids)) == 2, "identical lines keep distinct ids"

# windows are consecutive in time and close together; a printed native total beats a nearer single
grocery = su.parse(export(
    line("Me", "3.1", "EUR", "F1", "3.1", "F1 pastries", "2030-04-24 10:25:00", "USD:0.92", "3.37"),
    line("Me", "1.25", "EUR", "Me", "1.25", "My pastry", "2030-04-24 10:31:00", "USD:0.92", "1.36"),
    line("Me", "9.4", "EUR", "Me;F1", "4.7;4.7", "Shared snacks", "2030-04-24 10:32:00", "USD:0.92", "10.22"),
    line("Me", "7.3", "EUR", "Me;F1", "3.65;3.65", "Pastries", "2030-04-24 14:05:00", "USD:0.92", "7.93"),
    line("Me", "4.1", "EUR", "F1", "4.1", "Beer at the pub", "2030-04-24 22:16:00", "USD:0.92", "4.46")))
gm = su.match(grocery, [txn("kfc", "2030-04-26", -3.41, "KFC 3.15 EUR"), txn("mini", "2030-04-24", -14.92, "MARKET 13.75 EUR"),
                        txn("past", "2030-04-24", -12.37, "BAKERY 11.40 EUR")], me={"Me"})
assert gm.get(2) == gm.get(3) == gm.get(4) == ("card", "mini"), "the charge printing the lines' 13.75 EUR total takes all three"
assert 5 not in gm and 6 not in gm, "7.30 + 4.10 hours apart is a coincidence, not one charge"

# a charge printing a different amount in the line's currency is some other purchase (a near miss counts only within a day)
moj = su.parse(export(line("Me", "8.5", "EUR", "F1", "8.5", "Mojito", "2030-04-20 18:18:00", "USD:0.92", "9.24")))
assert su.match(moj, [txn("bolt", "2030-04-22", -9.13, "BOLT.EU 8.40 EUR")], me={"Me"}) == {}
thb = su.parse(export(line("Me", "7240", "THB", "F1;Me", "3620;3620", "Flight", "2031-05-29 09:00:00", "USD:33.4", "216.77")))
assert su.match(thb, [txn("air", "2031-05-30", -223.40, "AIRLINE 7,240.00 THB"), txn("x", "2031-05-29", -216.77)], me={"Me"}) == {2: ("card", "air")}

# foreign lines combine only when the charge prints their total; a close printed amount (tip, rounding) still matches alone
snack = su.parse(export(line("Me", "3.6", "EUR", "Me;F1", "1.8;1.8", "Beer", "2030-05-09 10:00:00", "USD:0.93", "3.87"),
                        line("Me", "1.5", "EUR", "Me", "1.5", "Bananas", "2030-05-09 10:01:00", "USD:0.93", "1.61"),
                        line("Me", "13.4", "EUR", "Me;F1", "6.7;6.7", "Snacks", "2030-05-09 10:02:00", "USD:0.93", "14.41"),
                        line("Me", "31.8", "EUR", "Me;F1", "15.9;15.9", "Taxi", "2030-05-11 17:46:00", "USD:0.938", "33.90")))
sm = su.match(snack, [txn("gpt", "2030-05-08", -19.89, "SUBSCRIPTION", source="other"), txn("taxi", "2030-05-11", -33.79, "TAXI 31.50 EUR")], me={"Me"})
assert sm == {5: ("card", "taxi")}, sm

# USD coincidences: a ride pays only rides, a named ride needs a ride charge, a filed parent keeps its kind
usd = su.parse(export(line("Me", "27.40", "USD", "F1", "27.40", "F1's entree plus tip", "2031-05-07 13:00:00", "", "27.40"),
                      line("Me", "27.10", "USD", "Me", "27.10", "Uber home from the airport", "2031-05-07 20:00:00", "", "27.10"),
                      line("Me", "8.80", "USD", "Me;F1", "4.40;4.40", "Mango rice", "2031-05-09 13:00:00", "", "8.80"),
                      line("Me", "61.30", "USD", "Me;F1", "30.65;30.65", "Ramen dinner", "2031-05-03 21:00:00", "", "61.30")))
um = su.match(usd, [txn("ride", "2031-05-07", -27.38, "UBER *TRIP"), txn("cafe", "2031-05-07", -26.90, "CAFE"),
                    txn("lab", "2031-05-09", -8.70, "LAB", category="Healthcare"), txn("oki", "2031-05-03", -61.34, "RAMEN SHOP", category="Dining")], me={"Me"})
assert um == {5: ("card", "oki"), 3: ("card", "ride")}, "a USD charge can grow by a tip, never shrink"

# a charge naming the place at the exact dollar amount is the line's, even entered days late with a near amount closer by
late = su.parse(export(line("Me", "37.18", "USD", "Me;F1", "18.59;18.59", "Xian famous foods", "2030-11-02 11:54:10", "", "37.18")))
near = txn("tacos", "2030-10-31", -37.12, "TST*LOS TACOS NO.1", category="Dining")
assert su.match(late, [near, txn("xian", "2030-10-29", -37.18, "TST*XIAN FAMOUS FOODS - New York NY", category="Dining")], {"Me"}) == {2: ("card", "xian")}
assert su.match(late, [near, txn("other", "2030-10-29", -37.18, "SOME DINER", category="Dining")], {"Me"}) == {2: ("card", "tacos")}, "the wider window needs the name"
assert su.match(late, [txn("xian", "2030-10-20", -37.18, "TST*XIAN FAMOUS FOODS - New York NY", category="Dining")], {"Me"}) == {}, "and stays within a week"

# the exact dollar amount outranks a near one a day closer
ex = su.parse(export(line("Me", "18.76", "USD", "Me", "18.76", "Sandwich at the airport", "2031-06-17 16:40:00", "", "18.76"),
                     line("Me", "18.73", "USD", "F1;F2", "9.37;9.36", "F1 and F2 dinner", "2031-06-18 13:09:00", "", "18.73")))
assert su.match(ex, [txn("sfo", "2031-06-18", -18.76, "AIRPORT DELI")], me={"Me"}) == {2: ("card", "sfo")}

# a foreign line needs a charge in its own currency: a different printed currency, or silence from a card that prints, is another purchase
fx = su.parse(export(line("Me", "120", "THB", "Me", "120", "Gave it away", "2031-06-27 20:00:00", "USD:32.7", "3.67"),
                     line("Me", "81000", "LAK", "F1", "81000", "Din din", "2031-06-24 13:00:00", "USD:21607", "3.75"),
                     line("Me", "48", "THB", "Me", "48", "Comb and nuts", "2031-06-29 10:00:00", "USD:32.7", "1.47")))
fxt = [txn("loca", "2031-06-27", -3.58, "RIDE APP 71,250.00 LAK"), txn("bar", "2031-06-23", -3.71, "ROOFTOP BAR"),
       txn("gcp", "2031-06-29", -1.44, "GOOGLE *CLOUD", category="Software"), txn("pr", "2031-06-25", -10.1, "SHOP 330.00 THB")]
assert su.match(fx, fxt, me={"Me"}) == {}, su.match(fx, fxt, me={"Me"})
# an unknown purpose may still claim a parent filed under a trip-like category (the purpose is often the merchant)
croc = su.parse(export(line("Me", "250000", "COP", "Me;F1", "125000;125000", "Xanadu", "2032-04-15 19:57:00", "USD:3719.7", "67.21")))
assert su.match(croc, [txn("hotel", "2032-04-15", -67.80, "HOTEL", category="Travel")], me={"Me"}) == {2: ("card", "hotel")}
# a bank row (ATM, cash advance) is never a parent
assert su.match(su.parse(export(line("Me", "38.90", "USD", "Me", "38.90", "eSIM", "2031-06-18 10:44:00", "", "38.90"))),
                [txn("dbs", "2031-06-20", -39.95, "SOME BANK 52.00 SGD")], me={"Me"}) == {}

# a filed parent that agrees with the purpose may come in under the line (a bill credit); Other is no evidence either way
bill = su.parse(export(line("Me", "318.64", "USD", "Me;F1", "159.32;159.32", "Electric bill", "2032-07-23 14:15:00", "", "318.64"),
                       line("Me", "96", "USD", "Me;F1", "48;48", "Show tickets", "2032-06-01 18:38:00", "", "96")))
assert su.match(bill, [txn("coned", "2032-07-24", -318.54, "UTILITY BILL PAYMENT", category="Utilities"),
                       txn("dice", "2032-06-01", -96.0, "TICKETS", category="Other")], me={"Me"}) == {2: ("card", "coned"), 3: ("card", "dice")}

# ...but a near miss two days off is another purchase
assert su.match(su.parse(export(line("Me", "31.8", "EUR", "Me;F1", "15.9;15.9", "Restaurant dinner", "2030-05-09 21:00:00", "USD:0.938", "33.90"))),
                [txn("tav", "2030-05-11", -33.79, "RESTAURANT 31.50 EUR")], me={"Me"}) == {}
# an unknown purpose never claims a home or recurring cost; a named ride never claims a non-ride, even a bigger one
odd = su.parse(export(line("Me", "1.44", "USD", "Me", "1.44", "xyzzy", "2031-06-29 10:00:00", "", "1.44"),
                      line("Me", "27.10", "USD", "Me", "27.10", "Uber home", "2031-05-07 20:00:00", "", "27.10")))
assert su.match(odd, [txn("gcp", "2031-06-29", -1.44, "GOOGLE *CLOUD", category="Software"), txn("cafe", "2031-05-07", -27.35, "CAFE")], me={"Me"}) == {}

# a hand-checked parent bigger than the itemized lines: the unitemized rest is my own part
hand = su.parse(export(line("Me", "14.6", "EUR", "F1", "14.6", "F1's dinner", "2030-04-22 22:30:00", "USD:0.92", "15.87"),
                       line("Me", "12.9", "EUR", "F2", "12.9", "F2's dinner", "2030-04-22 22:48:00", "USD:0.92", "14.02")))
hp = su.plan(hand, {2: ("card", "ind"), 3: ("card", "ind")}, [txn("ind", "2030-04-22", -38.45, "RESTAURANT 35.50 EUR")], {}, people,
             {"Me"}, "g", {}, [], [], {})
assert [(s["amount"], s["source_id"]) for s in hp["shares"]] == [(-8.56, "ind")], "38.45 - 15.87 - 14.02 stays mine"
assert {o["id"]: o for o in hp["overlays"]}["card:ind"]["category"] is None

# a candidate already claimed elsewhere (another group, excluded) is never a parent
assert su.match(lines[:1], [txn("a", "2030-04-23", -34.25, group="other-trip")], me={"Me"}) == {}
# a payment another worker filed today is reported, not overwritten
pl = su.plan(lines, m, txns, overlays={"venmo:v1": {"id": "venmo:v1", "category": "Transfer", "group": "x", "excluded": 1, "fresh": True}},
             people=people, me={"Me"}, group="trip-1", rates={}, settlements=[],
             payments=[txn("v1", "2030-04-30", 15.0, source="venmo")], payment_people={("venmo", "v1"): "p-f1"})
assert "venmo:v1" not in {o["id"] for o in pl["overlays"]} and pl["held"], "fresh foreign rows are held"

# a parent another writer filed today is still the parent: its category rides onto the share unchanged
fp = su.parse(export(line("Me", "6.2", "EUR", "Me;F1", "3.1;3.1", "Uber to the tour", "2030-04-21 08:22:00", "USD:0.92", "6.74")))
ft = [txn("ub", "2030-04-21", -6.74, "UBER 6.20 EUR", category="Transit")]
ft[0]["fresh"], ft[0]["kind"] = True, "spending"
fm = su.match(fp, ft, me={"Me"})
assert fm == {2: ("card", "ub")}
fplan = su.plan(fp, fm, ft, {"card:ub": {"id": "card:ub", "category": "Transit", "group": None, "fresh": True}}, people, {"Me"}, "g", {}, [], [], {},
                spending={"Transit"})
assert fplan["shares"][0]["category"] == "Transit" and not fplan["held"]

# fresh = another writer's decision since the cutoff outside this group; an Unsure filing is not a decision
assert su.fresh({"updated_at": "2032-11-06T02:39:39.020Z", "group": None, "category": "Trip Settlement"}, "2032-11-05", "g")
assert not su.fresh({"updated_at": "2032-11-06T02:39:39.020Z", "group": None, "category": "Unsure"}, "2032-11-05", "g")
assert not su.fresh({"updated_at": "2032-11-06T02:39:39.020Z", "group": "g", "category": "Trip Settlement"}, "2032-11-05", "g")
assert not su.fresh({"updated_at": "2032-10-01T18:15:21.510Z", "group": None, "category": "Transfer"}, "2032-11-05", "g")

# a human note on a settlement row stays; the importer's own note is refreshed
kept = su.plan(lines, m, txns, {"venmo:v1": {"id": "venmo:v1", "category": "Unsure", "group": None, "note": "F1 paid me back for March"},
                                "venmo:v2": {"id": "venmo:v2", "category": None, "group": None, "note": "Settle Up trip-1: old"}},
               people, {"Me"}, "trip-1", {}, [], [txn("v1", "2030-04-30", 15.0, source="venmo"), txn("v2", "2030-05-01", -4.0, source="venmo")],
               {("venmo", "v1"): "p-f1", ("venmo", "v2"): "p-f2"})
kov = {o["id"]: o for o in kept["overlays"]}
assert "note" not in kov["venmo:v1"] and kov["venmo:v2"]["note"].startswith("Settle Up trip-1: settlement leg")
# a charge fronted only for friends that matches nothing is reported (it is part of the group's residual)
fr = su.plan(su.parse(export(line("Me", "10", "USD", "F1", "10", "F1's lunch", "2030-04-23 12:00:00", "", "10"))), {}, [], {}, people, {"Me"}, "g", {}, [], [], {})
assert fr["unmatched"] == [{"line": 2, "purpose": "F1's lunch", "usd": 10.0, "mine": 0.0}] and fr["shares"] == []

# a hand-checked settlement claims the transfer line it settles, even paid weeks before Settle Up logged it
early = su.parse(export(line("F1", "248.30", "USD", "Me", "248.30", "", "2032-09-20 10:00:00", "", "248.30", kind="transfer")))
ep = su.plan(early, {}, [], {}, people, {"Me"}, "g", {}, ["venmo:e1=paid before it was logged"],
             [txn("e1", "2032-08-12", 248.30, source="venmo")], {("venmo", "e1"): "p-f1"})
assert ep["unsettled"] == [] and ep["edges"][0]["from_ref"].endswith("#L2") and ep["overlays"][0]["category"] == "Trip Settlement"

# two payments that both fit a transfer: neither is tagged, both are reported
amb = su.plan(lines, m, txns, {}, people, {"Me"}, "g", {}, [], [txn("p1", "2030-04-30", 15.0, source="venmo"), txn("p2", "2030-05-02", 15.0, source="venmo")],
              {("venmo", "p1"): "p-f1", ("venmo", "p2"): "p-f1"})
assert not any(o["category"] == "Trip Settlement" for o in amb["overlays"] if o.get("category")) and len(amb["unsettled"][0]["candidates"]) == 2

# diff: rerunning against what is stored writes nothing
stored = {"shares": {s["id"]: s for s in again["shares"]}, "overlay": {o["id"]: o for o in again["overlays"]},
          "provenance": {e["id"]: e for e in again["edges"]}}
assert su.diff(again, stored) == {"shares": [], "overlay": [], "provenance": []}
tomb = {**stored, "shares": {k: {**v, "amount": 0.0, "deleted_at": "2032-10-28T00:00:00.000Z"} for k, v in stored["shares"].items()}}
assert su.diff(again, tomb)["shares"] == [], "a soft-deleted share is never revived"
# evidence enriched after the import (context added, locator cleared) and a note someone extended both survive a rerun
rich = {**stored, "shares": {k: {**v, "note": v["note"] + ". Confirmed by hand"} for k, v in stored["shares"].items()},
        "provenance": {k: {**v, "from_ref": None, "field": "category", "detail": su.json.dumps({**su.json.loads(v["detail"]), "context": "full line"})}
                       for k, v in stored["provenance"].items()}}
assert su.diff(again, rich) == {"shares": [], "overlay": [], "provenance": []}
# a changed fact is still written
moved_edge = {k: {**v, "detail": su.json.dumps({**su.json.loads(v["detail"]), "cue": "old purpose"})} for k, v in rich["provenance"].items()}
assert len(su.diff(again, {**rich, "provenance": moved_edge})["provenance"]) == len(again["edges"])
assert su.diff(again, {**stored, "shares": {k: {**v, "note": "old"} for k, v in stored["shares"].items()}})["shares"], "a different note is refreshed"
# A complete CSV with an unresolved identity/FX line is still an incomplete
# plan: applying it must not remove that line's previously imported share.
import contextlib
import io
import sys
import tempfile
from unittest.mock import patch

for currency in ("USD", "EUR"):
    incomplete = export(line("F1", "20", currency, "Me;F1", "10;10", "Lunch", "2030-04-23 10:00:00"))
    existing_id = su._share_ids(su.parse(incomplete), "trip-1")[2]
    calls = []

    def fake_soma(*args):
        calls.append(args)
        query = args[-1]
        if "FROM categories" in query:
            return [{"id": "dining", "name": "Dining", "kind": "spending", "parent_id": None}]
        if "SELECT * FROM shares WHERE" in query:
            return [{"id": existing_id, "group": "trip-1", "origin": "settleup", "source": None,
                     "source_id": None, "deleted_at": None, "category": "Dining"}]
        return []

    with tempfile.TemporaryDirectory() as directory:
        csv_path = Path(directory) / "group.csv"
        csv_path.write_bytes(incomplete)
        argv = ["settleup", str(csv_path), "--group", "trip-1", "--me", "Me", "--evidence", "retained-test"]
        with patch.object(sys, "argv", argv), patch.object(su, "soma", fake_soma), contextlib.redirect_stdout(io.StringIO()):
            try:
                su.main()
            except SystemExit as exc:
                assert "skipped" in str(exc), exc
            else:
                raise AssertionError("unresolved export must refuse writes")
        assert not any(not str(call[-1]).lstrip().startswith("SELECT") for call in calls), "refusal precedes every write"

print("settleup: parsing, USD, categories, matching, shares, settlement legs, edges, idempotency and incomplete-plan refusal checked")


# A specific category still matches a general settlement memo.
su.load_families([
    {"id": "d", "name": "Dining", "parent_id": None},
    {"id": "r", "name": "Restaurants", "parent_id": "d"},
    {"id": "f", "name": "Fast casual", "parent_id": "r"},
    {"id": "t", "name": "Transit", "parent_id": None},
    {"id": "b", "name": "Bikeshare", "parent_id": "t"},
    {"id": "v", "name": "Travel", "parent_id": None},
    {"id": "i", "name": "Intercity rail", "parent_id": "v"},
])
assert su._plausible({"category": "Fast casual"}, [{"purpose": "dinner"}])
assert su._plausible({"category": "Intercity rail"}, [{"purpose": "train"}])
assert not su._plausible({"category": "Bikeshare"}, [{"purpose": "dinner"}])


# Writes store category ids (categories.id), never names; reads map ids back to names.
paid = export(line("Me", "30", "USD", "Me;F1", "15;15", "Dinner", "2030-04-22 21:00:00", "", "30"))
writes = []


def id_soma(*args):
    query = str(args[-1])
    if not query.lstrip().startswith("SELECT"):
        writes.append(query)
        return []
    if "FROM categories" in query:
        return [{"id": "dining", "name": "Dining", "kind": "spending", "parent_id": None},
                {"id": "trip-settlement", "name": "Trip Settlement", "kind": "transfer", "parent_id": None}]
    if "FROM txns WHERE date BETWEEN" in query and "amount < 0" in query:
        return [txn("a", "2030-04-22", -30.0, "TAVERNA")]
    return []


with tempfile.TemporaryDirectory() as directory:
    csv_path = Path(directory) / "group.csv"
    csv_path.write_bytes(paid)
    argv = ["settleup", str(csv_path), "--group", "trip-1", "--me", "Me", "--evidence", "retained-test"]
    with patch.object(sys, "argv", argv), patch.object(su, "soma", id_soma), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        su.main()
share_writes = [w for w in writes if w.startswith("INSERT INTO shares")]
assert share_writes and all('"category_id"' in w and "'dining'" in w for w in share_writes), share_writes
assert not any('"category"' in w or "'Dining'" in w for w in writes), writes
print("settleup: writes category ids")

# A line that replaces another on the same charge: the stale share goes before the new one, and comes back if that is rejected.
writes.clear()


def swap_soma(*args):
    if "SELECT * FROM shares WHERE" in str(args[-1]):
        return [{"id": "old", "group": "trip-1", "origin": "settleup", "source": "card", "source_id": "a", "deleted_at": None,
                 "category_id": "dining", "amount": -20.0, "date": "2030-04-21", "note": "Dinner"}]
    return id_soma(*args)


def reject_soma(*args):
    out = swap_soma(*args)
    if str(args[-1]).startswith("INSERT INTO shares"):
        sys.exit("rejected")
    return out


for fake in (swap_soma, reject_soma):
    writes.clear()
    with tempfile.TemporaryDirectory() as directory:
        csv_path = Path(directory) / "group.csv"
        csv_path.write_bytes(paid)
        argv = ["settleup", str(csv_path), "--group", "trip-1", "--me", "Me", "--evidence", "retained-test"]
        with patch.object(sys, "argv", argv), patch.object(su, "soma", fake), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            try:
                su.main()
            except SystemExit:
                assert fake is reject_soma
    on_shares = [w[:46] for w in writes if "shares" in w[:20]]
    want = ["UPDATE shares SET deleted_at = updated_at WHER", "INSERT INTO shares"] + (["UPDATE shares SET deleted_at = NULL WHERE id I"] if fake is reject_soma else [])
    assert len(on_shares) == len(want) and all(a.startswith(b) for a, b in zip(on_shares, want)), on_shares
print("settleup: a replaced line swaps its share, and a rejected swap is undone")
