# GT7 Tyre Telemetry

[![CI](https://github.com/francmarra/gt7-telemetry/actions/workflows/ci.yml/badge.svg)](https://github.com/francmarra/gt7-telemetry/actions/workflows/ci.yml)

**Tyre-focused telemetry for Gran Turismo 7.** It records the telemetry your PS5 streams and, after
the session, shows where you reached the grip limit, where you went past it and where you left grip
on the table, and links that to the time you gained or lost.

It is meant to back up what you already hear from the tyres in the game, not to replace it.

## Quick start (no PS5 needed)

```bash
git clone https://github.com/francmarra/gt7-telemetry.git
cd gt7-telemetry
uv sync
uv run gt7 app
```

The app opens with the sample session in `sample_data/`, which I recorded myself.

## Recording your own session

1. On the PS5, find its IP address (*Settings → Network → View Connection Status*).
2. Start GT7, then on a computer on the same network run:

   ```bash
   uv run gt7 record --ps5 192.168.1.50
   ```

   It asks for the track and the tyre compound (or pass `--track spa --tyres RM`). Drive, then
   stop with **Ctrl+C**. The session is saved under `sessions/`.
3. Run `uv run gt7 app` and pick the session in the sidebar.

`uv run gt7 replay <session>` prints a summary of a session. `--reparse` rebuilds its frames from
the raw packets after a parser update.

## Live dashboard

`gt7 live` opens a race dashboard in the browser (http://127.0.0.1:8765) that updates about
30 times a second: shift lights, gear, speed and RPM, lap times and the delta to your best lap,
tyre temperatures coloured by the compound's window, slip per wheel, a 15-second throttle/brake
trace and the g-g point over your grip envelope for this car and track.

```bash
uv run gt7 live --ps5 192.168.1.50   # drive in GT7; the session is recorded as with `gt7 record`
uv run gt7 live --demo <session>     # replay a recorded session as if it were live
uv run gt7 live --keyboard           # no PS5: drive a toy car with W/A/S/D in the browser
```

**Race display layout.** `gt7 live --layout 296` shows a second layout styled after the
"RACE 1" page of the Ferrari 296 GT3's Bosch DDU 10 race display: shift lights over a rev scale,
big gear, speed, wheel slip, throttle/brake and TCS/ASM, fuel (level, used this stint, last lap,
predicted next lap), tyre temperatures (blue cold, black in window, red hot), previous lap, live
diff to the best lap and predicted lap, plus lock-up lights at the sides (magenta fronts, cyan
rears). Fields GT7 does not send (tyre pressures, ABS/TC levels, brake bias) are replaced by ones
it does.

**Shift lights.** The LEDs fill up to the ideal upshift RPM of the current gear and then all
turn **fluorescent blue**: shift now. The points are learned per car from your own recorded
sessions (full throttle, straight line, no wheelspin): every gear drives the same engine, so one
force-vs-RPM curve is fitted to all of them, and the ideal shift is where the next gear, at the same
speed, pushes at least as hard. Pass `--bop H|M|L` when recording to keep the BoP versions apart
(sessions of the same BoP are preferred, then any BoP). Without enough data a gear falls back to the
game's own shift alert. Known limit: different gear-ratio setups of the same car are not told apart.

While `gt7 live --ps5` is recording, `gt7 app` shows that session as **🔴 LIVE** and refreshes
it as new laps come in. The keyboard simulator closes a lap every 2 km and is never recorded.

## What it shows

| Page | What you get |
|---|---|
| **Lap** | Time delta to the reference lap by distance, and lined up underneath it: slip ratio per wheel (lock-ups and wheelspin marked), % of the grip limit used, understeer index and sideslip. |
| **Corners** | One row per corner: time lost against the reference, peak % of the limit, lock-ups, wheelspin, peak understeer. Selecting a corner zooms the Lap page to it. |
| **Map** | The track coloured by % of the limit, a tyre temperature or a wheel's slip, plus the lap's g-g diagram over the grip envelope. |
| **Stints** | Lap time and tyre temperature trends per stint, % of the distance spent inside the compound's temperature window, and an editor to fix stints and compounds. |

## What can and cannot be measured

GT7's telemetry packet has, for each wheel, the tyre surface temperature, the wheel's rotation
speed, the tyre radius and the suspension height. It has **no tyre wear, no tyre pressure and no
tyre forces**, and no pit-lane flag or track name. So:

- **Slip ratio is measured.** It compares each wheel's speed (rotation × radius) with the car's
  speed, so lock-ups and wheelspin come straight from the data.
- **The grip limit is estimated.** The tool computes your accelerations in the car's frame and
  builds a g-g envelope from your own valid laps with the same car at the same track. "% of the
  limit" is relative to that envelope, not to the tyre's physical limit. With a single session
  the envelope is marked *provisional*. It improves as you record more sessions.
- **The understeer index is relative.** It compares the car's yaw rate with what the steering
  input should give, calibrated on your own low-grip-demand corners. GT7 does not send the
  wheelbase or the steering ratio.
- **Temperature windows are approximate.** They are community values, not official data. Copy
  `src/gt7telemetry/default_tyres.toml` to `./tyres.toml` and edit it.
- **Wear can only be inferred**, from how lap time and temperatures evolve over a stint.
- **Pit stops are inferred** from a refuel or a sudden drop of all four tyre temperatures. You
  can correct them in the Stints page.

## Export to bop-radar

`gt7 export-measurements --out ../bop-radar/data/measured.json` writes measured fuel use
(% of the tank per lap and per km) and a grip-loss indicator (% per lap, from the g-g envelope
of each lap in the first stint) for each car, track and compound. The file format is
`schema: 1`, and bop-radar shows these values on the car page.

Only sessions recorded with fuel and wear at x1 are used (`--fuel-mult 1 --wear-mult 1`, or
answer the prompt), with at most 1 % packet loss and at least 5 clean laps. Skipped sessions are
listed with the reason. How to record useful sessions: `docs/telemetry-protocol.md` in
[bop-radar](https://github.com/francmarra/bop-radar).

## Architecture

```
PS5 ──UDP 33740──▶ capture ──▶ recorder ──▶ sessions/*/frames.parquet
      ◀─heartbeat 33739─┘                            │
                              analysis: laps / tyres / grip (DuckDB/pandas)
                                                     │
                                                app (Streamlit)
       live: capture / replay / keyboard sim ──▶ LiveState ──WebSocket──▶ browser dashboard
       replay (reads recorded sessions) ──▶ same frame interface as capture
```

| Module | Responsibility |
|---|---|
| `capture` | Heartbeat to the PS5, UDP receive, Salsa20 decryption, packet parsing, sequencing. |
| `recorder` | Writes the session in 10-second chunks (2 s under `gt7 live`) (`frames.parquet`, `meta.json`, optional `raw.bin`). |
| `replay` | Reads sessions back, recovers crashed recordings, re-parses `raw.bin`. |
| `analysis` | Pure functions on DataFrames: laps, slip and stints, grip and envelope. |
| `app` | Streamlit UI on top of `analysis`. |
| `live` | Live state (pure calculations), keyboard simulator, Starlette/uvicorn server and the dashboard page. |
| `cli` | `gt7 record`, `gt7 live`, `gt7 replay`, `gt7 app`. |

## How the protocol works

The client sends a one-byte heartbeat (`A`, `B` or `~`) to port 33739 on the PS5, about every
10 seconds. The PS5 answers with about 60 packets per second to port 33740. Each packet is
encrypted with Salsa20:

- key: the first 32 bytes of `Simulator Interface Packet GT7 ver 0.0`;
- nonce: built from a 4-byte IV stored at offset `0x40` of the packet. IV1 is that value, IV2 is
  IV1 XOR a constant that depends on the heartbeat (`A` `0xDEADBEAF`, `B` `0xDEADBEEF`, `~`
  `0x55FABB4F`), and the nonce is IV2 followed by IV1, both little-endian;
- after decryption the packet starts with the magic `G7S0` (`0x47375330`).

This tool always uses heartbeat `~`, which gives the largest packet, the 344-byte one that
includes the steering angle.

The parser in this repository is my own code, but the protocol itself was reverse-engineered by
the community. Thanks to:

- **Nenkai**: [PDTools](https://github.com/Nenkai/PDTools) (`SimulatorInterface`), the reference
  for packet layout, flags and the per-heartbeat keys;
- **Bornhall**: [gt7telemetry](https://github.com/Bornhall/gt7telemetry), the original Python
  decoder;
- **snipem**: [gt7dashboard](https://github.com/snipem/gt7dashboard), a dashboard and its packet
  handling.

## Design decisions

- **Parquet files instead of a database.** One user, one session at a time: a folder per session
  is simple, portable and fast to query with DuckDB.
- **Distance instead of time.** Laps are resampled every metre, so two laps are compared at the
  same point of the track, not at the same second.
- **An envelope per car and track, built across sessions.** A single session underestimates the
  limit. Pooling your valid laps gives a steadier reference.
- **Raw packets kept.** `raw.bin` plus a `parser_version` in `meta.json` mean a session can be
  re-parsed if the protocol or the parser changes.

## Limitations

- The protocol is unofficial and may change with GT7 updates. If most packets stop decrypting,
  the recorder warns about it.
- The track is typed in by hand. Automatic track recognition is not implemented.
- Setup analysis is out of scope (most of my races are BoP with fixed setups).

## Roadmap

- **Phase 2 (done):** live dashboard (`gt7 live`).
- **Phase 3 (optional):** an LLM coach working on the computed metrics, evaluated against
  annotated laps.

## Development

```bash
uv sync
uv run ruff check && uv run ruff format --check && uv run mypy src && uv run pytest
```

## License

[MIT](LICENSE)
