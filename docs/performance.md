# Performance Notes

The pipeline uses multiprocessing for inversion search, OpenMP on the CPU, and an optional CUDA backend for state evaluation and exact reconstruction. CPU parallelism is configured in two places:

1. Python multiprocessing during inversion search (Phase 1)
2. OpenMP-style threading inside the C++ backend (Phase 3)

The best settings depend on your braid type and whether you can skip phases using precomputed data.

## Key Knobs

Inversion search (Python):

- `max_workers`: number of worker processes
- `chunk_size`: index range per worker task
- `include_flip`: try mirrored braid variants (increases search)
- `max_shifts`: limit cyclic shifts (reduces search)
- `partial_signs`: constrain some signs to shrink the space
- `weight`: optional stratified weight bound used in feasibility checks

C++ compute:

- `threads`: passed to `fk_main --threads`

I/O (avoid recompute):

- `save_data: true` to persist inversion + ILP + final JSON
- `inversion` / `inversion_file` to skip Phase 1
- `ilp_file` to skip Phase 1 and Phase 2

## Presets

If you are using config files, presets are the easiest way to start:

- `single thread`: low overhead, good for small problems
- `parallel`: uses `cpu_count-1` for both workers and threads

Presets live in `src/fkcompute/api/presets.py`.

## Practical Guidance

- If inversion search dominates:
  - Provide `inversion` when you can (or reuse `*_inversion.json` from a prior run).
  - Try `include_flip: false` unless you know you need flips.
  - Limit `max_shifts` for very long braids.
  - Use `partial_signs` to fix known segments.

- If C++ compute dominates:
  - Increase `threads`.
  - Consider skipping Python phases by reusing an `ilp_file`.

- If you see CPU oversubscription:
  - Reduce either `max_workers` or `threads`.
  - Be aware that BLAS implementations (OpenBLAS) may also use threads; setting `OPENBLAS_NUM_THREADS=1` can help when the C++ backend is already parallel.

## FLINT and CUDA benchmarks

These measurements use prepared ILPs on an AMD Ryzen 9 7900X with four OpenMP threads, FLINT 3.6.0, and an NVIDIA GeForce RTX 5090. Times are wall-clock milliseconds. FLINT includes starting the executable and writing its JSON. CUDA includes state export, GPU evaluation, inverse NTT, CRT, and construction of the Python result. Inversion search, ILP generation, and benchmark validation are outside both timers.

The baseline was the working checkout before these optimizations, including its existing binary state export and shared-factor CUDA evaluator. All 18 inputs matched across both versions and both backends after checking every coefficient, exponent, and the numerical metadata. CPU values are medians of three runs. GPU values are medians of three except for the degree-18 non-torus table knots and the two weaving inputs, which have one GPU run per version.

| Braid or knot | Degree | Lattice points | FLINT before → after (ms) | Speedup | CUDA before → after (ms) | Speedup |
|---|---:|---:|---:|---:|---:|---:|
| W(3,9) | 8 | 184,717 | 794 → 468 | 1.70× | 3,368 → 812 | 4.15× |
| 14n_9277 | 10 | 1,951 | 5.2 → 5.0 | 1.06× | 31.1 → 8.0 | 3.89× |
| 15nh_117112 | 10 | 845 | 3.4 → 3.5 | 0.98× | 14.3 → 4.9 | 2.89× |
| T(2,20) | 10 | 166,114 | 175 → 120 | 1.45× | 2,914 → 497 | 5.87× |
| 10_132 | 12 | 19,297 | 45.0 → 26.4 | 1.71× | 209 → 41.2 | 5.07× |
| 8_20 | 12 | 21,098 | 43.7 → 27.1 | 1.61× | 209 → 54.8 | 3.81× |
| Borromean | 12 | 2,366 | 235 → 110 | 2.14× | 262 → 62.0 | 4.24× |
| Borromean | 16 | 6,936 | 2,389 → 1,104 | 2.16× | 2,786 → 676 | 4.12× |
| T(2,19) | 16 | 22,694 | 35.6 → 31.2 | 1.14× | 397 → 79.4 | 5.00× |
| 14n_9277 | 18 | 1,045,324 | 2,086 → 1,180 | 1.77× | 16,144 → 3,409 | 4.74× |
| 15nh_117112 | 18 | 420,424 | 857 → 493 | 1.74× | 6,309 → 1,240 | 5.09× |
| W(3,10) | 20 | 139,953 | 274 → 206 | 1.33× | 2,762 → 654 | 4.23× |
| T(19,2) | 35 | 1,033 | 9.3 → 5.3 | 1.75× | 30.6 → 9.1 | 3.37× |
| T(20,2) | 35 | 20,545 | 224 → 99.3 | 2.25× | 1,069 → 216 | 4.95× |
| 4_1 | 50 | 650 | 206 → 56.7 | 3.64× | 41.5 → 18.4 | 2.26× |
| T(19,2) | 50 | 8,357 | 69.1 → 25.0 | 2.76× | 215 → 47.1 | 4.56× |
| T(20,2) | 50 | 245,439 | 7,552 → 2,483 | 3.04× | 52,618 → 12,208 | 4.31× |
| T(2,4) | 50 | 650 | 1,029 → 426 | 2.41× | 6,258 → 1,753 | 3.57× |

T(19,2) and T(20,2) use the closures of two repetitions of the ascending generator sequence on 19 and 20 strands. They represent the 19-crossing torus knot and the 20-crossing two-component torus link using 36 and 38 braid crossings. The shorter two-strand presentations were measured separately at degrees 16 and 10. W(3,10) and W(3,9) use ten and nine repetitions of [1, −2], giving a 20-crossing knot and an 18-crossing three-component link. Presentation and truncation degree both affect state count. The figure-eight uses its dedicated kernel. All other CUDA cases use the generic evaluator.

The benchmark directory contains the [raw timings and result hashes](../cpp/benchmarks/backend_results.csv), [prepared ILPs](../cpp/benchmarks/backend_inputs.zip), and [comparison script](../cpp/benchmarks/compare_backends.py). To rerun, extract the ILPs, build both versions, and run the script from an environment importing the candidate Python package. Supply the baseline Python adapter, both binaries, both CUDA libraries, the desired input files, and an output CSV. The script checks results on each run and accepts `--threads` and `--repeats`.
