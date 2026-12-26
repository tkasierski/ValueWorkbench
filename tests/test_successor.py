"""A listed company that moved to a new SEC record (SYY in December 2026)."""
import copy

import pytest

from valueworkbench.config import Settings
from valueworkbench.edgar import successor as S
from valueworkbench.edgar.client import EdgarError, RawFacts
from valueworkbench.store import Store
from valueworkbench.workspace import load_company, with_predecessor

OLD, NEW = "0000084839", "0009999999"
SYSCO = ("<p>This Current Report establishes Sysco Holdings Corporation as the successor issuer to Sysco Corporation "
         "pursuant to Rule 12g-3(a) under the Exchange Act.</p>")
BLK = ("<p>by and among BlackRock, Inc. (formerly known as BlackRock Funding, Inc.), a Delaware corporation (&#8220; New "
       "BlackRock &#8221;), BlackRock Finance, Inc. (formerly known as BlackRock, Inc.), a Delaware corporation (&#8220; "
       "Old BlackRock &#8221;). New BlackRock is the successor issuer to Old BlackRock pursuant to Rule 12g-3(a)</p>")


def test_reads_the_notice():
    assert S.read_notice(SYSCO) == ([], ["Sysco Corporation"])
    assert "BlackRock Finance, Inc." in S.read_notice(BLK)[1]
    assert "BlackRock Funding, Inc." not in S.read_notice(BLK)[1]        # that's the new one's old name
    assert S.read_notice("successor issuer to Old Co (CIK No. 0000012345)")[0] == ["0000012345"]
    assert S.plain_name("SYSCO CORP") == S.plain_name("Sysco Corporation") == "sysco"


class Client:
    """Rollins under a made-up new CIK that has filed nothing but the notice."""

    def __init__(self, payload, tmp_path, notice="successor issuer to Rollins, Inc. pursuant to Rule 12g-3"):
        self.payload, self.cache_dir, self.notice, self.asked = payload, tmp_path, notice, 0

    def lookup(self, text):
        return NEW, "ROL", "Rollins Holdings"

    def company_facts(self, cik, refresh=False):
        body = {OLD: self.payload, NEW: {"entityName": "Rollins Holdings", "facts": {}}}.get(cik)
        if body is None:
            raise EdgarError("no such company")
        return RawFacts(cik, copy.deepcopy(body), "2026-12-18T03:00:00+00:00", "test://" + cik, cik, False)

    def filings(self, cik, max_age_days=1):
        f = {"accn": cik + "-1", "form": "8-K12B" if cik == NEW else "10-K", "filed": "2026-12-16", "doc": "a.htm",
             "url": "https://x/a.htm", "index": f"https://x/{cik}/i.htm", "items": ""}
        return [f]

    def older_filings(self, cik, pages=5):
        return []

    def profile(self, cik):
        return {}

    def _get(self, url):
        self.asked += 1
        if url.endswith("headers.html"):
            return (f"COMPANY CONFORMED NAME:\t\tRollins Holdings\n CENTRAL INDEX KEY:\t\t{NEW}\n"
                    f"COMPANY CONFORMED NAME:\t\tROLLINS INC\n CENTRAL INDEX KEY:\t\t{OLD}\n").encode()
        return self.notice.encode()


@pytest.fixture
def env(tmp_path, monkeypatch, rol_payload):
    monkeypatch.setenv("VALUEWORKBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("VALUEWORKBENCH_OFFLINE", "1")
    return Store(tmp_path / "w.db"), Settings(sec_user_agent="Test test@example.com"), Client(rol_payload, tmp_path)


def test_history_and_work_follow_the_company(env):
    store, s, client = env
    store.save_assumptions(OLD, "moat", {"verdict": "wide"})
    store.save_assumptions(OLD, "watch", {"saved": True})
    d = load_company("ROL", s, store, client=client, filings_fetcher=False)
    assert d.cik == NEW and d.predecessor["cik"] == OLD
    assert d.statements.value("Revenue", "FY2025") > 3e9
    assert {f["accn"] for f in d.filings} == {OLD + "-1", NEW + "-1"}
    warn = d.checks[0]
    assert warn.name == "New SEC record" and "NOT in these numbers" in warn.detail
    assert store.load_assumptions(NEW, "moat") == {"verdict": "wide"}
    assert store.load_assumptions(NEW, "watch")["saved"] and not store.load_assumptions(OLD, "watch")["saved"]


def test_the_answer_is_remembered(env):
    _store, s, client = env
    assert S.find(client, NEW)["cik"] == OLD
    asked = client.asked
    assert S.find(client, NEW)["cik"] == OLD and client.asked == asked


def test_never_guesses(env):
    _store, s, client = env
    client.notice = "successor issuer to Somebody Else, Inc. pursuant to Rule 12g-3"
    raw = client.company_facts(NEW)
    assert with_predecessor(client, raw, s) == (raw, None)


def test_long_history_is_left_alone(env):
    _store, s, client = env
    raw = client.company_facts(OLD)
    s.history_years = 5
    assert with_predecessor(client, raw, s) == (raw, None) and client.asked == 0


def test_adopt_never_overwrites(env):
    store, _s, _c = env
    store.save_assumptions(OLD, "moat", {"v": "old"})
    store.save_assumptions(NEW, "moat", {"v": "new"})
    store.set_override(OLD, "Capex", "FY2025", 50e6, "mine")
    store.adopt(OLD, NEW)
    store.adopt(OLD, NEW)
    assert store.load_assumptions(NEW, "moat") == {"v": "new"}
    assert len(store.current_overrides(NEW)) == 1
