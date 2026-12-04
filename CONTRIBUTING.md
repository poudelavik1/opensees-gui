# Contributing

Thanks for helping.

1. Fork the repository and create a branch.
2. Install in editable mode: `python -m pip install -e .[dev]`
3. Make your change. Keep these boundaries:
   - `core/` must not import Qt or PyVista.
   - `codegen/` only reads the model and returns text.
   - `gui/` holds everything visual.
4. Add or update tests. For new analysis features, add a test that runs the
   generated script and compares it with a hand calculation.
5. Run `python -m pytest` and open a pull request describing what changed and why.

Please open an issue first for big changes, so we can agree on the approach.
