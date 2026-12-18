from valueworkbench import news as N
from valueworkbench.store import Store

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Rollins to acquire Saela for $350 million - Reuters</title><link>https://x/1</link>
<pubDate>Mon, 15 Dec 2026 10:00:00 GMT</pubDate><source>Reuters</source><description>Deal adds pest control routes.</description></item>
<item><title>Rollins to acquire Saela for $350 million - Bloomberg</title><link>https://x/2</link>
<pubDate>Mon, 15 Dec 2026 11:00:00 GMT</pubDate><source>Bloomberg</source></item>
<item><title>Rollins announces $1 billion share repurchase authorization</title><link>https://x/3</link>
<pubDate>Tue, 16 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>Rollins shares fell 6% after termite claims update</title><link>https://x/4</link>
<pubDate>Wed, 17 Dec 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""

ACTIVE = {"eps": 1.20, "tax": 0.25, "shares": 485e6, "margin": 0.22, "materiality": 0.05, "price": 55.0}
FACTORS = [{"text": "Termite damage claims", "keywords": "termite, claims", "E": 4, "P": 3, "I": 3, "C": 3},
           {"text": "Acquisition pace", "keywords": "acquire, acquisition", "E": 3, "P": 4, "I": 3, "C": 2}]


def test_parse_dedupe_and_bins():
    items = N.dedupe(N.parse_feed(RSS, "Google News"))
    assert len(items) == 3                              # two outlets, one story
    deal = next(i for i in items if "Saela" in i["title"])
    assert set(deal["sources"]) == {"Reuters", "Bloomberg"}
    crit = [0, 1]
    bins = N.bin_items(items, FACTORS, crit, ACTIVE, 3.5e9)
    by = {r["title"][:12]: k for k, rows in bins.items() for r in rows}
    # $1bn buyback at $55 = 18.2M shares of 485M -> +3.9% EPS: below 5%
    buy = next(r for rows in bins.values() for r in rows if "repurchase" in r["title"])
    assert buy["tags"]["zone"] == "O-shares" and abs(buy["impact"]["pct"] - 0.039) < 0.002
    assert by["Rollins anno"] == "below"
    # deal price is not revenue: unsized, but it hits a critical factor
    assert by["Rollins to a"] == "unsized"
    assert deal_candidate(bins) == "$350 million"
    # a stock move is never used as a size
    move = next(r for rows in bins.values() for r in rows if "fell" in r["title"])
    assert move["tags"]["size"] is None and move["tags"]["candidate"] == ""


def deal_candidate(bins):
    return next(r for r in bins["unsized"] if "Saela" in r["title"])["tags"]["candidate"]


def test_overrides_and_8k_priors(tmp_path):
    s = Store(tmp_path / "w.db")
    filings = [{"form": "8-K", "filed": "2099-01-05", "items": "2.05,9.01", "url": "https://sec/a"},
               {"form": "8-K", "filed": "2099-01-06", "items": "2.02,9.01", "url": "https://sec/b"}]
    items = N.dedupe(N.from_8ks(filings, "2000-01-01"))
    s.save_news("1", items)
    got, ovs = s.news("1")
    bins = N.bin_items(got, [], [], ACTIVE, 3.5e9, overrides=ovs)
    assert [r["url"] for r in bins["unsized"]] == ["https://sec/a"]      # 2.05 exit costs: prior
    assert [r["url"] for r in bins["below"]] == ["https://sec/b"]
    # he sizes the restructuring: $40mm cost -> -40*0.75/485/1.20 = -5.2%
    key = bins["unsized"][0]["key"]
    s.set_news_override("1", key, {"size": 40.0, "unit": "$mm cost"}, 0.05)
    got, ovs = s.news("1")
    bins = N.bin_items(got, [], [], ACTIVE, 3.5e9, overrides=ovs)
    assert abs(bins["material"][0]["impact"]["pct"] + 0.0515) < 0.001
    s.set_news_override("1", key, {"verdict": "not material"}, 0.05)
    bins = N.bin_items(*[s.news("1")[0], [], [], ACTIVE, 3.5e9], overrides=s.news("1")[1])
    assert len(bins["below"]) == 2


def test_size_rules():
    r = N.extract_size("Company raises prices 4% across its service lines")
    assert r["zone"] == "P" and r["size"] == 4.0
    r = N.extract_size("Restructuring plan", "The company expects a charge of $25 million. It also targets annual savings of $10 million.")
    assert r["zone"] == "OC" and r["size"] == 25.0 and r["recurring"] is False
    assert N.parse_yahoo([{"content": {"title": "T", "pubDate": "2026-12-01T10:00:00Z",
                                       "canonicalUrl": {"url": "u"}, "provider": {"displayName": "Motley"}}}])[0] == \
        {"title": "T", "url": "u", "summary": "", "date": "2026-12-01", "sources": ["Motley"]}
