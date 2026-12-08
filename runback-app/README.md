# Runback

CLI that builds a points leaderboard for a start.gg tournament series over a time period.
See `docs/SPEC.md`.

```
uv sync
uv run pre-commit install  # one-time: runs ruff, mypy and pytest before each commit
uv run runback init        # writes ./runback.toml
```

The start.gg API token is read from the `STARTGG_TOKEN` environment variable (see `.env.example`).
It never goes in the config file.
