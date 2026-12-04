# 3.329.A1 The simulator bake-off: results

*Which physics engine the Rover's simulator is built on. Recorded
2026-12-04 in the cloud container, one engine at a time. Plan:
[`3.329-mujoco-contact-body.md`](../../../docs/plans/ros-alignment/3.329-mujoco-contact-body.md)
(A1, amendments 4-6). Raw numbers: [`results/`](results/) and
[`results/round2/`](results/round2/). Table page: [`results.html`](results.html).
Stills: [`frames/`](frames/). Videos (not committed): the recordings bucket,
`evaluations/mujoco-3329/videos/<engine>/`, listed in [`videos.md`](videos.md)
and in the Lab console's Evaluations tab.*

**The answer: MuJoCo, set up as round 2** (`cone="elliptic"`,
`impratio` 10, a 1 ms step, `implicitfast`). It is the only engine that met
every bar. Round 1 put all four engines out. Round 2, which changed only
settings each engine's own documentation offers, left MuJoCo passing
everything. Genesis fell short on the board (5/10), on speed and on the
scan.

## 1. The concepts

**Why a physics engine at all.** Today's simulator is kinematic: the Rover
moves exactly as commanded. The problems hit on the real Rover are about
forces, which a kinematic simulator cannot produce:
* slipping and braking on hardwood;
* catching on a rug edge a few millimetres high;
* sinking into shag;
* shoving the balance board.

Each of those is currently a hand-written rule with a `[PLACEHOLDER]`. A
physics engine produces them from contact, friction and mass.

**What an engine has to get right here.**
* **Contact:** two solids touching push each other apart. Every engine
  lets surfaces overlap a little to compute that push. *Interpenetration*
  is how far they overlap; too much, and wheels sink into a floor that
  should be hard.
* **Friction:** the sideways grip at a contact, at most mu times the
  normal force (Coulomb). How an engine approximates that limit (a
  *pyramidal* or an *elliptic* "friction cone") changes braking and
  skidding.
* **Compliance:** how soft a contact is. A shag patch is a contact that
  gives about 2-15 mm under the Rover. Called *rest sinkage* here.
* **Time step:** the engine advances in small steps. A smaller step is
  more accurate and slower. *Real-time factor* (RTF) is simulated seconds
  per wall-clock second: 5 means a 10 s drive takes 2 s to compute.
* **Determinism:** the same inputs give the same answer to the bit, so a
  failure found once can be replayed.

**The four engines** (chosen by A0 from ten, each through five gates: CPU
only, Python in process, installs here, licence, alive):

| Engine | What it is known for | How contact works |
|---|---|---|
| MuJoCo 4.1 | Robotics and RL standard (DeepMind) | Soft constraints solved together; fast |
| Drake 1.58 | Accuracy (Toyota Research) | *Hydroelastic*: contact as overlapping pressure fields |
| Genesis 1.5 | Newer, GPU-first, CPU backend | Rigid contact with a soft time constant |
| Project Chrono 10 | Vehicles and soft soil | NSC (complementarity) contact, explicit motors |

**The same world in every engine** (one `params.json`):
* **The Rover:** six wheels, 40 mm radius, 172 mm track, four driven. A
  torque-limited speed motor (0.5 N m). 3.2 kg, 25 mm clearance.
* **Four scenes:** a flat floor; a hard 12 mm lip; a 20 mm shag patch; a
  balance board (a 1.8 kg deck on a curved rocker). Placeholder values,
  until the attended Rover session (3.329.D) measures the real ones.

## 2. The tests and their bars (written before measuring)

| | What it checks | Bar |
|---|---|---|
| K1 | Speed: RTF in the slowest scene | at least 5 |
| K2 | Stable: park 60 s; drive 2 m over each scene, 10 seeds | drift at most 1 mm; no blow-up; rigid contact at most 2 mm; 40/40 |
| K3 | Repeatable: the same run in 10 fresh processes | 10/10 identical to the bit |
| K4a | Braking grows with speed, shrinks with friction | monotone (0.5 mm), ends differ by more than 1 mm |
| K4b | The lip holds a slow Rover and lets a fast one cross | some friction with held speeds below crossing ones |
| K4c | A pivot falls short of kinematics, more so at higher friction | monotone (0.5 degrees) |
| K4d | On the shag patch, slip grows with softness | monotone (0.005); slip(15 mm) > slip(2 mm) + 0.01 |
| K5 | The board rocks or slides and its deck rises; never a wall | tilt 2 degrees or move 10 mm, deck up 5 mm; 10/10 |
| K6 | A 450-ray lidar scan in `scaled_house` | at most 2 ms |
| K7 | Cost to build | recorded |
| K8 | Videos of the board push and the lip | recorded |

**Decision rule.** A failure of K2, K3, K4 or K5 is out. A failure of K1
or K6 is out unless every engine fails it.

## 3. Round 1: each engine as its documentation sets it up

| | MuJoCo (2 ms) | Drake (1 ms) | Genesis (10 ms) | Chrono (0.1 ms) |
|---|---|---|---|---|
| K1 RTF | **113** | 0.56 FAIL | **29** | 0.29 FAIL |
| K2 drift | 0.000 mm | 0.164 mm | 0.000 mm | 0.079 mm |
| K2 runs | 39/40 FAIL (board 2.08 mm) | 39/40 FAIL (board 3.29) | 20/40 FAIL (board 4.31, lip 3.83) | 33/40 FAIL (patch 4.42) |
| K3 | 10/10 | 10/10 | 10/10 | 10/10 |
| K4a braking | FAIL (not monotone) | pass | FAIL (70 mm at every friction) | pass |
| K4b lip | pass | pass | pass | pass |
| K4c pivot (of 90 degrees) | pass, 23.9 to 10.2 | pass, 42.2 to 40.6 | FAIL, 32.4-33.9 flat | pass, 37.7 to 26.4 |
| K4d slip | pass, 0.024 to 0.139 | FAIL (none, -0.002 to -0.010) | pass, 0.026 to 0.197 | FAIL (none, 0.000-0.002) |
| K5 board | 2/10 FAIL (deck +2.8 to 5.2 mm) | 9/10 FAIL | 10/10 (+17 to 27 mm) | 10/10 (+10 to 13 mm) |
| K6 scan | **0.14 ms**, exact | 1.37 ms, 99.7 % | 2.06 ms FAIL | 1.29 ms, 98.3 % |
| K7 | pip, 1.5 h | pip, 0.75 h | pip + torch, 2.5 h | conda only, 2 h |

**Every engine out.** Each failed K2, and each also failed one of K4 or K5.
Why each failed:
* **MuJoCo:** its default pyramidal friction cone shoved the board instead
  of letting it rock. Braking's order broke by up to 3.8 mm.
* **Drake:** hydroelastic contact runs at 0.6 RTF on this CPU, 9x too
  slow. Its compliance acts only on the normal force, so the patch gives no
  slip.
* **Genesis:** its velocity controller adds phantom inertia to each driven
  wheel, so braking ignores friction. The 10 ms step lets impacts reach
  4 mm.
* **Chrono:** the motor law forces a 0.1 ms explicit step, 17x too slow.
  Normal-only compliance again: no slip on the patch.

## 4. Round 2: settings the documentation offers (amendment 6)

The user chose a second round for the two engines that met K1. The bars
were unchanged.
* **MuJoCo:** elliptic cone, `impratio` 10, 1 ms step.
* **Genesis:** 1 ms step.

| | MuJoCo round 2 | Genesis round 2 |
|---|---|---|
| K1 RTF | **31.9** | 3.25 FAIL |
| K2 | 40/40, deepest **1.98 mm** (board) | 40/40, deepest 1.02 mm |
| K3 | 10/10 | 10/10 |
| K4a braking at 0.5 m/s | pass: 67.2 mm at friction 0.3, 21.1 mm at 1.0 | pass: 44.0, 20.1 |
| K4b lip | pass: held at 0.3 m/s, crosses at 0.5 | pass |
| K4c pivot | pass: 23.0 to 9.6 degrees | pass: 32.9 to 28.5 |
| K4d slip | pass: 0.025 to 0.180 | pass: 0.026 to 0.166 |
| K5 board | **10/10**, deck +16.3 to 18.8 mm, tilt 3.0-3.4 degrees | 5/10 FAIL, +3.6 to 6.5 mm |
| K6 scan | 0.14 ms, exact | 2.27 ms FAIL |

**MuJoCo passes every bar, so it is chosen.** The elliptic cone fixed both
of round 1's MuJoCo failures. Braking now orders right, because friction
saturates on a true circle. The board now rocks, because a pushing contact
no longer locks against the pyramid's edges. The smaller step brought the
board contact under 2 mm. The price is speed: 113 down to 32 RTF, still
six times the bar.

## 5. What the videos show (stills at the same moment)

The camera is fixed, above and to the side, the same in every engine.

**Board push at 5 s** (`frames/<engine>-board*.jpg`):

| Engine | What happens |
|---|---|
| MuJoCo round 1 | The Rover parks against the deck; the board barely moves (K5 2/10) |
| MuJoCo round 2 | The deck tips and the board is carried ahead of the Rover (K5 10/10) |
| Genesis round 1 | The board is driven off across the floor, rocking |
| Genesis round 2 | On screen much as round 1, but the deck rises only 3.6-6.5 mm: under 5 mm in half the seeds |
| Drake | The Rover presses into the deck; the board tilts 7 degrees on its rocker |
| Chrono | The board is pushed away along the floor |

**The 12 mm lip at 2.2 s** (`frames/<engine>-lip*.jpg`, at each engine's
first crossing speed): in every engine the Rover is just over the edge, so
K4b agrees across all four. The engines differ on the board and on the
patch, not on the lip.

## 6. Carried to the design step (A), not hidden

* **K2's margin is 1 %:** the deepest board contact is 1.98 mm against a
  2 mm bar. A heavier Rover or a stiffer board from 3.329.D may cross it.
  The step is 1 ms and could halve.
* **MuJoCo's pivot reaches only 10-23 of 90 degrees**, the least of the
  four engines. K4c has no bar on the amount; accuracy is E's, against the
  Rover.
* **The elliptic cone's effect was seen first** in a harness check before
  round 2 was asked for (`mujoco/SETUP.md`). Round 2's settings were
  written down before its run.
* **Every value is a placeholder** until 3.329.D measures the Rover. A1
  judged behaviour (does the physics respond the right way), not accuracy.
* **Genesis's builder noted** that under pure Coulomb friction a skid-steer
  pivot's shortfall depends on geometry, not friction. K4c's "more at
  higher friction" may therefore not be physics. The bar stood as written.

## 7. Reproduce

```bash
cd evaluations/mujoco-3329/engines/bakeoff
python3 run_all.py mujoco                        # round 1, one engine
BAKEOFF_ROUND=2 python3 run_all.py mujoco genesis --videos
python3 results_page.py                          # results.html from the JSON
```

Each engine's environment and install command: `<engine>/SETUP.md`.
