import Mathlib
import Kota.ShareProps

/-!
# Merge and split of holders for the prefix measures

`topSum k m` is the sum of the `k` largest units. A merge of two holders does not lower it, and
it is at most `topSum (k + 1)` of the table before the merge. From this: the Elephant Factor and
the number of major owners do not rise on a merge and fall by at most one; CRk does not fall.
A split is the reverse of a merge.
-/

namespace Kota

open Multiset

/-- Sum of the `k` largest units. -/
def topSum (k : ℕ) (m : Multiset ℕ) : ℕ := ((desc m).take k).sum

/-- The prefix of a list in descending order has the largest sum of all sub-multisets of at most
`k` elements. -/
theorem sum_le_take_of_sorted :
    ∀ (l : List ℕ), l.Pairwise (· ≥ ·) → ∀ (k : ℕ) (t : Multiset ℕ), t ≤ (l : Multiset ℕ) →
      Multiset.card t ≤ k → t.sum ≤ (l.take k).sum := by
  intro l hl
  induction l with
  | nil =>
    intro k t ht _
    rw [Multiset.coe_nil, Multiset.le_zero] at ht
    simp [ht]
  | cons x l ih =>
    rw [List.pairwise_cons] at hl
    intro k t ht hk
    cases k with
    | zero =>
      rw [Nat.le_zero, Multiset.card_eq_zero] at hk
      simp [hk]
    | succ k =>
      rw [← Multiset.cons_coe] at ht
      simp only [List.take_succ_cons, List.sum_cons]
      by_cases hx : x ∈ t
      · have h1 : t.erase x ≤ (l : Multiset ℕ) := by
          have := Multiset.erase_le_erase x ht
          rwa [Multiset.erase_cons_head] at this
        have h2 : Multiset.card (t.erase x) ≤ k := by
          rw [Multiset.card_erase_of_mem hx, Nat.pred_eq_sub_one]; omega
        have := ih hl.2 k _ h1 h2
        have hs := Multiset.sum_erase hx
        omega
      · rw [Multiset.le_cons_of_notMem hx] at ht
        by_cases ht0 : t = 0
        · simp [ht0]
        · obtain ⟨y, hy⟩ := Multiset.exists_mem_of_ne_zero ht0
          have hyl : y ∈ l := Multiset.mem_coe.mp (Multiset.mem_of_le ht hy)
          have hyx : y ≤ x := hl.1 y hyl
          have h1 : t.erase y ≤ (l : Multiset ℕ) := le_trans (Multiset.erase_le y t) ht
          have h2 : Multiset.card (t.erase y) ≤ k := by
            rw [Multiset.card_erase_of_mem hy, Nat.pred_eq_sub_one]; omega
          have := ih hl.2 k _ h1 h2
          have hs := Multiset.sum_erase hy
          omega

/-- Every sub-multiset of at most `k` units sums to at most `topSum k`. -/
theorem sum_le_topSum (k : ℕ) (m t : Multiset ℕ) (ht : t ≤ m) (hk : Multiset.card t ≤ k) :
    t.sum ≤ topSum k m := by
  have h1 : pos t ≤ ((desc m : List ℕ) : Multiset ℕ) := by
    rw [desc, Multiset.sort_eq]; exact Multiset.filter_le_filter _ ht
  have h2 : Multiset.card (pos t) ≤ k := le_trans (Multiset.card_le_card (Multiset.filter_le _ _)) hk
  have := sum_le_take_of_sorted (desc m) (desc_sorted m) k (pos t) h1 h2
  rwa [sum_pos] at this

/-- The `k` largest units, as a sub-multiset. -/
theorem topSum_attained (k : ℕ) (m : Multiset ℕ) :
    ∃ t ≤ m, Multiset.card t ≤ k ∧ t.sum = topSum k m := by
  refine ⟨((desc m).take k : Multiset ℕ), ?_, ?_, ?_⟩
  · have h1 : (((desc m).take k : List ℕ) : Multiset ℕ) ≤ ((desc m : List ℕ) : Multiset ℕ) :=
      Multiset.coe_le.mpr (List.take_sublist _ _).subperm
    rw [desc, Multiset.sort_eq] at h1
    exact le_trans h1 (Multiset.filter_le _ _)
  · simp
  · simp [topSum]

/-- A merge of two holders does not lower the sum of the `k` largest units. -/
theorem topSum_merge_ge (k a b : ℕ) (s : Multiset ℕ) :
    topSum k (a ::ₘ b ::ₘ s) ≤ topSum k ((a + b) ::ₘ s) := by
  obtain ⟨t, ht, hk, hs⟩ := topSum_attained k (a ::ₘ b ::ₘ s)
  rw [← hs]
  by_cases ha : a ∈ t
  · have h1 : t.erase a ≤ b ::ₘ s := by
      have := Multiset.erase_le_erase a ht; rwa [Multiset.erase_cons_head] at this
    have hsa := Multiset.sum_erase ha
    have hca := Multiset.card_erase_of_mem ha
    rw [Nat.pred_eq_sub_one] at hca
    have := Multiset.card_pos_iff_exists_mem.mpr ⟨_, ha⟩
    by_cases hb : b ∈ t.erase a
    · have h2 : (t.erase a).erase b ≤ s := by
        have := Multiset.erase_le_erase b h1; rwa [Multiset.erase_cons_head] at this
      have hsb := Multiset.sum_erase hb
      have hcb := Multiset.card_erase_of_mem hb
      rw [Nat.pred_eq_sub_one] at hcb
      have := Multiset.card_pos_iff_exists_mem.mpr ⟨_, hb⟩
      have := sum_le_topSum k ((a + b) ::ₘ s) ((a + b) ::ₘ (t.erase a).erase b)
        (Multiset.cons_le_cons _ h2) (by rw [Multiset.card_cons]; omega)
      rw [Multiset.sum_cons] at this
      omega
    · rw [Multiset.le_cons_of_notMem hb] at h1
      have := sum_le_topSum k ((a + b) ::ₘ s) ((a + b) ::ₘ t.erase a)
        (Multiset.cons_le_cons _ h1) (by rw [Multiset.card_cons]; omega)
      rw [Multiset.sum_cons] at this
      omega
  · rw [Multiset.le_cons_of_notMem ha] at ht
    by_cases hb : b ∈ t
    · have h1 : t.erase b ≤ s := by
        have := Multiset.erase_le_erase b ht; rwa [Multiset.erase_cons_head] at this
      have hsb := Multiset.sum_erase hb
      have hcb := Multiset.card_erase_of_mem hb
      rw [Nat.pred_eq_sub_one] at hcb
      have := Multiset.card_pos_iff_exists_mem.mpr ⟨_, hb⟩
      have := sum_le_topSum k ((a + b) ::ₘ s) ((a + b) ::ₘ t.erase b)
        (Multiset.cons_le_cons _ h1) (by rw [Multiset.card_cons]; omega)
      rw [Multiset.sum_cons] at this
      omega
    · rw [Multiset.le_cons_of_notMem hb] at ht
      exact sum_le_topSum k _ t (le_trans ht (Multiset.le_cons_self _ _)) hk

/-- After a merge, `k` holders hold at most what `k + 1` holders held before. -/
theorem topSum_merge_le_succ (k a b : ℕ) (s : Multiset ℕ) :
    topSum k ((a + b) ::ₘ s) ≤ topSum (k + 1) (a ::ₘ b ::ₘ s) := by
  obtain ⟨t, ht, hk, hs⟩ := topSum_attained k ((a + b) ::ₘ s)
  rw [← hs]
  by_cases hab : a + b ∈ t
  · have h1 : t.erase (a + b) ≤ s := by
      have := Multiset.erase_le_erase (a + b) ht; rwa [Multiset.erase_cons_head] at this
    have hsa := Multiset.sum_erase hab
    have hca := Multiset.card_erase_of_mem hab
    rw [Nat.pred_eq_sub_one] at hca
    have := Multiset.card_pos_iff_exists_mem.mpr ⟨_, hab⟩
    have := sum_le_topSum (k + 1) (a ::ₘ b ::ₘ s) (a ::ₘ b ::ₘ t.erase (a + b))
      (Multiset.cons_le_cons _ (Multiset.cons_le_cons _ h1))
      (by rw [Multiset.card_cons, Multiset.card_cons]; omega)
    rw [Multiset.sum_cons, Multiset.sum_cons] at this
    omega
  · rw [Multiset.le_cons_of_notMem hab] at ht
    exact sum_le_topSum _ _ t (le_trans ht (le_trans (Multiset.le_cons_self _ b)
      (Multiset.le_cons_self _ a))) (by omega)

theorem merge_sum (a b : ℕ) (s : Multiset ℕ) : ((a + b) ::ₘ s).sum = (a ::ₘ b ::ₘ s).sum := by
  simp [Nat.add_assoc]

/-! ## The prefix count of a monotone test -/

/-- The first prefix length is at most any length `j ≥ 1` whose prefix passes the test. -/
theorem firstPrefix_le_of (p : ℕ → Bool) (l : List ℕ) (hl : p l.sum = true) (j : ℕ) (hj : 0 < j)
    (hp : p (l.take j).sum = true) : firstPrefix p 0 l ≤ j := by
  by_contra h
  have := (firstPrefix_spec p 0 l (by simpa using hl)).2 j hj (by omega)
  simp at this
  rw [hp] at this
  exact Bool.false_ne_true this.symm

/-- The prefix count of a test that is monotone in the running sum does not rise when every
prefix sum does not fall. -/
theorem firstPrefix_mono (p : ℕ → Bool) (hmono : ∀ x y, x ≤ y → p x = true → p y = true)
    (l l' : List ℕ) (hne : l ≠ []) (hl : p l.sum = true) (hl' : p l'.sum = true)
    (hge : ∀ k, (l.take k).sum ≤ (l'.take k).sum) : firstPrefix p 0 l' ≤ firstPrefix p 0 l := by
  have hpos := firstPrefix_pos p 0 hne
  have hspec := (firstPrefix_spec p 0 l (by simpa using hl)).1
  simp only [Nat.zero_add] at hspec
  exact firstPrefix_le_of p l' hl' _ hpos (hmono _ _ (hge _) hspec)

theorem desc_ne_nil (m : Multiset ℕ) (h : m.sum ≠ 0) : desc m ≠ [] := by
  intro hd
  have := desc_sum m
  rw [hd] at this
  exact h (by simpa using this.symm)

/-! ## Merge results -/

section Merge

variable (a b : ℕ) (s : Multiset ℕ)

theorem desc_take_merge_ge (k : ℕ) :
    ((desc (a ::ₘ b ::ₘ s)).take k).sum ≤ ((desc ((a + b) ::ₘ s)).take k).sum :=
  topSum_merge_ge k a b s

/-- A merge of two holders does not raise the Elephant Factor (for `share ≤ 1`). -/
theorem elephant_merge_le (share : ℚ) (hs : share ≤ 1) :
    elephant share ((a + b) ::ₘ s) ≤ elephant share (a ::ₘ b ::ₘ s) := by
  unfold elephant
  rw [merge_sum]
  split_ifs with h
  · exact le_refl _
  · have hT : (0 : ℚ) ≤ ((a ::ₘ b ::ₘ s).sum : ℚ) := by positivity
    have reach : ∀ m : Multiset ℕ, m.sum = (a ::ₘ b ::ₘ s).sum →
        (fun c : ℕ => decide (share * ((a ::ₘ b ::ₘ s).sum : ℚ) ≤ c)) (desc m).sum = true := by
      intro m hm
      simp only [desc_sum, hm, decide_eq_true_eq]
      nlinarith
    refine firstPrefix_mono _ ?_ _ _ (desc_ne_nil _ h) ?_ ?_ ?_
    · intro x y hxy hx
      simp only [decide_eq_true_eq] at hx ⊢
      have : (x : ℚ) ≤ y := by exact_mod_cast hxy
      linarith
    · exact reach _ rfl
    · exact reach _ (merge_sum a b s)
    · exact desc_take_merge_ge a b s

/-- A merge of two holders lowers the Elephant Factor by at most one. -/
theorem elephant_le_merge_succ (share : ℚ) (hs : share ≤ 1) :
    elephant share (a ::ₘ b ::ₘ s) ≤ elephant share ((a + b) ::ₘ s) + 1 := by
  unfold elephant
  rw [merge_sum]
  split_ifs with h
  · omega
  · have hT : (0 : ℚ) ≤ ((a ::ₘ b ::ₘ s).sum : ℚ) := by positivity
    set p : ℕ → Bool := fun c : ℕ => decide (share * ((a ::ₘ b ::ₘ s).sum : ℚ) ≤ c) with hp
    have reach : ∀ m : Multiset ℕ, m.sum = (a ::ₘ b ::ₘ s).sum → p (desc m).sum = true := by
      intro m hm
      simp only [hp, desc_sum, hm, decide_eq_true_eq]
      nlinarith
    have hw := (firstPrefix_spec p 0 (desc ((a + b) ::ₘ s))
      (by simpa using reach _ (merge_sum a b s))).1
    simp only [Nat.zero_add] at hw
    apply firstPrefix_le_of p _ (reach _ rfl) _ (by omega)
    simp only [hp, decide_eq_true_eq] at hw ⊢
    have := topSum_merge_le_succ (firstPrefix p 0 (desc ((a + b) ::ₘ s))) a b s
    unfold topSum at this
    have : (((desc ((a + b) ::ₘ s)).take (firstPrefix p 0 (desc ((a + b) ::ₘ s)))).sum : ℚ) ≤
        (((desc (a ::ₘ b ::ₘ s)).take (firstPrefix p 0 (desc ((a + b) ::ₘ s)) + 1)).sum : ℚ) := by
      exact_mod_cast this
    linarith

/-- The Pony Factor is the Elephant Factor at 1/2. -/
theorem pony_merge_le : pony ((a + b) ::ₘ s) ≤ pony (a ::ₘ b ::ₘ s) :=
  elephant_merge_le a b s _ (by norm_num)

/-- A split of one holder into two does not lower the Elephant Factor. -/
theorem elephant_split_ge (share : ℚ) (hs : share ≤ 1) :
    elephant share ((a + b) ::ₘ s) ≤ elephant share (a ::ₘ b ::ₘ s) :=
  elephant_merge_le a b s share hs

/-- A merge of two holders does not lower CRk. -/
theorem cr_merge_ge (k : ℕ) (x y : ℚ) (hx : cr k (a ::ₘ b ::ₘ s) = some x)
    (hy : cr k ((a + b) ::ₘ s) = some y) : x ≤ y := by
  unfold cr at hx hy
  split_ifs at hx hy
  simp only [Option.some.injEq] at hx hy
  subst hx; subst hy
  rw [merge_sum]
  apply div_le_div_of_nonneg_right _ (by positivity)
  exact_mod_cast desc_take_merge_ge a b s k

/-- A split does not raise CRk. -/
theorem cr_split_le (k : ℕ) (x y : ℚ) (hx : cr k (a ::ₘ b ::ₘ s) = some x)
    (hy : cr k ((a + b) ::ₘ s) = some y) : x ≤ y := cr_merge_ge a b s k x y hx hy

/-- The test of major owners is monotone in the running sum. -/
theorem ownerTest_mono (share : ℚ) (strict : Bool) (total : ℕ) :
    ∀ x y, x ≤ y → ownerTest share strict total x = true → ownerTest share strict total y = true := by
  intro x y hxy hx
  have : (x : ℚ) ≤ y := by exact_mod_cast hxy
  cases strict <;> simp only [ownerTest, decide_eq_true_eq, Bool.false_eq_true, ite_false,
    ite_true] at hx ⊢ <;> linarith

/-- With `total` = all kept units and `share < 1`, the test passes on all units. -/
theorem ownerTest_all (share : ℚ) (hs : share < 1) (strict : Bool) (m : Multiset ℕ)
    (h : m.sum ≠ 0) : ownerTest share strict m.sum (desc m).sum = true := by
  have hT : (0 : ℚ) < m.sum := by exact_mod_cast Nat.pos_of_ne_zero h
  rw [desc_sum]
  cases strict <;> simp only [ownerTest, decide_eq_true_eq, Bool.false_eq_true, ite_false,
    ite_true] <;> nlinarith

/-- A merge of two holders does not raise the number of major owners (`total` = kept units). -/
theorem major_merge_le (share : ℚ) (hs : share < 1) (strict : Bool) :
    major share strict (a ::ₘ b ::ₘ s).sum ((a + b) ::ₘ s) ≤
      major share strict (a ::ₘ b ::ₘ s).sum (a ::ₘ b ::ₘ s) := by
  unfold major
  split_ifs with h
  · exact le_refl _
  · refine firstPrefix_mono _ (ownerTest_mono share strict _) _ _ (desc_ne_nil _ h) ?_ ?_ ?_
    · exact ownerTest_all share hs strict _ h
    · have := ownerTest_all share hs strict ((a + b) ::ₘ s) (by rwa [merge_sum])
      rwa [merge_sum] at this
    · exact desc_take_merge_ge a b s

/-- A merge of two holders lowers the number of major owners by at most one. -/
theorem major_le_merge_succ (share : ℚ) (hs : share < 1) (strict : Bool) :
    major share strict (a ::ₘ b ::ₘ s).sum (a ::ₘ b ::ₘ s) ≤
      major share strict (a ::ₘ b ::ₘ s).sum ((a + b) ::ₘ s) + 1 := by
  unfold major
  split_ifs with h
  · omega
  · set p := ownerTest share strict (a ::ₘ b ::ₘ s).sum with hp
    have hw' : p (desc ((a + b) ::ₘ s)).sum = true := by
      have := ownerTest_all share hs strict ((a + b) ::ₘ s) (by rwa [merge_sum])
      rwa [merge_sum] at this
    have hw := (firstPrefix_spec p 0 (desc ((a + b) ::ₘ s)) (by simpa using hw')).1
    simp only [Nat.zero_add] at hw
    apply firstPrefix_le_of p _ (ownerTest_all share hs strict _ h) _ (by omega)
    exact ownerTest_mono share strict _ _ _ (topSum_merge_le_succ _ a b s) hw

/-- A split of one holder into two does not lower the number of major owners. -/
theorem major_split_ge (share : ℚ) (hs : share < 1) (strict : Bool) :
    major share strict (a ::ₘ b ::ₘ s).sum ((a + b) ::ₘ s) ≤
      major share strict (a ::ₘ b ::ₘ s).sum (a ::ₘ b ::ₘ s) :=
  major_merge_le a b s share hs strict

end Merge

/-! ## Holder counts and the Gini coefficient -/

/-- A merge of two holders with units removes one kept holder. -/
theorem holders_merge (a b : ℕ) (ha : 0 < a) (hb : 0 < b) (s : Multiset ℕ) :
    holders ((a + b) ::ₘ s) + 1 = holders (a ::ₘ b ::ₘ s) := by
  simp [holders, pos, Multiset.filter_cons_of_pos, ha, hb, Nat.add_pos_left ha]

/-- A merge of two holders with units does not raise the number of minor owners. -/
theorem minor_merge_le (a b : ℕ) (ha : 0 < a) (hb : 0 < b) (s : Multiset ℕ) (share : ℚ)
    (hs : share < 1) (strict : Bool) :
    minor share strict (a ::ₘ b ::ₘ s).sum ((a + b) ::ₘ s) ≤
      minor share strict (a ::ₘ b ::ₘ s).sum (a ::ₘ b ::ₘ s) := by
  have h1 := major_le_merge_succ a b s share hs strict
  have h2 := holders_merge a b ha hb s
  have h3 := major_le_holders share strict (a ::ₘ b ::ₘ s).sum ((a + b) ::ₘ s)
  simp only [minor]
  omega

theorem asc_of (m : Multiset ℕ) (l : List ℕ) (h : pos m = ↑l) (hs : l.Pairwise (· ≤ ·)) :
    asc m = l := by
  rw [asc, h, Multiset.coe_sort]
  exact List.mergeSort_eq_self _ (by simpa using hs)

/-- The Gini coefficient has no merge direction. From {1, 1, 2} (Gini 1/6), the merge of the
two holders with 1 gives {2, 2} (Gini 0), and the merge of 1 and 2 gives {1, 3} (Gini 1/4). -/
theorem gini_no_merge_direction :
    gini {1, 1, 2} = 1 / 6 ∧ gini {1 + 1, 2} = 0 ∧ gini {1, 1 + 2} = 1 / 4 := by
  refine ⟨?_, ?_, ?_⟩
  · rw [gini, asc_of _ [1, 1, 2] (by simp [pos]; rfl) (by decide)]; norm_num [wsum]
  · rw [gini, asc_of _ [2, 2] (by simp [pos]; rfl) (by decide)]; norm_num [wsum]
  · rw [gini, asc_of _ [1, 3] (by simp [pos]; rfl) (by decide)]; norm_num [wsum]

end Kota
