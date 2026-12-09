BeginPackage["FkCompute`"]

FK::usage =
  "FK[braid, degree, opts] computes the FK invariant using the installed fkcompute Python package.\n" <>
  "FK[configPath] runs from a YAML/JSON config file (same format as the fk CLI).";

InversionDatum::usage =
  "InversionDatum[braid] returns an association containing the sign assignment and braid representative for reuse with FK[braid, degree, datum].";

InversionData::usage =
  "InversionData[braid] lists the distinct valid inversion data found by the permutation search on the given braid word. Each datum can be passed to FK[braid, degree, datum].";

FkComputeVersion::usage =
  "FkComputeVersion[] returns version info for Python and fkcompute as seen by the wrapper.";

$FkComputePythonExecutable::usage =
  "$FkComputePythonExecutable sets the default Python executable used by FkCompute (e.g. \"python3\" or a full path).";

SetFkComputePythonExecutable::usage =
  "SetFkComputePythonExecutable[exe_String] sets the Python executable used by FkCompute.";

GetFkComputePythonExecutable::usage =
  "GetFkComputePythonExecutable[] returns the current Python executable used by FkCompute.";

FK::rettype = "ReturnType must be Expression or Association.";
FK::backend = "Unknown backend `1`. Use Automatic, \"Auto\", \"CPU\", or \"CUDA\".";
FK::pyfail = "Python bridge failed (exit code `1`). stderr: `2`";
FK::pybadjson = "Python bridge returned non-JSON output: `1`";
FK::pyerror = "fkcompute raised `1`: `2`";

Begin["`Private`"]

$FkComputePythonExecutable = Automatic;

SetFkComputePythonExecutable[exe_String] := ($FkComputePythonExecutable = exe)

GetFkComputePythonExecutable[] := $FkComputePythonExecutable

Options[FK] = {
  "PythonExecutable" -> Automatic,
  "ReturnType" -> "Expression",
  "Backend" -> Automatic,
  "Symbolic" -> False,
  "Threads" -> Automatic,
  "Verbose" -> False,
  "Name" -> Automatic,
  "MaxWorkers" -> Automatic,
  "ChunkSize" -> Automatic,
  "IncludeFlip" -> Automatic,
  "MaxShifts" -> Automatic,
  "SaveData" -> Automatic,
  "SaveDir" -> Automatic,
  "ILPFile" -> Automatic,
  "InversionFile" -> Automatic,
  "InversionDatum" -> Automatic,
  "PartialSigns" -> Automatic,
  "Preset" -> Automatic
};

Options[InversionDatum] = FilterRules[Options[FK], {
  "PythonExecutable", "PartialSigns", "MaxWorkers", "ChunkSize", "IncludeFlip", "MaxShifts", "Verbose"
}];

Options[InversionData] = FilterRules[Options[FK], {"PythonExecutable", "PartialSigns", "Verbose"}];

Options[FkComputeVersion] = {"PythonExecutable" -> Automatic};

FkComputePythonExe[opt_] := Replace[
  opt,
  Automatic :> Replace[$FkComputePythonExecutable, Automatic :> "python3"]
];

FkComputeDropAutomatic[assoc_Association] := KeySelect[assoc, assoc[#] =!= Automatic &];

FkComputeBackend[value_] := Switch[value,
  Automatic, Automatic, "Auto", "auto", "CPU", "cpu", "CUDA", "cuda",
  _, Message[FK::backend, value]; $Failed
];

FkComputeToKwargs[opts_Association] := Module[{m},
  m = <|
    "backend" -> FkComputeBackend[opts["Backend"]],
    "symbolic" -> opts["Symbolic"],
    "threads" -> opts["Threads"],
    "verbose" -> opts["Verbose"],
    "name" -> opts["Name"],
    "max_workers" -> opts["MaxWorkers"],
    "chunk_size" -> opts["ChunkSize"],
    "include_flip" -> opts["IncludeFlip"],
    "max_shifts" -> opts["MaxShifts"],
    "save_data" -> opts["SaveData"],
    "save_dir" -> opts["SaveDir"],
    "ilp_file" -> opts["ILPFile"],
    "inversion" -> opts["InversionDatum"],
    "inversion_file" -> opts["InversionFile"],
    "partial_signs" -> opts["PartialSigns"],
    "preset" -> opts["Preset"]
  |>;
  FkComputeDropAutomatic[m]
];

FkComputeCallBridge[pyExe_, req_Association] := Module[
  {reqJson, proc, code, out, errout, parsed, err},

  reqJson = ExportString[req, "RawJSON"];

  (* Run bridge directly (no shell). Use the real python binary path, e.g. .../bin/python3.13 *)
  proc = RunProcess[{pyExe, "-m", "fkcompute.mathematica_bridge"}, All, reqJson];

  If[proc === $Failed,
    Message[FK::pyfail, $Failed, "RunProcess returned $Failed (python executable not runnable)."];
    Return[$Failed];
  ];

  code = proc["ExitCode"];
  out = proc["StandardOutput"];
  errout = proc["StandardError"];

  parsed = Quiet@Check[ImportString[out, "RawJSON"], $Failed];
  If[parsed === $Failed,
    Message[FK::pybadjson, StringTake[ToString[out, InputForm], UpTo[800]]];
    Message[FK::pyfail, code, StringTake[ToString[errout, InputForm], UpTo[800]]];
    Return[$Failed];
  ];

  If[TrueQ[parsed["ok"]],
    parsed["result"],
    err = parsed["error"];
    Message[FK::pyerror, Lookup[err, "type", "Error"], Lookup[err, "message", ""]];
    If[code =!= 0 && StringLength[ToString[errout]] > 0,
      Message[FK::pyfail, code, StringTake[ToString[errout, InputForm], UpTo[800]]]
    ];
    $Failed
  ]
];

coefficient[n_Integer] := n
coefficient[s_String] /; StringMatchQ[s, RegularExpression["-?[0-9]+"]] :=
  If[StringStartsQ[s, "-"], -FromDigits[StringDrop[s, 1]], FromDigits[s]]

polynomial[data_Association] := Module[
  {meta = data["metadata"], names, vars, offsets, monomial, term, q = Global`q},
  names = Switch[meta["num_x_variables"],
    1, {"x"}, 2, {"x", "y"},
    _, Table[If[i <= 25, FromCharacterCode[96 + i + Boole[i >= 17]], "x" <> ToString[i]],
      {i, meta["num_x_variables"]}]
  ];
  vars = Symbol["Global`" <> #] & /@ names;
  offsets = Lookup[meta, "overall_x_powers", {}];
  monomial[powers_] := Times @@ MapThread[Power, {Take[vars, Length[powers]], powers}];
  term[t_] := monomial[t["x"]] Total[(coefficient[#["c"]] q^#["q"]) & /@ t["q_terms"]];
  monomial[Rationalize[offsets, 0]] q^Rationalize[Lookup[meta, "overall_q_power", 0], 0]
    * Total[term /@ data["terms"]]
];

FK[braid_List, degree_Integer, opts : OptionsPattern[]] := Module[
  {pyExe, optsAssoc, req, result, returnType = OptionValue["ReturnType"]},
  pyExe = FkComputePythonExe[OptionValue["PythonExecutable"]];
  If[!MemberQ[{"Expression", "Association"}, returnType], Message[FK::rettype]; Return[$Failed]];
  optsAssoc = Join[
    Association[Options[FK]],
    Association@FilterRules[{opts}, Options[FK]]
  ];
  optsAssoc = FkComputeToKwargs[optsAssoc];
  If[Lookup[optsAssoc, "backend", Automatic] === $Failed, Return[$Failed]];
  req = <|
    "mode" -> "compute",
    "structured" -> True,
    "braid" -> braid,
    "degree" -> degree,
    "kwargs" -> optsAssoc
  |>;
  result = FkComputeCallBridge[pyExe, req];
  If[AssociationQ[result] && returnType === "Expression", polynomial[result], result]
];

FK[braid_List, degree_Integer, datum_Association, opts : OptionsPattern[]] :=
  FK[braid, degree, "InversionDatum" -> datum, opts];

FK[configPath_String, opts : OptionsPattern[]] := Module[
  {pyExe, req, backend = FkComputeBackend[OptionValue["Backend"]]},
  If[backend === $Failed, Return[$Failed]];
  pyExe = FkComputePythonExe[OptionValue["PythonExecutable"]];
  req = <|"mode" -> "config", "config" -> configPath|>;
  If[backend =!= Automatic, AssociateTo[req, "backend" -> backend]];
  FkComputeCallBridge[pyExe, req]
];

InversionDatum[braid_List, opts : OptionsPattern[]] := Module[
  {settings = Join[Association[Options[InversionDatum]], Association[{opts}]], kwargs},
  kwargs = KeyTake[FkComputeToKwargs[Join[Association[Options[FK]], settings]], {
    "partial_signs", "max_workers", "chunk_size", "include_flip", "max_shifts", "verbose"
  }];
  FkComputeCallBridge[FkComputePythonExe[OptionValue["PythonExecutable"]],
    <|"mode" -> "inversion", "braid" -> braid, "kwargs" -> kwargs|>]
];

InversionData[braid_List, OptionsPattern[]] :=
  FkComputeCallBridge[FkComputePythonExe[OptionValue["PythonExecutable"]], <|
    "mode" -> "inversions", "braid" -> braid,
    "kwargs" -> FkComputeDropAutomatic[<|
      "partial_signs" -> OptionValue["PartialSigns"], "verbose" -> OptionValue["Verbose"]
    |>]
  |>];

(* Compatibility with notebooks that supplied the FK truncation degree. *)
InversionDatum[braid_List, _Integer, opts : OptionsPattern[]] := InversionDatum[braid, opts];
InversionData[braid_List, _Integer, opts : OptionsPattern[]] := InversionData[braid, opts];

FkComputeVersion[opts : OptionsPattern[]] := Module[
  {pyExe, req},
  pyExe = FkComputePythonExe[OptionValue["PythonExecutable"]];
  req = <|"mode" -> "version"|>;
  FkComputeCallBridge[pyExe, req]
];

End[]
EndPackage[]
