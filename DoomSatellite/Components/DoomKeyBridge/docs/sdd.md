# Components::DoomKeyBridge

Python (fprime-python) component on DoomCoprocessor. A daemon thread receives `DKEY` datagrams (`>4sBB`: magic,
pressed flag, `Doom.DoomKey` code) from `doom-satellite-view` or the DOOM player on `DOOM_KEY_BIND` (default
`127.0.0.1:50602`) and invokes `keyDownOut` / `keyUpOut` (`Doom.KeyEvent`). The topology connects those to
`hub.serialIn[0..1]`; DoomFlight connects `hub.serialOut[0..1]` to `doom.keyDownIn` / `doom.keyUpIn`, so a key reaches
the engine's input queue without going through the command dispatcher. Codes that are not `Doom.DoomKey` enumerators
raise `KeyRejected` (throttled). `KeysSent` counts forwarded presses and releases.

## Keys do not outlive their sender

The engine keeps a key down until it is told otherwise, so a sender that is killed while holding keys, or a release
datagram that is lost, would leave a key down for good. The bridge keeps, for every key it has pressed and not
released, the arrival time of the last press datagram for it:

- **Press of a key that is not held:** forwarded as a key-down.
- **Press of a key that is held:** confirms the key (restarts its timer) and is not forwarded. The engine acts on
  every key-down it is given: in the menus a second key-down is a second action, and `PAUSE` toggles.
- **Release of a held key:** forwarded as a key-up.
- **Release of a key that is not held:** forwarded once if the bridge has not released that key since the key was
  last pressed through it (the engine may hold it from a bridge that was restarted), otherwise dropped. At most one
  key-up per key code can therefore leave the bridge without a press before it.
- **Every `CHECK_SECONDS` (0.1 s):** each held key whose last press datagram is older than the time-out is released
  with a key-up; `KeysTimedOut` is raised and a line is printed.

Each key has its own timer. Datagrams for other keys, datagrams from a second sender and rejected datagrams do not
keep a key held.

A key is recorded as held only after its key-down port call returned, and no datagram or failed port call ends the
listener thread (the first five failures print a traceback). A press that arrives before F Prime has connected the
component is therefore neither forwarded nor held, and the next press datagram for that key presses it.

### What a sender has to do

A sender that holds a key must send the press of that key again, more often than the time-out. The time-out is
`KEY_TIMEOUT_SECONDS` = 1 s, or the `DOOM_KEY_TIMEOUT` environment variable in seconds. A key is released between 1.0
and 1.1 s after its last press datagram.

- `doom-satellite-view` sends the press of every held key again each 0.25 s: three repeats in a row can be late or
  lost before a held key drops.
- A sender that repeats a held key less often than once a second, or not at all, has that key released after a
  second and pressed again by its next repeat. For a player that repeats the state of one key per 0.1 s in turn over
  nine keys (each key once in 0.9 s), 1 s leaves no margin: either it sends the presses of all its held keys each
  time (recommended: every 0.3 s or faster), or the bridge is started with a longer `DOOM_KEY_TIMEOUT` (2.5 s
  tolerates one lost repeat at 0.9 s).

One second is a compromise that prefers letting go: at 30 engine tics a second it is 30 tics of a key held after its
sender died.

### A key-up lost on the way to the engine

The hub link to DoomFlight is UDP and the engine does not answer, so a key-up lost there would leave the key down
however often its sender repeats the release: the bridge forwards a release once. Every key-up the bridge sends
(release by the sender, time-out, stop) is therefore sent again `KEY_UP_REPEATS` = 3 times, `KEY_UP_REPEAT_SECONDS`
= 0.3 s apart: a key whose key-up, or any one repeat, was lost is up 0.3 s later, and a link outage of up to 0.9 s
after the release is survived.

What a repeated key-up costs in the engine (`I_GetEvent`, `i_input.c`): it reads its key queue once per tic and stops
after the first key-up, so every key-up, also one for a key that is already up, holds the events behind it back by
one tic (33 ms). Otherwise a key-up for a key that is up changes nothing. So:

- **One repeat at a time.** Repeats of all keys together are at least `KEY_UP_GAP_SECONDS` = 0.05 s (1.5 tics) apart,
  the longest-due first. No more than one repeat is then waiting in an engine that keeps up, and a real key is held
  back by at most one tic. With many keys released at once the later repeats are late rather than bunched: for all
  eleven play keys the last repeat leaves about 1.5 s after the release.
- **Never after a newer press.** A press of the key withdraws its repeats before the key-down is sent, on the same
  thread, so a quick release and press of one key leaves it down. (UDP could still deliver the two out of order;
  on the point-to-point cable it does not.)
- **Queue.** The engine's queue holds 64 events and drops what does not fit. Three repeats for each of eleven keys
  are 33 events over 1.5 s; an engine that stalls for that long while all keys are released and pressed again can
  overflow (`KeyQueueOverflow`), as it can without the repeats.

A lost key-**down** is not repaired: the key has no effect until it is released and pressed again. Repeating
key-downs is not safe with this firmware (see above).

### Orderly stop

When the coprocessor is stopped with SIGTERM, SIGINT, SIGHUP or SIGQUIT, `fsw_main.py` calls `DoomKeyBridge.stop()` after the rate
groups have stopped and before the topology is torn down, so the ports and the hub link still work. The listener
thread, which owns the held keys, sends the key-up of each, and then again `KEY_UP_REPEATS` times at
`KEY_UP_REPEAT_SECONDS`, together with the repeats still owed for keys released shortly before; then it closes its
socket and ends. `stop()` waits up to 2 s for it and then 0.1 s for the hub's UDP socket to send: a stop with keys to
release takes about 1 s, one without is not delayed. The time-out event is
not raised for these releases.

`fprime_py.hold_signals()` takes over these four signals as soon as the module is imported and keeps them to the
end of the process: the first signal stops the rate groups, every later one is ignored, so a second signal cannot end
the process between the stop and the key-ups. A signal that comes before the topology runs is kept and stops it at
its first tick, and one during the imports at the top of `fsw_main.py` is noted by a Python handler. Until Python
reaches the first lines of `fsw_main.py` a signal has the action Python gives it; no key can be held then. A stop
that hangs has to be ended with SIGKILL, and the keys held then stay down. SIGQUIT no longer writes a core file.

SIGHUP is what the coprocessor gets when the terminal or SSH session it was started in goes away. A signal that is
ignored when `fsw_main.py` starts is left ignored, so a coprocessor started with `nohup` runs on after its session
has gone, and one started as a background job of a script is not stopped by Ctrl-C. Once the terminal is gone every
write to it fails; `fsw_main.py` then sends what is printed nowhere, so neither the stop nor a coprocessor that runs
on is ended by a `print`.

### Not covered here

The bridge cannot release anything when its own process is killed (SIGKILL, a crash), or the coprocessor's host or
the link to DoomFlight is lost; the keys
held in the engine at that moment stay down until a bridge comes back and a sender releases them. Covering that needs
the check on DoomFlight.

| Name | Kind | Description |
| --- | --- | --- |
| `KeyRejected` | event, WARNING_LO | A datagram carried a code that is not a `Doom.DoomKey` enumerator |
| `KeysTimedOut` | event, WARNING_HI, at most 5 a minute | Held keys released because they were not confirmed |
| `KeysSent` | telemetry | Presses and releases forwarded |
| `KeysTimedOut` | telemetry | Keys released because they were not confirmed |

The bridge's events go to DoomFlight over the hub; DoomCoprocessor has no telemetry downlink, so the counters are
visible only on the console line above.

Verification: `test/int/key_bridge_test.py` runs the built DoomCoprocessor against a UDP socket standing in for
DoomFlight's hub and checks the port calls that real `DKEY` datagrams produce.
