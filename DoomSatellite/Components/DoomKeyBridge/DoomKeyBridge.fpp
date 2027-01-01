module Components {

  @ fprime-python
  @
  @ Python bridge from the viewer's keyboard to the engine's key ports (the "fprime-python" annotation line above
  @ marks the component as Python-implemented, DoomKeyBridge.py). Listens for key datagrams from doom-satellite-view
  @ on a UDP port and invokes keyDownOut / keyUpOut, which DoomCoprocessor wires into the GenericHub so they arrive at
  @ DoomFlight's doom.keyDownIn / keyUpIn.
  @
  @ A press is forwarded once; further press datagrams for a held key confirm it, and a key not confirmed for a second
  @ is released, each key on its own timer (docs/sdd.md).
  passive component DoomKeyBridge {

    @ Key pressed
    output port keyDownOut: Doom.KeyEvent

    @ Key released
    output port keyUpOut: Doom.KeyEvent

    @ A datagram carried a code that is not a Doom.DoomKey enumerator
    event KeyRejected(
                       code: U8 @< Rejected key code
                     ) severity warning low \
      format "Key code {} rejected" \
      throttle 5

    @ Held keys were released because their sender stopped confirming them
    event KeysTimedOut(
                        count: U8 @< Keys released
                      ) severity warning high \
      format "{} held key(s) not confirmed by their sender: released" \
      throttle 5 every {seconds = 60}

    @ Key presses and releases forwarded (repeats not counted)
    telemetry KeysSent: U32

    @ Keys released because their sender stopped confirming them
    telemetry KeysTimedOut: U32

    event port eventOut
    text event port logTextOut
    telemetry port tlmOut
    time get port timeCaller
  }
}
