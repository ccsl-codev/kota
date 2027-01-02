import Kota.Share
import Mathlib.Data.List.Dedup

/-!
# Truck Factor (greedy, file experts)

Follows `kota.metrics.core.file_experts` and `kota.metrics.core.truck_factor` with the
share rule. A file table is a list of (file, list of (holder, units)); holder ids are unique
inside each file.
-/

namespace Kota

abbrev FileHolders := List (String × List (String × ℕ))

structure TruckConfig where
  /-- τ: a holder is an expert of a file with at least `tau` of its kept units. -/
  tau : ℚ := 1 / 20
  /-- The loop stops once more than `orphanShare` of the files have no expert. -/
  orphanShare : ℚ := 1 / 2
  /-- A file with no holder at τ gets its largest holder as expert. -/
  fallback : Bool := true
  /-- Ties break by total units, then id (`units`); `false` is the id only (`id`). -/
  tieUnits : Bool := true

/-- The holders of a file that are not excluded (zero-unit holders stay). -/
def keptHc (ex : List String) (hc : List (String × ℕ)) : List (String × ℕ) :=
  hc.filter (fun p => !(ex.contains p.1))

/-- Total units of a holder over all files, without the excluded holders. -/
def unitsOf (ex : List String) (fh : FileHolders) (h : String) : ℕ :=
  (fh.map (fun f => (((keptHc ex f.2).filter (fun p => p.1 == h)).map Prod.snd).sum)).sum

/-- Lexicographic order on keys (score, units, id). -/
def keyLt : ℕ × ℕ × String → ℕ × ℕ × String → Bool
  | (a1, b1, s1), (a2, b2, s2) =>
    decide (a1 < a2) || (decide (a1 = a2) && (decide (b1 < b2) || (decide (b1 = b2) && decide (s1 < s2))))

/-- The element with the largest key; the first one on equal keys. -/
def argmax (key : String → ℕ × ℕ × String) : List String → Option String
  | [] => none
  | h :: t =>
    match argmax key t with
    | none => some h
    | some b => if keyLt (key h) (key b) then some b else if keyLt (key b) (key h) then some h
      else some h

/-- The tie key of a holder: (total units, id) or (0, id). -/
def tieKey (cfg : TruckConfig) (ex : List String) (fh : FileHolders) (h : String) : ℕ × String :=
  (if cfg.tieUnits then unitsOf ex fh h else 0, h)

/-- Experts of one file; none when the file has no kept unit. -/
def fileExperts (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (hc : List (String × ℕ)) : Option (List String) :=
  let k := keptHc ex hc
  let t := (k.map Prod.snd).sum
  if t = 0 then none else
    let e := (k.filter (fun p => decide (cfg.tau ≤ (p.2 : ℚ) / t))).map Prod.fst
    if e.isEmpty && cfg.fallback then
      some ((argmax (fun h => (((k.lookup h).getD 0), tieKey cfg ex fh h)) (k.map Prod.fst)).toList)
    else some e

/-- The experts of every file with kept units, in file order. -/
def experts (cfg : TruckConfig) (ex : List String) (fh : FileHolders) : List (List String) :=
  fh.filterMap (fun f => fileExperts cfg ex fh f.2)

/-- The candidates: every holder of any file, without the excluded holders. -/
def candidates (ex : List String) (fh : FileHolders) : List String :=
  ((fh.flatMap (fun f => f.2.map Prod.fst)).dedup).filter (fun h => !(ex.contains h))

/-- The greedy loop. `E`: experts per file; `n`: number of files; `r`: removed holders. -/
def tfLoop (E : List (List String)) (n : ℕ) (share : ℚ) (tie : String → ℕ × String) :
    ℕ → List String → List String → List String
  | 0, _, r => r
  | fuel + 1, cands, r =>
    if cands.isEmpty then r else
      let alive := E.map (fun e => e.filter (fun h => !(r.contains h)))
      let orph := alive.countP (fun a => a.isEmpty)
      if share * n < orph then r else
        let sole := fun h => alive.countP (fun a => a == [h])
        let cover := fun h => (E.zip alive).countP (fun p => p.1.contains h && !p.2.isEmpty)
        match argmax (fun h => (sole h, tie h)) cands with
        | none => r
        | some b0 =>
          let b := if sole b0 = 0 then (argmax (fun h => (cover h, tie h)) cands).getD b0 else b0
          tfLoop E n share tie fuel (cands.erase b) (r ++ [b])

/-- The removed holders, in removal order. -/
def truckRemoved (cfg : TruckConfig) (ex : List String) (fh : FileHolders) : List String :=
  let E := experts cfg ex fh
  if E.length = 0 then [] else
    let C := candidates ex fh
    tfLoop E E.length cfg.orphanShare (tieKey cfg ex fh) C.length C []

/-- Truck Factor: the number of removed holders. -/
def truckFactor (cfg : TruckConfig) (ex : List String) (fh : FileHolders) : ℕ :=
  (truckRemoved cfg ex fh).length

/-- Number of files with kept units (the `files` column of the share rule). -/
def files (cfg : TruckConfig) (ex : List String) (fh : FileHolders) : ℕ :=
  (experts cfg ex fh).length

end Kota
