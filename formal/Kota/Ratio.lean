import Mathlib.Algebra.Order.Ring.Rat

/-!
# TF ratio and survival ratio
-/

namespace Kota

/-- person-TF / firm-TF; none when firm-TF is 0 (`kota.metrics.core.tf_ratio`). -/
def tfRatio (p f : ℕ) : Option ℚ := if f = 0 then none else some ((p : ℚ) / f)

/-- Survival ratio of one holder: surviving units over contributed units; none when the holder
contributed no unit. KOTA has no survival ratio yet. -/
def survival (surviving contributed : ℕ) : Option ℚ :=
  if contributed = 0 then none else some ((surviving : ℚ) / contributed)

end Kota
