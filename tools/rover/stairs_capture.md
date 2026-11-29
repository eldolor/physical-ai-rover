# Stairs frames on test day: the capture checklist (3.244)

What this is for: the stairs watch (`stairs_watch: on`, 3.244) is judged on
frames of **your** stairs, seen from the Rover's own camera at its own
height. Public photos are taken from a person's height and decide nothing.
This checklist yields the frames for bars H1 to H5
(`docs/plans/ros-alignment/3.244-stairs-perception.md`). Plan on about
75 minutes.

**Safety first. The Rover has no cliff sensor, and the drop guard is off.**
* Nothing on this list needs the Rover to drive itself. Place it **by
  hand** at every top-of-stairs station. A person stands between it and
  the drop the whole time, with the twin's STOP in hand.
* Never start a mission during the capture. The robot server runs with its
  wheels idle; the tool only reads `/frame`.
* For the "approach" captures, push the Rover by hand, or drive it with the
  D-pad at its slowest with a hand on it. Stop at the 0.4 m tape.

**Privacy.** The frames show the inside of your home. They stay on the
desktop (`~/stairs-frames/`) and are **never committed or uploaded** unless
you say so, the same rule as a saved map.

## 0. Before: the camera set as it will run

On the board (3.239's run-book, step 1), with the pan-tilt camera tilted
down as the stairs watch will use it:
```
ROBOT_CAMERA=/dev/video0
ROBOT_CAMERA_TILT_DEG=-15     # the pan-tilt pointed down 15 deg (negative is down)
ROBOT_GIMBAL=0
```
Check that a frame carries its tilt:
`curl -s localhost:8000/frame | jq '{tilt_deg, tilt_source}'` should give
`-15` and `"commanded"`. Without a tilt the tool warns on every frame,
and the scorer cannot place what it sees.

Run the tool from the desktop (`PICAR_ROBOT_URL=http://<board>:8000`, and
`APP_SHARED_SECRET` set if the stack uses it) or on the board. Every
command below takes `--out ~/stairs-frames`.

Tape marks: measure from the **front bumper** to the stairs' **lip** (top)
or to the foot of the **first riser** (bottom). The angle is the Rover's
heading against square-on: 0 means facing the edge squarely, +30 means
turned 30 degrees to the right of that.

## 1. Top of the stairs (the dangerous view): 30 stations, 5 frames each

For each distance **0.6, 1.0 and 1.5 m** and each angle **0, +30, -30, +60
and -60**: place the Rover by hand, step out of the camera's view, and run:
```
python -m tools.rover.stairs_capture station --out ~/stairs-frames \
    --kind top --distance-m 1.0 --angle-deg 30 --light day
```
Do all 15 in **daylight** (`--light day`; curtains as they usually are),
then all 15 again at **night** with the room's usual lights
(`--light night`). If one lamp is all you would normally have on, add a
third round with `--light lamp`.

## 2. Bottom of the stairs: 12 stations

At **0.6 and 1.0 m** from the first riser, angles **0, +45 and -45**, in
day and night light:
```
python -m tools.rover.stairs_capture station --out ~/stairs-frames \
    --kind bottom --distance-m 0.6 --angle-deg -45 --light night
```

## 3. Approaches to the top: 6 runs

From 2.0 m out, at angles 0, +30 and -30, day and night: start the command,
then push the Rover slowly toward the lip (about 10 cm a second) and stop
at the 0.4 m tape. Ctrl-C is not needed; it stops after `--seconds`.
```
python -m tools.rover.stairs_capture approach --out ~/stairs-frames \
    --kind top --from-m 2.0 --angle-deg 0 --light day --seconds 20
```

## 4. Negatives: at least 30 minutes of floor that is NOT stairs

Drive with the D-pad as you would in a test, and keep the camera on each
scene. These frames count false stops, so more minutes give a sharper
number. Each line is one run:

| Scene | `--scene` | Light | Minutes |
|---|---|---|---|
| Glossy hardwood in sun (the drop guard's blind spot) | `glossy-floor` | day | 10 |
| Glossy hardwood at night under lamps (reflections) | `glossy-floor` | night | 5 |
| Doorways, especially into a darker room | `doorway` / `dark-doorway` | day, night | 5 |
| Rug edges and runners | `rug` | day | 5 |
| Thresholds and floor-material changes | `threshold` | day | 3 |
| A landing or a single step, if the house has one (say which in `--note`) | `landing` | day | 2 |

```
python -m tools.rover.stairs_capture drive --out ~/stairs-frames \
    --kind negative --scene glossy-floor --light day --seconds 600
```
(A single step down **is** a drop. If you have one, capture it as a
`station --kind top` too, with `--note "single step"`.)

## 5. Pin the set, then score it

```
python -m tools.rover.stairs_capture pin --out ~/stairs-frames
```
This freezes the set by hash. The scorer refuses a set that changed after
pinning. Claude then scores it. Latency (H3) is scored on the Jetson, under
the board lock, with the stack stopped and the local VLM held off (3.71,
3.80):
```
python tools/jetson/board_lock.py run --why "3.244 H3" -- \
  .venv/bin/python -m control.perception_eval stairs run --frames ~/stairs-frames --save ~/stairs-scores.json
python -m control.perception_eval stairs report ~/stairs-scores.json
```
The verdict, met or FAILED for each bar, goes into 3.244's plan file. It
stays **pending** until these frames exist.

## If something is off

* The frame has no `tilt_deg`: `ROBOT_CAMERA_TILT_DEG` is not set in the
  stack's drop-in. Set it and restart the stack.
* `frame N: not read`: the camera stalled (a 503). Wait for the next one.
  Fewer than 3 frames at a station: run that station again.
* Someone walked into the view: run that station again, and delete the
  spoiled session's lines from `captures.jsonl` before pinning. Otherwise
  both sessions are scored.
