import Kota.Doa
import Kota.SignLog

/-!
# The DOA decision of `kota-oracle`

`doaDecide k m ex cs` computes the DOA authors of one file in the steps of
`kota.metrics.doa.authors`, with integers, rationals and `SignLog.signMinusLogs`. It is the
code that `kota-oracle doa` runs. `doaDecide_eq` proves that it equals `Kota.authors` with
the same k, m, exclusion list and change table, for every input.

1000 DOA = A - 321 ln a, with the integers A = 3293 + 1098 FA + 164 DL and a = 1 + AC
(`score_eq`). With k = kn / kd and m = mn / md:

* a holder s has a higher DOA than t when (A_s - A_t) - 321 ln a_s + 321 ln a_t > 0;
* the top DOA is above 0 when A_top - 321 ln a_top > 0;
* DOA / top > k (top > 0) when (kd A - kn A_top) - 321 kd ln a + 321 kn ln a_top > 0;
* DOA ≥ m when (md A - 1000 mn) - 321 md ln a ≥ 0.
-/

namespace Kota

open SignLog

/-- A = 3293 + 1098 FA + 164 DL of one change entry. -/
def aOf (p : String × ℕ × ℕ) : ℚ := 3293 + 1098 * (faBit p.2.1 : ℚ) + 164 * (p.2.2 : ℚ)

/-- a = 1 + AC of one change entry, AC = T - DL. -/
def nOf (T : ℕ) (p : String × ℕ × ℕ) : ℕ := 1 + (T - p.2.2)

/-- The holder with the highest DOA, in the order of `doa.authors`: start with the first
holder, and take a later holder when its DOA is higher. -/
def pickTop (T : ℕ) : String × ℕ × ℕ → Changes → String × ℕ × ℕ
  | t, [] => t
  | t, s :: rest =>
    pickTop T (if 0 < signMinusLogs (aOf s - aOf t) [(321, nOf T s), (-321, nOf T t)] then s else t)
      rest

/-- DOA(p) / DOA(t) > k, for DOA(t) > 0. -/
def aboveK (k : ℚ) (T : ℕ) (t p : String × ℕ × ℕ) : Bool :=
  0 < signMinusLogs ((k.den : ℚ) * aOf p - k.num * aOf t)
    [((k.den : ℤ) * 321, nOf T p), (-k.num * 321, nOf T t)]

/-- DOA(p) ≥ m. -/
def atLeastM (m : ℚ) (T : ℕ) (p : String × ℕ × ℕ) : Bool :=
  0 ≤ signMinusLogs ((m.den : ℚ) * aOf p - 1000 * m.num) [((m.den : ℤ) * 321, nOf T p)]

/-- DOA authors of one file (`kota.metrics.doa.authors`), in the order of the change table. -/
def doaDecide (k m : ℚ) (ex : List String) (cs : Changes) : List String :=
  match keptC ex cs with
  | [] => []
  | s0 :: rest =>
    let t := pickTop (totalDL cs) s0 rest
    if signMinusLogs (aOf t) [(321, nOf (totalDL cs) t)] ≤ 0 then [] else
      ((s0 :: rest).filter (fun p => aboveK k (totalDL cs) t p && atLeastM m (totalDL cs) p)).map
        Prod.fst

/-! ## The proof -/

theorem score_eq (T : ℕ) (p : String × ℕ × ℕ) :
    1000 * score T p = (aOf p : ℝ) - 321 * Real.log (nOf T p) := by
  unfold score doa aOf nOf faBit
  split_ifs <;> push_cast <;> ring

theorem val_one (r : ℚ) (c : ℤ) (x : ℕ) : val r [(c, x)] = r - c * Real.log x := by
  simp [val, lsum]

theorem val_two (r : ℚ) (c1 c2 : ℤ) (x1 x2 : ℕ) :
    val r [(c1, x1), (c2, x2)] = r - (c1 * Real.log x1 + c2 * Real.log x2) := by
  simp [val, lsum]

theorem higher_iff (T : ℕ) (s t : String × ℕ × ℕ) :
    0 < signMinusLogs (aOf s - aOf t) [(321, nOf T s), (-321, nOf T t)] ↔
      score T t < score T s := by
  rw [signMinusLogs_eq, sgnR_pos_iff, val_two]
  have hs := score_eq T s
  have ht := score_eq T t
  push_cast
  constructor <;> intro h <;> linarith

theorem top_pos_iff (T : ℕ) (t : String × ℕ × ℕ) :
    signMinusLogs (aOf t) [(321, nOf T t)] ≤ 0 ↔ score T t ≤ 0 := by
  rw [signMinusLogs_eq, sgnR_nonpos_iff, val_one]
  have ht := score_eq T t
  push_cast
  constructor <;> intro h <;> linarith

theorem aboveK_iff (k : ℚ) (T : ℕ) (t p : String × ℕ × ℕ) (ht : 0 < score T t) :
    aboveK k T t p = true ↔ (k : ℝ) < score T p / score T t := by
  unfold aboveK
  rw [decide_eq_true_iff, signMinusLogs_eq, sgnR_pos_iff, val_two, lt_div_iff₀ ht]
  have hp := score_eq T p
  have htt := score_eq T t
  have hd : (0 : ℝ) < k.den := by exact_mod_cast k.den_pos
  have hk : (k : ℝ) * k.den = k.num := by exact_mod_cast Rat.mul_den_eq_num k
  have e : ((((k.den : ℚ) * aOf p - k.num * aOf t : ℚ) : ℝ) -
      ((((k.den : ℤ) * 321 : ℤ) : ℝ) * Real.log (nOf T p) +
        (((-k.num * 321 : ℤ)) : ℝ) * Real.log (nOf T t))) =
      1000 * k.den * (score T p - k * score T t) := by
    push_cast
    linear_combination (-(k.den : ℝ)) * hp + (k.num : ℝ) * htt + (1000 * score T t) * hk
  rw [e, mul_pos_iff_of_pos_left (by positivity), sub_pos]

theorem atLeastM_iff (m : ℚ) (T : ℕ) (p : String × ℕ × ℕ) :
    atLeastM m T p = true ↔ (m : ℝ) ≤ score T p := by
  unfold atLeastM
  rw [decide_eq_true_iff, signMinusLogs_eq, sgnR_nonneg_iff, val_one]
  have hp := score_eq T p
  have hd : (0 : ℝ) < m.den := by exact_mod_cast m.den_pos
  have hm : (m : ℝ) * m.den = m.num := by exact_mod_cast Rat.mul_den_eq_num m
  have e : ((((m.den : ℚ) * aOf p - 1000 * m.num : ℚ) : ℝ) -
      ((((m.den : ℤ) * 321 : ℤ) : ℝ) * Real.log (nOf T p))) =
      1000 * m.den * (score T p - m) := by
    push_cast
    linear_combination (-(m.den : ℝ)) * hp + 1000 * hm
  rw [e, mul_nonneg_iff_of_pos_left (by positivity), sub_nonneg]

theorem pickTop_spec (T : ℕ) :
    ∀ (l : Changes) (t : String × ℕ × ℕ), (pickTop T t l = t ∨ pickTop T t l ∈ l) ∧
      score T t ≤ score T (pickTop T t l) ∧ ∀ s ∈ l, score T s ≤ score T (pickTop T t l)
  | [], t => by simp [pickTop]
  | s :: rest, t => by
    simp only [pickTop]
    set t' := if 0 < signMinusLogs (aOf s - aOf t) [(321, nOf T s), (-321, nOf T t)] then s else t
      with ht'
    obtain ⟨hm, hle, hall⟩ := pickTop_spec T rest t'
    have hst : score T t ≤ score T t' ∧ score T s ≤ score T t' := by
      rw [ht']
      split_ifs with hc
      · exact ⟨le_of_lt ((higher_iff T s t).mp hc), le_refl _⟩
      · exact ⟨le_refl _, not_lt.mp (fun h => hc ((higher_iff T s t).mpr h))⟩
    refine ⟨?_, le_trans hst.1 hle, ?_⟩
    · rcases hm with h | h
      · rw [h, ht']
        split_ifs
        · exact Or.inr List.mem_cons_self
        · exact Or.inl rfl
      · exact Or.inr (List.mem_cons_of_mem _ h)
    · intro x hx
      rcases List.mem_cons.mp hx with rfl | hx
      · exact le_trans hst.2 hle
      · exact hall x hx

/-- The oracle's DOA decision equals the Lean definition `Kota.authors`, for every input. -/
theorem doaDecide_eq (k m : ℚ) (ex : List String) (cs : Changes) :
    doaDecide k m ex cs = authors (k : ℝ) (m : ℝ) ex cs := by
  unfold doaDecide authors topScore
  rcases hkc : keptC ex cs with _ | ⟨s0, rest⟩
  · simp [lmax]
  · simp only
    set T := totalDL cs
    set u := pickTop T s0 rest with hu
    obtain ⟨hm, _, hall⟩ := pickTop_spec T rest s0
    have hmem : u ∈ s0 :: rest := by
      rcases hm with h | h
      · rw [hu, h]; exact List.mem_cons_self
      · exact List.mem_cons_of_mem _ h
    have hub : ∀ s ∈ s0 :: rest, score T s ≤ score T u := by
      intro s hs
      rcases List.mem_cons.mp hs with rfl | hs
      · exact (pickTop_spec T rest s).2.1
      · exact hall s hs
    have htop : lmax ((s0 :: rest).map (score T)) = score T u := by
      apply lmax_unique (List.mem_map_of_mem hmem)
      intro y hy
      obtain ⟨s, hs, rfl⟩ := List.mem_map.mp hy
      exact hub s hs
    rw [htop]
    have hiff := top_pos_iff T u
    split_ifs with ha hb hb
    · rfl
    · exact absurd (hiff.mp ha) hb
    · exact absurd (hiff.mpr hb) ha
    · have ht : 0 < score T u := lt_of_not_ge hb
      congr 1
      apply List.filter_congr
      intro p _
      rw [Bool.eq_iff_iff, Bool.and_eq_true, aboveK_iff k T u p ht, atLeastM_iff, decide_eq_true_iff]

end Kota
