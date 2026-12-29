"""Zapfköpfe: Nachrichten wie im Mitschnitt vom 29.12.2026."""
import time

import pytest

from cansniffer.capture import Capture, Frame
from cansniffer.db import Store
from cansniffer.ngt import NgtState, head_of, names_from_xml


def feed(st, ts, *msgs):
    for can_id, text in msgs:
        st.feed(Frame(ts, can_id, False, text.encode()))


def block(dev, parts, checksum):
    return [(p << 8 | dev, t) for p, t in zip((1, 2, 3, 2, 3, 2, 4), ["00000023", *parts, checksum])]


BEER_READY = ["ST169000", "40000000", "40000000", "00000000", "000"]


def items(st, head, now):
    return {i["key"]: i for i in st.snapshot(now)["heads"][head - 1]["items"]}


def test_head_numbers():
    assert [head_of(k) for k in (0x001, 0x01E, 0x01F, 0x079, 0x14B, 0x16A, 0x1E0)] == [1, 1, 2, 5, 12, 13, 16]


def test_list_is_complete_after_short_pause_and_replaces_old():
    st = NgtState({"16A": "0,25 Spezial"})
    assert not st.snapshot(1)["list_seen"]
    feed(st, 10, (0xFA, "KA00000"), (0xFA, "KA16E0E"), (0xFA, "KA16A02"), (0xFA, "KA07902"))
    assert not st.snapshot(10.1)["list_seen"]
    assert items(st, 13, 11)["16E"]["open"] == 14
    assert items(st, 13, 11)["16A"]["name"] == "0,25 Spezial"
    assert items(st, 5, 11)["079"]["open"] == 2
    feed(st, 20, (0xFA, "KA00000"), (0xFA, "KA16E0E"))
    assert set(items(st, 13, 21)) == {"16E"} and not items(st, 5, 21)


def test_status_block_all_keys_and_checksum():
    st = NgtState()
    feed(st, 1, *block(0x8D, BEER_READY, "000006EF"))
    assert {k: i["status"] for k, i in items(st, 13, 2).items()} == {"16A": "bereit", "16E": "bereit"}
    assert items(st, 13, 2)["16A"]["open"] is None  # Anzahl ist noch unbekannt
    feed(st, 3, *block(0x8D, ["ST169000", "00000000", "00000000", "00000000", "000"], "000006EF"))
    assert "16A" in items(st, 13, 4)  # falsche Prüfsumme wird verworfen


def test_pour_progress_ends_with_status_block():
    st = NgtState()
    feed(st, 1, (0x00D, "TA16A0"), (0x00D, "WK"), (0x00D, "TA16A1"), (0xFA, "SF16A38"))
    assert items(st, 13, 2)["16A"]["progress"] == 0x38 and items(st, 13, 2)["16A"]["status"] == "zapft"
    assert [p["head"] for p in st.snapshot(2)["presses"]] == [13]
    feed(st, 3, *block(0x8D, BEER_READY, "000006EF"))
    assert items(st, 13, 4)["16A"]["progress"] is None


@pytest.mark.parametrize("text", ["KA", "SF", "KAxyz01", "TA", "\xff"])
def test_garbage_is_ignored(text):
    NgtState().feed(Frame(1, 0xFA, False, text.encode("latin1")))


def test_own_frames_do_not_change_state(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    cap._dispatch(Frame(1, 0xFA, False, b"SF16A10"), own=True)
    assert not cap.ngt.pours


def test_names_from_xml(tmp_path):
    p = tmp_path / "linie.xml"
    p.write_bytes('<Linie Taste="872"> <ID> 872 </ID> <Name> Süß </Name></Linie><Linie Taste="874"> <Name> Linie 874 </Name></Linie>'
                  '<Linie Taste="257"> <Name> Alt </Name></Linie>'.encode("cp1252"))
    assert names_from_xml(p) == {"16A": "Süß"}


class _SilentBus:
    firmware = "test"

    def recv(self, timeout):
        time.sleep(0.01)

    def shutdown(self):
        pass


def test_bookings_survive_reopen_and_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(Capture, "_open_passive_capable", staticmethod(lambda *a: _SilentBus()))
    store, now = Store(tmp_path / "t.db"), time.time() - 60
    cap = Capture(store)
    cap.start_recording("t")
    for can_id, text in [(0xFA, "KA00000"), (0xFA, "KA16A02"), (0xFA, "KA16E10"), *block(0x8D, BEER_READY, "000006EF")]:
        cap._dispatch(Frame(now, can_id, False, text.encode()))
    for c in (cap, cap, Capture(store)):  # zweimal neu öffnen, dann Neustart
        c.open("slcan", "x", 125000, False)
        try:
            snap = c.ngt.snapshot()
            assert snap["stale"] and snap["list_ts"] == now
            got = {i["key"]: (i["open"], i["status"]) for i in snap["heads"][12]["items"]}
            assert got == {"16A": (2, "bereit"), "16E": (16, "bereit")}
        finally:
            c.close()
    feed(c.ngt, now + 30, (0xFA, "KA00000"), (0xFA, "KA16E10"))  # neue Liste ersetzt den alten Stand
    assert not c.ngt.snapshot()["stale"] and c.ngt.open == {0x16E: 16}


def test_simulator_state_is_not_kept(tmp_path):
    cap = Capture(Store(tmp_path / "t.db"))
    cap.open("sim", "", 0)
    feed(cap.ngt, 1, (0xFA, "KA00000"), (0xFA, "KA16A02"))
    cap.ngt.snapshot()
    cap.close()
    assert cap.ngt.open is None


def test_hold_drops_status_without_booking():
    st = NgtState()
    feed(st, 1, *block(0x8D, BEER_READY, "000006EF"), (0xFA, "KA00000"), (0xFA, "KA16E10"))
    st.hold()  # Statusblock zu 16A ging in einer Lücke verloren
    assert set(items(st, 13, 2)) == {"16E"}


def test_snapshot_lists_keys_per_head_in_order():
    st = NgtState({"16B": "0,5 Spezial", "16A": "0,25 Spezial", "0D3": "0,2 Cola"})
    heads = st.snapshot(1)["heads"]
    assert heads[12]["keys"] == [{"key": "16A", "name": "0,25 Spezial"}, {"key": "16B", "name": "0,5 Spezial"}]
    assert [k["key"] for k in heads[7]["keys"]] == ["0D3"] and heads[0]["keys"] == []
