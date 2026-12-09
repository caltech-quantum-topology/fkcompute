# Mathematica / Wolfram Language (`FkCompute` Paclet)

This repo includes a Wolfram Language wrapper (Paclet) under `mathematica/FkCompute/`.

It calls into Python via a small JSON bridge implemented in `src/fkcompute/mathematica_bridge.py`.

Open [GettingStarted.nb](../mathematica/GettingStarted.nb) in Mathematica for an executable walkthrough.

## Requirements

- Mathematica 12+
- Python 3.9+ with `fkcompute` installed
- Paclet 0.2.2 requires the Python bridge from the same release or checkout.

## Install The Paclet

From Mathematica:

```wl
PacletInstall["/path/to/fkcompute/mathematica/FkCompute.paclet"]
Needs["FkCompute`"]
```

## Basic Usage

Compute from a braid + degree:

```wl
res = FK[{1, 1, 1}, 2];
braid820 = {1, 1, 1, -2, -1, -1, -1, -2};
datum = FkCompute`InversionDatum[braid820];
res = FK[braid820, 2, datum];
signs = datum["inversion_data"];
```

Compute from a YAML/JSON config file (same format as the `fk config` CLI):

```wl
res = FK["config.yaml"];
```

Enumerate the distinct valid assignments from the permutation search on the exact braid word. The result is an empty list when no candidate passes.

```wl
braids = <|"L9n18{0}" -> {-1, -2, -2, -2, -1, -2, -2, -2, -1},
           "L9n18{1}" -> {2, -3, 2, 3, 1, 2, -3, 2, 3, 1}|>;
data = Map[FkCompute`InversionData, braids];
Map[Function[datums, Lookup[datums, "inversion_data"]], data]
```

## CUDA backend

On Linux, install the packages from this checkout into the Python environment that
Mathematica uses. Building the helper from source requires a CUDA toolkit and
CMake 3.24 or later. Installing its prebuilt wheel only requires a compatible
NVIDIA driver at runtime.

```bash
python -m pip install . ./cuda
```

```wl
SetFkComputePythonExecutable["/path/to/that/environment/bin/python"];
FK[{1, -2, 1, -2}, 31, "Backend" -> "CUDA"]
result = FK[{1, -2, 1, -2}, 31, "Backend" -> "Auto", "ReturnType" -> "Association"];
result["metadata"]["backend"]
```

CUDA evaluates bounded FK state sums for knots and multicomponent links. The
CPU enumerates the same lattice points as OpenMP and reconstructs the exact
integer coefficients. Memory usage grows with the component degree grid and
the range of Laurent powers. The common figure-eight presentation also has a
specialized kernel for degrees 1–64. `"CUDA"` requires the matching native
helpers and a compatible device. `"Auto"` can fall back to CPU. `"CPU"` selects OpenMP. Omitting the option or using
`Automatic` inherits the Python default (`auto`) or the config file setting.
An explicit option on `FK["run.json", ...]` overrides the file setting for every
job. Config files use lowercase `backend` values. Batch failures appear under
the affected job name. Each notebook call starts its own Python process.

## Options

Options are defined in `mathematica/FkCompute/Kernel/FkCompute.wl`.

Common ones:

- "PythonExecutable" -> Automatic | "/path/to/python"
- "Symbolic" -> True|False
- "Threads" -> Automatic|int
- "Verbose" -> True|False
- "Preset" -> "single thread" | "parallel"
- "MaxWorkers" / "ChunkSize" / "IncludeFlip" / "MaxShifts"
- "SaveData" / "SaveDir" / "Name"

Example:

```wl
res = FK[{1, -2, 1, -2}, 3,
  "Symbolic" -> True,
  "Threads" -> 8,
  "Preset" -> "parallel",
  "Verbose" -> True
];
```

## What Gets Returned?

Braid calls return an exact Wolfram expression by default. Set
`"ReturnType" -> "Association"` for the sparse terms and metadata. Both return
types work without SymPy. Config calls return the result association.

Rebuild the archive with `python mathematica/build_paclet.py`. With a licensed
kernel and the matching Python package installed, run
`wolframscript -file mathematica/test_paclet.wls` to test the installed archive.

## Debugging

- Confirm Python executable:

```wl
FkComputeVersion[]
```

You can also set a default Python executable (see `mathematica/FkCompute/Kernel/FkCompute.wl`):

```wl
$FkComputePythonExecutable = "/usr/bin/python3";
```

- If you see Python bridge failures, ensure the selected Python has `fkcompute` installed and can run:

```bash
python -m fkcompute.mathematica_bridge <<<'{"mode":"version"}'
```
