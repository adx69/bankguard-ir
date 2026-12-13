# BankGuard-IR

A local workbench for investigating suspected account takeover behind disputed payments. It groups noisy alerts into incidents, ranks them with visible arithmetic, tests three explanations under fixed limits, and cites the original records for every claim. When evidence is missing or contradictory, it says so.

All data is synthetic. There are no bank integrations, account changes or automated actions.

> **Status:** the pipeline, model, ranking and investigation work from the command line. The web interface, evidence pack export and benchmark are not built yet. See [PLAN.md](PLAN.md).

## Quick start

Needs [uv](https://docs.astral.sh/uv/) and about 250 MB of disk for dependencies. uv fetches Python 3.13 if it is missing. No GPU.

```bash
uv sync
```

```bash
uv run bankguard seed
```

```bash
uv run bankguard train
```

```bash
uv run bankguard incidents --disputed
```

The top incident is the walkthrough case: a disputed ₹49,999 payment at 02:13 IST. Copy its `inc_…` ID and investigate it:

```bash
uv run bankguard investigate <incident-id>
```

Now replay it with one record changed. The original run is kept.

```bash
uv run bankguard investigate <incident-id> --replay-confirmation approved
```

```bash
uv run bankguard investigate <incident-id> --replay-confirmation removed
```

| Confirmation record | Outcome |
|---|---|
| As stored (customer denied the payment) | Evidence supports possible unauthorized use |
| Changed to approved | Inconclusive, contradiction shown |
| Removed | Inconclusive, missing evidence named |

## How it works

1. **Import.** Typed adapters for login, device, payment and dispute records. Bad rows are quarantined with a reason. Importing a file twice changes nothing.
2. **Correlate.** Versioned rules raise alerts, repeats collapse, and a weighted graph joins them. A shared IP address alone never joins two customers.
3. **Rank.** An Isolation Forest, trained only on earlier behaviour, feeds one of nine factors in a 0–100 score. An anomaly is unusual behaviour, not proof of wrongdoing.
4. **Investigate.** At most 2 evidence bundles, 10 queries, 3 model calls and 30 seconds. Fixed contracts decide the outcome. An optional local model may only choose which check runs next.

More detail: [architecture](docs/architecture.md), [decisions](docs/adr/), [handoff and server setup](docs/handoff.md).

## Tests

```bash
uv run pytest -q
```

## Limitations

- Results describe a simulator that we wrote. They say nothing about real fraud rates.
- The generator and the evidence contracts share authors, so agreement between them is partly by design.
- A takeover in which the customer is tricked into approving both the device and the payment looks legitimate to this system.
- The local model path has been tested only with fake models. No real model has been run.
- There is no login. Keep it on one machine or a private network.

## Authors

ADX and Sarthak.
