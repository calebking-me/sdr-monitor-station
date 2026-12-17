"""Trunking system configurations: talkgroup and site lists per plugin, RadioReference channel plans, CSV
export / import, which configuration a control channel belongs to, and following calls per system."""

import csv
import io

from sdrscanner.config import AppConfig, ChannelConfig
from sdrscanner.trunking import (
    MAX_LISTS, FollowRouter, Site, SiteDB, Talkgroup, TalkgroupDB, TrunkLibrary, TrunkSettings, make_lookup,
    parse_channel_plan,
)

# TN Homeland Security District 7, site 014 (Clarksville West), as copied from RadioReference.
CLARKSVILLE_WEST = "453.400c\t452.4375\t453.125\t453.475\t461.7875\t462.1375\t463.2625\t463.2875\t464.150"


def test_radioreference_frequencies_become_a_numbered_channel_plan():
    plan, control, bad = parse_channel_plan(CLARKSVILLE_WEST)
    assert not bad
    assert plan[0] == [1, 453_400_000.0] and plan[1] == [2, 452_437_500.0] and plan[-1] == [9, 464_150_000.0]
    assert [n for n, _ in plan] == list(range(1, 10)) and control == [453_400_000.0]
    # Numbered from another first channel; also spaces, commas or one per line.
    plan, _, _ = parse_channel_plan(CLARKSVILLE_WEST.replace("\t", "\n"), first=0)
    assert plan[0] == [0, 453_400_000.0] and plan[-1][0] == 8
    # Numbered channels and ranges as typed from a licence; junk is reported.
    plan, control, bad = parse_channel_plan("1=451.0125, 2 = 451.025c; 10-12=452.000/6.25, junk, 5-3=451, 20=9999")
    assert plan == [[1, 451_012_500.0], [2, 451_025_000.0], [10, 452_000_000.0], [11, 452_006_250.0],
                    [12, 452_012_500.0]]
    assert control == [451_025_000.0] and bad == ["junk", "5-3=451", "20=9999"]


def test_channel_plans_paste_as_a_site_or_a_site_table_and_round_trip_as_csv():
    db = SiteDB()
    n, problems = db.import_any(CLARKSVILLE_WEST, "TN HSD 7", numbered=True, name="Clarksville West", site=14)
    assert n == 1 and not problems
    (x,) = db.sites
    assert (x.site, x.name, x.system) == (14, "Clarksville West", "TN HSD 7")
    assert x.channels()[1] == 453_400_000.0 and x.control == [453_400_000.0] and len(x.plan) == 9
    # Pasting the same site again replaces it; the site table (several sites) is numbered per site.
    db.import_any(CLARKSVILLE_WEST.replace("464.150", "464.175"), "TN HSD 7", numbered=True,
                  name="Clarksville West", site=14)
    assert len(db.sites) == 1 and db.sites[0].channels()[9] == 464_175_000.0
    table = ("Site\tName\tCounty\tFreqs\n"
             "014 (E)\tClarksville West\tMontgomery\t453.400c\t452.4375\n"
             "015 (F)\tClarksville East\tMontgomery\t451.1000c\t452.2000\t453.3000\n")
    t = SiteDB()
    n, _ = t.import_any(table, "TN HSD 7", numbered=True)
    assert n == 2 and t.sites[1].channels() == {1: 451_100_000.0, 2: 452_200_000.0, 3: 453_300_000.0}
    # Export, then import the file back: the same sites and plans (formula-like text is made safe).
    t.sites[0].name = "=cmd|' /C calc'!A0"
    text = SiteDB.export_csv(t.sites, numbered=True)
    assert "'=cmd" in text and "1=453.40000c" in text
    back = SiteDB()
    assert back.import_any(text, numbered=True) == (2, [])
    assert back.to_list() == t.to_list()
    # P25 sites (no channel plan) round trip too.
    p25 = SiteDB()
    p25.import_text("RFSS\tSite\tName\tCounty\tFreqs\n1 (1)\t010 (A)\tKnoxville\tKnox\t851.0125c\t851.2625\n",
                    "TACN", 0x2A5)
    again = SiteDB()
    again.import_any(SiteDB.export_csv(p25.sites))
    assert again.to_list() == p25.to_list() and again.sites[0].sysid == 0x2A5


def test_talkgroup_csv_export_imports_back():
    groups = [Talkgroup(100, name="Fire Disp", tag="Fire", category="County", priority=2, record=True, alert=True,
                        receiver=2, audio_device="Left"),
              Talkgroup(200, name="+danger", lockout=True, encrypted=True, count=5, last_seen=1.7e9)]
    text = TalkgroupDB.export_csv(groups)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert rows[0]["Hex"] == "64" and rows[1]["Alpha Tag"] == "'+danger" and rows[1]["Heard"] == "5"
    db = TalkgroupDB()
    n, problems = db.import_csv(text)
    assert n == 2 and not problems
    a, b = db.get(100), db.get(200)
    assert (a.name, a.tag, a.category, a.priority, a.record, a.alert, a.receiver, a.audio_device) == \
        ("Fire Disp", "Fire", "County", 2, True, True, 2, "Left")
    assert (b.name, b.lockout, b.encrypted, a.lockout, a.encrypted) == ("+danger", True, True, False, False)


def _two_systems() -> TrunkLibrary:
    lib = TrunkLibrary()
    for name, sysid, cc, tg_name in (("TACN", 0x2A5, 851.0125e6, "THP"), ("City", 0x3B1, 856.2e6, "City Fire")):
        tl = lib.add_talkgroup_list(name, "p25")
        tl.groups.by_tg[100] = Talkgroup(100, name=tg_name, priority=1 if name == "City" else 5)
        sl = lib.add_site_list(name, "p25")
        sl.sites.sites.append(Site(10, 1, f"{name} site", system=name, sysid=sysid, freqs=[cc], control=[cc]))
        lib.add_system(name, "p25", tl.id, sl.id)
    return lib


def test_each_control_channel_uses_its_own_system_configuration():
    lib = _two_systems()
    tacn, city = lib.systems
    assert lib.resolve("p25", frequency=856.2e6) is city
    assert lib.resolve("p25", sysid=0x2A5, rfss=1, site=10) is tacn
    assert lib.resolve("p25", frequency=999e6) is tacn                 # unknown: the first ticked one
    assert lib.resolve("nxdn", frequency=856.2e6) is None             # another plugin's systems
    cfg = AppConfig()
    cfg.trunk_systems = lib
    look = make_lookup(lambda: cfg)
    sys_city = look("system", {"frequency": 856.2e6}, "p25")
    assert sys_city == {"id": city.id, "name": "City"}
    assert look("talkgroup", {"tg": 100, "system": city.id}, "p25")["name"] == "City Fire"
    assert look("talkgroup", {"tg": 100, "system": tacn.id}, "p25")["name"] == "THP"
    assert look("talkgroup", 100, "p25")["name"] == "THP"             # no system given: the first that has it
    assert look("site", {"system": city.id, "frequency": 856.2e6}, "p25")["name"] == "City site"
    city.enabled = False                                               # unticked: not used any more
    assert look("system", {"frequency": 856.2e6}, "p25")["id"] == tacn.id
    assert look("talkgroup", {"tg": 100, "system": city.id}, "p25")["name"] == "THP"


class _Engine:
    def __init__(self, center):
        self.center, self.sample_rate, self.running, self.follow_tune = center, 2.4e6, True, False
        self.started, self.ended, self.follow_ended = [], [], []

    def follow_start(self, fid, cfg, hold):
        self.started.append((fid, cfg))

    def follow_end(self, fid):
        self.ended.append(fid)


class _PM:
    def __init__(self):
        self.reqs, self.ended = [], []

    def take_follow_requests(self):
        out, self.reqs = self.reqs, []
        return out

    def follow_ended(self, fid):
        self.ended.append(fid)


def _req(fid, tg, system=None, plugin="p25"):
    return ("start", {"id": fid, "plugin": plugin, "frequency": 852e6, "mode": "FM", "bandwidth": 12500.0,
                      "label": f"TG {tg} ← 1", "record": False, "audio_device": "", "hold": 1.0,
                      "decoders": [plugin], "talkgroup": tg, "source": 1, "system": system})


def test_followed_calls_use_the_talkgroups_of_their_system():
    cfg = AppConfig()
    cfg.trunk_systems = lib = _two_systems()
    tacn, city = lib.systems
    cfg.trunking = TrunkSettings(max_follows=8)
    e, pm = _Engine(852e6), _PM()
    r = FollowRouter(pm, lambda: [e], lambda: cfg, lambda t: None)
    pm.reqs = [_req("a", 100, city.id), _req("b", 100, tacn.id), _req("c", 555, city.id)]
    r.tick()
    names = [c.name for _, c in e.started]
    assert names == ["City Fire", "THP", "TG 555 ← 1"]
    assert lib.talkgroups_for(city).get(555).unknown                  # heard on City: listed there
    assert lib.talkgroups_for(tacn).get(555) is None
    assert lib.talkgroups_for(city).get(100).count == 1 and lib.talkgroups_for(tacn).get(100).count == 1
    # Locked out in one system only.
    lib.talkgroups_for(city).get(100).lockout = True
    pm.reqs = [_req("d", 100, city.id), _req("e", 100, tacn.id)]
    r.tick()
    assert "d" in pm.ended and e.started[-1][0] == "e"
    # Unknown talkgroups not followed when asked, even when they aren't listed.
    cfg.trunking = TrunkSettings(follow_unknown=False, log_unknown=False)
    pm.reqs = [_req("f", 777, city.id)]
    r.tick()
    assert "f" in pm.ended and lib.talkgroups_for(city).get(777) is None


def test_library_storage_migration_and_limits():
    lib = _two_systems()
    lib.systems[1].enabled = False
    back = TrunkLibrary.from_dict(lib.to_dict())
    assert back.to_dict() == lib.to_dict()
    # Junk: bad plugin names, ids and references are dropped or replaced.
    junk = TrunkLibrary.from_dict({
        "talkgroup_lists": [{"id": "../x", "name": "A", "plugin": "p25", "talkgroups": [{"tg": 1}]},
                            {"id": "t2", "name": "B", "plugin": "Evil Plugin!"}, "nonsense"],
        "site_lists": [{"id": "s1", "name": "", "plugin": "nxdn", "sites": [{"site": 1, "plan": [[1, 451e6], [1, 452e6],
                                                                                         ["x", 1], [2, 1e20]]}]}],
        "systems": [{"name": "S", "plugin": "p25", "talkgroups": "missing", "sites": "s1", "enabled": "yes"}] * 3})
    assert len(junk.talkgroup_lists) == 1 and junk.talkgroup_lists[0].id != "../x"
    assert junk.site_lists[0].name == "Sites" and junk.site_lists[0].sites.sites[0].plan == [[1, 451e6]]
    assert all(s.talkgroups == "" and s.sites == "s1" and s.enabled for s in junk.systems)
    assert len({s.id for s in junk.systems}) == 3
    big = TrunkLibrary.from_dict({"systems": [{"name": "S", "plugin": "p25"}] * (MAX_LISTS + 5)})
    assert len(big.systems) == MAX_LISTS
    # A profile from before: its sites make a configuration per system name, sharing the talkgroups.
    d = AppConfig().to_dict()
    del d["trunk_systems"]
    d["talkgroups"] = [{"tg": 1, "name": "One"}]
    d["sites"] = [{"site": 1, "system": "TACN"}, {"site": 2, "system": "City"}]
    old = AppConfig.from_dict(d)
    assert [s.name for s in old.trunk_systems.systems] == ["TACN", "City"]
    assert len({s.talkgroups for s in old.trunk_systems.systems}) == 1
    # ... owned by DMR when only DMR channels used them.
    d["channels"] = [ChannelConfig(name="TIII", frequency=451e6, decoders=["dmr"]).__dict__]
    assert {s.plugin for s in AppConfig.from_dict(d).trunk_systems.systems} == {"dmr"}


def test_unknown_talkgroups_go_to_a_new_configuration_only_when_there_is_none():
    lib = TrunkLibrary()
    db = lib.unknown_target("nxdn")
    assert db is not None and [s.name for s in lib.systems_of("nxdn")] == ["NXDN system"]
    assert lib.unknown_target("nxdn") is db
    lib.systems_of("nxdn")[0].enabled = False
    assert lib.unknown_target("nxdn") is None                         # turned off: left alone


def test_edits_of_one_plugin_keep_the_others_and_the_calls_counted_meanwhile():
    from sdrscanner.gui.trunkpages import TrunkEdit, apply_trunk_edit
    live = _two_systems()
    other = live.add_talkgroup_list("DMR", "dmr")
    edit = TrunkEdit("p25", live.copy(), TrunkSettings())
    edit.library.talkgroup_lists[0].groups.by_tg[100].name = "THP Dispatch"
    edit.library.remove_site_list(edit.library.site_lists[1].id)
    live.talkgroup_lists[0].groups.by_tg[100].count = 7               # a call while the dialog was open
    other.groups.by_tg[5] = Talkgroup(5, unknown=True)               # heard by DMR meanwhile
    out = apply_trunk_edit(live, edit)
    tg = out.find_talkgroup("p25", 100)
    assert tg.name == "THP Dispatch" and tg.count == 7
    assert len(out.site_lists_of("p25")) == 1 and out.systems[1].sites == ""
    assert out.talkgroup_list(other.id).groups.get(5) is not None
