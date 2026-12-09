Mathematica / Wolfram Language Integration
==========================================

A Wolfram Language paclet wrapper is included under ``mathematica/FkCompute/``.
It provides a thin Mathematica interface that delegates all computation to the
Python ``fkcompute`` package via a Python bridge.

Prerequisites
-------------

* **fkcompute** installed and working in a Python environment (``fk --help``
  should succeed).
* **Wolfram Mathematica** 12.0 or later (or a compatible Wolfram Engine).

Installation
------------

Install the paclet from the repository:

.. code-block:: mathematica

   (* From within Mathematica *)
   PacletInstall["path/to/mathematica/FkCompute.paclet"]

Or load it directly without installing:

.. code-block:: mathematica

   Get["path/to/mathematica/FkCompute/Kernel/FkCompute.wl"]

Basic Usage
-----------

Use the Python bridge from the same checkout as the paclet.

.. code-block:: mathematica

   Needs["FkCompute`"]
   FK[{1, 1, 1}, 2]
   result = FK[{1, 1, 1}, 2, "ReturnType" -> "Association"]
   result["terms"]

For knot 8_20, set braid to {1, 1, 1, -2, -1, -1, -1, -2}. Compute the inversion once with ``datum = InversionDatum[braid]`` and reuse it with
``FK[braid, degree, datum]``. The signs are in ``datum["inversion_data"]``.

Enumerate the distinct valid assignments from the permutation search on the exact braid word. The result is an empty list when no candidate passes.

.. code-block:: mathematica

   braids = <|"L9n18{0}" -> {-1, -2, -2, -2, -1, -2, -2, -2, -1},
              "L9n18{1}" -> {2, -3, 2, 3, 1, 2, -3, 2, 3, 1}|>;
   data = Map[FkCompute`InversionData, braids];
   Map[Function[datums, Lookup[datums, "inversion_data"]], data]

GPU selection
-------------

With the matching Linux CUDA helper installed in the selected Python environment
(build both packages with ``python -m pip install . ./cuda``), use
``FK[{1,-2,1,-2}, 31, "Backend" -> "CUDA"]``. CUDA supports bounded FK state sums
for knots and links, subject to memory and transform size. Use ``"Auto"`` for CPU fallback, or
``"CPU"`` to force OpenMP. The default ``Automatic`` inherits the Python default (auto) or the file
setting. An explicit backend overrides all jobs in a config call. Inspect
``result["metadata"]["backend"]`` with ``"ReturnType" -> "Association"``.

Symbolic Output from the Python Layer
---------------------------------------

The Python backend can produce LaTeX or Mathematica-syntax strings directly:

From Python:

.. code-block:: python

   from fkcompute import fk
   from fkcompute.output.symbolic import format_symbolic_output

   result = fk([1, 1, 1], 2)
   mma_str = format_symbolic_output(result, "mathematica")
   print(mma_str)

From the CLI:

.. code-block:: bash

   fk simple "[1,1,1]" 2 --format mathematica

The resulting string can be pasted directly into a Mathematica notebook.

Reformatting a Saved Result
----------------------------

If you saved an FK result to JSON, you can reformat it for Mathematica at
any time:

.. code-block:: bash

   fk print-as data/trefoil.json --format mathematica

Or from Python:

.. code-block:: python

   import json
   from fkcompute.output.symbolic import format_symbolic_output

   with open("data/trefoil.json") as f:
       result = json.load(f)
   print(format_symbolic_output(result, "mathematica"))

Architecture of the Paclet
----------------------------

The paclet calls:

.. code-block:: bash

   python -m fkcompute.mathematica_bridge <braid_json> <degree>

and parses the JSON output.  The bridge module simply wraps
:func:`fkcompute.fk` and serialises the result.

Troubleshooting
---------------

Python Not Found by Mathematica
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Set the Python executable path explicitly before loading the paclet:

.. code-block:: mathematica

   FkCompute`PythonPath = "/usr/bin/python3";
   Needs["FkCompute`"]

Wrong Python Environment
~~~~~~~~~~~~~~~~~~~~~~~~

If ``fkcompute`` is installed in a virtual environment, activate it or point
``FkCompute`PythonPath`` to the environment's Python binary:

.. code-block:: mathematica

   FkCompute`PythonPath = "/home/user/myenv/bin/python3";
