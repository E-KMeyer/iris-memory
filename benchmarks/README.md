# Benchmarks

`run_synthetic.py` is a deterministic smoke benchmark. Its isolated checks
cover exact hashes, historical/current facts, cross-project negatives and a
two-hop graph case that must fail when graph expansion is disabled. It records
evidence IDs/types, cold and warm latency, environment/commit, operational and
checkpointed storage, and the estimated context-token count.

```bash
uv run python benchmarks/run_synthetic.py --events 1000 --repeats 5
```

It is still not evidence of general memory quality or a baseline comparison.
The planned evaluation matrix in
[`docs/BENCHMARKS.md`](../docs/BENCHMARKS.md) freezes the reader model,
embedder, token budget, commits and datasets before comparing OptMem, Graphify
and Iris Memory.
