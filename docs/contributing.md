---
title: Contributing — timeseries-qc
description: How to contribute to the timeseries-qc library — development setup, testing, and pull request guidelines.
---

# Contributing

## Development Setup

```bash
git clone https://github.com/your-org/timeseries-qc.git
cd timeseries-qc
pip install -e ".[dev]"
```

## Running Tests

```bash
pytest tests/
```

## Adding a New Rule

1. Subclass `Rule` in `tsqc/rules/builtins.py`
2. Set `name` and implement `check(series: pd.Series) -> pd.Series[bool]` (same index, `True` = flagged; must tolerate NaN)
3. Export from `tsqc/rules/__init__.py` and `tsqc/__init__.py`
4. Add a `check: <name>` handler in `tsqc/config/yaml_parser.py`
5. Add tests in `tests/test_rules.py`

Rules must not add or drop rows. The one exception is `GapRule` (`tsqc/rules/gap.py`), which works through the "align to expected grid" stage in `tsqc.check()`. See [Architecture](architecture.md).

## Code Style

- Follow PEP 8
- Type hints for all public functions
- Docstrings for all public classes and methods

## Brand & Design

Visual identity (logo, colors, typography, social cards, report chrome) is
documented in the [Design System](design.md).

When changing docs UI, README badges, HTML reports, or marketing images:

1. Follow [Design System](design.md) tokens and do/don’t rules
2. Rebuild assets with `python scripts/build_brand_assets.py` and
   `python scripts/generate_social_preview.py` when the logo or social card changes
3. Keep Material indigo for docs accents; keep Plotly chart colors unless the
   change is intentional and documented

## Pull Request Process

1. Fork the repository
2. Create a feature branch
3. Add tests for your changes
4. Ensure all tests pass
5. Submit a pull request

## Reporting Issues

Report bugs and feature requests at:

[https://github.com/nagusubra/timeseries-qc/issues](https://github.com/nagusubra/timeseries-qc/issues)

## License

By contributing, you agree that your contributions will be licensed under the MIT License.

## Next Steps

- [Roadmap](roadmap.md) — planned features
- [Architecture](architecture.md) — internal design
- [Changelog](changelog.md) — version history
