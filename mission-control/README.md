# Agent Mission Control

Public, local-only subset of a project registry and AI work-planning toolkit.
It inspects repository metadata, produces bounded goal packets, recommends
routes from an explicit policy, and accounts for usage across attempts and
actors. Unknown costs stay unknown; aggregate usage is not presented as
exclusive actor attribution. The policy uses fictional model names.

```sh
python demo.py
python -m unittest discover -s tests -v
```

For tests, set `PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH='src'`).
The demo invokes the CLI to create a fabricated goal, choose a synthetic
route, write metadata to a temporary ledger and summarize the result.
The public copy contains no actual registry, ledger, model settings,
provider calls, or deployment capability. Route recommendations are
illustrative and do not measure model performance.
