"""Integration test for Components.DoomKeyBridge: real DKEY datagrams in, GenericHub port calls out.

Starts the built DoomCoprocessor (fsw_main.py) with a UDP socket of this test standing in for DoomFlight's hub, sends
DKEY datagrams to the key bridge as doom-satellite-view and the player do, and checks the keyDownOut / keyUpOut calls
that leave over the hub. No Teensy is involved.

Run after building the deployment and its Python module (`fprime-util generate native`, `fprime-util build native`
in DoomSatellite/DoomCoprocessor, `cmake --build build-fprime-automatic-native --target fprime_py`):
    pytest DoomSatellite/Components/DoomKeyBridge/test/int/key_bridge_test.py
DOOM_COPROCESSOR_MAIN names fsw_main.py when it is not under build-artifacts/python.
"""
import fcntl
import os
import pathlib
import pty
import signal
import socket
import struct
import subprocess
import sys
import termios
import time

import pytest
from unittest import mock

REPOSITORY = pathlib.Path(__file__).resolve().parents[5]
FSW_MAIN = pathlib.Path(os.environ.get("DOOM_COPROCESSOR_MAIN", REPOSITORY / "build-artifacts/python/fsw_main.py"))
KEY = struct.Struct(">4sBB")
# Svc.GenericHub port transmission: U32 HubType (0 = port), U32 port, FwBuffSizeType size, then the port arguments
HUB_PORT_CALL = struct.Struct(">IIQ")
HUB_TYPE_PORT, HUB_TYPE_EVENT = 0, 2
DOWN, UP = 0, 1  # hub.serialIn index of keyBridge.keyDownOut / keyUpOut (DoomCoprocessor topology.fpp)
FORWARD, FIRE, LEFT = 0xAD, 0xA3, 0xAC
PROBE = 0x09  # TAB
PLAY_KEYS = (0xAD, 0xAF, 0xAC, 0xAE, 0xA0, 0xA1, 0xA2, 0xA3, 0xB6, 0x1B, 0x0D)
KEY_TIMEOUT_SECONDS = 1.0
CHECK_SECONDS = 0.1
# A time-out release leaves the bridge this long after the last press datagram, with 0.1 s of slack for a loaded machine
# Every key-up is sent again this many times, this far apart, at least the gap after any other repeat
KEY_UP_REPEATS = 3
KEY_UP_REPEAT_SECONDS = 0.3
KEY_UP_GAP_SECONDS = 0.05
RELEASE_WINDOW = (KEY_TIMEOUT_SECONDS, KEY_TIMEOUT_SECONDS + CHECK_SECONDS + 0.1)


class Bridge:
    """A running DoomCoprocessor, its key port and the hub datagrams it sends"""

    def __init__(self, timeout=None, ignore=(), terminal=False):
        """`ignore`: signals ignored when the coprocessor starts, as under nohup. `terminal`: it runs as the leader of
        its own session on a pseudo-terminal, which hang_up() takes away"""
        self.hub = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.hub.bind(("127.0.0.1", 0))
        self.keys = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.keys.bind(("127.0.0.1", 0))  # now, so that it cannot be given a port found free below
        ports = []
        for _ in range(2):  # free ports for the coprocessor's own hub socket and for the key bridge
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.bind(("127.0.0.1", 0))
            ports.append(probe.getsockname()[1])
            probe.close()
        self.key_address = ("127.0.0.1", ports[1])
        self.up = set()  # codes whose last hub call was a key-up
        self.terminal, slave = pty.openpty() if terminal else (None, None)

        def start():
            for signum in ignore:
                signal.signal(signum, signal.SIG_IGN)
            if terminal:
                os.setsid()
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # the controlling terminal: its end is a SIGHUP to this process

        self.process = subprocess.Popen(
            [sys.executable, str(FSW_MAIN), "-a", "127.0.0.1", "-p", str(self.hub.getsockname()[1]),
             "-u", str(ports[0]), "-k", f"127.0.0.1:{ports[1]}", "-s", "none"],
            cwd=FSW_MAIN.parent, text=True, preexec_fn=start,
            stdin=slave if terminal else None, stdout=slave if terminal else subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(os.environ, **({"DOOM_KEY_TIMEOUT": str(timeout)} if timeout is not None else {})))
        if terminal:
            os.close(slave)
            self.process.stdout = os.fdopen(self.terminal, errors="replace")
        for line in self.process.stdout:  # the bridge's socket is bound once this line is printed
            if "keyBridge: listening" in line:
                break
        else:
            raise RuntimeError("DoomCoprocessor exited before the key bridge started")
        # F Prime binds the component and sets up the hub's UDP link after that; a press that arrives before then is
        # not forwarded and not held, so press and release a key no test uses until the press comes out
        deadline = time.monotonic() + 20
        while ("down", PROBE) not in calls(self.press_and_release(PROBE)):
            if time.monotonic() > deadline:
                self.process.kill()
                raise RuntimeError(f"DoomCoprocessor forwarded no key over its hub link (exit {self.process.poll()}):\n"
                                   + self.process.stdout.read())

    def press_and_release(self, code):
        self.send(1, code)
        seen = self.collect(0.1)
        self.send(0, code)
        return seen + self.collect(0.1)

    def hang_up(self):
        """Take the terminal away, as a dropped SSH session does: SIGHUP, and every later write to it fails"""
        self.process.stdout.close()

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
        self.hub.close()
        self.keys.close()

    def send(self, pressed, code, magic=b"DKEY", sender=None):
        (sender or self.keys).sendto(KEY.pack(magic, pressed, code), self.key_address)

    def collect(self, seconds):
        """Hub transmissions of the next `seconds`: (monotonic time, kind, key code or None).

        The kind is 'down', 'up', 'again' for a key-up that follows a key-up of the same key, or 'event'.
        """
        seen = []
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return seen
            self.hub.settimeout(left)
            try:
                data = self.hub.recv(4096)
            except socket.timeout:
                return seen
            kind, port, size = HUB_PORT_CALL.unpack_from(data)
            if kind == HUB_TYPE_PORT:
                assert size == 1 and len(data) == HUB_PORT_CALL.size + 1 and port in (DOWN, UP)
                code = data[-1]
                seen.append((time.monotonic(), "down" if port == DOWN else "again" if code in self.up else "up", code))
                (self.up.discard if port == DOWN else self.up.add)(code)
            elif kind == HUB_TYPE_EVENT:
                seen.append((time.monotonic(), "event", None))


def calls(seen, what=None):
    """The key changes in `seen`, without the repeated key-ups; or the entries of kind `what`"""
    return [(kind, code) for _, kind, code in seen
            if (kind == what if what else kind in ("down", "up"))]


def engine_keys(seen, lost):
    """What the engine is left with if the hub datagram `lost` (an index into the key calls of `seen`) never arrives.

    Returns {code: time of the call that last changed the key to up} for the keys that end up, and the set of keys
    that end down.
    """
    down, up = set(), {}
    keys = [entry for entry in seen if entry[1] != "event"]
    for index, (when, kind, code) in enumerate(keys):
        if index == lost:
            continue
        if kind == "down":
            down.add(code)
            up.pop(code, None)
        elif code in down or code not in up:
            down.discard(code)
            up[code] = when
    return up, down


@pytest.fixture
def bridge():
    if not FSW_MAIN.exists():
        pytest.skip(f"{FSW_MAIN} not built")
    running = Bridge()
    yield running
    running.close()


def hold(bridge, seconds, confirm=(), also=None):
    """Collect for `seconds` while a sender confirms the keys in `confirm` every 0.25 s, as doom-satellite-view does"""
    seen = []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for code in confirm:
            bridge.send(1, code)
        if also is not None:
            also()
        seen += bridge.collect(0.25)
    return seen


def test_confirmed_key_is_pressed_once_and_stays_held(bridge):
    """A key whose press keeps arriving is forwarded once, is not released by the time-out, and is released once"""
    bridge.send(1, FORWARD)
    assert calls(hold(bridge, 3 * KEY_TIMEOUT_SECONDS, confirm=[FORWARD])) == [("down", FORWARD)]
    bridge.send(0, FORWARD)
    assert calls(bridge.collect(0.3)) == [("up", FORWARD)]
    # released once: no time-out release and no event follow, only the repeats of the key-up
    assert bridge.collect(RELEASE_WINDOW[1]) == [(mock.ANY, "again", FORWARD)] * KEY_UP_REPEATS


def test_unconfirmed_keys_are_released(bridge):
    """A sender that stops (kill -9) has every held key released one time-out after its last press, with one event"""
    bridge.send(1, FORWARD)
    bridge.send(1, FIRE)
    quiet_from = time.monotonic()
    seen = bridge.collect(RELEASE_WINDOW[1] + 0.3)
    assert sorted(calls(seen)) == sorted([("down", FORWARD), ("down", FIRE), ("up", FORWARD), ("up", FIRE)])
    for when, kind, _ in seen:
        if kind == "up":
            assert RELEASE_WINDOW[0] <= when - quiet_from <= RELEASE_WINDOW[1]
    assert [kind for _, kind, _ in seen].count("event") == 1  # KeysTimedOut
    assert calls(bridge.collect(0.5)) == []

    # A sender that comes back presses its key again with its next repeat
    bridge.send(1, FIRE)
    assert calls(bridge.collect(0.3)) == [("down", FIRE)]


def test_lost_release_while_another_key_is_held(bridge):
    """FORWARD and FIRE held, the release of FORWARD is lost, FIRE goes on being confirmed: FORWARD times out alone"""
    bridge.send(1, FORWARD)
    bridge.send(1, FIRE)
    lost_at = time.monotonic()
    seen = hold(bridge, 3 * KEY_TIMEOUT_SECONDS, confirm=[FIRE])
    assert calls(seen) == [("down", FORWARD), ("down", FIRE), ("up", FORWARD)]
    released = [when for when, kind, _ in seen if kind == "up"][0]
    assert RELEASE_WINDOW[0] <= released - lost_at <= RELEASE_WINDOW[1]


def test_second_sender_does_not_hold_the_keys_of_a_dead_one(bridge):
    """The player dies holding FORWARD while the viewer keeps holding FIRE and talking"""
    viewer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        bridge.send(1, FORWARD)  # the player, then killed
        bridge.send(1, FIRE, sender=viewer)
        seen = hold(bridge, 2 * KEY_TIMEOUT_SECONDS, also=lambda: bridge.send(1, FIRE, sender=viewer))
        assert calls(seen) == [("down", FORWARD), ("down", FIRE), ("up", FORWARD)]
    finally:
        viewer.close()


def test_other_datagrams_do_not_confirm_a_key(bridge):
    """Releases of other keys, a wrong magic, a code outside Doom.DoomKey and a short datagram confirm nothing"""
    def noise():
        bridge.send(0, LEFT)
        bridge.send(1, FORWARD, magic=b"XKEY")
        bridge.send(1, 0x79)  # 'y': confirms Quit, deliberately not a DoomKey
        bridge.keys.sendto(b"DKEY\x01", bridge.key_address)

    bridge.send(1, FORWARD)
    seen = calls(hold(bridge, 2 * KEY_TIMEOUT_SECONDS, also=noise))
    # LEFT was never pressed through this bridge: its first release is passed on once (see the next test)
    assert sorted(seen) == sorted([("down", FORWARD), ("up", LEFT), ("up", FORWARD)])
    assert 0x79 not in [code for _, code in seen]


def test_duplicates_are_not_forwarded(bridge):
    """A second press of a held key changes nothing; a release without a press is forwarded once per key at most"""
    bridge.send(1, FIRE)
    bridge.send(1, FIRE)
    bridge.send(0, FIRE)
    bridge.send(0, FIRE)
    assert calls(bridge.collect(0.3)) == [("down", FIRE), ("up", FIRE)]

    # The player's exit: five releases of each of its eleven keys, none of them held. The first of each key goes
    # through once, in case the engine holds it from before this bridge started; FIRE was released above.
    for _ in range(5):
        for code in PLAY_KEYS:
            bridge.send(0, code)
    seen = calls(bridge.collect(0.5))
    assert sorted(seen) == sorted(("up", code) for code in PLAY_KEYS if code != FIRE)
    for code in PLAY_KEYS:
        bridge.send(0, code)
    assert calls(bridge.collect(0.5)) == []


def drain(bridge):
    """Wait out the repeats of the start-up probe's key-up"""
    bridge.collect(KEY_UP_REPEATS * KEY_UP_REPEAT_SECONDS + 0.2)


def test_key_up_is_repeated(bridge):
    """A release is followed by three more key-ups of that key, 0.3 s apart, and then by nothing"""
    drain(bridge)
    bridge.send(1, FIRE)
    bridge.send(0, FIRE)
    seen = bridge.collect(2.0)
    assert [(kind, code) for _, kind, code in seen] == [("down", FIRE), ("up", FIRE)] + [("again", FIRE)] * 3
    times = [when for when, kind, _ in seen if kind != "down"]
    for earlier, later in zip(times, times[1:]):
        assert KEY_UP_REPEAT_SECONDS - 0.05 <= later - earlier <= KEY_UP_REPEAT_SECONDS + 0.15


@pytest.mark.parametrize("release", ["sender", "time-out", "stop"])
def test_any_one_lost_key_up_leaves_no_key_down(bridge, release):
    """Two keys released by their sender, by the time-out or by a stop: whichever one hub datagram is lost, both keys
    are up in the engine, and no later than 0.5 s after the bridge let them go"""
    drain(bridge)
    bridge.send(1, FORWARD)
    bridge.send(1, FIRE)
    seen = bridge.collect(0.2)
    if release == "sender":
        bridge.send(0, FORWARD)
        bridge.send(0, FIRE)
    elif release == "stop":
        bridge.process.send_signal(signal.SIGTERM)
    seen += bridge.collect(3.0)
    if release == "stop":
        assert bridge.process.wait(timeout=10) == 0
    keys = [entry for entry in seen if entry[1] != "event"]
    assert sorted(calls(keys, "up")) == [("up", FIRE), ("up", FORWARD)]
    assert sorted(calls(keys, "again")) == sorted([("again", FIRE), ("again", FORWARD)] * KEY_UP_REPEATS)
    let_go = min(when for when, kind, _ in keys if kind == "up")
    for lost in range(len(keys)):
        up, down = engine_keys(keys, lost)
        if keys[lost][1] == "down":
            continue  # a lost key-down is a key that was never pressed: up, which is the safe side
        assert down == set(), f"key-up {lost} lost"
        assert max(up.values()) - let_go <= 0.5, f"key-up {lost} lost"
    # and the harness does see a stuck key when there are no repeats
    assert engine_keys([entry for entry in keys if entry[1] != "again"], 2)[1] != set()


@pytest.mark.parametrize("gap", [0.0, 0.02, 0.2, 0.4, 0.7])
def test_no_key_up_follows_a_newer_press(bridge, gap):
    """A key released and pressed again `gap` seconds later, before, between and around its repeats: it stays down"""
    drain(bridge)
    bridge.send(1, FIRE)
    bridge.send(0, FIRE)
    seen = bridge.collect(gap) if gap else []
    bridge.send(1, FIRE)
    seen += hold(bridge, 2.0, confirm=[FIRE])
    keys = [(kind, code) for _, kind, code in seen if kind != "event"]
    assert keys.count(("down", FIRE)) == 2 and keys[-1] == ("down", FIRE)
    assert keys.count(("up", FIRE)) == 1
    assert len(keys) == 3 + int(gap / KEY_UP_REPEAT_SECONDS + 0.1)  # only the repeats that were due before the press
    # the second release is repeated in full
    bridge.send(0, FIRE)
    assert [kind for _, kind, _ in bridge.collect(1.5) if kind != "event"] == ["up"] + ["again"] * KEY_UP_REPEATS


def test_repeats_do_not_bunch_or_delay_keys(bridge):
    """All play keys released at once: their repeats leave one at a time, and a key pressed meanwhile is not held up"""
    drain(bridge)
    for code in PLAY_KEYS:
        bridge.send(1, code)
    bridge.collect(0.2)
    for code in PLAY_KEYS:
        bridge.send(0, code)
    seen = bridge.collect(0.5)
    sent = time.monotonic()
    bridge.send(1, PROBE)
    bridge.send(0, PROBE)
    seen += bridge.collect(2.5)
    assert sorted(calls(seen, "again")) == sorted([("again", code) for code in PLAY_KEYS] * KEY_UP_REPEATS
                                                  + [("again", PROBE)] * KEY_UP_REPEATS)
    again = [when for when, kind, _ in seen if kind == "again"]
    assert min(later - earlier for earlier, later in zip(again, again[1:])) >= KEY_UP_GAP_SECONDS - 0.02
    probe = [when for when, kind, code in seen if code == PROBE and kind in ("down", "up")]
    assert len(probe) == 2 and probe[1] - sent < 0.05
    assert bridge.collect(0.5) == []



def test_time_out_can_be_set():
    """DOOM_KEY_TIMEOUT replaces the one-second time-out"""
    if not FSW_MAIN.exists():
        pytest.skip(f"{FSW_MAIN} not built")
    running = Bridge(timeout=0.3)
    try:
        running.send(1, FORWARD)
        pressed = time.monotonic()
        seen = running.collect(1.0)
        assert calls(seen) == [("down", FORWARD), ("up", FORWARD)]
        assert 0.3 <= [when for when, kind, _ in seen if kind == "up"][0] - pressed <= 0.3 + CHECK_SECONDS + 0.1
    finally:
        running.close()


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT])
def test_orderly_stop_releases_the_held_keys(bridge, stop):
    """The coprocessor is stopped while two keys are held: both key-ups leave over the hub before it is torn down"""
    bridge.send(1, FORWARD)
    bridge.send(1, FIRE)
    assert sorted(calls(bridge.collect(0.3))) == sorted([("down", FORWARD), ("down", FIRE)])
    bridge.process.send_signal(stop)
    stopped_at = time.monotonic()
    seen = bridge.collect(0.9)  # less than the key time-out: these are not time-out releases
    assert sorted(calls(seen)) == sorted([("up", FORWARD), ("up", FIRE)])
    assert bridge.process.wait(timeout=10) == 0
    assert time.monotonic() - stopped_at < 5
    assert "2 held key(s) released" in bridge.process.stdout.read()


@pytest.mark.parametrize("gap", [0.0, 0.001, 0.005, 0.01, 0.02, 0.05, 0.1, 0.3])
@pytest.mark.parametrize("second", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT])
def test_second_signal_does_not_cut_the_stop_short(bridge, gap, second):
    """SIGTERM and a second signal `gap` seconds later, all play keys held: every key-up leaves, exit status 0"""
    for code in PLAY_KEYS:
        bridge.send(1, code)
    assert sorted(calls(bridge.collect(0.3))) == sorted(("down", code) for code in PLAY_KEYS)
    bridge.process.send_signal(signal.SIGTERM)
    time.sleep(gap)
    bridge.process.send_signal(second)
    assert sorted(calls(bridge.collect(0.9))) == sorted(("up", code) for code in PLAY_KEYS)
    assert bridge.process.wait(timeout=10) == 0
    output = bridge.process.stdout.read()
    assert f"{len(PLAY_KEYS)} held key(s) released" in output and "Exiting..." in output
    assert "KeyboardInterrupt" not in output


def running_bridge(**how):
    if not FSW_MAIN.exists():
        pytest.skip(f"{FSW_MAIN} not built")
    return Bridge(**how)


@pytest.mark.parametrize("ignored", [signal.SIGHUP, signal.SIGQUIT, signal.SIGINT])
def test_signal_ignored_on_entry_stays_ignored(ignored):
    """Started with a signal ignored, as under nohup: that signal neither stops the coprocessor nor releases a key"""
    running = running_bridge(ignore=[ignored])
    try:
        running.send(1, FORWARD)
        assert calls(running.collect(0.3)) == [("down", FORWARD)]
        for _ in range(3):
            running.process.send_signal(ignored)
        assert calls(hold(running, 1.5, confirm=[FORWARD])) == []
        assert running.process.poll() is None
        running.process.send_signal(signal.SIGTERM)  # and the others still stop it in order
        assert calls(running.collect(0.9)) == [("up", FORWARD)]
        assert running.process.wait(timeout=10) == 0
    finally:
        running.close()


def test_terminal_gone_releases_the_held_keys():
    """The terminal of the coprocessor goes away with two keys held: SIGHUP, and no print works any more. Both
    key-ups and their repeats leave over the hub, exit status 0"""
    running = running_bridge(terminal=True)
    try:
        drain(running)
        running.send(1, FORWARD)
        running.send(1, FIRE)
        assert sorted(calls(running.collect(0.3))) == sorted([("down", FORWARD), ("down", FIRE)])
        running.hang_up()
        seen = running.collect(0.9)  # less than the key time-out: these are not time-out releases
        assert sorted(calls(seen)) == sorted([("up", FORWARD), ("up", FIRE)])
        assert running.process.wait(timeout=10) == 0
        assert sorted(calls(seen + running.collect(0.5), "again")) == sorted([("again", FORWARD), ("again", FIRE)] * 3)
    finally:
        running.close()


def test_terminal_gone_under_nohup_changes_nothing():
    """SIGHUP ignored and the terminal goes away: the coprocessor runs on, keys and the time-out (which prints) work"""
    running = running_bridge(terminal=True, ignore=[signal.SIGHUP])
    try:
        drain(running)
        running.send(1, FORWARD)
        assert calls(running.collect(0.3)) == [("down", FORWARD)]
        running.hang_up()
        assert calls(hold(running, 1.5, confirm=[FORWARD])) == []
        assert calls(running.collect(RELEASE_WINDOW[1] + 0.1)) == [("up", FORWARD)]  # timed out, with its print
        running.send(1, FIRE)
        running.send(0, FIRE)
        assert calls(running.collect(0.3)) == [("down", FIRE), ("up", FIRE)]
        assert running.process.poll() is None
        running.send(1, FIRE)
        running.collect(0.2)
        running.process.send_signal(signal.SIGTERM)
        assert calls(running.collect(0.9)) == [("up", FIRE)]
        assert running.process.wait(timeout=10) == 0
    finally:
        running.close()


def test_kill_ends_a_stop_in_progress(bridge):
    """The signals are held during the stop, so SIGKILL must still end it"""
    bridge.send(1, FORWARD)
    assert calls(bridge.collect(0.3)) == [("down", FORWARD)]
    bridge.process.send_signal(signal.SIGTERM)
    bridge.process.send_signal(signal.SIGKILL)
    assert bridge.process.wait(timeout=2) == -signal.SIGKILL


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT])
def test_signal_during_start_up_stops_in_order(stop):
    """A signal at any time in the first 0.4 s ends the process by itself; once fsw_main.py runs, in order"""
    if not FSW_MAIN.exists():
        pytest.skip(f"{FSW_MAIN} not built")
    results = []
    for run in range(20):
        process = subprocess.Popen([sys.executable, str(FSW_MAIN), "-a", "127.0.0.1", "-p", "9", "-u", "0",
                                    "-k", "127.0.0.1:0", "-s", "none"], cwd=FSW_MAIN.parent,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(run * 0.02)
        process.send_signal(stop)
        try:
            output, _ = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            output = "still running\n" + process.communicate()[0]
        # Until Python has run the first lines of fsw_main.py the signal has the action Python gives it (exit status
        # -stop or 1); from "Hit Ctrl-C to quit" on the stop must be in order
        bad = ("still running" in output or "KeyboardInterrupt" in output and process.returncode == 0
               or "Hit Ctrl-C to quit" in output and process.returncode != 0)
        results.append((run, process.returncode, bad))
    assert [result for result in results if result[2]] == []
    assert [result[1] for result in results[10:]] == [0] * 10


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGINT])
def test_exit_is_clean(stop):
    """Ten stops with each signal, half of them with a key held: exit status 0 every time, no crash in a destructor"""
    if not FSW_MAIN.exists():
        pytest.skip(f"{FSW_MAIN} not built")
    statuses = []
    for run in range(10):
        running = Bridge()
        try:
            if run % 2:
                running.send(1, FORWARD)
            time.sleep(0.5)
            running.process.send_signal(stop)
            statuses.append(running.process.wait(timeout=10))
        finally:
            running.close()
    assert statuses == [0] * 10
