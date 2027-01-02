import Kota.RatioProps

/-!
# Deprecated aliases

`kota.metrics.core.fold_ratio` is `tf_ratio` and `kota.metrics.core.gdi` is `log2_ratio`.
The aliases have the properties of the measures they alias.
-/

namespace Kota

/-- `fold_ratio`: the TF ratio. -/
def foldRatio (p f : ℕ) : Option ℚ := tfRatio p f

/-- `gdi`: the log2 ratio. -/
noncomputable def gdi (p f : ℕ) : Option ℝ := log2Ratio p f

theorem foldRatio_eq (p f : ℕ) : foldRatio p f = tfRatio p f := rfl

theorem gdi_eq (p f : ℕ) : gdi p f = log2Ratio p f := rfl

theorem foldRatio_scale {k : ℕ} (hk : 0 < k) (p f : ℕ) :
    foldRatio (k * p) (k * f) = foldRatio p f := tfRatio_scale hk p f

theorem gdi_scale {k : ℕ} (hk : 0 < k) (p f : ℕ) : gdi (k * p) (k * f) = gdi p f :=
  log2Ratio_scale hk p f

theorem foldRatio_zero_firm (p : ℕ) : foldRatio p 0 = none := tfRatio_zero_firm p

theorem gdi_zero_firm (p : ℕ) : gdi p 0 = none := by
  simp [gdi, log2Ratio, tfRatio_zero_firm]

theorem gdi_zero_person (f : ℕ) : gdi 0 f = none := log2Ratio_zero_person f

theorem foldRatio_nonneg (p f : ℕ) (r : ℚ) (h : foldRatio p f = some r) : 0 ≤ r :=
  tfRatio_pos p f r h

theorem gdi_reversed_iff {p f : ℕ} (hp : 0 < p) (hf : 0 < f) (r : ℝ) (h : gdi p f = some r) :
    (r < 0 ↔ p < f) := reversed_iff hp hf r h

end Kota
