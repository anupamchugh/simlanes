# Contributing

SimLanes is early. Keep changes focused on simulator identity, lane isolation, and release evidence.

## Development

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest
```

## Good First Issues

- Add manifest examples for real iOS/watchOS/visionOS projects without private paths.
- Improve `simctl launch` proof for short-lived apps.
- Add safer cleanup diagnostics for stuck simulators.
- Add JSON schema validation for manifests.

## Scope

Belongs here:

- simulator lane assignment
- queue locks
- identity verification
- app conflict cleanup
- evidence reports

Probably belongs upstream in `serve-sim`:

- browser streaming UI
- stream protocol changes
- multi-stream dashboard rendering
