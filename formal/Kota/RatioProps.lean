import Mathlib
import Kota.Ratio

/-! # log2 ratio and the properties of the ratios -/

namespace Kota

/-- log2(person-TF / firm-TF); none when the ratio is none or 0
(`kota.metrics.core.log2_ratio`). Defined on the reals: it cannot be exact in ℚ. -/
noncomputable def log2Ratio (p f : ℕ) : Option ℝ :=
  match tfRatio p f with
  | none => none
  | some r => if r = 0 then none else some (Real.logb 2 (r : ℝ))

theorem tfRatio_scale {k : ℕ} (hk : 0 < k) (p f : ℕ) : tfRatio (k * p) (k * f) = tfRatio p f := by
  have hkq : (k : ℚ) ≠ 0 := by positivity
  have hk0 : k ≠ 0 := Nat.pos_iff_ne_zero.mp hk
  unfold tfRatio
  by_cases h : f = 0
  · simp [h]
  · simp only [Nat.mul_eq_zero, hk0, h, or_self, ite_false, Nat.cast_mul]
    rw [mul_div_mul_left _ _ hkq]

theorem log2Ratio_scale {k : ℕ} (hk : 0 < k) (p f : ℕ) :
    log2Ratio (k * p) (k * f) = log2Ratio p f := by
  simp only [log2Ratio, tfRatio_scale hk]

theorem tfRatio_zero_firm (p : ℕ) : tfRatio p 0 = none := by simp [tfRatio]

theorem log2Ratio_zero_person (f : ℕ) : log2Ratio 0 f = none := by
  unfold log2Ratio tfRatio
  split_ifs <;> simp

/-- Reversed subsystem: firm-TF above person-TF gives a ratio below 1 and a negative log2. -/
theorem reversed_iff {p f : ℕ} (hp : 0 < p) (hf : 0 < f) (r : ℝ) (h : log2Ratio p f = some r) :
    (r < 0 ↔ p < f) := by
  have hf0 : f ≠ 0 := Nat.pos_iff_ne_zero.mp hf
  have hpq : (0 : ℚ) < p := by exact_mod_cast hp
  have hfq : (0 : ℚ) < f := by exact_mod_cast hf
  have hr0 : ((p : ℚ) / f) ≠ 0 := by positivity
  simp only [log2Ratio, tfRatio, hf0, ite_false, hr0] at h
  simp only [Option.some.injEq] at h
  subst h
  have hpos : (0 : ℝ) < (((p : ℚ) / f : ℚ) : ℝ) := by exact_mod_cast div_pos hpq hfq
  rw [Real.logb_neg_iff (by norm_num) hpos]
  have : (((p : ℚ) / f : ℚ) : ℝ) < 1 ↔ (p : ℚ) / f < 1 := by exact_mod_cast Iff.rfl
  rw [this, div_lt_one hfq]
  exact_mod_cast Iff.rfl

theorem tfRatio_pos (p f : ℕ) (r : ℚ) (h : tfRatio p f = some r) : 0 ≤ r := by
  unfold tfRatio at h
  split_ifs at h
  simp only [Option.some.injEq] at h
  subst h; positivity

theorem survival_scale {k : ℕ} (hk : 0 < k) (s c : ℕ) :
    survival (k * s) (k * c) = survival s c := by
  have hkq : (k : ℚ) ≠ 0 := by positivity
  have hk0 : k ≠ 0 := Nat.pos_iff_ne_zero.mp hk
  unfold survival
  by_cases h : c = 0
  · simp [h]
  · simp only [Nat.mul_eq_zero, hk0, h, or_self, ite_false, Nat.cast_mul]
    rw [mul_div_mul_left _ _ hkq]

theorem survival_bounds (s c : ℕ) (hsc : s ≤ c) (r : ℚ) (h : survival s c = some r) :
    0 ≤ r ∧ r ≤ 1 := by
  unfold survival at h
  split_ifs at h with hc
  simp only [Option.some.injEq] at h
  subst h
  have hcq : (0 : ℚ) < c := by exact_mod_cast Nat.pos_of_ne_zero hc
  refine ⟨by positivity, ?_⟩
  rw [div_le_one hcq]
  exact_mod_cast hsc

theorem survival_none_iff (s c : ℕ) : survival s c = none ↔ c = 0 := by
  unfold survival; split_ifs with h <;> simp [h]

end Kota
