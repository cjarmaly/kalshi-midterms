"""
data_pull.py -- the raw data pulls for "Forecast Accuracy in Kalshi's 2026 Congressional Markets"
(Bishop, Scheuermann, Armaly; STAT 139). Nothing is cleaned here; that is build_dataset.R.

Writes
  data/raw/kalshi/kalshi_events_raw.csv          one row per Kalshi race event
  data/raw/kalshi/kalshi_markets_raw.csv         one row per contract (D, R, occasionally a named candidate)
  data/raw/kalshi/kalshi_candles_daily_raw.csv   one row per contract per day, Jul 1 - Nov 5 2026
  data/raw/kalshi/kalshi_candles_hourly_raw.csv  one row per contract per hour, Nov 2-3 2026 (for the 6 pm ET price)
  data/raw/results/results_2026_raw.csv          every candidate / votes / % row from each state's Wikipedia results
                                            pages, labeled with section headings and table caption

Not pulled here (manual downloads, see README): data/raw/fec/weball26.txt (FEC bulk candidate summary),
data/raw/fec/fec_independent_expenditures_2026.csv (FEC Schedule E export), data/raw/pres2024/*.csv (2024 presidential results).

Usage
  pip install requests pandas beautifulsoup4 lxml
  python data_pull.py              # Kalshi (~10 min), then Wikipedia (~2 min)
  python data_pull.py --kalshi     # Kalshi only;  --results for Wikipedia only

The Kalshi pull resumes where it left off if re-run, and de-duplicates the candle files when done.
Kalshi quirks: House races use three ticker schemes, some races have both a party event and a "(Person)"
event, and SENATELA-26 is titled "Kentucky Senate winner?", so races are keyed by title, not ticker.
"""
import json, os, re, sys, time
from datetime import datetime, timezone

import pandas as pd
import requests

# =====================================================================================
# KALSHI
# =====================================================================================
BASE = "https://api.elections.kalshi.com/trade-api/v2"
KOUT = "data/raw/kalshi"
S = requests.Session()
S.headers["User-Agent"] = "stat139-final-project (student research)"

ST = {'alabama':'AL','alaska':'AK','arizona':'AZ','arkansas':'AR','california':'CA','colorado':'CO',
      'connecticut':'CT','delaware':'DE','florida':'FL','georgia':'GA','hawaii':'HI','idaho':'ID',
      'illinois':'IL','indiana':'IN','iowa':'IA','kansas':'KS','kentucky':'KY','louisiana':'LA',
      'maine':'ME','maryland':'MD','massachusetts':'MA','michigan':'MI','minnesota':'MN',
      'mississippi':'MS','missouri':'MO','montana':'MT','nebraska':'NE','nevada':'NV',
      'new hampshire':'NH','new jersey':'NJ','new mexico':'NM','new york':'NY','north carolina':'NC',
      'north dakota':'ND','ohio':'OH','oklahoma':'OK','oregon':'OR','pennsylvania':'PA',
      'rhode island':'RI','south carolina':'SC','south dakota':'SD','tennessee':'TN','texas':'TX',
      'utah':'UT','vermont':'VT','virginia':'VA','washington':'WA','west virginia':'WV',
      'wisconsin':'WI','wyoming':'WY'}

EXCLUDE = re.compile(
    r"primary|nominee|primaries|runoff|state senate|state house|margin|within|closer|sweep|combo|"
    r"count|seats|control|turnout|counties|drop|committee|leader|speaker|whip|popular|generic|"
    r"AP call|advance|outright|ballot|endorse|votes|exact outcome|how many|which|japan|brazil|"
    r"italy|australia|colombia|paraguay|nigeria|chile|philippines|kenya|bolivia|sao paulo|"
    r"delegates|assembly", re.I)


def get(url, params=None, tries=8):
    """GET with retries; sleeps on 429 / 5xx."""
    for a in range(tries):
        r = S.get(url, params=params, timeout=60)
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(0.8 * (a + 1))
            continue
        raise RuntimeError(f"HTTP {r.status_code} {r.url} :: {r.text[:200]}")
    raise RuntimeError(f"gave up on {url}")


def paged(url, key, params=None, limit=200, max_pages=50):
    params = dict(params or {}, limit=limit)
    out, cursor = [], None
    for _ in range(max_pages):
        if cursor:
            params["cursor"] = cursor
        j = get(url, params)
        out += j.get(key, [])
        cursor = j.get("cursor")
        if not cursor:
            break
    return out


def is_race(e):
    t = e.get("title", "")
    return bool(re.search(r"(house|senate)\s+winner|win the (house|senate) race|who will win|"
                          r"house race for|senate race in|House [A-Z]{2}|HOUSE ", t, re.I)) \
        and not re.search(r"primary|nominee|runoff|state senate|state house|\(20(27|28|30|32)\)", t, re.I)


def is_2026(e):
    ms = e.get("markets") or []
    return any("2026-10-15" <= (m.get("close_time") or "") < "2027-03-01" for m in ms) \
        or bool(re.search(r"-26(NOV\d*)?$", e["event_ticker"])) \
        or any(m.get("status") == "active" and "2026-11-01" < (m.get("expected_expiration_time") or "") < "2027-03-01" for m in ms)


def race_key(e):
    """Parse chamber / state / district from the event title (falling back to the ticker)."""
    t, k = e.get("title", ""), e["event_ticker"]
    if re.search(r"senate", t, re.I):
        st = next((a for n, a in ST.items() if re.match(rf"^{n}\b", t, re.I)), None)
        special = "S" if re.match(r"^SENATE[A-Z]{2}S-", k) else ""
        return dict(chamber="Senate", state=st, district="", special=special,
                    person_market=bool(re.search(r"person", t, re.I)), race_key=f"SEN-{st}{special}")
    m = re.search(r"\b([A-Z]{2})-(\d{1,2}|AL)\b", t) or re.search(r"HOUSE(?:RACE-|PARTY-)?([A-Z]{2})(\d{1,2}|AL)-", k)
    if not m:
        m2 = re.search(r"House\s+([A-Z]{2})\s*'?s?\s*(\d{1,2})", t, re.I) or \
             re.search(r"House\s+([A-Za-z ]+?)'?s?\s+(\d{1,2})(st|nd|rd|th)", t, re.I)
        if m2:
            st = m2.group(1).upper() if len(m2.group(1)) == 2 else ST.get(m2.group(1).lower())
            m = (None, st, m2.group(2))
        elif k == "KXALASKAHOUSE-26":
            m = (None, "AK", "AL")
        else:
            return None
    st, d = (m[1], m[2]) if isinstance(m, tuple) else (m.group(1), m.group(2))
    d = "AL" if d == "AL" else f"{int(d):02d}"
    sp = "S" if re.search(r"special", t, re.I) else ""
    return dict(chamber="House", state=st, district=d, special=sp,
                person_market=k == "KXALASKAHOUSE-26", race_key=f"H-{st}-{d}{sp}")


def ts(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())


def flat_candle(c, ticker, interval):
    p, b, a = c.get("price", {}), c.get("yes_bid", {}), c.get("yes_ask", {})
    return dict(ticker=ticker, interval_min=interval, end_period_ts=c["end_period_ts"],
                end_period_utc=datetime.fromtimestamp(c["end_period_ts"], timezone.utc).isoformat(),
                open=p.get("open_dollars"), high=p.get("high_dollars"), low=p.get("low_dollars"),
                close=p.get("close_dollars"), mean=p.get("mean_dollars"), previous=p.get("previous_dollars"),
                volume_fp=c.get("volume_fp"), open_interest_fp=c.get("open_interest_fp"),
                yes_bid_open=b.get("open_dollars"), yes_bid_close=b.get("close_dollars"),
                yes_ask_open=a.get("open_dollars"), yes_ask_close=a.get("close_dollars"))


def dedupe_csv(path):
    """Drop repeated header rows and exact duplicate rows (a resumed pull can append both)."""
    if not os.path.exists(path):
        return
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    n0 = len(df)
    df = df[df.iloc[:, 0] != df.columns[0]].drop_duplicates()
    df.to_csv(path, index=False)
    if len(df) != n0:
        print(f"  de-duplicated {path}: {n0} -> {len(df)} rows")


def pull_kalshi():
    os.makedirs(KOUT, exist_ok=True)

    # 1. the series that hold House and Senate race markets
    print("listing all series ...")
    series = get(f"{BASE}/series", {"limit": 5000})["series"]
    cand = [x["ticker"] for x in series
            if x.get("category") == "Elections"
            and (re.search(r"house|senate|congress", x.get("title", ""), re.I)
                 or re.match(r"^KX?(HOUSE|SENATE)", x["ticker"]) or x["ticker"].endswith("SENATE"))
            and not EXCLUDE.search(x.get("title", ""))]
    print(f"  {len(series)} series on the exchange, {len(cand)} House/Senate-related")

    # 2. every event (with nested markets) in those series
    events = []
    for i, st in enumerate(cand, 1):
        evs = paged(f"{BASE}/events", "events", {"series_ticker": st, "with_nested_markets": "true"})
        for e in evs:
            e["_series"] = st
        events += evs
        if i % 25 == 0:
            print(f"  events: {i}/{len(cand)} series, {len(events)} events so far")

    # 3. keep 2026 general-election race events, parse a race key
    races = []
    for e in events:
        if e["event_ticker"] in ("KXCLOSESTSENATE-27JAN03",) or e["event_ticker"].startswith("KXUSINDEPENDENTCONGRESS"):
            continue
        if not (is_race(e) or e["event_ticker"] == "KXALASKAHOUSE-26") or not is_2026(e):
            continue
        meta = race_key(e)
        if meta is None or meta["state"] is None:
            continue
        e.update(meta)
        races.append(e)

    # some races have both a party-based event and a "(Person)" event: flag the party one as primary
    by_key = {}
    for e in races:
        by_key.setdefault(e["race_key"], []).append(e)
    for key, lst in by_key.items():
        lst.sort(key=lambda e: (len(e.get("markets") or []) == 0, e["person_market"]))
        for j, e in enumerate(lst):
            e["primary_event_for_race"] = (j == 0)

    ev_rows = [{k: v for k, v in e.items() if k != "markets"} | {"n_markets": len(e.get("markets") or [])} for e in races]
    pd.DataFrame(ev_rows).to_csv(f"{KOUT}/kalshi_events_raw.csv", index=False)
    print(f"  {len(races)} race events -> {len(by_key)} distinct races "
          f"({sum(1 for k in by_key if k.startswith('H-'))} House, {sum(1 for k in by_key if k.startswith('SEN-'))} Senate)")

    # 4. per-contract detail + daily candles (Jul 1 - Nov 5) + hourly candles (Nov 2-3)
    D0, D1 = ts("2026-07-01T00:00:00"), ts("2026-11-05T12:00:00")
    H0, H1 = ts("2026-11-02T05:00:00"), ts("2026-11-04T05:00:00")   # 00:00 ET Nov 2 -> 00:00 ET Nov 4
    mk_path = f"{KOUT}/kalshi_markets_raw.csv"
    cd_path = f"{KOUT}/kalshi_candles_daily_raw.csv"
    ch_path = f"{KOUT}/kalshi_candles_hourly_raw.csv"
    done = set(pd.read_csv(mk_path)["ticker"]) if os.path.exists(mk_path) else set()
    targets = [(e, m) for e in races for m in (e.get("markets") or [])]
    print(f"pulling {len(targets)} contracts ({len(done)} already on disk) ...")

    mk_cols = list(pd.read_csv(mk_path, nrows=0).columns) if os.path.exists(mk_path) else None
    for i, (e, m) in enumerate(targets, 1):
        t = m["ticker"]
        if t in done:
            continue
        try:
            d = get(f"{BASE}/markets/{t}")["market"]
            cd = get(f"{BASE}/series/{e['_series']}/markets/{t}/candlesticks",
                     {"start_ts": D0, "end_ts": D1, "period_interval": 1440}).get("candlesticks", [])
            ch = get(f"{BASE}/series/{e['_series']}/markets/{t}/candlesticks",
                     {"start_ts": H0, "end_ts": H1, "period_interval": 60}).get("candlesticks", [])
        except Exception as ex:
            print("  !! ", t, ex)
            continue
        row = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in d.items()}
        row.update(race_key=e["race_key"], chamber=e["chamber"], state=e["state"], district=e["district"],
                   special=e["special"], person_market=e["person_market"],
                   primary_event_for_race=e["primary_event_for_race"], series_ticker=e["_series"],
                   event_title=e.get("title"))
        if mk_cols is None:
            mk_cols = list(row.keys())
        # header only when the file does not exist yet (checked per file, so a resumed pull never repeats it)
        pd.DataFrame([row]).reindex(columns=mk_cols).to_csv(mk_path, mode="a", header=not os.path.exists(mk_path), index=False)
        pd.DataFrame([flat_candle(c, t, 1440) for c in cd]).to_csv(cd_path, mode="a", header=not os.path.exists(cd_path), index=False)
        pd.DataFrame([flat_candle(c, t, 60) for c in ch]).to_csv(ch_path, mode="a", header=not os.path.exists(ch_path), index=False)
        done.add(t)
        if i % 50 == 0:
            print(f"  {i}/{len(targets)}")

    for p in (mk_path, cd_path, ch_path):
        dedupe_csv(p)

    print("Kalshi done. files in data/raw/kalshi/")


# =====================================================================================
# WIKIPEDIA RESULTS
# =====================================================================================
ROUT = "data/raw/results"
H = {"User-Agent": "stat139-final-project (student research; contact via Harvard email)"}
W = "https://en.wikipedia.org/wiki/"

STATES = ['Alabama','Alaska','Arizona','Arkansas','California','Colorado','Connecticut','Delaware',
          'Florida','Georgia','Hawaii','Idaho','Illinois','Indiana','Iowa','Kansas','Kentucky',
          'Louisiana','Maine','Maryland','Massachusetts','Michigan','Minnesota','Mississippi',
          'Missouri','Montana','Nebraska','Nevada','New Hampshire','New Jersey','New Mexico',
          'New York','North Carolina','North Dakota','Ohio','Oklahoma','Oregon','Pennsylvania',
          'Rhode Island','South Carolina','South Dakota','Tennessee','Texas','Utah','Vermont',
          'Virginia','Washington','West Virginia','Wisconsin','Wyoming']
SENATE_STATES = ['Alabama','Alaska','Arkansas','Colorado','Delaware','Georgia','Idaho','Illinois','Iowa',
                 'Kansas','Kentucky','Louisiana','Maine','Massachusetts','Michigan','Minnesota',
                 'Mississippi','Montana','Nebraska','New Hampshire','New Jersey','New Mexico',
                 'North Carolina','Oklahoma','Oregon','Rhode Island','South Carolina','South Dakota',
                 'Tennessee','Texas','Virginia','West Virginia','Wyoming']
SENATE_SPECIALS = ['Ohio', 'Florida']


def clean(s):
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def parse_page(html, page, url, state, chamber):
    """Walk the page in order; return labeled rows from every results-style table.
    For a typical Wikipedia results table: c0 = party colour cell (blank), c1 = party,
    c2 = candidate, c3 = votes, c4 = %. 'Total votes' rows etc. are kept; filter later."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    body = soup.find("div", class_="mw-parser-output") or soup
    rows, heads = [], {"h2": "", "h3": "", "h4": ""}
    t_idx = 0
    for el in body.descendants:
        if getattr(el, "name", None) in ("h2", "h3", "h4"):
            txt = re.sub(r"\[edit\]$", "", clean(el.get_text())).strip()
            heads[el.name] = txt
            if el.name == "h2":
                heads["h3"] = heads["h4"] = ""
            elif el.name == "h3":
                heads["h4"] = ""
        elif getattr(el, "name", None) == "table":
            if "wikitable" not in " ".join(el.get("class", [])):
                continue
            header_txt = clean(" ".join(th.get_text() for th in el.find_all("th")))
            if not re.search(r"Candidate", header_txt, re.I) or not re.search(r"Votes|%", header_txt, re.I):
                continue
            cap = el.find("caption")
            caption = clean(cap.get_text()) if cap else ""
            t_idx += 1
            for r_idx, tr in enumerate(el.find_all("tr")):
                cells = [clean(td.get_text()) for td in tr.find_all(["td", "th"])]
                if not cells:
                    continue
                row = dict(chamber=chamber, page=page, page_url=url, state=state, h2=heads["h2"], h3=heads["h3"],
                           h4=heads["h4"], caption=caption, table_index=t_idx, row_index=r_idx)
                for i in range(8):
                    row[f"c{i}"] = cells[i] if i < len(cells) else ""
                row["n_cells"] = len(cells)
                rows.append(row)
    return rows


def pull_results():
    os.makedirs(ROUT, exist_ok=True)
    house_pages = [(f"house_2026_{s}", W + f"2026_United_States_House_of_Representatives_elections_in_{s.replace(' ', '_')}", s)
                   for s in STATES]
    senate_pages = [(f"senate_2026_{s}", W + f"2026_United_States_Senate_election_in_{s.replace(' ', '_')}", s)
                    for s in SENATE_STATES]
    senate_pages += [(f"senate_2026_{s}_special", W + f"2026_United_States_Senate_special_election_in_{s}", s)
                     for s in SENATE_SPECIALS]
    rows = []
    for chamber, pages in (("House", house_pages), ("Senate", senate_pages)):
        print(f"{chamber} ...")
        for page, url, state in pages:
            r = requests.get(url, headers=H, timeout=60)
            if r.status_code != 200:
                print(f"  !! missing: {url}")
                continue
            new = parse_page(r.text, page, url, state, chamber)
            print(f"  {page}: {len(new)} rows from {len({x['table_index'] for x in new})} tables")
            rows += new
            time.sleep(1.0)
    out = f"{ROUT}/results_2026_raw.csv"
    pd.DataFrame(rows).to_csv(out, index=False)
    print(f"wrote {out} ({len(rows)} rows)")


# =====================================================================================
if __name__ == "__main__":
    args = sys.argv[1:]
    do_kalshi = "--kalshi" in args or not ("--results" in args)
    do_results = "--results" in args or not ("--kalshi" in args)
    if do_kalshi:
        pull_kalshi()
    if do_results:
        pull_results()
