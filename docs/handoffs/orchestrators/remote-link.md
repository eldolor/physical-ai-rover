---
scope: remote-link
kind: cloud
session: none
handoff: none; its plan is `ros-alignment/3.388-aws-remote-link.md`
slots: 0 until the user starts it
running: none
paused: not started (the user assigns it, 2026-12-18)
updated: 2026-12-19 15:50
---

# remote-link

The deployed twin reaches the Rover through AWS instead of ngrok: the board
dials out to IoT Core, the phone signs in with Cognito, WebRTC video from
the start (the user, 2026-12-18 and 12-19). Steps C to G and K are cloud
work against a local broker. B, H, J, M and N run on the Jetson or the
Rover and belong to the desktop scope. Every deploy is the user's yes, one
item at a time.

## Queue

1. Decisions item 2 answered by the user, 2026-12-19 (recorded in the
   section). Nothing to ask before C.
2. 3.388.C and 3.388.D at once (they share no file). Hand 3.388.B and
   3.388.J to the desktop queue the same day.
3. 3.388.E after D; 3.388.F after C; 3.388.G after F; 3.388.K after C, E
   and F.
4. 3.388.H on the desktop once B, E, G, J and K are on `dev`: the stack
   deploy and the twin's sync are asked of the user, each on its own.
5. Then, each on the user's word: 3.388.M (cut-over), 3.388.L (push, if H's
   message count calls for it).
6. 3.388.N waits on the replacement Rover (late January 2027).
