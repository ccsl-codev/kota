import Mathlib

/-!
# Degree of Authorship (DOA) file authors

Follows `kota.metrics.doa` (Avelino et al. 2016):

    DOA(FA, DL, AC) = 3.293 + 1.098 FA + 0.164 DL - 0.321 ln(1 + AC)

The coefficients are their exact decimals and `Real.log` is the natural logarithm, so the
definitions are the exact values. KOTA decides the limits exactly with
`kota.metrics.exact.sign_minus_logs`; these definitions state the same decision rule.

A change table of one file is a list of (holder, FA, DL); holder ids are unique inside a file
(a Python dict) where a theorem says so.
-/

namespace Kota

/-- The changes of one file: (holder, FA, DL). -/
abbrev Changes := List (String × ℕ × ℕ)

/-- The changes of every file: (file, changes). -/
abbrev FileChanges := List (String × Changes)

/-- The absolute DOA of one developer in one file (`kota.metrics.doa.doa`). -/
noncomputable def doa (fa dl ac : ℕ) : ℝ :=
  3293 / 1000 + 1098 / 1000 * (fa : ℝ) + 164 / 1000 * (dl : ℝ) - 321 / 1000 * Real.log (1 + ac)

/-- `1 if fa else 0`. -/
def faBit (fa : ℕ) : ℕ := if fa = 0 then 0 else 1

/-- The normalized limit k = 0.75 (`NORMALIZED_MIN`). -/
def doaK : ℚ := 3 / 4

/-- The absolute limit m = 3.293 (`ABSOLUTE_MIN`). -/
def doaM : ℚ := 3293 / 1000

/-- All changes to the file, excluded holders included. -/
def totalDL (cs : Changes) : ℕ := (cs.map (fun p => p.2.2)).sum

/-- The changes of the holders that are not excluded. -/
def keptC (ex : List String) (cs : Changes) : Changes := cs.filter (fun p => !(ex.contains p.1))

/-- The DOA of one change entry; AC is the file's other changes, `T - DL`. -/
noncomputable def score (T : ℕ) (p : String × ℕ × ℕ) : ℝ := doa (faBit p.2.1) p.2.2 (T - p.2.2)

/-- The largest element; 0 for the empty list. -/
noncomputable def lmax : List ℝ → ℝ
  | [] => 0
  | [x] => x
  | x :: y :: t => max x (lmax (y :: t))

/-- The highest DOA among the holders that are not excluded; 0 when there is none. -/
noncomputable def topScore (ex : List String) (cs : Changes) : ℝ :=
  lmax ((keptC ex cs).map (score (totalDL cs)))

/-- DOA authors of one file (`kota.metrics.doa.authors`): no author when the highest DOA is at
most 0; else the holders with DOA / top > k and DOA ≥ m. -/
noncomputable def authors (k m : ℝ) (ex : List String) (cs : Changes) : List String :=
  if topScore ex cs ≤ 0 then [] else
    ((keptC ex cs).filter (fun p => decide (k < score (totalDL cs) p / topScore ex cs ∧
      m ≤ score (totalDL cs) p))).map Prod.fst

/-- DOA authors of each file (`kota.metrics.doa.file_authors`). -/
noncomputable def fileAuthors (k m : ℝ) (ex : List String) (fc : FileChanges) :
    List (String × List String) :=
  fc.map (fun f => (f.1, authors k m ex f.2))

/-! ## The coefficients -/

theorem doa_dl_succ (fa dl ac : ℕ) : doa fa (dl + 1) ac - doa fa dl ac = 164 / 1000 := by
  unfold doa; push_cast; ring

theorem doa_fa_one (dl ac : ℕ) : doa 1 dl ac - doa 0 dl ac = 1098 / 1000 := by
  unfold doa; push_cast; ring

theorem doa_ac_succ_lt (fa dl ac : ℕ) : doa fa dl (ac + 1) < doa fa dl ac := by
  unfold doa
  have h : Real.log (1 + (ac : ℝ)) < Real.log (1 + ((ac + 1 : ℕ) : ℝ)) :=
    Real.log_lt_log (by positivity) (by push_cast; linarith)
  linarith

theorem doa_zero : doa 0 0 0 = (doaM : ℝ) := by
  unfold doa doaM; simp

/-- DOA falls when AC rises. -/
theorem doa_anti_ac (fa dl : ℕ) {a b : ℕ} (h : a ≤ b) : doa fa dl b ≤ doa fa dl a := by
  unfold doa
  have hab : (a : ℝ) ≤ b := by exact_mod_cast h
  have : Real.log (1 + (a : ℝ)) ≤ Real.log (1 + (b : ℝ)) :=
    Real.log_le_log (by positivity) (by linarith)
  linarith

/-! ## The largest element -/

theorem lmax_mem : ∀ {l : List ℝ}, l ≠ [] → lmax l ∈ l
  | [], h => absurd rfl h
  | [x], _ => by simp [lmax]
  | x :: y :: t, _ => by
    simp only [lmax]
    rcases le_total x (lmax (y :: t)) with h | h
    · rw [max_eq_right h]; exact List.mem_cons_of_mem _ (lmax_mem (List.cons_ne_nil _ _))
    · rw [max_eq_left h]; exact List.mem_cons_self

theorem le_lmax : ∀ {l : List ℝ} {y : ℝ}, y ∈ l → y ≤ lmax l
  | [], _, h => absurd h List.not_mem_nil
  | [x], y, h => by simp at h; simp [lmax, h]
  | x :: z :: t, y, h => by
    simp only [lmax]
    rcases List.mem_cons.mp h with rfl | h
    · exact le_max_left _ _
    · exact le_trans (le_lmax h) (le_max_right _ _)

theorem lmax_unique {l : List ℝ} {x : ℝ} (hx : x ∈ l) (hub : ∀ y ∈ l, y ≤ x) : lmax l = x :=
  le_antisymm (hub _ (lmax_mem (List.ne_nil_of_mem hx))) (le_lmax hx)

theorem lmax_congr {l1 l2 : List ℝ} (h : ∀ y, y ∈ l1 ↔ y ∈ l2) : lmax l1 = lmax l2 := by
  by_cases h1 : l1 = []
  · subst h1
    by_cases h2 : l2 = []
    · rw [h2]
    · exact absurd ((h _).mpr (lmax_mem h2)) List.not_mem_nil
  · exact (lmax_unique ((h _).mp (lmax_mem h1)) (fun y hy => le_lmax ((h y).mpr hy))).symm

/-! ## The decision rule -/

theorem mem_authors (k m : ℝ) (ex : List String) (cs : Changes) (h : String) :
    h ∈ authors k m ex cs ↔ 0 < topScore ex cs ∧ ∃ p ∈ keptC ex cs, p.1 = h ∧
      k < score (totalDL cs) p / topScore ex cs ∧ m ≤ score (totalDL cs) p := by
  unfold authors
  split_ifs with ht
  · simp only [List.not_mem_nil, false_iff, not_and]; intro h0; exact absurd h0 (not_lt.mpr ht)
  · simp only [List.mem_map, List.mem_filter, decide_eq_true_eq]
    constructor
    · rintro ⟨p, ⟨hp, hk, hm⟩, rfl⟩; exact ⟨lt_of_not_ge ht, p, hp, rfl, hk, hm⟩
    · rintro ⟨_, p, hp, rfl, hk, hm⟩; exact ⟨p, ⟨hp, hk, hm⟩, rfl⟩

/-- Every author is a holder of the file that is not excluded. -/
theorem authors_sub (k m : ℝ) (ex : List String) (cs : Changes) (h : String)
    (hh : h ∈ authors k m ex cs) : ∃ p ∈ cs, p.1 = h ∧ h ∉ ex := by
  obtain ⟨_, p, hp, rfl, _⟩ := (mem_authors k m ex cs h).mp hh
  obtain ⟨hp, hx⟩ := List.mem_filter.mp hp
  exact ⟨p, hp, rfl, by simpa using hx⟩

/-- With m > 0, the authors are the holders with DOA / top > k and DOA ≥ m: the rule
`top ≤ 0` removes no holder that passes m. -/
theorem mem_authors_of_pos {k m : ℝ} (hm : 0 < m) (ex : List String) (cs : Changes) (h : String) :
    h ∈ authors k m ex cs ↔ ∃ p ∈ keptC ex cs, p.1 = h ∧
      k < score (totalDL cs) p / topScore ex cs ∧ m ≤ score (totalDL cs) p := by
  rw [mem_authors]
  constructor
  · exact fun h => h.2
  · rintro ⟨p, hp, rfl, hk, hm'⟩
    refine ⟨lt_of_lt_of_le hm (le_trans hm' (le_lmax (List.mem_map_of_mem hp))), p, hp, rfl, hk, hm'⟩

/-- A holder with the highest DOA is an author when the highest DOA is at least m
(k < 1, m > 0). -/
theorem top_mem_authors {k m : ℝ} (hk : k < 1) (hm : 0 < m) (ex : List String) (cs : Changes)
    {p : String × ℕ × ℕ} (hp : p ∈ keptC ex cs) (htop : score (totalDL cs) p = topScore ex cs)
    (hmt : m ≤ topScore ex cs) : p.1 ∈ authors k m ex cs := by
  have h0 : 0 < topScore ex cs := lt_of_lt_of_le hm hmt
  refine (mem_authors_of_pos hm ex cs p.1).mpr ⟨p, hp, rfl, ?_, htop ▸ hmt⟩
  rw [htop, div_self (ne_of_gt h0)]; exact hk

/-- No holder is an author when the highest DOA is below m. -/
theorem authors_eq_nil_of_top_lt {k m : ℝ} (ex : List String) (cs : Changes)
    (ht : topScore ex cs < m) : authors k m ex cs = [] := by
  apply List.eq_nil_iff_forall_not_mem.mpr
  intro h hh
  obtain ⟨_, p, hp, _, _, hm⟩ := (mem_authors k m ex cs h).mp hh
  exact absurd (le_trans hm (le_lmax (List.mem_map_of_mem hp))) (not_le.mpr ht)

/-- Higher limits give fewer authors. -/
theorem authors_mono {k1 k2 m1 m2 : ℝ} (hk : k1 ≤ k2) (hm : m1 ≤ m2) (ex : List String)
    (cs : Changes) (h : String) (hh : h ∈ authors k2 m2 ex cs) : h ∈ authors k1 m1 ex cs := by
  obtain ⟨h0, p, hp, rfl, hk2, hm2⟩ := (mem_authors k2 m2 ex cs h).mp hh
  exact (mem_authors k1 m1 ex cs _).mpr ⟨h0, p, hp, rfl, lt_of_le_of_lt hk hk2, le_trans hm hm2⟩

/-! ## Empty input -/

theorem authors_nil (k m : ℝ) (ex : List String) : authors k m ex [] = [] := by
  simp [authors, topScore, keptC, lmax]

theorem fileAuthors_nil (k m : ℝ) (ex : List String) : fileAuthors k m ex [] = [] := rfl

/-- The authors of each file are the authors of its changes. -/
theorem lookup_fileAuthors (k m : ℝ) (ex : List String) (fc : FileChanges) (f : String) :
    (fileAuthors k m ex fc).lookup f = (fc.lookup f).map (authors k m ex) := by
  induction fc with
  | nil => rfl
  | cons a t ih =>
    obtain ⟨x, cs⟩ := a
    simp only [fileAuthors] at ih
    by_cases hf : f = x
    · subst hf; simp [fileAuthors, List.lookup]
    · have hb : (f == x) = false := by simpa using hf
      simp only [fileAuthors, List.map_cons, List.lookup, hb]
      exact ih

/-! ## Order of holders -/

theorem totalDL_perm {cs1 cs2 : Changes} (hp : cs1.Perm cs2) : totalDL cs1 = totalDL cs2 :=
  (hp.map _).sum_eq

theorem topScore_perm (ex : List String) {cs1 cs2 : Changes} (hp : cs1.Perm cs2) :
    topScore ex cs1 = topScore ex cs2 := by
  unfold topScore
  rw [totalDL_perm hp]
  exact lmax_congr (fun y => ((hp.filter _).map _).mem_iff)

/-- Order: a permutation of the changes of a file gives a permutation of its authors. -/
theorem authors_perm (k m : ℝ) (ex : List String) {cs1 cs2 : Changes} (hp : cs1.Perm cs2) :
    (authors k m ex cs1).Perm (authors k m ex cs2) := by
  unfold authors
  rw [topScore_perm ex hp, totalDL_perm hp]
  split_ifs
  · exact List.Perm.refl _
  · exact ((hp.filter _).filter _).map _

theorem mem_authors_perm (k m : ℝ) (ex : List String) {cs1 cs2 : Changes} (hp : cs1.Perm cs2)
    (h : String) : h ∈ authors k m ex cs1 ↔ h ∈ authors k m ex cs2 :=
  (authors_perm k m ex hp).mem_iff

/-! ## Developers with no change -/

theorem totalDL_append_zeros (cs zs : Changes) (hz : ∀ p ∈ zs, p.2 = (0, 0)) :
    totalDL (cs ++ zs) = totalDL cs := by
  unfold totalDL
  rw [List.map_append, List.sum_append]
  have : (zs.map (fun p => p.2.2)).sum = 0 :=
    List.sum_eq_zero (fun x hx => by
      obtain ⟨p, hp, rfl⟩ := List.mem_map.mp hx
      simp [hz p hp])
  omega

theorem score_zero (T : ℕ) (h : String) :
    score T (h, 0, 0) = 3293 / 1000 - 321 / 1000 * Real.log (1 + T) := by
  simp [score, doa, faBit]

theorem score_zero_lt_m {T : ℕ} (hT : 0 < T) (h : String) : score T (h, 0, 0) < (doaM : ℝ) := by
  rw [score_zero]
  have : 0 < Real.log (1 + (T : ℝ)) :=
    Real.log_pos (by have : (0 : ℝ) < T := by exact_mod_cast hT
                     linarith)
  unfold doaM; push_cast; linarith

theorem score_zero_lt {T : ℕ} (p : String × ℕ × ℕ) (hp : 0 < p.2.2) (h : String) :
    score T (h, 0, 0) < score T p := by
  rw [score_zero]
  unfold score doa
  have hl : Real.log (1 + ((T - p.2.2 : ℕ) : ℝ)) ≤ Real.log (1 + (T : ℝ)) :=
    Real.log_le_log (by positivity) (by
      have : ((T - p.2.2 : ℕ) : ℝ) ≤ T := by exact_mod_cast Nat.sub_le T p.2.2
      linarith)
  have hd : (0 : ℝ) < p.2.2 := by exact_mod_cast hp
  have hf : (0 : ℝ) ≤ (faBit p.2.1 : ℕ) := by positivity
  linarith

/-- Developers with no change (FA 0, DL 0) are no authors and change no author, when some
holder that is not excluded has a change and m ≥ 3.293 (KOTA: m = 3.293). -/
theorem authors_add_zeros (k : ℝ) {m : ℝ} (hm : (doaM : ℝ) ≤ m) (ex : List String)
    (cs zs : Changes) (hz : ∀ p ∈ zs, p.2 = (0, 0))
    (hpos : ∃ p ∈ keptC ex cs, 0 < p.2.2) :
    authors k m ex (cs ++ zs) = authors k m ex cs := by
  obtain ⟨q, hq, hq0⟩ := hpos
  have hT := totalDL_append_zeros cs zs hz
  have hqc : q ∈ cs := (List.mem_filter.mp hq).1
  have hTpos : 0 < totalDL cs :=
    lt_of_lt_of_le hq0 (List.le_sum_of_mem (List.mem_map_of_mem (f := fun p => p.2.2) hqc))
  have hzs : ∀ p ∈ zs, score (totalDL cs) p < score (totalDL cs) q ∧
      score (totalDL cs) p < (doaM : ℝ) := by
    intro p hp
    obtain ⟨h, a, b⟩ := p
    have e := hz _ hp
    simp only [Prod.mk.injEq] at e
    obtain ⟨rfl, rfl⟩ := e
    exact ⟨score_zero_lt q hq0 h, score_zero_lt_m hTpos h⟩
  have hkz : ∀ p ∈ keptC ex zs, p ∈ zs := fun p hp => (List.mem_filter.mp hp).1
  have htop : topScore ex (cs ++ zs) = topScore ex cs := by
    unfold topScore
    rw [hT, keptC, List.filter_append, ← keptC, ← keptC, List.map_append]
    apply lmax_unique
    · exact List.mem_append_left _ (lmax_mem (by
        simpa using List.ne_nil_of_mem hq))
    · intro y hy
      rcases List.mem_append.mp hy with hy | hy
      · exact le_lmax hy
      · obtain ⟨p, hp, rfl⟩ := List.mem_map.mp hy
        exact le_trans (le_of_lt (hzs p (hkz p hp)).1) (le_lmax (List.mem_map_of_mem hq))
  unfold authors
  rw [htop, hT, keptC, List.filter_append, ← keptC, ← keptC, List.filter_append, List.map_append]
  split_ifs
  · rfl
  · have : (keptC ex zs).filter (fun p => decide (k < score (totalDL cs) p / topScore ex cs ∧
        m ≤ score (totalDL cs) p)) = [] := by
      apply List.filter_eq_nil_iff.mpr
      intro p hp
      have := (hzs p (hkz p hp)).2
      simp only [decide_eq_true_eq, not_and, not_le]
      intro _; linarith
    rw [this, List.map_nil, List.append_nil]

/-- A developer with no change that is not a holder of the file is no author. -/
theorem zero_not_mem_authors (k : ℝ) {m : ℝ} (hm : (doaM : ℝ) ≤ m) (ex : List String)
    (cs zs : Changes) (hz : ∀ p ∈ zs, p.2 = (0, 0)) (hpos : ∃ p ∈ keptC ex cs, 0 < p.2.2)
    (h : String) (hh : h ∉ cs.map Prod.fst) : h ∉ authors k m ex (cs ++ zs) := by
  rw [authors_add_zeros k hm ex cs zs hz hpos]
  intro ha
  obtain ⟨p, hp, rfl, _⟩ := authors_sub k m ex cs h ha
  exact hh (List.mem_map_of_mem hp)

/-! ## The KOTA limits k = 0.75 and m = 3.293 -/

theorem doaK_lt_one : ((doaK : ℚ) : ℝ) < 1 := by unfold doaK; norm_num

theorem doaM_pos : (0 : ℝ) < ((doaM : ℚ) : ℝ) := by unfold doaM; norm_num

/-- With the KOTA limits, the authors are the holders with DOA / top > 0.75 and DOA ≥ 3.293. -/
theorem mem_authors_kota (ex : List String) (cs : Changes) (h : String) :
    h ∈ authors doaK doaM ex cs ↔ ∃ p ∈ keptC ex cs, p.1 = h ∧
      (doaK : ℝ) < score (totalDL cs) p / topScore ex cs ∧ (doaM : ℝ) ≤ score (totalDL cs) p :=
  mem_authors_of_pos doaM_pos ex cs h

/-- With the KOTA limits, a holder with the highest DOA is an author exactly when the highest
DOA is at least 3.293. -/
theorem top_mem_authors_kota (ex : List String) (cs : Changes) {p : String × ℕ × ℕ}
    (hp : p ∈ keptC ex cs) (htop : score (totalDL cs) p = topScore ex cs) :
    (p.1 ∈ authors doaK doaM ex cs ↔ (doaM : ℝ) ≤ topScore ex cs) := by
  constructor
  · intro hh
    obtain ⟨q, hq, _, _, hm⟩ := (mem_authors_kota ex cs p.1).mp hh
    exact le_trans hm (le_lmax (List.mem_map_of_mem hq))
  · exact top_mem_authors doaK_lt_one doaM_pos ex cs hp htop

/-! ## The zero-change property needs its hypotheses -/

/-- With m below 3.293 (here k = m = 0), a developer with no change can become an author. -/
theorem authors_add_zeros_needs_m :
    authors 0 0 [] ([("a", 0, 1)] ++ [("z", 0, 0)]) ≠ authors 0 0 [] [("a", 0, 1)] := by
  intro h
  have hl : Real.log 2 < 1 := by have := Real.log_two_lt_d9; linarith
  have hsa : score (totalDL ([("a", 0, 1)] ++ [("z", 0, 0)])) ("a", 0, 1) = 3293 / 1000 + 164 / 1000 := by
    simp [score, doa, faBit, totalDL]
  have hsz : score (totalDL ([("a", 0, 1)] ++ [("z", 0, 0)])) ("z", 0, 0) =
      3293 / 1000 - 321 / 1000 * Real.log 2 := by
    simp [score, doa, faBit, totalDL]; norm_num
  have hmem : ∀ p ∈ ([("a", 0, 1), ("z", 0, 0)] : Changes),
      p ∈ keptC [] ([("a", 0, 1)] ++ [("z", 0, 0)]) := by
    intro p hp; simpa [keptC] using hp
  have htop : 3293 / 1000 + 164 / 1000 ≤ topScore [] ([("a", 0, 1)] ++ [("z", 0, 0)]) := by
    rw [← hsa]; exact le_lmax (List.mem_map_of_mem (hmem _ (by simp)))
  have hz : "z" ∈ authors 0 0 [] ([("a", 0, 1)] ++ [("z", 0, 0)]) := by
    rw [mem_authors]
    refine ⟨by linarith, ("z", 0, 0), hmem _ (by simp), rfl, ?_, ?_⟩
    · rw [hsz]; exact div_pos (by linarith) (by linarith)
    · rw [hsz]; linarith
  rw [h] at hz
  obtain ⟨p, hp, hpz, _⟩ := authors_sub _ _ _ _ _ hz
  simp at hp; rw [hp] at hpz; simp at hpz

/-- When no holder has a change, a developer with no change has the top DOA and becomes an
author, also with the KOTA limits. -/
theorem authors_add_zeros_needs_change :
    authors doaK doaM [] ([("a", 0, 0)] ++ [("z", 0, 0)]) ≠ authors doaK doaM [] [("a", 0, 0)] := by
  intro h
  have hs : ∀ x : String, score (totalDL ([("a", 0, 0)] ++ [("z", 0, 0)])) (x, 0, 0) =
      ((doaM : ℚ) : ℝ) := by
    intro x; simp [score, doa, faBit, totalDL, doaM]
  have htop : topScore [] ([("a", 0, 0)] ++ [("z", 0, 0)]) = ((doaM : ℚ) : ℝ) := by
    simp only [topScore, keptC, List.cons_append, List.nil_append, List.filter_cons,
      List.contains_nil, Bool.not_false, ite_true, List.filter_nil, List.map_cons, List.map_nil]
    have hs2 : ∀ x : String, score (totalDL [("a", 0, 0), ("z", 0, 0)]) (x, 0, 0) =
        ((doaM : ℚ) : ℝ) := hs
    rw [hs2, hs2]; simp [lmax]
  have hz : "z" ∈ authors doaK doaM [] ([("a", 0, 0)] ++ [("z", 0, 0)]) := by
    rw [mem_authors_kota]
    refine ⟨("z", 0, 0), by simp [keptC], rfl, ?_, ?_⟩
    · rw [hs, htop, div_self (ne_of_gt doaM_pos)]; exact doaK_lt_one
    · rw [hs]
  rw [h] at hz
  obtain ⟨p, hp, hpz, _⟩ := authors_sub _ _ _ _ _ hz
  simp at hp; rw [hp] at hpz; simp at hpz

end Kota
