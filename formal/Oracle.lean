import Kota.Share
import Kota.Truck
import Kota.Ratio

/-!
# kota-oracle

Reads a tab-separated table on stdin and writes the measures of each group and layer on stdout.

* `kota-oracle holders`: rows `group, layer, holder, units`.
* `kota-oracle files [--tie id|units] [--no-fallback]`: rows `group, layer, file, holder, units`.
* `kota-oracle ratio`: rows `group, person_tf, firm_tf`.

The DOA authors are in `OracleDoa.lean`, which the Lean interpreter runs.

Rationals are written as `n` or `n/d`; a missing value as `null`. On the firm layer the pseudo
holders of `NON_FIRMS` are excluded.
-/

open Kota

def nonFirms : List String := ["unknown", "independent", "free-provider", "pre-git-import"]

def excludeOf (layer : String) : List String := if layer == "firm" then nonFirms else []

def fmtQ (q : ℚ) : String := if q.den = 1 then toString q.num else s!"{q.num}/{q.den}"

def fmtO (q : Option ℚ) : String := (q.map fmtQ).getD "null"

partial def readLines (s : IO.FS.Stream) (acc : Array String) : IO (Array String) := do
  let line ← s.getLine
  if line.isEmpty then return acc
  let l := line.trimAsciiEnd.toString
  readLines s (if l.isEmpty then acc else acc.push l)

def parseNat (s : String) : IO ℕ :=
  match s.toNat? with
  | some n => pure n
  | none => throw (IO.userError s!"not a natural number: {s}")

/-- Sum the units of repeated holders, as `holder_units` does. -/
def aggregate (rows : Array (String × ℕ)) : List (String × ℕ) :=
  let m : Std.HashMap String ℕ := rows.foldl (fun m (h, u) => m.insert h (m.getD h 0 + u)) {}
  (m.toList.toArray.qsort (fun a b => a.1 < b.1)).toList

def holdersRow (group layer : String) (rows : Array (String × ℕ)) : String :=
  let ex := excludeOf layer
  let all := aggregate rows
  let kept := all.filter (fun p => !(ex.contains p.1))
  let ma := vals all
  let mk := vals kept
  let ua := ma.sum
  let uk := mk.sum
  let cols := [group, layer, toString ua, toString uk, fmtQ (coverage uk ua),
    toString (holders ma), toString (holders mk), toString (elephant (1 / 2) mk),
    (if layer == "person" then toString (pony mk) else "null"),
    fmtQ (hhi mk), fmtQ (effective mk), fmtQ (gini mk),
    fmtO (cr 1 mk), fmtO (cr 4 mk), fmtO (cr 10 mk), fmtO (topShare mk),
    toString (major (1 / 2) true uk mk), toString (minor (1 / 2) true uk mk),
    fmtO (majorDensity (1 / 2) true uk mk), fmtO (minorDensity (1 / 2) true uk mk)]
  "\t".intercalate cols

def holdersHeader : String :=
  "\t".intercalate ["group", "layer", "units_all", "units_kept", "coverage", "holders_all",
    "holders_kept", "elephant_factor", "pony_factor", "hhi", "effective_holders", "gini", "cr1",
    "cr4", "cr10", "top_share", "major_owners", "minor_owners", "major_density", "minor_density"]

def groupBy {α : Type} (rows : Array (String × String × α)) : Array ((String × String) × Array α) :=
  let m : Std.HashMap (String × String) (Array α) :=
    rows.foldl (fun m (g, l, a) => m.insert (g, l) ((m.getD (g, l) #[]).push a)) {}
  m.toList.toArray.qsort (fun a b => a.1.1 < b.1.1 || (a.1.1 == b.1.1 && a.1.2 < b.1.2))

def runHolders (lines : Array String) : IO Unit := do
  let mut rows : Array (String × String × (String × ℕ)) := #[]
  for line in lines do
    match line.splitOn "\t" with
    | [g, l, h, u] => rows := rows.push (g, l, h, ← parseNat u)
    | _ => throw (IO.userError s!"bad holders row: {line}")
  IO.println holdersHeader
  for ((g, l), rs) in groupBy rows do
    IO.println (holdersRow g l rs)

def fileTable (rows : Array (String × String × ℕ)) : FileHolders :=
  let m : Std.HashMap String (Std.HashMap String ℕ) :=
    rows.foldl (fun m (f, h, u) =>
      let hm := m.getD f {}
      m.insert f (hm.insert h (hm.getD h 0 + u))) {}
  let fs := m.toList.toArray.qsort (fun a b => a.1 < b.1)
  (fs.map (fun (f, hm) => (f, (hm.toList.toArray.qsort (fun a b => a.1 < b.1)).toList))).toList

def runFiles (cfg : TruckConfig) (lines : Array String) : IO Unit := do
  let mut rows : Array (String × String × (String × String × ℕ)) := #[]
  for line in lines do
    match line.splitOn "\t" with
    | [g, l, f, h, u] => rows := rows.push (g, l, f, h, ← parseNat u)
    | _ => throw (IO.userError s!"bad files row: {line}")
  IO.println ("\t".intercalate ["group", "layer", "files", "truck_factor", "truck_factor_removed"])
  for ((g, l), rs) in groupBy rows do
    let fh := fileTable rs
    let ex := excludeOf l
    let removed := truckRemoved cfg ex fh
    IO.println ("\t".intercalate [g, l, toString (files cfg ex fh), toString removed.length,
      ",".intercalate removed])

def runRatio (lines : Array String) : IO Unit := do
  IO.println ("\t".intercalate ["group", "tf_ratio"])
  for line in lines do
    match line.splitOn "\t" with
    | [g, p, f] => IO.println ("\t".intercalate [g, fmtO (tfRatio (← parseNat p) (← parseNat f))])
    | _ => throw (IO.userError s!"bad ratio row: {line}")

def parseCfg : TruckConfig → List String → IO TruckConfig
  | c, [] => pure c
  | c, "--tie" :: "id" :: r => parseCfg { c with tieUnits := false } r
  | c, "--tie" :: "units" :: r => parseCfg { c with tieUnits := true } r
  | c, "--no-fallback" :: r => parseCfg { c with fallback := false } r
  | _, a :: _ => throw (IO.userError s!"unknown option: {a}")

def main (args : List String) : IO UInt32 := do
  let lines ← readLines (← IO.getStdin) #[]
  match args with
  | ["holders"] => runHolders lines; pure 0
  | "files" :: opts => runFiles (← parseCfg {} opts) lines; pure 0
  | ["ratio"] => runRatio lines; pure 0
  | _ =>
    IO.eprintln "usage: kota-oracle holders | files [--tie id|units] [--no-fallback] | ratio"
    pure 2
