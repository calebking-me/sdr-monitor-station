"""DMR Tier III trunking: CSBK grants, the channel plan, and following grants on another receiver."""

from __future__ import annotations

from dmr import DmrPlugin, discriminator
from dmr import codec as C
from dmr.plugin import parse_channel_plan
from sdrscanner.plugins.testing import FakeHost, feed


def test_csbk_roundtrip_and_parse():
    g = C.make_grant(lpcn=7, lsn=1, target=9, source=2345678, emergency=True)
    info = C.csbk_encode(g)
    raw = C.csbk_check(info)
    assert raw == g
    p = C.parse_csbk(raw)
    assert p["grant"] == "talkgroup voice" and p["lpcn"] == 7 and p["lsn"] == 1 and p["dst"] == 9
    assert p["src"] == 2345678 and p["emergency"] and p["group"]
    bad = list(info)
    bad[20] ^= 1
    assert C.csbk_check(bad) is None
    assert C.parse_csbk(bytes((0x3E, 0x10)) + bytes(8))["vendor"].startswith("Motorola")


def test_channel_plan_parsing():
    assert parse_channel_plan("1=451.0125, 2=451.5125; x=1, 3=99999, 4=") == {1: 451012500, 2: 451512500}


class _TrunkHost(FakeHost):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.follows = []

    def follow(self, frequency, mode="FM", bandwidth=12500.0, label="", record=False, audio_device="", hold=2.0,
               decoders=(), talkgroup=None, source=None):
        self.follows.append((frequency, label, talkgroup, source))
        return f"f{len(self.follows)}"


def test_dmr_plugin_follows_tier3_grants():
    host = _TrunkHost(DmrPlugin, follow=True, channel_plan="7=451.5125")
    p = DmrPlugin(host)
    grant = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(7, 0, 9, 3100123)), "bs_data")
    other = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(8, 1, 91, 5)), "bs_data")
    slot1 = [grant] * 6 + [other] * 3
    feed(p, discriminator(C.repeater_symbols(slot1, [C.idle_burst(1)] * 9, cc=1), lead=3000, noise=0.1),
         name="Control")
    p.stop()
    assert host.follows == [(451512500, "TG 9 ← 3100123", 9, 3100123)]       # once, though repeated
    rows = [r for r in host.records if str(r.get("type", "")).startswith("grant")]
    assert {r["to"] for r in rows} == {9, 91}
    assert any("not in the channel plan" in r["status"] for r in rows if r["to"] == 91)


def test_dmr_grants_not_followed_unless_enabled():
    host = _TrunkHost(DmrPlugin, channel_plan="7=451.5125")
    p = DmrPlugin(host)
    grant = C.data_burst(1, C.DT_CSBK, C.csbk_encode(C.make_grant(7, 0, 9, 1)), "bs_data")
    feed(p, discriminator(C.repeater_symbols([grant] * 4, [], cc=1), lead=3000))
    p.stop()
    assert not host.follows and any(str(r.get("type")).startswith("grant") for r in host.records)
