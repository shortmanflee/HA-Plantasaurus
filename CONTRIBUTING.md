# Contribution guidelines

Contributing to this project should be as easy and transparent as possible, whether it's:

- Reporting a bug
- Discussing the current state of the code
- Submitting a fix
- Proposing new features

## Github is used for everything

Github is used to host code, to track issues and feature requests, as well as accept pull requests.

Pull requests are the best way to propose changes to the codebase.

1. Fork the repo and create your branch from `main`.
2. If you've changed something, update the documentation.
3. Make sure your code lints (using `scripts/lint`).
4. Make sure the tests pass (`python3 -m pytest`), and add tests for what you changed.
5. Issue that pull request!

## Any contributions you make will be under the MIT Software License

In short, when you submit code changes, your submissions are understood to be under the same [MIT License](http://choosealicense.com/licenses/mit/) that covers the project. Feel free to contact the maintainers if that's a concern.

## Report bugs using Github's [issues](../../issues)

GitHub issues are used to track public bugs.
Report a bug by [opening a new issue](../../issues/new/choose); it's that easy!

## Write bug reports with detail, background, and sample code

**Great Bug Reports** tend to have:

- A quick summary and/or background
- Steps to reproduce
  - Be specific!
  - Give sample code if you can.
- What you expected would happen
- What actually happens
- Notes (possibly including why you think this might be happening, or stuff you tried that didn't work)

People *love* thorough bug reports. I'm not even kidding.

## Use a Consistent Coding Style

The code is formatted and linted with [ruff](https://docs.astral.sh/ruff/) (`scripts/lint`), using the rules in [`.ruff.toml`](./.ruff.toml).

## Test your code modification

This integration started from the [integration_blueprint template](https://github.com/ludeeus/integration_blueprint).

It comes with a development environment in a container, easy to launch
if you use Visual Studio Code. `scripts/develop` starts a stand-alone
Home Assistant instance configured with the included
[`configuration.yaml`](./config/configuration.yaml) file, with this integration loaded.
To try it end to end you also need a Plantasaurus server (0.2.0 or newer) and an API token.

The tests use [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)
and a recorded snapshot in [`tests/fixtures/snapshot.json`](./tests/fixtures/snapshot.json), so they don't need a server:

```bash
python3 -m pytest
```

## License

By contributing, you agree that your contributions will be licensed under its MIT License.
