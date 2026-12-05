# Contributing

Thank you for your interest! **Everyone is welcome to contribute** to OpenSees GUI:
engineers, students, researchers and developers, beginners and experts alike.
Every contribution helps, big or small.

## Ways to help without writing code

- **Report bugs**: open an [issue](https://github.com/poudelavik1/opensees-gui/issues)
  saying what you did, what you expected and what happened. Attach the project file
  (`*.osg.json`) or the `.e2k` file if you can.
- **Suggest features**: tell us what would make the tool useful for your work.
- **Check results**: compare the app's results with hand calculations, other
  structural analysis software or plain OpenSees, and report any difference.
- **Share test models**, especially `.e2k` files that don't import correctly.
  Remove anything confidential first.
- **Improve documentation**: tutorials, screenshots, examples, translations.

## Contributing code

1. Fork the repository and create a branch for your change.
2. Install in editable mode: `python -m pip install -e .[dev]`
3. Run `python -m opensees_gui.dev` while you work: the app restarts each time you
   save a file.
4. Make your change. Keep these boundaries:
   - `core/` must not import Qt or PyVista.
   - `codegen/` only reads the model and returns text.
   - `gui/` holds everything visual.
5. Add or update tests. For new analysis features, add a test that runs the
   generated script and compares it with a hand calculation.
6. Run `python -m pytest` and open a pull request describing what changed and why.

Good first tasks are in the **Roadmap** section of the [README](README.md). For big
changes, please open an issue first so we can agree on the approach together.

## Questions

Not sure where to start, or stuck? Open an issue and ask. There are no silly
questions, and we're happy to help you make your first contribution.

## Code of conduct

Be kind and respectful. We want this to be a friendly place for people of every
background and experience level.
