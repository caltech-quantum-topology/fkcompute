(* Run with wolframscript -file mathematica/test_paclet.wls and fkcompute installed. *)
notebookDirectory = DirectoryName[$InputFileName];
notebook = Get[FileNameJoin[{notebookDirectory, "GettingStarted.nb"}]];
inputs = Cases[notebook, Cell[BoxData[boxes_], "Input", ___] :> boxes, Infinity];
If[inputs === {}, Print["GettingStarted.nb has no input cells."]; Exit[1]];

(* Simulate a session that already loaded a version without the inversion API. *)
Quiet[Needs["FkCompute`"]];
If[!MemberQ[$Packages, "FkCompute`"], AppendTo[$Packages, "FkCompute`"]];
Clear[FkCompute`InversionDatum, FkCompute`InversionData];
Global`InversionData;
Do[
  parsed = MakeExpression[inputs[[i]], StandardForm];
  If[!MatchQ[parsed, _HoldComplete],
    Print["Invalid input in GettingStarted.nb cell ", i]; Exit[1]];
  If[i == 1, parsed = parsed /. HoldPattern[NotebookDirectory[]] :> notebookDirectory];
  notebookResult = Quiet[Check[ReleaseHold[parsed], $Failed, {Get::noopen, Lookup::invrl}],
    {Global`InversionData::shdw, FkCompute`InversionData::shdw}];
  If[notebookResult === $Failed,
    Print["Evaluation failed in GettingStarted.nb cell ", i]; Exit[1]],
  {i, Length[inputs]}
];
installDir = CreateDirectory[];
config = FileNameJoin[{installDir, "trefoil.json"}];
Export[config, <|"braid" -> {1, 1, 1}, "degree" -> 2|>, "RawJSON"];
hopfData = FkCompute`InversionData[{1, 1}];
datum = InversionDatum[{1, 1, 1}];
report = TestReport[{
  VerificationTest[AssociationQ[datum820] && KeyFreeQ[datum820, "degree"], True],
  VerificationTest[Map[Length, linkData], <|"L9n18{0}" -> 2, "L9n18{1}" -> 6|>],
  VerificationTest[Map[Length, notebookResult], Map[Length, linkData]],
  VerificationTest[FK[{1,1,1}, 2, "Backend" -> "Auto"], FK[{1,1,1}, 2, "Backend" -> "CPU"]],
  VerificationTest[FK[config, "Backend" -> "CPU"]["metadata"]["backend"], "cpu"],
  VerificationTest[If[FK[{1,1}, 2, "Backend" -> "Auto", "ReturnType" -> "Association"]["metadata"]["backend"] === "cuda",
    FK[{1,1}, 2, "Backend" -> "CUDA"] === FK[{1,1}, 2, "Backend" -> "CPU"],
    Quiet[FK[{1,1}, 2, "Backend" -> "CUDA"]] === $Failed], True],
  VerificationTest[Quiet[FK[config, "Backend" -> "invalid"]], $Failed],
  VerificationTest[KeyFreeQ[datum, "degree"], True],
  VerificationTest[FK[{1, 1, 1}, 4, datum], FK[{1, 1, 1}, 4]],
  VerificationTest[Length[DeleteDuplicates[Lookup[hopfData, "inversion_data"]]], 2],
  VerificationTest[(FK[{1, 1}, 2, #, "ReturnType" -> "Association"]["metadata"]["inversion"] & /@ hopfData), Lookup[hopfData, "inversion_data"]],
  VerificationTest[InversionDatum[{1, 1, 1}]["inversion_data"], FK[{1, 1, 1}, 2, "ReturnType" -> "Association"]["metadata"]["inversion"]],
  VerificationTest[FK[{1, 1, 1}, 2, datum], -q Sqrt[x]],
  VerificationTest[AssociationQ[FkComputeVersion[]], True],
  VerificationTest[FK[{1, 1, 1}, 2, "Verbose" -> True], -q Sqrt[x]],
  VerificationTest[FK[{1, 1}, 2], -Sqrt[q]],
  VerificationTest[KeyExistsQ[FK[{1, 1}, 2, "ReturnType" -> "Association"], "terms"], True],
  VerificationTest[KeyExistsQ[FK[config], "metadata"], True],
  VerificationTest[Quiet[FK[config <> ".missing"]], $Failed]
}];
Print[report];
Exit[If[report["TestsSucceededCount"] === 19, 0, 1]];
