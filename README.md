# openfront-duo-relay

Local duo relay for an OpenFront Solo AggroBot userscript.

The userscript POSTs to `http://127.0.0.1:8767/duo` every ~950ms with room/match/state info. This server pairs two browser instances sharing the same room code + match fingerprint and returns the partner state.

## Run
Windows:
```bat
Start_Live_Duo.bat
```
Or directly:
```bash
python duo_relay.py
```

## Notes
- Stdlib only, binds to `127.0.0.1` (not exposed to LAN).
- Writes a local `relay.log` (rotated at ~2 MB).
