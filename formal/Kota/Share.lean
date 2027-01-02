import Mathlib.Data.Multiset.Sort
import Mathlib.Algebra.Order.Ring.Rat
import Mathlib.Algebra.BigOperators.Group.Multiset.Defs

/-!
# Holder measures of one subsystem at one layer

A holder table is a list of (holder id, units). The measures of this file use only the units,
so each measure is a function of the multiset of units (`vals`). Holders with zero units are
dropped (`pos`), as in `kota.metrics.core._kept`.
-/

namespace Kota

/-- The units of a holder table, without the holder ids. -/
def vals (l : List (String × ℕ)) : Multiset ℕ := ↑(l.map Prod.snd)

/-- The units that are more than zero. -/
def pos (m : Multiset ℕ) : Multiset ℕ := m.filter (0 < ·)

/-- The kept units, from the largest to the smallest. -/
def desc (m : Multiset ℕ) : List ℕ := (pos m).sort (· ≥ ·)

/-- The kept units, from the smallest to the largest. -/
def asc (m : Multiset ℕ) : List ℕ := (pos m).sort (· ≤ ·)

/-- Number of holders with more than zero units. -/
def holders (m : Multiset ℕ) : ℕ := Multiset.card (pos m)

/-- Sum of the squared units. -/
def sumSq (m : Multiset ℕ) : ℕ := (m.map (fun v => v ^ 2)).sum

/-- Herfindahl-Hirschman index: the sum of the squared unit shares; 0 when the total is 0. -/
def hhi (m : Multiset ℕ) : ℚ := (sumSq m : ℚ) / (m.sum : ℚ) ^ 2

/-- Effective holders: 1 / HHI; 0 when HHI is 0 (Lean defines `0⁻¹ = 0`). -/
def effective (m : Multiset ℕ) : ℚ := (hhi m)⁻¹

/-- The 1-based length of the shortest prefix of `l` whose running sum (from `c`) makes `p`
true; the length of `l` when no prefix does. -/
def firstPrefix (p : ℕ → Bool) : ℕ → List ℕ → ℕ
  | _, [] => 0
  | c, v :: l => if p (c + v) then 1 else firstPrefix p (c + v) l + 1

/-- Elephant Factor: the fewest holders whose units reach `share` of all units; 0 when the
total is 0. KOTA uses `share = 1/2`. -/
def elephant (share : ℚ) (m : Multiset ℕ) : ℕ :=
  if m.sum = 0 then 0 else firstPrefix (fun c => decide (share * (m.sum : ℚ) ≤ c)) 0 (desc m)

/-- Pony Factor: the Elephant Factor at 1/2 on the person layer. -/
def pony (m : Multiset ℕ) : ℕ := elephant (1 / 2) m

/-- `Σ i · v_i` with `i` from `i₀`. -/
def wsum : ℕ → List ℕ → ℕ
  | _, [] => 0
  | i, v :: l => i * v + wsum (i + 1) l

/-- Gini coefficient of the kept units; 0 when there is no kept holder. -/
def gini (m : Multiset ℕ) : ℚ :=
  let l := asc m
  let n : ℚ := l.length
  if l.length = 0 then 0 else 2 * (wsum 1 l : ℚ) / (n * l.sum) - (n + 1) / n

/-- Concentration ratio CRk: the share of the `k` largest holders; none when no holder has
units (the SQL of `kota.site.build.subsystem_tables` gives no row). -/
def cr (k : ℕ) (m : Multiset ℕ) : Option ℚ :=
  if pos m = 0 then none else some ((((desc m).take k).sum : ℚ) / m.sum)

/-- Largest holder share (`top_share` of `kota.stages.patchflow._conc`). -/
def topShare (m : Multiset ℕ) : Option ℚ := cr 1 m

/-- Coverage: kept units over all units; 0 when there is no unit. -/
def coverage (kept all : ℕ) : ℚ := (kept : ℚ) / all

/-- The test of major owners at share `share` of `total`: strict `>` or not strict `≥`. -/
def ownerTest (share : ℚ) (strict : Bool) (total : ℕ) (c : ℕ) : Bool :=
  if strict then decide (share * total < c) else decide (share * total ≤ c)

/-- Number of major owners (Pilone and Meirelles): the fewest holders, by descending units,
whose share of `total` passes `share`; every kept holder when it never passes; 0 when
`total = 0`. KOTA uses `share = 1/2`, `strict = true`, `total` = kept units. -/
def major (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) : ℕ :=
  if total = 0 then 0 else firstPrefix (ownerTest share strict total) 0 (desc m)

/-- Number of minor owners: kept holders that are not major owners. -/
def minor (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) : ℕ :=
  holders m - major share strict total m

/-- Major and minor owner densities: counts over `total`; none when `total < 1`. -/
def majorDensity (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) : Option ℚ :=
  if total < 1 then none else some ((major share strict total m : ℚ) / total)

def minorDensity (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) : Option ℚ :=
  if total < 1 then none else some ((minor share strict total m : ℚ) / total)

end Kota
