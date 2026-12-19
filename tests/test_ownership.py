from datetime import date

from valueworkbench import ownership as O

F4 = """<?xml version="1.0"?><ownershipDocument><issuer><issuerCik>1</issuerCik></issuer>
<reportingOwner><reportingOwnerId><rptOwnerCik>9</rptOwnerCik><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>CFO</officerTitle>
</reportingOwnerRelationship></reportingOwner><aff10b5One>0</aff10b5One>
<nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>2026-06-01</value></transactionDate>
<transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>{sh}</value></transactionShares>
<transactionPricePerShare><value>40</value></transactionPricePerShare>
<transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
<postTransactionAmounts><sharesOwnedFollowingTransaction><value>5000</value></sharesOwnedFollowingTransaction>
</postTransactionAmounts></nonDerivativeTransaction></nonDerivativeTable>
<footnotes><footnote id="F1">{fn}</footnote></footnotes></ownershipDocument>"""

DG = """<?xml version="1.0"?><edgarSubmission xmlns="http://www.sec.gov/edgar/schedule13D"><formData><coverPageHeader>
<issuerInfo><issuerCusips><issuerCusipNumber>775711104</issuerCusipNumber></issuerCusips></issuerInfo></coverPageHeader>
<reportingPersons><reportingPersonInfo><reportingPersonName>Family Trust</reportingPersonName>
<aggregateAmountOwned>160000000.00</aggregateAmountOwned><percentOfClass>33.3</percentOfClass></reportingPersonInfo>
</reportingPersons></formData></edgarSubmission>"""

F13 = """<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
<infoTable><nameOfIssuer>ROLLINS INC</nameOfIssuer><cusip>775711104</cusip><value>1000</value>
<shrsOrPrnAmt><sshPrnamt>30</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
<infoTable><nameOfIssuer>ROLLINS INC</nameOfIssuer><cusip>775711104</cusip><value>500</value>
<shrsOrPrnAmt><sshPrnamt>15</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
<infoTable><nameOfIssuer>OTHER CO</nameOfIssuer><cusip>123456789</cusip><value>9</value>
<shrsOrPrnAmt><sshPrnamt>1</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable></informationTable>"""


def test_form4_and_summary():
    buy = O.parse_form4(F4.format(code="P", sh=1000, fn=""), {"index": "u", "filed": "2026-06-02"})[0]
    assert buy["role"] == "CFO, Director" and buy["value"] == 40000 and not buy["plan"]
    sale = O.parse_form4(F4.format(code="S", sh=500, fn="Sold under a Rule 10b5-1 trading plan."))[0]
    assert sale["plan"]
    joint = dict(buy, owner="Doe Holdings LLC")
    others = [dict(buy, owner=f"Person {i}", date=f"2026-06-{10 + i}") for i in range(2)]
    s = O.summarise([buy, joint, sale] + others, today=date(2026, 12, 1))
    assert s["buy_value_12m"] == 40000 * 3            # joint filing counted once
    assert s["sell_plan_12m"] == 20000
    assert len(s["clusters"]) == 1 and len(s["clusters"][0]["people"]) == 3
    kept = [t for t in s["txns"] if t["date"] == "2026-06-01" and t["code"] == "P"]
    assert len(kept) == 1 and len(kept[0]["also"]) == 1


def test_13dg_and_13f():
    d = O.parse_13dg(DG)
    assert d["cusip"] == "775711104" and abs(d["holders"][0]["pct"] - 0.333) < 1e-9
    rows = O.parse_13f(F13)
    assert O.position(rows, "775711104", "")["shares"] == 45
    assert O.position(rows, "", "Rollins, Inc.")["value"] == 1500
    assert O.raw_url({"url": "https://x/a/b/xslF345X06/f.xml", "doc": "xslF345X06/f.xml"}) == "https://x/a/b/f.xml"


def test_insider_txns_concurrent_cached_and_partial(tmp_path, monkeypatch):
    import threading
    import time as _t
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setattr(O, "_LIMITER", O._RateLimiter(1000))
    today = date.today().isoformat()
    filings = [{"form": "4", "filed": today, "accn": f"0000-{i:02d}", "url": f"https://x/{i}/xslF345X05/f.xml",
                "doc": "xslF345X05/f.xml", "index": f"u{i}"} for i in range(30)]
    filings.append({"form": "4", "filed": "2001-01-01", "accn": "old", "url": "https://x/o/f.xml", "doc": "f.xml"})
    calls, threads = [], set()

    class C(O.OwnershipClient):
        def _get(self, url):
            calls.append(url)
            threads.add(threading.get_ident())
            _t.sleep(0.01)
            if "/7/" in url:
                raise OSError("boom")
            return F4.format(code="P", sh=int(url.split("/")[3]) + 1, fn="").encode()

    c = C("test agent@example.com")
    assert c.insider_txns(filings, cache_only=True) == ([], [], 30)
    parts, prog = [], []
    tx, errors, missing = c.insider_txns(filings, partial=parts.append, progress=lambda i, n: prog.append(n))
    assert len(calls) == 30 and len(threads) > 1            # concurrent, old filing outside the lookback skipped
    assert [t["shares"] for t in tx] == [i + 1 for i in range(30) if i != 7]   # filing order kept
    assert errors == ["0000-07: OSError"] and missing == 0 and parts and prog == [30] * 30
    calls.clear()
    tx2, _e, missing = c.insider_txns(filings, cache_only=True)
    assert tx2 == tx and missing == 1 and not calls           # saved copies only, nothing refetched
    c.insider_txns(filings)
    assert calls == [O.raw_url(filings[7])]                   # only the failed one is retried


def test_rate_limiter_spaces_requests():
    import time as _t
    lim = O._RateLimiter(50)
    t0 = _t.monotonic()
    for _ in range(11):
        lim.wait()
    assert _t.monotonic() - t0 >= 0.15     # 10 gaps of 20 ms; Windows sleep granularity is ~15 ms
