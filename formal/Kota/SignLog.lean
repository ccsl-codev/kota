import Mathlib

/-!
# The exact sign of a rational minus multiples of logarithms

`signMinusLogs r ts` is the sign (1, -1 or 0) of r - Σ c ln x over `ts = [(c, x)]`, for a
rational r, integers c and natural numbers x. `Real.log 0 = 0`, so a term with x = 0 counts
as 0. The oracle decides the DOA limits with this procedure (`Kota.DoaDecide`).
`signMinusLogs_eq` proves that the result is the sign of the real value, for every input.

Method:

* Bounds of ln n for a natural number n ≥ 2: n = 2^e / (1 - y) with e = `Nat.log2 n` and
  0 ≤ y < 1/2, so ln n = e (-ln (1 - 1/2)) + (-ln (1 - y)). The series
  -ln (1 - y) = Σ y^(i+1)/(i+1) has a rest of at most y^(p+1)/(1 - y) after p terms
  (`Real.abs_log_sub_add_sum_range_le`).
* Bounds of the value from the bounds of each ln x. When the bounds have one sign, that is
  the sign.
* When r = 0, an exact test of Σ c ln x = 0 on natural numbers: the product of x^c over the
  terms with c > 0 equals the product of x^(-c) over the terms with c < 0.
* Else the procedure tries again with 2p + 1 terms. It starts with 16 terms.

The loop stops for every input (`step_eventually`). For a value other than 0 the bounds close
in on the value. A value 0 needs r = 0, because e^r is not a rational number for a rational
r ≠ 0 (Lindemann, `transcendental_exp`); then the exact test holds.
-/

namespace Kota.SignLog

/-- (Σ_{i<p} y^(i+1)/(i+1), y^p), with one product per term. -/
def lserP (y : ℚ) : ℕ → ℚ × ℚ
  | 0 => (0, 1)
  | p + 1 =>
    let sw := lserP y p
    let w := sw.2 * y
    (sw.1 + w / (p + 1), w)

/-- Σ_{i<p} y^(i+1)/(i+1). -/
def lser (y : ℚ) (p : ℕ) : ℚ := (lserP y p).1

/-- The bound y^(p+1)/(1 - y) of the rest of `lser y p`. -/
def lerr (y : ℚ) (p : ℕ) : ℚ := y ^ (p + 1) / (1 - y)

/-- Lower and upper bounds of ln n after p terms of the series; (0, 0) for n ≤ 1. -/
def lnB (n p : ℕ) : ℚ × ℚ :=
  if n ≤ 1 then (0, 0) else
    let e : ℚ := (Nat.log2 n : ℚ)
    let y : ℚ := ((n - 2 ^ Nat.log2 n : ℕ) : ℚ) / n
    let s2 := lser (1 / 2) p
    let r2 := lerr (1 / 2) p
    let sy := lser y p
    let ry := lerr y p
    (e * (s2 - r2) + (sy - ry), e * (s2 + r2) + (sy + ry))

/-- Σ c ln x over the terms. -/
noncomputable def lsum (ts : List (ℤ × ℕ)) : ℝ := (ts.map (fun t => (t.1 : ℝ) * Real.log t.2)).sum

/-- The value r - Σ c ln x. -/
noncomputable def val (r : ℚ) (ts : List (ℤ × ℕ)) : ℝ := r - lsum ts

/-- The sign of a real number: 1, -1 or 0. -/
noncomputable def sgnR (v : ℝ) : ℤ := if 0 < v then 1 else if v < 0 then -1 else 0

/-- Lower and upper bounds of Σ c ln x after p terms of each series. -/
def sumB (p : ℕ) : List (ℤ × ℕ) → ℚ × ℚ
  | [] => (0, 0)
  | (c, x) :: t =>
    let b := lnB x p
    let s := sumB p t
    if 0 ≤ c then (c * b.1 + s.1, c * b.2 + s.2) else (c * b.2 + s.1, c * b.1 + s.2)

/-- The product of x^c over the terms with c > 0 and x > 0. -/
def posProd : List (ℤ × ℕ) → ℕ
  | [] => 1
  | (c, x) :: t => (if x = 0 then 1 else x ^ c.toNat) * posProd t

/-- The product of x^(-c) over the terms with c < 0 and x > 0. -/
def negProd : List (ℤ × ℕ) → ℕ
  | [] => 1
  | (c, x) :: t => (if x = 0 then 1 else x ^ (-c).toNat) * negProd t

/-- One try with p terms: the sign when the bounds or the exact test decide it, else none. -/
def step (r : ℚ) (ts : List (ℤ × ℕ)) (p : ℕ) : Option ℤ :=
  let b := sumB p ts
  if 0 < r - b.2 then some 1
  else if r - b.1 < 0 then some (-1)
  else if r = 0 ∧ posProd ts = negProd ts then some 0
  else none

/-! ## Bounds of ln n -/

theorem lserP_eq (y : ℚ) (p : ℕ) :
    lserP y p = (∑ i ∈ Finset.range p, y ^ (i + 1) / (i + 1), y ^ p) := by
  induction p with
  | zero => simp [lserP]
  | succ p ih =>
    rw [lserP, ih, Finset.sum_range_succ]
    simp only [Prod.mk.injEq]
    constructor <;> ring

theorem lser_cast (y : ℚ) (p : ℕ) :
    ((lser y p : ℚ) : ℝ) = ∑ i ∈ Finset.range p, (y : ℝ) ^ (i + 1) / (i + 1) := by
  rw [lser, lserP_eq]
  push_cast
  rfl

theorem neglog_bounds (y : ℚ) (h0 : 0 ≤ y) (h1 : y < 1) (p : ℕ) :
    ((lser y p : ℝ) - (lerr y p : ℝ)) ≤ -Real.log (1 - y) ∧
      -Real.log (1 - y) ≤ ((lser y p : ℝ) + (lerr y p : ℝ)) := by
  have h0' : (0 : ℝ) ≤ y := by exact_mod_cast h0
  have h1' : (y : ℝ) < 1 := by exact_mod_cast h1
  have habs : |(y : ℝ)| < 1 := by rw [abs_of_nonneg h0']; exact h1'
  have hb := Real.abs_log_sub_add_sum_range_le habs p
  rw [abs_of_nonneg h0', abs_le] at hb
  have e : ((lerr y p : ℚ) : ℝ) = (y : ℝ) ^ (p + 1) / (1 - y) := by
    unfold lerr; push_cast; ring
  rw [lser_cast, e]
  constructor <;> linarith [hb.1, hb.2]

theorem lnB_spec (n p : ℕ) : ((lnB n p).1 : ℝ) ≤ Real.log n ∧ Real.log n ≤ (lnB n p).2 := by
  unfold lnB
  split_ifs with hn
  · interval_cases n <;> simp
  · push Not at hn
    simp only
    have hn0 : n ≠ 0 := by omega
    have h1 : 2 ^ Nat.log2 n ≤ n := Nat.log2_self_le hn0
    have hnR : (0 : ℝ) < n := by exact_mod_cast (show 0 < n by omega)
    have hnQ : (0 : ℚ) < n := by exact_mod_cast (show 0 < n by omega)
    set e := Nat.log2 n with he
    have hy0 : (0 : ℚ) ≤ ((n - 2 ^ e : ℕ) : ℚ) / n := by positivity
    have hy1 : ((n - 2 ^ e : ℕ) : ℚ) / n < 1 := by
      rw [div_lt_one hnQ]
      have : 0 < 2 ^ e := Nat.pow_pos (by norm_num)
      exact_mod_cast (show n - 2 ^ e < n by omega)
    have hy : ((((n - 2 ^ e : ℕ) : ℚ) / n : ℚ) : ℝ) = 1 - (2 : ℝ) ^ e / n := by
      push_cast [Nat.cast_sub h1]; field_simp
    have hlog : Real.log n = (e : ℝ) * (-Real.log (1 - ((1 / 2 : ℚ) : ℝ))) +
        (-Real.log (1 - ((((n - 2 ^ e : ℕ) : ℚ) / n : ℚ) : ℝ))) := by
      rw [hy]
      have h2 : (1 : ℝ) - (1 - 2 ^ e / n) = 2 ^ e / n := by ring
      have h3 : (1 : ℝ) - ((1 / 2 : ℚ) : ℝ) = 2⁻¹ := by push_cast; norm_num
      rw [h2, h3, Real.log_div (by positivity) hnR.ne', Real.log_pow, Real.log_inv]
      ring
    obtain ⟨a1, a2⟩ := neglog_bounds (1 / 2) (by norm_num) (by norm_num) p
    obtain ⟨b1, b2⟩ := neglog_bounds _ hy0 hy1 p
    have he0 : (0 : ℝ) ≤ e := Nat.cast_nonneg _
    rw [hlog]
    push_cast
    push_cast at a1 a2 b1 b2
    constructor
    · nlinarith [mul_le_mul_of_nonneg_left a1 he0]
    · nlinarith [mul_le_mul_of_nonneg_left a2 he0]

theorem lnB_width (n p : ℕ) : (lnB n p).2 - (lnB n p).1 ≤ (2 * n + 2) * (1 / 2) ^ p := by
  unfold lnB
  split_ifs with hn
  · simp only [sub_self]; positivity
  · push Not at hn
    simp only
    have hn0 : n ≠ 0 := by omega
    have h1 : 2 ^ Nat.log2 n ≤ n := Nat.log2_self_le hn0
    have h2 : n < 2 ^ (Nat.log2 n + 1) := Nat.lt_log2_self
    have hnQ : (0 : ℚ) < n := by exact_mod_cast (show 0 < n by omega)
    set e := Nat.log2 n with he
    have hen : e ≤ n := le_trans (Nat.lt_two_pow_self).le h1
    set y : ℚ := ((n - 2 ^ e : ℕ) : ℚ) / n with hyd
    have hy0 : 0 ≤ y := by positivity
    have hy2 : y ≤ 1 / 2 := by
      rw [hyd, div_le_iff₀ hnQ, Nat.cast_sub h1]
      have : (n : ℚ) < 2 ^ (e + 1) := by exact_mod_cast h2
      push_cast
      rw [pow_succ] at this
      linarith
    have hr2 : lerr (1 / 2) p = (1 / 2) ^ p := by
      unfold lerr; rw [pow_succ]; field_simp; ring
    have hry : lerr y p ≤ (1 / 2) ^ p := by
      unfold lerr
      have hpow : y ^ (p + 1) ≤ (1 / 2) ^ (p + 1) := pow_le_pow_left₀ hy0 hy2 _
      rw [div_le_iff₀ (by linarith)]
      calc y ^ (p + 1) ≤ (1 / 2) ^ (p + 1) := hpow
        _ = (1 / 2) ^ p * (1 / 2) := by rw [pow_succ]
        _ ≤ (1 / 2) ^ p * (1 - y) := by
          apply mul_le_mul_of_nonneg_left (by linarith) (by positivity)
    have heQ : (e : ℚ) ≤ n := by exact_mod_cast hen
    have he0 : (0 : ℚ) ≤ e := Nat.cast_nonneg _
    have hp0 : (0 : ℚ) ≤ (1 / 2) ^ p := by positivity
    rw [hr2]
    nlinarith [mul_le_mul_of_nonneg_right heQ hp0]

/-! ## Bounds of the sum -/

theorem lsum_nil : lsum [] = 0 := by simp [lsum]

theorem lsum_cons (c : ℤ) (x : ℕ) (t : List (ℤ × ℕ)) :
    lsum ((c, x) :: t) = (c : ℝ) * Real.log x + lsum t := by simp [lsum]

theorem sumB_spec (p : ℕ) :
    ∀ ts : List (ℤ × ℕ), ((sumB p ts).1 : ℝ) ≤ lsum ts ∧ lsum ts ≤ (sumB p ts).2
  | [] => by simp [sumB, lsum_nil]
  | (c, x) :: t => by
    obtain ⟨h1, h2⟩ := sumB_spec p t
    obtain ⟨l1, l2⟩ := lnB_spec x p
    rw [lsum_cons]
    simp only [sumB]
    split_ifs with hc
    · have hc' : (0 : ℝ) ≤ c := by exact_mod_cast hc
      push_cast
      constructor
      · nlinarith [mul_le_mul_of_nonneg_left l1 hc']
      · nlinarith [mul_le_mul_of_nonneg_left l2 hc']
    · have hc' : (c : ℝ) ≤ 0 := by exact_mod_cast (le_of_lt (not_le.mp hc))
      push_cast
      constructor
      · nlinarith [mul_le_mul_of_nonpos_left l2 hc']
      · nlinarith [mul_le_mul_of_nonpos_left l1 hc']

/-- A bound of the width of `sumB`: Σ |c| (2x + 2), times (1/2)^p. -/
def wK : List (ℤ × ℕ) → ℚ
  | [] => 0
  | (c, x) :: t => |(c : ℚ)| * (2 * x + 2) + wK t

theorem wK_nonneg : ∀ ts : List (ℤ × ℕ), 0 ≤ wK ts
  | [] => le_refl _
  | (c, x) :: t => by
    have := wK_nonneg t
    simp only [wK]
    positivity

theorem sumB_width (p : ℕ) :
    ∀ ts : List (ℤ × ℕ), (sumB p ts).2 - (sumB p ts).1 ≤ wK ts * (1 / 2) ^ p
  | [] => by simp [sumB, wK]
  | (c, x) :: t => by
    have ih := sumB_width p t
    have hw := lnB_width x p
    have hc0 : (0 : ℚ) ≤ |(c : ℚ)| := abs_nonneg _
    have hm := mul_le_mul_of_nonneg_left hw hc0
    simp only [sumB, wK]
    split_ifs with hc
    · have : |(c : ℚ)| = c := abs_of_nonneg (by exact_mod_cast hc)
      rw [this] at hm ⊢
      dsimp only
      nlinarith
    · have : |(c : ℚ)| = -c := abs_of_neg (by exact_mod_cast (not_le.mp hc))
      rw [this] at hm ⊢
      dsimp only
      nlinarith

/-! ## The exact test of Σ c ln x = 0 -/

theorem posProd_pos : ∀ ts : List (ℤ × ℕ), 0 < posProd ts
  | [] => by simp [posProd]
  | (c, x) :: t => by
    have := posProd_pos t
    simp only [posProd]
    split_ifs with hx
    · simpa using this
    · exact Nat.mul_pos (Nat.pow_pos (Nat.pos_of_ne_zero hx)) this

theorem negProd_pos : ∀ ts : List (ℤ × ℕ), 0 < negProd ts
  | [] => by simp [negProd]
  | (c, x) :: t => by
    have := negProd_pos t
    simp only [negProd]
    split_ifs with hx
    · simpa using this
    · exact Nat.mul_pos (Nat.pow_pos (Nat.pos_of_ne_zero hx)) this

theorem lsum_eq_log :
    ∀ ts : List (ℤ × ℕ), lsum ts = Real.log (posProd ts) - Real.log (negProd ts)
  | [] => by simp [lsum_nil, posProd, negProd]
  | (c, x) :: t => by
    have ih := lsum_eq_log t
    have hp : (0 : ℝ) < posProd t := by exact_mod_cast posProd_pos t
    have hn : (0 : ℝ) < negProd t := by exact_mod_cast negProd_pos t
    rw [lsum_cons, ih]
    simp only [posProd, negProd]
    split_ifs with hx
    · subst hx; simp
    · have hxR : (0 : ℝ) < x := by exact_mod_cast Nat.pos_of_ne_zero hx
      have hc : (c : ℝ) = ((c.toNat : ℕ) : ℝ) - (((-c).toNat : ℕ) : ℝ) := by
        have := Int.toNat_sub_toNat_neg c
        have h' : ((c.toNat : ℤ) : ℝ) - (((-c).toNat : ℤ) : ℝ) = (c : ℝ) := by exact_mod_cast this
        rw [← h']; push_cast; ring
      push_cast
      rw [Real.log_mul (by positivity) hp.ne', Real.log_mul (by positivity) hn.ne',
        Real.log_pow, Real.log_pow, hc]
      ring

theorem lsum_eq_zero_iff (ts : List (ℤ × ℕ)) : lsum ts = 0 ↔ posProd ts = negProd ts := by
  have hp : (0 : ℝ) < posProd ts := by exact_mod_cast posProd_pos ts
  have hn : (0 : ℝ) < negProd ts := by exact_mod_cast negProd_pos ts
  rw [lsum_eq_log, sub_eq_zero]
  constructor
  · intro h
    have := Real.log_injOn_pos (Set.mem_Ioi.mpr hp) (Set.mem_Ioi.mpr hn) h
    exact_mod_cast this
  · intro h; rw [h]

/-- A rational number is algebraic over ℤ in ℂ. -/
theorem ratCast_isAlgebraic (q : ℚ) : IsAlgebraic ℤ (q : ℂ) := by
  have : Algebra.IsAlgebraic ℤ ℚ := IsLocalization.isAlgebraic ℚ (nonZeroDivisors ℤ)
  exact (isAlgebraic_ratCast ℚ q).restrictScalars ℤ

/-- A value 0 needs r = 0: e^r is not a rational number for a rational r ≠ 0 (Lindemann). -/
theorem r_eq_zero_of_val_eq_zero {r : ℚ} {ts : List (ℤ × ℕ)} (h : val r ts = 0) : r = 0 := by
  by_contra hr
  have hp : (0 : ℝ) < posProd ts := by exact_mod_cast posProd_pos ts
  have hn : (0 : ℝ) < negProd ts := by exact_mod_cast negProd_pos ts
  have hl : (r : ℝ) = Real.log ((posProd ts : ℝ) / negProd ts) := by
    rw [Real.log_div hp.ne' hn.ne', ← lsum_eq_log]
    unfold val at h; linarith
  have hexp : Real.exp r = (((posProd ts : ℚ) / negProd ts : ℚ) : ℝ) := by
    rw [hl, Real.exp_log (by positivity)]; push_cast; rfl
  have ht := Complex.transcendental_exp (a := ((r : ℝ) : ℂ)) (by exact_mod_cast hr)
    (by rw [Complex.ofReal_ratCast]; exact ratCast_isAlgebraic r)
  apply ht
  rw [← Complex.ofReal_exp, hexp, Complex.ofReal_ratCast]
  exact ratCast_isAlgebraic _

/-! ## Soundness and termination of one try -/

theorem step_sound {r : ℚ} {ts : List (ℤ × ℕ)} {p : ℕ} {s : ℤ} (h : step r ts p = some s) :
    s = sgnR (val r ts) := by
  obtain ⟨l1, l2⟩ := sumB_spec p ts
  unfold step at h
  simp only at h
  unfold sgnR val
  split_ifs at h with h1 h2 h3
  · cases h
    have : (0 : ℝ) < r - (sumB p ts).2 := by exact_mod_cast h1
    have hv : (0 : ℝ) < r - lsum ts := by linarith
    simp [hv]
  · cases h
    have : (r : ℝ) - (sumB p ts).1 < 0 := by exact_mod_cast h2
    have hv : (r : ℝ) - lsum ts < 0 := by linarith
    simp [hv, not_lt.mpr hv.le]
  · cases h
    have hz : lsum ts = 0 := (lsum_eq_zero_iff ts).mpr h3.2
    simp [hz, h3.1]

theorem step_eventually (r : ℚ) (ts : List (ℤ × ℕ)) : ∃ N, ∀ p ≥ N, (step r ts p).isSome := by
  by_cases hv : val r ts = 0
  · have hr := r_eq_zero_of_val_eq_zero hv
    have hl : lsum ts = 0 := by unfold val at hv; rw [hr] at hv; simp at hv; linarith
    have hpn := (lsum_eq_zero_iff ts).mp hl
    refine ⟨0, fun p _ => ?_⟩
    unfold step
    simp only
    split_ifs <;> simp_all
  · have hd : 0 < |val r ts| := abs_pos.mpr hv
    have hK := wK_nonneg ts
    have hK1 : (0 : ℝ) < (wK ts : ℝ) + 1 := by
      have : (0 : ℝ) ≤ wK ts := by exact_mod_cast hK
      linarith
    obtain ⟨N, hN⟩ := exists_pow_lt_of_lt_one (div_pos hd hK1) (show (1 / 2 : ℝ) < 1 by norm_num)
    refine ⟨N, fun p hp => ?_⟩
    obtain ⟨l1, l2⟩ := sumB_spec p ts
    have hw : (((sumB p ts).2 - (sumB p ts).1 : ℚ) : ℝ) ≤ ((wK ts * (1 / 2) ^ p : ℚ) : ℝ) := by
      exact_mod_cast sumB_width p ts
    push_cast at hw
    have hpow : (1 / 2 : ℝ) ^ p ≤ (1 / 2) ^ N := pow_le_pow_of_le_one (by norm_num) (by norm_num) hp
    have hKR : (0 : ℝ) ≤ wK ts := by exact_mod_cast hK
    have hwid : ((sumB p ts).2 : ℝ) - (sumB p ts).1 < |val r ts| := by
      have e1 : (wK ts : ℝ) * (1 / 2) ^ p ≤ ((wK ts : ℝ) + 1) * (1 / 2) ^ N := by
        have : (0 : ℝ) ≤ (1 / 2) ^ p := by positivity
        nlinarith
      have e2 : ((wK ts : ℝ) + 1) * (1 / 2) ^ N < |val r ts| := by
        rw [lt_div_iff₀ hK1] at hN; linarith
      linarith
    unfold step
    simp only
    split_ifs with h1 h2 h3
    · rfl
    · rfl
    · rfl
    · exfalso
      have a1 : ¬ (0 : ℝ) < r - (sumB p ts).2 := by exact_mod_cast h1
      have a2 : ¬ (r : ℝ) - (sumB p ts).1 < 0 := by exact_mod_cast h2
      unfold val at hwid
      rcases abs_cases ((r : ℝ) - lsum ts) with ⟨ha, _⟩ | ⟨ha, _⟩ <;> rw [ha] at hwid <;>
        push Not at a1 a2 <;> linarith

/-! ## The procedure -/

/-- Tries p, 2p + 1, 4p + 3, ... terms until one try decides the sign. -/
def signFrom (r : ℚ) (ts : List (ℤ × ℕ)) (h : ∃ N, ∀ p ≥ N, (step r ts p).isSome) (p : ℕ) : ℤ :=
  match hs : step r ts p with
  | some s => s
  | none => signFrom r ts h (2 * p + 1)
termination_by Classical.choose h - p
decreasing_by
  have hN := Classical.choose_spec h
  have : p < Classical.choose h := by
    by_contra hc
    have := hN p (not_lt.mp hc)
    rw [hs] at this
    simp at this
  omega

/-- The exact sign of r - Σ c ln x (1, -1 or 0). -/
def signMinusLogs (r : ℚ) (ts : List (ℤ × ℕ)) : ℤ := signFrom r ts (step_eventually r ts) 16

theorem signFrom_eq (r : ℚ) (ts : List (ℤ × ℕ)) (h : ∃ N, ∀ p ≥ N, (step r ts p).isSome) :
    ∀ p, signFrom r ts h p = sgnR (val r ts) := by
  intro p
  induction hk : Classical.choose h - p using Nat.strong_induction_on generalizing p with
  | _ k ih =>
    rw [signFrom]
    split
    · next s hs => exact step_sound hs
    · next hs =>
      have hN := Classical.choose_spec h
      have : p < Classical.choose h := by
        by_contra hc
        have := hN p (not_lt.mp hc)
        rw [hs] at this
        simp at this
      exact ih (Classical.choose h - (2 * p + 1)) (by omega) (2 * p + 1) rfl

/-- `signMinusLogs` is the sign of the real value r - Σ c ln x, for every input. -/
theorem signMinusLogs_eq (r : ℚ) (ts : List (ℤ × ℕ)) :
    signMinusLogs r ts = sgnR (val r ts) :=
  signFrom_eq r ts _ 16

theorem sgnR_pos_iff (v : ℝ) : 0 < sgnR v ↔ 0 < v := by
  unfold sgnR; split_ifs with h1 h2 <;> simp [h1]

theorem sgnR_nonneg_iff (v : ℝ) : 0 ≤ sgnR v ↔ 0 ≤ v := by
  unfold sgnR; split_ifs with h1 h2 <;> simp <;> linarith

theorem sgnR_nonpos_iff (v : ℝ) : sgnR v ≤ 0 ↔ v ≤ 0 := by
  unfold sgnR; split_ifs with h1 h2 <;> simp <;> linarith

end Kota.SignLog
