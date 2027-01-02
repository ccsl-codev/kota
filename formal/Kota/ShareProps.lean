import Mathlib
import Kota.Share

/-!
# Properties of the holder measures

Order of holders, scale of units, holders with zero units, empty input, bounds, and the
merge of two holders.
-/

namespace Kota

open Multiset

/-! ## Basic facts -/

theorem vals_perm {l l' : List (String × ℕ)} (h : l.Perm l') : vals l = vals l' :=
  Multiset.coe_eq_coe.mpr (h.map _)

theorem pos_add_zeros (m : Multiset ℕ) (k : ℕ) : pos (m + replicate k 0) = pos m := by
  simp [pos, Multiset.filter_add]
  exact fun a ha => Multiset.eq_of_mem_replicate ha

theorem sum_pos (m : Multiset ℕ) : (pos m).sum = m.sum := by
  have h := Multiset.sum_filter_add_sum_filter_not (s := m) (fun v => 0 < v)
  have h0 : (m.filter (fun v => ¬ 0 < v)).sum = 0 :=
    Multiset.sum_eq_zero (fun x hx => by
      have := (Multiset.mem_filter.mp hx).2
      omega)
  simp only [pos]
  omega

theorem mem_pos {m : Multiset ℕ} {v : ℕ} : v ∈ pos m ↔ v ∈ m ∧ 0 < v := Multiset.mem_filter

theorem desc_sum (m : Multiset ℕ) : (desc m).sum = m.sum := by
  rw [← sum_pos, desc, ← Multiset.sum_coe, Multiset.sort_eq]

theorem asc_sum (m : Multiset ℕ) : (asc m).sum = m.sum := by
  rw [← sum_pos, asc, ← Multiset.sum_coe, Multiset.sort_eq]

theorem desc_length (m : Multiset ℕ) : (desc m).length = holders m := by
  simp [desc, holders]

theorem asc_length (m : Multiset ℕ) : (asc m).length = holders m := by
  simp [asc, holders]

theorem mem_desc {m : Multiset ℕ} {v : ℕ} : v ∈ desc m ↔ v ∈ m ∧ 0 < v := by
  simp [desc, mem_pos]

theorem mem_asc {m : Multiset ℕ} {v : ℕ} : v ∈ asc m ↔ v ∈ m ∧ 0 < v := by
  simp [asc, mem_pos]

theorem desc_sorted (m : Multiset ℕ) : (desc m).Pairwise (· ≥ ·) := Multiset.pairwise_sort _ _

theorem asc_sorted (m : Multiset ℕ) : (asc m).Pairwise (· ≤ ·) := Multiset.pairwise_sort _ _

theorem sum_eq_zero_iff_pos (m : Multiset ℕ) : m.sum = 0 ↔ pos m = 0 := by
  constructor
  · intro h
    apply Multiset.eq_zero_of_forall_notMem
    intro v hv
    have ⟨hm, hp⟩ := mem_pos.mp hv
    have := Multiset.le_sum_of_mem hm
    omega
  · intro h
    rw [← sum_pos, h, Multiset.sum_zero]

theorem holders_eq_zero_iff (m : Multiset ℕ) : holders m = 0 ↔ m.sum = 0 := by
  rw [sum_eq_zero_iff_pos, holders, Multiset.card_eq_zero]

/-! ## Zero-unit holders -/

theorem desc_add_zeros (m : Multiset ℕ) (k : ℕ) : desc (m + replicate k 0) = desc m := by
  simp only [desc, pos_add_zeros]

theorem asc_add_zeros (m : Multiset ℕ) (k : ℕ) : asc (m + replicate k 0) = asc m := by
  simp only [asc, pos_add_zeros]

theorem sum_add_zeros (m : Multiset ℕ) (k : ℕ) : (m + replicate k 0).sum = m.sum := by
  simp

theorem hhi_add_zeros (m : Multiset ℕ) (k : ℕ) : hhi (m + replicate k 0) = hhi m := by
  simp [hhi, sumSq, Multiset.map_replicate]

theorem effective_add_zeros (m : Multiset ℕ) (k : ℕ) :
    effective (m + replicate k 0) = effective m := by
  simp only [effective, hhi_add_zeros]

theorem elephant_add_zeros (share : ℚ) (m : Multiset ℕ) (k : ℕ) :
    elephant share (m + replicate k 0) = elephant share m := by
  simp only [elephant, sum_add_zeros, desc_add_zeros]

theorem gini_add_zeros (m : Multiset ℕ) (k : ℕ) : gini (m + replicate k 0) = gini m := by
  simp only [gini, asc_add_zeros]

theorem cr_add_zeros (j : ℕ) (m : Multiset ℕ) (k : ℕ) : cr j (m + replicate k 0) = cr j m := by
  simp only [cr, pos_add_zeros, desc_add_zeros, sum_add_zeros]

theorem holders_add_zeros (m : Multiset ℕ) (k : ℕ) : holders (m + replicate k 0) = holders m := by
  simp only [holders, pos_add_zeros]

theorem major_add_zeros (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) (k : ℕ) :
    major share strict total (m + replicate k 0) = major share strict total m := by
  simp only [major, desc_add_zeros]

theorem minor_add_zeros (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) (k : ℕ) :
    minor share strict total (m + replicate k 0) = minor share strict total m := by
  simp only [minor, major_add_zeros, holders_add_zeros]

/-- Zero-unit rows in the holder table add only zeros to the units. -/
theorem vals_append_zeros (l : List (String × ℕ)) (zs : List String) :
    vals (l ++ zs.map (fun h => (h, 0))) = vals l + replicate zs.length 0 := by
  simp only [vals, List.map_append, List.map_map]
  rw [← Multiset.coe_add, ← Multiset.coe_replicate]
  congr 2
  simp [Function.comp_def, List.map_const']

/-! ## Scale of units -/

section Scale

variable {k : ℕ}

theorem pos_scale (hk : 0 < k) (m : Multiset ℕ) :
    pos (m.map (k * ·)) = (pos m).map (k * ·) := by
  simp only [pos, Multiset.filter_map]
  congr 1
  apply Multiset.filter_congr
  intro x _
  simp only [Function.comp]
  constructor
  · intro h; exact Nat.pos_of_mul_pos_left h
  · intro h; exact Nat.mul_pos hk h

theorem desc_scale (hk : 0 < k) (m : Multiset ℕ) : desc (m.map (k * ·)) = (desc m).map (k * ·) := by
  rw [desc, desc, pos_scale hk]
  symm
  apply Multiset.map_sort
  intro a _ b _
  exact (Nat.mul_le_mul_left_iff hk).symm

theorem asc_scale (hk : 0 < k) (m : Multiset ℕ) : asc (m.map (k * ·)) = (asc m).map (k * ·) := by
  rw [asc, asc, pos_scale hk]
  symm
  apply Multiset.map_sort
  intro a _ b _
  exact (Nat.mul_le_mul_left_iff hk).symm

theorem sum_scale (m : Multiset ℕ) : (m.map (k * ·)).sum = k * m.sum := by
  induction m using Multiset.induction_on with
  | empty => simp
  | cons a s ih => simp [ih, Nat.mul_add]

theorem lsum_scale (l : List ℕ) : (l.map (k * ·)).sum = k * l.sum := by
  induction l with
  | nil => simp
  | cons a l ih => simp [ih, Nat.mul_add]

theorem scale_le_iff (hk : 0 < k) (s : ℚ) (t x : ℕ) :
    s * ((k : ℚ) * t) ≤ (k : ℚ) * x ↔ s * t ≤ x := by
  have hkq : (0 : ℚ) < k := by exact_mod_cast hk
  constructor <;> intro h <;> nlinarith

theorem scale_lt_iff (hk : 0 < k) (s : ℚ) (t x : ℕ) :
    s * ((k : ℚ) * t) < (k : ℚ) * x ↔ s * t < x := by
  have hkq : (0 : ℚ) < k := by exact_mod_cast hk
  constructor <;> intro h <;> nlinarith

theorem sumSq_scale (m : Multiset ℕ) : sumSq (m.map (k * ·)) = k ^ 2 * sumSq m := by
  simp only [sumSq, Multiset.map_map, Function.comp_def, mul_pow]
  exact Multiset.sum_map_mul_left

theorem hhi_scale (hk : 0 < k) (m : Multiset ℕ) : hhi (m.map (k * ·)) = hhi m := by
  have hk' : ((k : ℚ) ^ 2) ≠ 0 := by positivity
  simp only [hhi, sumSq_scale, sum_scale]
  push_cast
  rw [mul_pow, mul_div_mul_left _ _ hk']

theorem effective_scale (hk : 0 < k) (m : Multiset ℕ) :
    effective (m.map (k * ·)) = effective m := by
  simp only [effective, hhi_scale hk]

theorem firstPrefix_scale (p q : ℕ → Bool) (hpq : ∀ x, p (k * x) = q x) :
    ∀ (c : ℕ) (l : List ℕ), firstPrefix p (k * c) (l.map (k * ·)) = firstPrefix q c l := by
  intro c l
  induction l generalizing c with
  | nil => rfl
  | cons v l ih =>
    simp only [List.map_cons, firstPrefix]
    rw [← Nat.mul_add, hpq, ih]

theorem elephant_scale (hk : 0 < k) (share : ℚ) (m : Multiset ℕ) :
    elephant share (m.map (k * ·)) = elephant share m := by
  unfold elephant
  rw [sum_scale, desc_scale hk]
  have hk0 : k ≠ 0 := Nat.pos_iff_ne_zero.mp hk
  by_cases h : m.sum = 0
  · simp [h]
  · have h' : k * m.sum ≠ 0 := Nat.mul_ne_zero hk0 h
    simp only [h, h', ite_false]
    have := firstPrefix_scale (k := k) (fun c => decide (share * ((k * m.sum : ℕ) : ℚ) ≤ c))
      (fun c => decide (share * (m.sum : ℚ) ≤ c)) (by
        intro x
        simp only [Nat.cast_mul, scale_le_iff hk]) 0 (desc m)
    simpa using this

theorem pony_scale (hk : 0 < k) (m : Multiset ℕ) : pony (m.map (k * ·)) = pony m :=
  elephant_scale hk _ m

theorem wsum_scale : ∀ (i : ℕ) (l : List ℕ), wsum i (l.map (k * ·)) = k * wsum i l := by
  intro i l
  induction l generalizing i with
  | nil => simp [wsum]
  | cons v l ih => simp only [List.map_cons, wsum, ih]; ring

theorem gini_scale (hk : 0 < k) (m : Multiset ℕ) : gini (m.map (k * ·)) = gini m := by
  have hkq : (k : ℚ) ≠ 0 := by positivity
  simp only [gini, asc_scale hk, List.length_map, wsum_scale, lsum_scale, Nat.cast_mul]
  split_ifs with h
  · rfl
  · congr 1
    rw [show (2 : ℚ) * (k * (wsum 1 (asc m) : ℚ)) = k * (2 * wsum 1 (asc m)) by ring,
      show ((asc m).length : ℚ) * (k * ((asc m).sum : ℚ)) = k * ((asc m).length * (asc m).sum) by ring,
      mul_div_mul_left _ _ hkq]

theorem cr_scale (hk : 0 < k) (j : ℕ) (m : Multiset ℕ) : cr j (m.map (k * ·)) = cr j m := by
  have hkq : (k : ℚ) ≠ 0 := by positivity
  simp only [cr, pos_scale hk, desc_scale hk, sum_scale, Multiset.map_eq_zero, ← List.map_take,
    lsum_scale, Nat.cast_mul]
  split_ifs
  · rfl
  · rw [mul_div_mul_left _ _ hkq]

theorem topShare_scale (hk : 0 < k) (m : Multiset ℕ) : topShare (m.map (k * ·)) = topShare m :=
  cr_scale hk 1 m

theorem coverage_scale (hk : 0 < k) (a b : ℕ) : coverage (k * a) (k * b) = coverage a b := by
  have hkq : (k : ℚ) ≠ 0 := by positivity
  simp only [coverage]
  push_cast
  rw [mul_div_mul_left _ _ hkq]

theorem major_scale (hk : 0 < k) (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) :
    major share strict (k * total) (m.map (k * ·)) = major share strict total m := by
  unfold major
  rw [desc_scale hk]
  have hk0 : k ≠ 0 := Nat.pos_iff_ne_zero.mp hk
  by_cases h : total = 0
  · simp [h]
  · have h' : k * total ≠ 0 := Nat.mul_ne_zero hk0 h
    simp only [h, h', ite_false]
    have := firstPrefix_scale (k := k) (ownerTest share strict (k * total))
      (ownerTest share strict total) (by
        intro x
        cases strict <;> simp only [ownerTest, Nat.cast_mul, scale_le_iff hk, scale_lt_iff hk]) 0 (desc m)
    simpa using this

theorem holders_scale (hk : 0 < k) (m : Multiset ℕ) : holders (m.map (k * ·)) = holders m := by
  simp [holders, pos_scale hk]

theorem minor_scale (hk : 0 < k) (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) :
    minor share strict (k * total) (m.map (k * ·)) = minor share strict total m := by
  simp only [minor, major_scale hk, holders_scale hk]

end Scale

/-! ## Empty input -/

theorem hhi_zero : hhi 0 = 0 := by simp [hhi, sumSq]
theorem effective_zero : effective 0 = 0 := by simp [effective, hhi_zero]
theorem elephant_zero (share : ℚ) : elephant share 0 = 0 := by simp [elephant]
theorem pony_zero : pony 0 = 0 := elephant_zero _
theorem gini_zero : gini 0 = 0 := by simp [gini, asc, pos]
theorem cr_zero (j : ℕ) : cr j 0 = none := by simp [cr, pos]
theorem topShare_zero : topShare 0 = none := cr_zero 1
theorem coverage_zero : coverage 0 0 = 0 := by simp [coverage]
theorem holders_zero : holders 0 = 0 := by simp [holders, pos]
theorem major_zero (share : ℚ) (strict : Bool) (total : ℕ) : major share strict total 0 = 0 := by
  unfold major
  split_ifs
  · rfl
  · simp [desc, pos, firstPrefix]
theorem minor_zero (share : ℚ) (strict : Bool) (total : ℕ) : minor share strict total 0 = 0 := by
  simp [minor, holders_zero]
theorem majorDensity_zero (share : ℚ) (strict : Bool) (m : Multiset ℕ) :
    majorDensity share strict 0 m = none := by simp [majorDensity]

/-- The measures of an empty holder table. -/
theorem vals_nil : vals [] = 0 := rfl

/-! ## firstPrefix -/

theorem firstPrefix_le_length (p : ℕ → Bool) :
    ∀ (c : ℕ) (l : List ℕ), firstPrefix p c l ≤ l.length := by
  intro c l
  induction l generalizing c with
  | nil => simp [firstPrefix]
  | cons v l ih =>
    simp only [firstPrefix, List.length_cons]
    split_ifs
    · omega
    · have := ih (c + v); omega

theorem firstPrefix_pos (p : ℕ → Bool) (c : ℕ) {l : List ℕ} (hl : l ≠ []) :
    0 < firstPrefix p c l := by
  cases l with
  | nil => contradiction
  | cons v l => simp only [firstPrefix]; split_ifs <;> omega

/-- `firstPrefix` stops at the first prefix whose running sum makes `p` true. -/
theorem firstPrefix_spec (p : ℕ → Bool) :
    ∀ (c : ℕ) (l : List ℕ), p (c + l.sum) = true →
      p (c + (l.take (firstPrefix p c l)).sum) = true ∧
      ∀ j, 0 < j → j < firstPrefix p c l → p (c + (l.take j).sum) = false := by
  intro c l
  induction l generalizing c with
  | nil => intro h; simp_all [firstPrefix]
  | cons v l ih =>
    intro h
    simp only [firstPrefix]
    by_cases hv : p (c + v) = true
    · simp only [hv, ite_true]
      refine ⟨by simpa using hv, fun j hj hj1 => by omega⟩
    · simp only [hv, ite_false, Bool.false_eq_true]
      have h' : p (c + v + l.sum) = true := by simpa [Nat.add_assoc] using h
      obtain ⟨h1, h2⟩ := ih (c + v) h'
      refine ⟨by simpa [Nat.add_assoc] using h1, ?_⟩
      intro j hj hjn
      cases j with
      | zero => omega
      | succ j =>
        cases j with
        | zero => simpa using hv
        | succ j =>
          have := h2 (j + 1) (by omega) (by omega)
          simpa [Nat.add_assoc] using this

/-! ## Bounds -/

theorem sumSq_le_sq_sum (m : Multiset ℕ) : sumSq m ≤ m.sum ^ 2 := by
  induction m using Multiset.induction_on with
  | empty => simp [sumSq]
  | cons a s ih =>
    simp only [sumSq, Multiset.map_cons, Multiset.sum_cons] at ih ⊢
    rw [add_sq]
    linarith [Nat.zero_le (2 * a * s.sum)]

theorem sq_sum_le_card_mul_sumSq (m : Multiset ℕ) :
    m.sum ^ 2 ≤ Multiset.card m * sumSq m := by
  induction m using Multiset.induction_on with
  | empty => simp [sumSq]
  | cons a s ih =>
    simp only [sumSq, Multiset.map_cons, Multiset.sum_cons, Multiset.card_cons] at ih ⊢
    generalize (s.map (fun v => v ^ 2)).sum = Q at ih ⊢
    generalize s.sum = S at ih ⊢
    generalize Multiset.card s = n at ih ⊢
    have ih' : ((S : ℤ)) ^ 2 ≤ (n : ℤ) * Q := by exact_mod_cast ih
    rcases Nat.eq_zero_or_pos n with h0 | hpos
    · subst h0
      have hS : (S : ℤ) = 0 := by nlinarith [sq_nonneg (S : ℤ)]
      have hS' : S = 0 := by exact_mod_cast hS
      subst hS'
      nlinarith
    · have hn : (0 : ℤ) < n := by exact_mod_cast hpos
      have h2 : (n : ℤ) * (2 * a * S) ≤ (n : ℤ) * (n * a ^ 2 + Q) := by
        nlinarith [sq_nonneg ((n : ℤ) * a - S)]
      have key : (2 * a * S : ℤ) ≤ n * a ^ 2 + Q := le_of_mul_le_mul_left h2 hn
      have : (((a + S) ^ 2 : ℕ) : ℤ) ≤ (((n + 1) * (a ^ 2 + Q) : ℕ) : ℤ) := by
        push_cast
        nlinarith
      exact_mod_cast this

theorem hhi_nonneg (m : Multiset ℕ) : 0 ≤ hhi m := by
  unfold hhi; positivity

theorem hhi_le_one (m : Multiset ℕ) : hhi m ≤ 1 := by
  unfold hhi
  by_cases h : m.sum = 0
  · simp [h]
  · have hpos : (0 : ℚ) < (m.sum : ℚ) ^ 2 := by positivity
    rw [div_le_one hpos]
    exact_mod_cast sumSq_le_sq_sum m

theorem sumSq_pos (m : Multiset ℕ) : sumSq (pos m) = sumSq m := by
  have h := Multiset.sum_filter_add_sum_filter_not (s := m.map (fun v => v ^ 2)) (fun v => 0 < v)
  have h0 : ((m.map (fun v => v ^ 2)).filter (fun v => ¬ 0 < v)).sum = 0 :=
    Multiset.sum_eq_zero (fun x hx => by
      have := (Multiset.mem_filter.mp hx).2
      omega)
  have hf : (m.map (fun v => v ^ 2)).filter (fun v => 0 < v) = (pos m).map (fun v => v ^ 2) := by
    rw [pos, Multiset.filter_map]
    congr 1
    apply Multiset.filter_congr
    intro x _
    simp [Function.comp, Nat.pos_iff_ne_zero]
  simp only [sumSq]
  rw [← hf]
  omega

/-- `1 / n ≤ HHI`, where `n` is the number of kept holders. -/
theorem inv_holders_le_hhi (m : Multiset ℕ) (h : m.sum ≠ 0) : (1 : ℚ) / holders m ≤ hhi m := by
  have hn : holders m ≠ 0 := fun h' => h ((holders_eq_zero_iff m).mp h')
  have hT : (0 : ℚ) < (m.sum : ℚ) ^ 2 := by positivity
  have hnq : (0 : ℚ) < holders m := by exact_mod_cast Nat.pos_of_ne_zero hn
  have cs := sq_sum_le_card_mul_sumSq (pos m)
  rw [sum_pos, sumSq_pos] at cs
  unfold hhi
  rw [div_le_div_iff₀ hnq hT, one_mul]
  have : ((m.sum : ℚ)) ^ 2 ≤ (holders m : ℚ) * sumSq m := by
    exact_mod_cast cs
  linarith

theorem hhi_pos (m : Multiset ℕ) (h : m.sum ≠ 0) : 0 < hhi m := by
  have hn : holders m ≠ 0 := fun h' => h ((holders_eq_zero_iff m).mp h')
  have hnq : (0 : ℚ) < holders m := by exact_mod_cast Nat.pos_of_ne_zero hn
  exact lt_of_lt_of_le (by positivity) (inv_holders_le_hhi m h)

theorem one_le_effective (m : Multiset ℕ) (h : m.sum ≠ 0) : 1 ≤ effective m := by
  unfold effective
  exact one_le_inv₀ (hhi_pos m h) |>.mpr (hhi_le_one m)

theorem effective_le_holders (m : Multiset ℕ) (h : m.sum ≠ 0) : effective m ≤ holders m := by
  have hn : holders m ≠ 0 := fun h' => h ((holders_eq_zero_iff m).mp h')
  have hnq : (0 : ℚ) < holders m := by exact_mod_cast Nat.pos_of_ne_zero hn
  have := inv_holders_le_hhi m h
  unfold effective
  rw [inv_le_comm₀ (hhi_pos m h) hnq]
  simpa using this

theorem elephant_le_holders (share : ℚ) (m : Multiset ℕ) : elephant share m ≤ holders m := by
  unfold elephant
  split_ifs
  · exact Nat.zero_le _
  · rw [← desc_length]; exact firstPrefix_le_length _ _ _

theorem one_le_elephant (share : ℚ) (m : Multiset ℕ) (h : m.sum ≠ 0) : 1 ≤ elephant share m := by
  unfold elephant
  rw [if_neg h]
  apply firstPrefix_pos
  intro hd
  have := desc_sum m
  rw [hd] at this
  simp at this
  exact h this.symm

/-- The Elephant Factor is the fewest holders, in descending order of units, that reach
`share` of all units (for `share ≤ 1`). -/
theorem elephant_spec (share : ℚ) (hs : share ≤ 1) (m : Multiset ℕ) (h : m.sum ≠ 0) :
    share * m.sum ≤ (((desc m).take (elephant share m)).sum : ℚ) ∧
    ∀ j, 0 < j → j < elephant share m → (((desc m).take j).sum : ℚ) < share * m.sum := by
  have hT : (0 : ℚ) ≤ m.sum := by positivity
  have hreach : (fun c : ℕ => decide (share * (m.sum : ℚ) ≤ c)) (0 + (desc m).sum) = true := by
    simp only [Nat.zero_add, desc_sum, decide_eq_true_eq]
    nlinarith
  obtain ⟨h1, h2⟩ := firstPrefix_spec (fun c : ℕ => decide (share * (m.sum : ℚ) ≤ c)) 0 (desc m) hreach
  unfold elephant
  rw [if_neg h]
  refine ⟨by simpa using h1, fun j hj hjn => ?_⟩
  have := h2 j hj hjn
  simpa using this

theorem major_le_holders (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) :
    major share strict total m ≤ holders m := by
  unfold major
  split_ifs
  · exact Nat.zero_le _
  · rw [← desc_length]; exact firstPrefix_le_length _ _ _

theorem major_add_minor (share : ℚ) (strict : Bool) (total : ℕ) (m : Multiset ℕ) :
    major share strict total m + minor share strict total m = holders m := by
  have := major_le_holders share strict total m
  simp only [minor]; omega

theorem sum_take_mono (l : List ℕ) {a b : ℕ} (hab : a ≤ b) : (l.take a).sum ≤ (l.take b).sum := by
  have h1 : (l.take b).take a = l.take a := by rw [List.take_take, Nat.min_eq_left hab]
  have h2 := List.take_append_drop a (l.take b)
  rw [h1] at h2
  have : (l.take b).sum = (l.take a).sum + ((l.take b).drop a).sum := by
    rw [← List.sum_append, h2]
  omega

theorem sum_take_le (l : List ℕ) (a : ℕ) : (l.take a).sum ≤ l.sum := by
  have h2 := List.take_append_drop a l
  have : l.sum = (l.take a).sum + (l.drop a).sum := by rw [← List.sum_append, h2]
  omega

/-- The value of CRk when there is a kept holder. -/
theorem cr_eq_some (j : ℕ) (m : Multiset ℕ) (h : pos m ≠ 0) :
    cr j m = some ((((desc m).take j).sum : ℚ) / m.sum) := by
  simp [cr, h]

theorem cr_eq_none_iff (j : ℕ) (m : Multiset ℕ) : cr j m = none ↔ m.sum = 0 := by
  rw [sum_eq_zero_iff_pos]; unfold cr; split_ifs with h <;> simp [h]

theorem cr_mono (m : Multiset ℕ) {a b : ℕ} (hab : a ≤ b) (x y : ℚ)
    (hx : cr a m = some x) (hy : cr b m = some y) : x ≤ y := by
  unfold cr at hx hy
  split_ifs at hx hy with h
  simp only [Option.some.injEq] at hx hy
  subst hx; subst hy
  apply div_le_div_of_nonneg_right _ (by positivity)
  exact_mod_cast sum_take_mono _ hab

theorem cr_bounds (j : ℕ) (m : Multiset ℕ) (x : ℚ) (hx : cr j m = some x) : 0 ≤ x ∧ x ≤ 1 := by
  unfold cr at hx
  split_ifs at hx with h
  simp only [Option.some.injEq] at hx
  subst hx
  refine ⟨by positivity, ?_⟩
  have hT : m.sum ≠ 0 := fun h' => h ((sum_eq_zero_iff_pos m).mp h')
  have hTq : (0 : ℚ) < m.sum := by exact_mod_cast Nat.pos_of_ne_zero hT
  rw [div_le_one hTq]
  have := sum_take_le (desc m) j
  rw [desc_sum] at this
  exact_mod_cast this

/-- CR1 ≤ CR4 ≤ CR10 ≤ 1. -/
theorem cr_1_4_10 (m : Multiset ℕ) (x1 x4 x10 : ℚ) (h1 : cr 1 m = some x1) (h4 : cr 4 m = some x4)
    (h10 : cr 10 m = some x10) : x1 ≤ x4 ∧ x4 ≤ x10 ∧ x10 ≤ 1 :=
  ⟨cr_mono m (by norm_num) _ _ h1 h4, cr_mono m (by norm_num) _ _ h4 h10, (cr_bounds _ _ _ h10).2⟩

theorem wsum_succ : ∀ (i : ℕ) (l : List ℕ), wsum (i + 1) l = wsum i l + l.sum := by
  intro i l
  induction l generalizing i with
  | nil => simp [wsum]
  | cons v l ih => simp only [wsum, List.sum_cons, ih]; ring

theorem wsum_add_sum_le : ∀ (i : ℕ) (l : List ℕ), wsum i l + l.sum ≤ (i + l.length) * l.sum := by
  intro i l
  induction l generalizing i with
  | nil => simp [wsum]
  | cons v l ih =>
    have := ih (i + 1)
    simp only [wsum, List.sum_cons, List.length_cons]
    nlinarith

theorem sum_le_wsum_of_sorted :
    ∀ (l : List ℕ), l.Pairwise (· ≤ ·) → (l.length + 1) * l.sum ≤ 2 * wsum 1 l := by
  intro l hl
  induction l with
  | nil => simp [wsum]
  | cons x l ih =>
    rw [List.pairwise_cons] at hl
    have ih' := ih hl.2
    have hx : l.length * x ≤ l.sum := by
      have : ∀ y ∈ l, x ≤ y := hl.1
      clear ih ih' hl
      induction l with
      | nil => simp
      | cons y l ih2 =>
        simp only [List.length_cons, List.sum_cons]
        have hy := this y (by simp)
        have := ih2 (fun z hz => this z (by simp [hz]))
        nlinarith
    simp only [wsum, List.sum_cons, List.length_cons]
    rw [wsum_succ 1 l]
    nlinarith

/-- `0 ≤ Gini ≤ 1 - 1/n`, where `n` is the number of kept holders. -/
theorem gini_bounds (m : Multiset ℕ) (h : m.sum ≠ 0) :
    0 ≤ gini m ∧ gini m ≤ 1 - 1 / (holders m : ℚ) := by
  have hn : holders m ≠ 0 := fun h' => h ((holders_eq_zero_iff m).mp h')
  have hl : (asc m).length ≠ 0 := by rw [asc_length]; exact hn
  have hnq : (0 : ℚ) < holders m := by exact_mod_cast Nat.pos_of_ne_zero hn
  have hTq : (0 : ℚ) < m.sum := by exact_mod_cast Nat.pos_of_ne_zero h
  have lo := sum_le_wsum_of_sorted (asc m) (asc_sorted m)
  have hi := wsum_add_sum_le 1 (asc m)
  rw [asc_length, asc_sum] at lo hi
  have lo' : ((holders m : ℚ) + 1) * m.sum ≤ 2 * wsum 1 (asc m) := by exact_mod_cast lo
  have hi' : (wsum 1 (asc m) : ℚ) + m.sum ≤ (1 + holders m) * m.sum := by exact_mod_cast hi
  unfold gini
  simp only [asc_length, asc_sum]
  rw [if_neg hn]
  constructor
  · rw [sub_nonneg, div_le_div_iff₀ hnq (by positivity)]
    nlinarith
  · have e : (1 : ℚ) - 1 / holders m = 2 - (holders m + 1) / holders m := by
      field_simp; ring
    rw [e]
    have : 2 * (wsum 1 (asc m) : ℚ) / (holders m * m.sum) ≤ 2 := by
      rw [div_le_iff₀ (by positivity)]
      nlinarith
    linarith

/-! ## Merge of two holders -/

/-- Merging two holders with `a` and `b` units raises HHI by `2ab / T²`. -/
theorem hhi_merge (a b : ℕ) (s : Multiset ℕ) :
    hhi ((a + b) ::ₘ s) = hhi (a ::ₘ b ::ₘ s) + 2 * a * b / ((a ::ₘ b ::ₘ s).sum : ℚ) ^ 2 := by
  simp only [hhi, sumSq, Multiset.map_cons, Multiset.sum_cons]
  rw [← add_div]
  congr 1
  · push_cast; ring
  · push_cast; ring

theorem hhi_merge_ge (a b : ℕ) (s : Multiset ℕ) : hhi (a ::ₘ b ::ₘ s) ≤ hhi ((a + b) ::ₘ s) := by
  rw [hhi_merge]
  have : (0 : ℚ) ≤ 2 * a * b / ((a ::ₘ b ::ₘ s).sum : ℚ) ^ 2 := by positivity
  linarith

/-- A split of one holder into two is the reverse of a merge: HHI does not rise. -/
theorem hhi_split_le (a b : ℕ) (s : Multiset ℕ) : hhi (a ::ₘ b ::ₘ s) ≤ hhi ((a + b) ::ₘ s) :=
  hhi_merge_ge a b s

theorem effective_merge_le (a b : ℕ) (s : Multiset ℕ) (h : (a ::ₘ b ::ₘ s).sum ≠ 0) :
    effective ((a + b) ::ₘ s) ≤ effective (a ::ₘ b ::ₘ s) := by
  unfold effective
  exact inv_anti₀ (hhi_pos _ h) (hhi_merge_ge a b s)

/-! ## Order of holders -/

section Order

variable {l l' : List (String × ℕ)} (h : l.Perm l')
include h

theorem hhi_perm : hhi (vals l) = hhi (vals l') := by rw [vals_perm h]
theorem effective_perm : effective (vals l) = effective (vals l') := by rw [vals_perm h]
theorem elephant_perm (share : ℚ) : elephant share (vals l) = elephant share (vals l') := by
  rw [vals_perm h]
theorem pony_perm : pony (vals l) = pony (vals l') := by rw [vals_perm h]
theorem gini_perm : gini (vals l) = gini (vals l') := by rw [vals_perm h]
theorem cr_perm (j : ℕ) : cr j (vals l) = cr j (vals l') := by rw [vals_perm h]
theorem holders_perm : holders (vals l) = holders (vals l') := by rw [vals_perm h]
theorem major_perm (share : ℚ) (strict : Bool) (total : ℕ) :
    major share strict total (vals l) = major share strict total (vals l') := by rw [vals_perm h]
theorem minor_perm (share : ℚ) (strict : Bool) (total : ℕ) :
    minor share strict total (vals l) = minor share strict total (vals l') := by rw [vals_perm h]

end Order

end Kota
