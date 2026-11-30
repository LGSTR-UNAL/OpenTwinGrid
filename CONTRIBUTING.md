# Contributing to OpenTwinGrid

Contributions are welcome through pull requests.

1. Fork the repository (or create a branch if you have write access) and make your changes there;
   never commit directly to `main`.
2. Run the unit tests before opening the pull request:

   ```bash
   python -m pytest -q tests
   ```

3. Open a pull request against `main` describing what changed and why. If the change affects the
   network construction or the validation, report how the results of `validation/` change.
4. Every pull request must be reviewed and approved by one of the maintainers
   (see `.github/CODEOWNERS`) before it is merged.

Notebooks `notebooks/1.05.*` and `notebooks/4.03.*` reproduce the paper; please clear their outputs
before committing.

By contributing you agree that your code is released under the BSD 3-Clause License of the project
and that data derived from OpenStreetMap follow the ODbL.

## Maintainers

- Ernesto Perez (@ErnestoPerezUN), Universidad Nacional de Colombia
- Dimitris Floros (@fcdimitr), Duke University
