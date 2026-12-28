# 3.447: the text for `docs/engineering/safety/ENGINEERING.md`

3.399.R holds that file. This draft moves into it, and this file is deleted, before 3.447 lands. Line numbers are `dev`'s at `a08eca813`.

## 1. Under "Clearance sources", the last sentence before "The band hold" (lines 103 to 106)

Replaces "The wheel vet computes `need` from the COMMANDED `v` before slowing it, and `run_verb()` from the asked speed, so the vet's own slowing never earns the creep margin."

> The wheel vet computes `need` from the speed the move was ASKED at (`_line_v()`, below), and `run_verb()` from the asked speed, so the
> vet's own slowing never earns the creep margin, nor a lower line.

## 2. A new section, before "### The speed cap (3.250)" (line 627)

> ### The line of a slowed move (3.447)
>
> A straight move keeps the line it was asked at until the next command, whatever slows it: the look-ahead (3.24), a speed cap (3.250), the
> retrace's 0.10 m/s (3.224). The wheel loop re-vets the speeds it reads back (`vet_wheel_velocity(..., revet=True)`), and a slowed speed has a
> lower line of its own. Judged at that one, a command held at 0.3 m/s crept from its 19.5 cm line to 5 cm of room.
>
> `_line_v(v, capped, revet)` answers the speed to bar the move at, and keeps it in `_cap_bar_v`, signed:
>
> * A new command (`revet` False) sets it to its own speed. A planner slowing near its goal so gets its own, lower line, and each nav2 post is
>   a new command.
> * A re-vet in the same direction is barred at the larger of the speed read back and the one kept.
> * Under a live cap, a held verb's asked speed (`_asked_v_m_s`) raises it, and the raised one is kept. With no cap it is not read, so a ROS
>   verb's ramp-down twists have their own lines.
> * While the tilt guard moves the wheels (`_tilt_limit()` gives a reason), each tick is a new command: the back-off keeps its own 0.05 m/s line.
>
> It is forgotten when a zero is read back: the wheel loop at rest calls `forget_cap_bar()` (a stop, the watchdog, ROS silent, a verb's end),
> and the vet clears it on `v == 0` (a zero command, a turn left after a veto, a tilt refusal). A change of direction drops it. **The vet does not
> forget it as it zeroes a move:** a zero that never reached the wheels would have the standing speed judged at its own low line.

## 3. In "The speed cap (3.250)" (lines 646 to 650)

Replaces from "`_capped_bar_v()`: a new command is barred" to "A new command under the cap forgets it.":

> `_line_v()` (above) keeps the asked speed through the wheel loop's re-vets, also when the cap is raised or lapses under a standing command.

## 4. The `vet_wheel_velocity` row (line 762)

The signature becomes `vet_wheel_velocity(left_rad_s, right_rad_s, revet=False)`. After "`reason` is None when only slowed (a speed cap's scaling
included, 3.250)." add:

> `revet`: the wheel loop judging the speeds it reads back, at the line of the command that set them (3.447).

## 5. The tests table, after the `tests/test_speed_limit_3250.py` row (line 1287)

> | `tests/test_slowed_line_3447.py` (34) | 3.447: a command sent once stops within 0.15 cm of the line it was sent at (0.1, 0.3 and 0.6 m/s, both stops, both ways; red on `dev`, 20 of the 34); one test for each thing that slows a move and each path that forgets the line, each red with its own rule taken out (`evaluations/slowed-line-3447/mutations.py`); at the server with the simulator's body and the fake motor board, a slowed post ended by `/stop`, a zero post and the watchdog, the line kept before and gone one idle tick after. The harness for the counted runs is `evaluations/slowed-line-3447/` |
