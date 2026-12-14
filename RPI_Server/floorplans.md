# GaKuna — Floor Plans (CDM Building 2, Floors 1 & 2)

Source: hand-drawn layout by the team (Xander's sketch). **Schematic, not to scale.**
Replace with the architect's measured plans once received (request letter to Arch. Aldous Frederick Tobias).

Images: [`floorplans/floor1.svg`](./floorplans/floor1.svg) · [`floorplans/floor2.svg`](./floorplans/floor2.svg)

Legend: `ROOM` = red · `STAIRS` = orange · `NODE` = blue · `EXIT` = green

---

## Floor 1 (ground) — Unity `floor = 0`

```
┌──────┬──────────────────────┬──────────────┬──────────────────────┬──────┐
│STAIRS│                      │ STAIRS (mid) │                      │STAIRS│
│ LEFT │        ROOM          ├──────────────┤        ROOM          │RIGHT │
│      │                      │              │                      │      │
├──────┴──────────────────────┴──────────────┴──────────────────────┴──────┤
│                              CORRIDOR                                     │
│  [N11]  - - - - - - - - - - - - - - ▼ - - - - - - - - - - - - -  [N12]   │
│                                     │                                     │
└─────────────────────────────────────┼─────────────────────────────────────┘
                                  ┌───┴────┐
                                  │  EXIT  │   ← only exit in the building
                                  └────────┘
```

| Node | Unity name | Position | Left neighbor | Right neighbor | isExitNode | isStairNode |
|---|---|---|---|---|---|---|
| Node 11 | `Node11` | Left end, bottom corridor | none (wall) | Node 12 | true | true |
| Node 12 | `Node12` | Right end, bottom corridor | Node 11 | none (wall) | true | true |

Reaching either floor-1 node counts as reaching the exit in training (`SimulateFromNode`).

---

## Floor 2 — Unity `floor = 1`

```
┌──────┬──────────────────────┬──────────────┬──────────────────────┬──────┐
│STAIRS│                      │ STAIRS (mid) │                      │STAIRS│
│ LEFT │        ROOM          ├──────────────┤        ROOM          │RIGHT │
│      │                      │              │                      │      │
├──────┴──────────────────────┴──────────────┴──────────────────────┴──────┤
│                              CORRIDOR                                     │
│  [N21]  - - - - - - - - - - - - - - ┬ - - - - - - - - - - - - -  [N23]   │
│                                   [N22]                                   │
└───────────────────────────────────────────────────────────────────────────┘
        ↓ left stairs → Node 11                    ↓ right stairs → Node 12
```

| Node | Unity name | Position | Left neighbor | Right neighbor | isExitNode | isStairNode |
|---|---|---|---|---|---|---|
| Node 21 | `Node21` | Left end | none (wall); stairs → Node 11 | Node 22 | false | true |
| Node 22 | `Node22` | Middle, bottom wall | Node 21 | Node 23 | false | false |
| Node 23 | `Node23` | Right end | Node 22 | none (wall); stairs → Node 12 | false | true |

---

## Combined Graph (what the ML model sees)

```
FLOOR 2:  N21 ─── N22 ─── N23
           │               │
        (left stairs)  (right stairs)
           │               │
FLOOR 1:  N11 ─── EXIT ─── N12
```

Stair connections are modeled as plain neighbor links: `Node21.leftNeighbor = Node11` and
`Node23.rightNeighbor = Node12`. There is no separate stairs state in `SignageState`.

---

## Notes for Agents / Open Items

- **Middle orange block** (small, top-center on both floors) is drawn as stairs in the sketch but is **not wired into the node graph**. Treat as decorative until the team confirms its function.
- **Room names, dimensions, and exact stair positions are unknown.** Do not invent measurements; keep `distanceToExit` as graph-hop or Unity-scene distance until real plans arrive.
- **Floor 2 has no exit.** All floor-2 evacuation must pass through a stair-adjacent node to floor 1.
- Unity Inspector needs `floor1Y` and `floor2Y` set from the actual scene (see `ml-training.md`).
- The black thick segment at the bottom center of the floor 2 sketch has no known meaning; it is omitted from the SVG.
