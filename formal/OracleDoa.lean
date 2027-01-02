import Kota.DoaDecide

/-!
# kota-oracle DOA authors

Run from `formal/`: `lake env lean --run OracleDoa.lean [--k n/d] [--m n/d] < rows`.

Reads tab-separated rows `group, layer, file, holder, fa, dl` on stdin and writes the DOA
authors of each file (`kota.metrics.doa.file_authors`): rows `group, layer, file, authors`,
the authors sorted and joined by commas. k = 3/4 and m = 3293/1000 unless given. On the firm
layer the pseudo holders of `NON_FIRMS` are excluded.

The authors of a file are `Kota.doaDecide`, and `Kota.doaDecide_eq` proves that they are
`Kota.authors` for every input. The Lean interpreter runs this file, so the program needs no
native code of Mathlib (`Kota.DoaDecide` imports the Mathlib analysis for its proofs).
-/

open Kota

def nonFirms : List String := ["unknown", "independent", "free-provider", "pre-git-import"]

def excludeOf (layer : String) : List String := if layer == "firm" then nonFirms else []

partial def readLines (s : IO.FS.Stream) (acc : Array String) : IO (Array String) := do
  let line ← s.getLine
  if line.isEmpty then return acc
  let l := line.trimAsciiEnd.toString
  readLines s (if l.isEmpty then acc else acc.push l)

def parseNat (s : String) : IO ℕ :=
  match s.toNat? with
  | some n => pure n
  | none => throw (IO.userError s!"not a natural number: {s}")

def parseQ (s : String) : IO ℚ :=
  match s.splitOn "/" with
  | [n] => match n.toInt? with
    | some a => pure a
    | none => throw (IO.userError s!"not a rational: {s}")
  | [n, d] => match n.toInt?, d.toNat? with
    | some a, some b => if b = 0 then throw (IO.userError s!"zero denominator: {s}") else pure ((a : ℚ) / b)
    | _, _ => throw (IO.userError s!"not a rational: {s}")
  | _ => throw (IO.userError s!"not a rational: {s}")

def groupBy {α : Type} (rows : Array (String × String × α)) : Array ((String × String) × Array α) :=
  let m : Std.HashMap (String × String) (Array α) :=
    rows.foldl (fun m (g, l, a) => m.insert (g, l) ((m.getD (g, l) #[]).push a)) {}
  m.toList.toArray.qsort (fun a b => a.1.1 < b.1.1 || (a.1.1 == b.1.1 && a.1.2 < b.1.2))

def parseDoaOpts : ℚ × ℚ → List String → IO (ℚ × ℚ)
  | km, [] => pure km
  | (_, m), "--k" :: v :: r => do parseDoaOpts (← parseQ v, m) r
  | (k, _), "--m" :: v :: r => do parseDoaOpts (k, ← parseQ v) r
  | _, a :: _ => throw (IO.userError s!"unknown option: {a}")

def main (args : List String) : IO UInt32 := do
  let (k, m) ← parseDoaOpts (3 / 4, 3293 / 1000) args
  let lines ← readLines (← IO.getStdin) #[]
  let mut rows : Array (String × String × (String × String × ℕ × ℕ)) := #[]
  for line in lines do
    match line.splitOn "\t" with
    | [g, l, f, h, fa, dl] => rows := rows.push (g, l, f, h, ← parseNat fa, ← parseNat dl)
    | _ => throw (IO.userError s!"bad doa row: {line}")
  let out ← IO.getStdout
  out.putStrLn ("\t".intercalate ["group", "layer", "file", "authors"])
  for ((g, l), rs) in groupBy rows do
    let m0 : Std.HashMap String (Array (String × ℕ × ℕ)) :=
      rs.foldl (fun mm (f, h, fa, dl) => mm.insert f ((mm.getD f #[]).push (h, fa, dl))) {}
    for (f, cs) in m0.toList.toArray.qsort (fun a b => a.1 < b.1) do
      let ids := cs.map (fun p => p.1)
      if ids.toList.dedup.length ≠ ids.size then
        throw (IO.userError s!"repeated holder in file {f} of group {g}")
      let au := (doaDecide k m (excludeOf l) cs.toList).toArray.qsort (· < ·)
      out.putStrLn ("\t".intercalate [g, l, f, ",".intercalate au.toList])
  pure 0
