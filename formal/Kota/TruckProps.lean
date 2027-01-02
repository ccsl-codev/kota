import Mathlib
import Kota.Truck

/-! # Properties of the Truck Factor

Order, scale, zero-unit holders, the stop rule and its greedy minimality, and merge. The main
step is `tfLoop_sim`: two runs of the loop give the same removals when their expert tables are
equivalent (`EqvE`), their tie keys compare in the same way, and the extra candidates of the
second run are no expert of any file.
-/

namespace Kota

theorem tfLoop_length (E : List (List String)) (n : ℕ) (share : ℚ) (tie : String → ℕ × String) :
    ∀ (fuel : ℕ) (c r : List String), (tfLoop E n share tie fuel c r).length ≤ r.length + fuel := by
  intro fuel
  induction fuel with
  | zero => intro c r; simp [tfLoop]
  | succ fuel ih =>
    intro c r
    simp only [tfLoop]
    split_ifs
    · omega
    · omega
    · split
      · omega
      · refine le_trans (ih _ _) ?_
        simp only [List.length_append, List.length_singleton]
        omega

/-- The Truck Factor is at most the number of candidates. -/
theorem truckFactor_le_candidates (cfg : TruckConfig) (ex : List String) (fh : FileHolders) :
    truckFactor cfg ex fh ≤ (candidates ex fh).length := by
  unfold truckFactor truckRemoved
  dsimp only
  split_ifs
  · simp
  · have := tfLoop_length (experts cfg ex fh) (experts cfg ex fh).length cfg.orphanShare
      (tieKey cfg ex fh) (candidates ex fh).length (candidates ex fh) []
    simpa using this

/-- No file with kept units gives a Truck Factor of 0. -/
theorem truckFactor_of_no_files (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (h : files cfg ex fh = 0) : truckFactor cfg ex fh = 0 := by
  unfold truckFactor truckRemoved
  unfold files at h
  simp [h]

/-- An empty file table gives a Truck Factor of 0. -/
theorem truckFactor_nil (cfg : TruckConfig) (ex : List String) : truckFactor cfg ex [] = 0 := by
  simp [truckFactor, truckRemoved, experts]

/-- Files with no kept unit (only excluded or zero-unit holders) are left out. -/
theorem fileExperts_none_of_zero (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (hc : List (String × ℕ)) (h : ((keptHc ex hc).map Prod.snd).sum = 0) :
    fileExperts cfg ex fh hc = none := by
  simp [fileExperts, h]

/-! ## Order of keys and `argmax` -/

/-- The key as a lexicographic value. -/
def kord (x : ℕ × ℕ × String) : Lex (ℕ × Lex (ℕ × String)) := toLex (x.1, toLex x.2)

theorem keyLt_iff (x y : ℕ × ℕ × String) : keyLt x y = true ↔ kord x < kord y := by
  obtain ⟨a1, b1, s1⟩ := x
  obtain ⟨a2, b2, s2⟩ := y
  simp [keyLt, kord, Prod.Lex.toLex_lt_toLex]

theorem kord_inj {x y : ℕ × ℕ × String} (h : kord x = kord y) : x = y := by
  obtain ⟨a1, b1, s1⟩ := x
  obtain ⟨a2, b2, s2⟩ := y
  simp only [kord, toLex_inj, Prod.mk.injEq] at h
  obtain ⟨h1, h2⟩ := h
  simp_all

theorem keyLt_false_iff (x y : ℕ × ℕ × String) : keyLt x y = false ↔ kord y ≤ kord x := by
  rw [← Bool.not_eq_true, keyLt_iff, not_lt]

theorem keyLt_of_fst_lt {x y : ℕ × ℕ × String} (h : x.1 < y.1) : keyLt x y = true := by
  obtain ⟨a1, b1, s1⟩ := x
  obtain ⟨a2, b2, s2⟩ := y
  simp only at h
  simp [keyLt, h]

theorem fst_le_of_kord_le {x y : ℕ × ℕ × String} (h : kord x ≤ kord y) : x.1 ≤ y.1 := by
  by_contra hc
  have := (keyLt_iff y x).mp (keyLt_of_fst_lt (by omega))
  exact absurd h (not_le.mpr this)

theorem argmax_eq_none (key : String → ℕ × ℕ × String) (l : List String) :
    argmax key l = none ↔ l = [] := by
  cases l with
  | nil => simp [argmax]
  | cons y t =>
    simp only [argmax, reduceCtorEq, iff_false]
    split
    · simp
    · split_ifs <;> simp

theorem argmax_spec (key : String → ℕ × ℕ × String) :
    ∀ (l : List String) (b : String), argmax key l = some b →
      b ∈ l ∧ ∀ x ∈ l, kord (key x) ≤ kord (key b)
  | [], b, h => by simp [argmax] at h
  | y :: t, b, h => by
    simp only [argmax] at h
    split at h
    · rename_i hn
      rw [argmax_eq_none] at hn
      subst hn
      cases h
      simp
    · rename_i c hc
      obtain ⟨hcm, hcmax⟩ := argmax_spec key t c hc
      split_ifs at h with h1 h2
      · cases h
        rw [keyLt_iff] at h1
        refine ⟨List.mem_cons_of_mem _ hcm, fun x hx => ?_⟩
        rcases List.mem_cons.mp hx with rfl | hx
        · exact le_of_lt h1
        · exact hcmax x hx
      all_goals
        cases h
        have h1' : kord (key c) ≤ kord (key y) := by
          rw [← keyLt_false_iff]; simpa using h1
        refine ⟨List.mem_cons_self .., fun x hx => ?_⟩
        rcases List.mem_cons.mp hx with rfl | hx
        · exact le_rfl
        · exact le_trans (hcmax x hx) h1'

theorem argmax_mem {key : String → ℕ × ℕ × String} {l : List String} {b : String}
    (h : argmax key l = some b) : b ∈ l := (argmax_spec key l b h).1

theorem argmax_some (key : String → ℕ × ℕ × String) {l : List String} (hl : l ≠ []) :
    ∃ b, argmax key l = some b := by
  cases h : argmax key l with
  | none => exact absurd ((argmax_eq_none key l).mp h) hl
  | some b => exact ⟨b, rfl⟩

/-- `argmax` uses only the comparisons of keys. -/
theorem argmax_congr (k1 k2 : String → ℕ × ℕ × String) :
    ∀ (l : List String), (∀ a ∈ l, ∀ b ∈ l, keyLt (k1 a) (k1 b) = keyLt (k2 a) (k2 b)) →
      argmax k1 l = argmax k2 l
  | [], _ => rfl
  | y :: t, h => by
    have ih := argmax_congr k1 k2 t
      (fun a ha b hb => h a (List.mem_cons_of_mem _ ha) b (List.mem_cons_of_mem _ hb))
    simp only [argmax, ih]
    cases hc : argmax k2 t with
    | none => rfl
    | some c =>
      have hcm := List.mem_cons_of_mem y (argmax_mem hc)
      simp only
      rw [h y List.mem_cons_self c hcm, h c hcm y List.mem_cons_self]

/-- More elements below the largest one do not change `argmax`. -/
theorem argmax_superset (key : String → ℕ × ℕ × String) (hk : ∀ a, (key a).2.2 = a)
    {l1 l2 : List String} {b : String} (h1 : argmax key l1 = some b) (hsub : ∀ x ∈ l1, x ∈ l2)
    (hext : ∀ x ∈ l2, x ∉ l1 → kord (key x) < kord (key b)) : argmax key l2 = some b := by
  obtain ⟨hbm, hbmax⟩ := argmax_spec key l1 b h1
  cases h2 : argmax key l2 with
  | none =>
    rw [argmax_eq_none] at h2
    subst h2
    exact absurd (hsub b hbm) List.not_mem_nil
  | some c =>
    obtain ⟨hcm, hcmax⟩ := argmax_spec key l2 c h2
    have hbc := hcmax b (hsub b hbm)
    by_cases hc1 : c ∈ l1
    · have hkey : key c = key b := kord_inj (le_antisymm (hbmax c hc1) hbc)
      have := congrArg (fun x => x.2.2) hkey
      simp only [hk] at this
      rw [this]
    · exact absurd (hext c hcm hc1) (not_lt.mpr hbc)

theorem argmax_mem_eq (key : String → ℕ × ℕ × String) (hk : ∀ a, (key a).2.2 = a)
    {l1 l2 : List String} (h : ∀ x, x ∈ l1 ↔ x ∈ l2) : argmax key l1 = argmax key l2 := by
  cases h1 : argmax key l1 with
  | none =>
    rw [argmax_eq_none] at h1
    subst h1
    symm
    rw [argmax_eq_none, List.eq_nil_iff_forall_not_mem]
    intro x hx
    exact List.not_mem_nil ((h x).mpr hx)
  | some b =>
    exact (argmax_superset key hk h1 (fun x hx => (h x).mp hx)
      (fun x hx hn => absurd ((h x).mpr hx) hn)).symm


/-! ## The state of the greedy loop -/

/-- The experts of each file that are not removed. -/
def aliveE (E : List (List String)) (r : List String) : List (List String) :=
  E.map (fun e => e.filter (fun h => !(r.contains h)))

/-- The number of files with no expert left after the removal of `r`. -/
def orphE (E : List (List String)) (r : List String) : ℕ :=
  (aliveE E r).countP (fun a => a.isEmpty)

/-- The number of files where `h` is the sole expert left. -/
def soleE (E : List (List String)) (r : List String) (h : String) : ℕ :=
  (aliveE E r).countP (fun a => a == [h])

/-- The number of files where `h` is an expert and some expert is left. -/
def coverE (E : List (List String)) (r : List String) (h : String) : ℕ :=
  (E.zip (aliveE E r)).countP (fun p => p.1.contains h && !p.2.isEmpty)

/-- The holder that one step of the loop removes. -/
def pick (E : List (List String)) (tie : String → ℕ × String) (c r : List String) :
    Option String :=
  match argmax (fun h => (soleE E r h, tie h)) c with
  | none => none
  | some b0 => some (if soleE E r b0 = 0 then
      (argmax (fun h => (coverE E r h, tie h)) c).getD b0 else b0)

theorem tfLoop_zero (E : List (List String)) (n : ℕ) (share : ℚ) (tie : String → ℕ × String)
    (c r : List String) : tfLoop E n share tie 0 c r = r := by
  simp [tfLoop]

theorem tfLoop_succ (E : List (List String)) (n : ℕ) (share : ℚ) (tie : String → ℕ × String)
    (fuel : ℕ) (c r : List String) :
    tfLoop E n share tie (fuel + 1) c r =
      if c.isEmpty then r else if share * n < orphE E r then r else
        match pick E tie c r with
        | none => r
        | some b => tfLoop E n share tie fuel (c.erase b) (r ++ [b]) := by
  simp only [tfLoop, pick, orphE, soleE, coverE, aliveE]
  split_ifs with h1 h2
  · rfl
  · simp only [h2, ↓reduceIte]
  · simp only [h2, ↓reduceIte]
    split <;> rename_i h <;> simp only [h]
    rfl

theorem orphE_eq (E : List (List String)) (r : List String) :
    orphE E r = E.countP (fun e => (e.filter (fun h => !(r.contains h))).isEmpty) := by
  simp only [orphE, aliveE, List.countP_map]
  rfl

theorem soleE_eq (E : List (List String)) (r : List String) (h : String) :
    soleE E r h = E.countP (fun e => e.filter (fun x => !(r.contains x)) == [h]) := by
  simp only [soleE, aliveE, List.countP_map]
  rfl

theorem coverE_eq (E : List (List String)) (r : List String) (h : String) :
    coverE E r h = E.countP (fun e => e.contains h && !(e.filter (fun x => !(r.contains x))).isEmpty) := by
  unfold coverE aliveE
  induction E with
  | nil => rfl
  | cons e E ih => simp only [List.map_cons, List.zip_cons_cons, List.countP_cons, ih]

/-- The files with no expert left are the files whose experts are all removed. -/
theorem orphE_eq_countP_all (E : List (List String)) (r : List String) :
    orphE E r = E.countP (fun e => e.all (fun h => r.contains h)) := by
  rw [orphE_eq]
  congr 1
  funext e
  rw [Bool.eq_iff_iff, List.isEmpty_iff, List.filter_eq_nil_iff, List.all_eq_true]
  simp

theorem orphE_le_length (E : List (List String)) (r : List String) : orphE E r ≤ E.length := by
  rw [orphE_eq]; exact List.countP_le_length

theorem orphE_full {E : List (List String)} {r : List String}
    (h : ∀ e ∈ E, ∀ x ∈ e, x ∈ r) : orphE E r = E.length := by
  rw [orphE_eq, List.countP_eq_length]
  intro e he
  rw [List.isEmpty_iff, List.filter_eq_nil_iff]
  intro x hx
  simpa using h e he x hx

theorem soleE_dead {E : List (List String)} {r : List String} {x : String}
    (hx : ∀ e ∈ E, x ∉ e) : soleE E r x = 0 := by
  rw [soleE_eq, List.countP_eq_zero]
  intro e he hc
  have hc' : e.filter (fun y => !(r.contains y)) = [x] := by simpa using hc
  have : x ∈ e.filter (fun y => !(r.contains y)) := by rw [hc']; exact List.mem_singleton_self x
  exact hx e he (List.mem_filter.mp this).1

theorem coverE_dead {E : List (List String)} {r : List String} {x : String}
    (hx : ∀ e ∈ E, x ∉ e) : coverE E r x = 0 := by
  rw [coverE_eq, List.countP_eq_zero]
  intro e he hc
  simp only [Bool.and_eq_true, List.contains_iff_mem] at hc
  exact hx e he hc.1

theorem exists_cover {E : List (List String)} {r c : List String}
    (hlive : ∀ e ∈ E, ∀ h ∈ e, h ∉ r → h ∈ c) (hlt : orphE E r < E.length) :
    ∃ h ∈ c, 0 < coverE E r h := by
  rw [orphE_eq] at hlt
  obtain ⟨e, he, hne⟩ : ∃ e ∈ E, (e.filter (fun h => !(r.contains h))).isEmpty = false := by
    by_contra hc
    have : E.countP (fun e => (e.filter (fun h => !(r.contains h))).isEmpty) = E.length :=
      List.countP_eq_length.mpr (fun e he => by
        by_contra h'
        exact hc ⟨e, he, by simpa using h'⟩)
    omega
  obtain ⟨h, hh⟩ : ∃ h, h ∈ e.filter (fun h => !(r.contains h)) := by
    cases hf : e.filter (fun h => !(r.contains h)) with
    | nil => rw [hf] at hne; simp at hne
    | cons y _ => exact ⟨y, List.mem_cons_self⟩
  have hmem := List.mem_filter.mp hh
  refine ⟨h, hlive e he h hmem.1 (by simpa using hmem.2), ?_⟩
  rw [coverE_eq]
  exact List.countP_pos_iff.mpr ⟨e, he, by simpa using ⟨hmem.1, h, hmem.1, by simpa using hmem.2⟩⟩

/-! ## Equivalent expert lists -/

/-- Two expert tables are equivalent when one is a permutation of files and, in each file, a
permutation of experts of the other. -/
def EqvE (E1 E2 : List (List String)) : Prop :=
  ∃ E', E1.Perm E' ∧ List.Forall₂ List.Perm E' E2

theorem EqvE.refl (E : List (List String)) : EqvE E E :=
  ⟨E, List.Perm.refl E, List.forall₂_same.mpr (fun x _ => List.Perm.refl x)⟩

theorem countP_forall₂ {α : Type} {R : α → α → Prop} (p : α → Bool)
    (hp : ∀ a b, R a b → p a = p b) :
    ∀ {l1 l2 : List α}, List.Forall₂ R l1 l2 → l1.countP p = l2.countP p
  | _, _, List.Forall₂.nil => rfl
  | _, _, List.Forall₂.cons h t => by
    simp only [List.countP_cons, hp _ _ h, countP_forall₂ p hp t]

theorem countP_eqv (p : List String → Bool) (hp : ∀ a b, a.Perm b → p a = p b)
    {E1 E2 : List (List String)} (h : EqvE E1 E2) : E1.countP p = E2.countP p := by
  obtain ⟨E', h1, h2⟩ := h
  rw [h1.countP_eq]
  exact countP_forall₂ p hp h2

theorem EqvE.length_eq {E1 E2 : List (List String)} (h : EqvE E1 E2) : E1.length = E2.length := by
  obtain ⟨E', h1, h2⟩ := h
  exact h1.length_eq.trans h2.length_eq

theorem orphE_eqv {E1 E2 : List (List String)} (h : EqvE E1 E2) (r : List String) :
    orphE E1 r = orphE E2 r := by
  rw [orphE_eq, orphE_eq]
  exact countP_eqv _ (fun a b hp => (hp.filter _).isEmpty_eq) h

theorem soleE_eqv {E1 E2 : List (List String)} (h : EqvE E1 E2) (r : List String) (x : String) :
    soleE E1 r x = soleE E2 r x := by
  rw [soleE_eq, soleE_eq]
  refine countP_eqv _ (fun a b hp => ?_) h
  have hp' := hp.filter (fun y => !(r.contains y))
  rw [Bool.eq_iff_iff]
  simp only [beq_iff_eq]
  constructor
  · intro e; rw [e] at hp'; exact List.perm_singleton.mp hp'.symm
  · intro e; rw [e] at hp'; exact List.perm_singleton.mp hp'

theorem coverE_eqv {E1 E2 : List (List String)} (h : EqvE E1 E2) (r : List String) (x : String) :
    coverE E1 r x = coverE E2 r x := by
  rw [coverE_eq, coverE_eq]
  refine countP_eqv _ (fun a b hp => ?_) h
  rw [(hp.filter _).isEmpty_eq]
  congr 1
  rw [Bool.eq_iff_iff, List.contains_iff_mem, List.contains_iff_mem]
  exact hp.mem_iff


/-! ## Two runs of the loop -/

theorem keyLt_tie {tie1 tie2 : String → ℕ × String} (ht1 : ∀ h, (tie1 h).2 = h)
    (ht2 : ∀ h, (tie2 h).2 = h) (hu : ∀ a b, (tie1 a).1 < (tie1 b).1 ↔ (tie2 a).1 < (tie2 b).1)
    (s s' : ℕ) (a b : String) :
    keyLt (s, tie1 a) (s', tie1 b) = keyLt (s, tie2 a) (s', tie2 b) := by
  have hab := hu a b
  have heq : (tie1 a).1 = (tie1 b).1 ↔ (tie2 a).1 = (tie2 b).1 := by
    rw [le_antisymm_iff, le_antisymm_iff, ← not_lt, ← not_lt, ← not_lt, ← not_lt, hu a b, hu b a]
  have e1 : tie1 a = ((tie1 a).1, a) := Prod.ext rfl (ht1 a)
  have e2 : tie1 b = ((tie1 b).1, b) := Prod.ext rfl (ht1 b)
  have e3 : tie2 a = ((tie2 a).1, a) := Prod.ext rfl (ht2 a)
  have e4 : tie2 b = ((tie2 b).1, b) := Prod.ext rfl (ht2 b)
  generalize (tie1 a).1 = u1a at e1 heq hab
  generalize (tie1 b).1 = u1b at e2 heq hab
  generalize (tie2 a).1 = u2a at e3 heq hab
  generalize (tie2 b).1 = u2b at e4 heq hab
  rw [e1, e2, e3, e4]
  simp only [keyLt, hab, heq]

theorem pick_sim {E1 E2 : List (List String)} (hE : EqvE E1 E2) {n : ℕ} {share : ℚ}
    {tie1 tie2 : String → ℕ × String} (ht1 : ∀ h, (tie1 h).2 = h) (ht2 : ∀ h, (tie2 h).2 = h)
    (hu : ∀ a b, (tie1 a).1 < (tie1 b).1 ↔ (tie2 a).1 < (tie2 b).1)
    {c1 c2 r : List String} (hc1 : c1 ≠ []) (hsub : ∀ x ∈ c1, x ∈ c2)
    (hdead : ∀ x ∈ c2, x ∉ c1 → ∀ e ∈ E1, x ∉ e)
    (hlive : ∀ e ∈ E1, ∀ h ∈ e, h ∉ r → h ∈ c1)
    (hext : (share < 1 ∧ n = E1.length ∧ 0 < n) ∨ ∀ x ∈ c2, x ∈ c1)
    (hgo : ¬ share * n < orphE E1 r) :
    ∃ b ∈ c1, pick E1 tie1 c1 r = some b ∧ pick E2 tie2 c2 r = some b := by
  have hS : ∀ x, soleE E2 r x = soleE E1 r x := fun x => (soleE_eqv hE r x).symm
  have hC : ∀ x, coverE E2 r x = coverE E1 r x := fun x => (coverE_eqv hE r x).symm
  have hk2 : ∀ (f : String → ℕ) a, ((f a, tie2 a) : ℕ × ℕ × String).2.2 = a := fun _ a => ht2 a
  have hcong : ∀ (f : String → ℕ) (l : List String),
      argmax (fun h => (f h, tie1 h)) l = argmax (fun h => (f h, tie2 h)) l :=
    fun f l => argmax_congr _ _ l (fun a _ b _ => keyLt_tie ht1 ht2 hu _ _ a b)
  have hlow : ∀ (f : String → ℕ) (b : String), (∀ x ∈ c2, x ∉ c1 → f x = 0) → 0 < f b →
      ∀ x ∈ c2, x ∉ c1 → kord (f x, tie2 x) < kord (f b, tie2 b) := by
    intro f b hf hb x hx hn
    rw [← keyLt_iff]
    exact keyLt_of_fst_lt (by simp only [hf x hx hn]; exact hb)
  obtain ⟨b0, hb0⟩ := argmax_some (fun h => (soleE E1 r h, tie1 h)) hc1
  have hb0m := argmax_mem hb0
  have hc2 : c2 ≠ [] := List.ne_nil_of_mem (hsub b0 hb0m)
  have hb0' : argmax (fun h => (soleE E1 r h, tie2 h)) c1 = some b0 := by rw [← hcong]; exact hb0
  by_cases hs : soleE E1 r b0 = 0
  · obtain ⟨m, hm⟩ := argmax_some (fun h => (coverE E1 r h, tie1 h)) hc1
    have hmm := argmax_mem hm
    have hm' : argmax (fun h => (coverE E1 r h, tie2 h)) c1 = some m := by rw [← hcong]; exact hm
    have hm2 : argmax (fun h => (coverE E1 r h, tie2 h)) c2 = some m := by
      rcases hext with ⟨hs1, hn, hn0⟩ | hall
      · have hlt : orphE E1 r < E1.length := by
          have h1 : (orphE E1 r : ℚ) ≤ share * n := not_lt.mp hgo
          have h0 : (0 : ℚ) < n := by exact_mod_cast hn0
          have h2 : share * (n : ℚ) < n := by nlinarith
          have : (orphE E1 r : ℚ) < n := lt_of_le_of_lt h1 h2
          rw [← hn]
          exact_mod_cast this
        obtain ⟨h, hh, hpos⟩ := exists_cover hlive hlt
        have hmax := (argmax_spec _ c1 m hm).2 h hh
        have hpos' : 0 < coverE E1 r m := lt_of_lt_of_le hpos (fst_le_of_kord_le hmax)
        exact argmax_superset _ (hk2 _) hm' hsub
          (hlow _ m (fun x hx hn => coverE_dead (hdead x hx hn)) hpos')
      · exact argmax_superset _ (hk2 _) hm' hsub (fun x hx hn => absurd (hall x hx) hn)
    obtain ⟨b2, hb2⟩ := argmax_some (fun h => (soleE E1 r h, tie2 h)) hc2
    have hs2 : soleE E1 r b2 = 0 := by
      by_cases hb2c : b2 ∈ c1
      · have := fst_le_of_kord_le ((argmax_spec _ c1 b0 hb0).2 b2 hb2c)
        simp only at this
        omega
      · exact soleE_dead (hdead b2 (argmax_mem hb2) hb2c)
    refine ⟨m, hmm, ?_, ?_⟩
    · simp only [pick, hb0, hs, hm, ↓reduceIte, Option.getD_some]
    · simp only [pick, hS, hC, hb2, hs2, hm2, ↓reduceIte, Option.getD_some]
  · have h2 : argmax (fun h => (soleE E1 r h, tie2 h)) c2 = some b0 :=
      argmax_superset _ (hk2 _) hb0' hsub
        (hlow _ b0 (fun x hx hn => soleE_dead (hdead x hx hn)) (Nat.pos_of_ne_zero hs))
    refine ⟨b0, hb0m, ?_, ?_⟩
    · simp only [pick, hb0, hs, ↓reduceIte]
    · simp only [pick, hS, h2, hs, ↓reduceIte]

theorem tfLoop_rhs_stop {E1 E2 : List (List String)} (hE : EqvE E1 E2) {n : ℕ} {share : ℚ}
    {tie2 : String → ℕ × String} {c2 r : List String} (f2 : ℕ)
    (hlive : ∀ e ∈ E1, ∀ h ∈ e, h ∉ r → h ∈ ([] : List String))
    (hext : (share < 1 ∧ n = E1.length ∧ 0 < n) ∨ ∀ x ∈ c2, x ∈ ([] : List String)) :
    tfLoop E2 n share tie2 f2 c2 r = r := by
  cases f2 with
  | zero => exact tfLoop_zero ..
  | succ f2 =>
    rw [tfLoop_succ]
    by_cases hc : c2.isEmpty = true
    · simp [hc]
    · rcases hext with ⟨hs1, hn, hn0⟩ | hall
      · have hfull : orphE E1 r = E1.length := orphE_full (fun e he x hx => by
          by_contra hxr
          exact List.not_mem_nil (hlive e he x hx hxr))
        have hlt : share * n < orphE E2 r := by
          rw [← orphE_eqv hE, hfull, ← hn]
          have : (0 : ℚ) < n := by exact_mod_cast hn0
          nlinarith
        simp [hc, hlt]
      · exfalso
        apply hc
        rw [List.isEmpty_iff, List.eq_nil_iff_forall_not_mem]
        exact fun x hx => List.not_mem_nil (hall x hx)

/-- Two runs of the loop give the same removals when their expert tables are equivalent, their
tie keys compare in the same way, and the second run has only extra candidates that are no
expert of any file. -/
theorem tfLoop_sim {E1 E2 : List (List String)} (hE : EqvE E1 E2) (n : ℕ) (share : ℚ)
    {tie1 tie2 : String → ℕ × String} (ht1 : ∀ h, (tie1 h).2 = h) (ht2 : ∀ h, (tie2 h).2 = h)
    (hu : ∀ a b, (tie1 a).1 < (tie1 b).1 ↔ (tie2 a).1 < (tie2 b).1) :
    ∀ (f1 f2 : ℕ) (c1 c2 r : List String), c1.length ≤ f1 → c1.length ≤ f2 →
      c1.Nodup → c2.Nodup → (∀ x ∈ c1, x ∈ c2) → (∀ x ∈ c2, x ∉ c1 → ∀ e ∈ E1, x ∉ e) →
      (∀ e ∈ E1, ∀ h ∈ e, h ∉ r → h ∈ c1) →
      ((share < 1 ∧ n = E1.length ∧ 0 < n) ∨ ∀ x ∈ c2, x ∈ c1) →
      tfLoop E1 n share tie1 f1 c1 r = tfLoop E2 n share tie2 f2 c2 r := by
  intro f1
  induction f1 with
  | zero =>
    intro f2 c1 c2 r hl1 _ _ _ _ _ hlive hext
    have : c1 = [] := List.eq_nil_of_length_eq_zero (by omega)
    subst this
    rw [tfLoop_zero, tfLoop_rhs_stop hE f2 hlive hext]
  | succ f1 ih =>
    intro f2 c1 c2 r hl1 hl2 hn1 hn2 hsub hdead hlive hext
    by_cases hc1 : c1 = []
    · subst hc1
      rw [tfLoop_succ, tfLoop_rhs_stop hE f2 hlive hext]
      simp
    · obtain ⟨f2, rfl⟩ : ∃ g, f2 = g + 1 :=
        ⟨f2 - 1, by have := List.length_pos_of_ne_nil hc1; omega⟩
      rw [tfLoop_succ, tfLoop_succ]
      have hc1e : c1.isEmpty = false := by simpa [List.isEmpty_iff] using hc1
      obtain ⟨b0, hb0⟩ := List.exists_mem_of_ne_nil c1 hc1
      have hc2e : c2.isEmpty = false := by
        simpa [List.isEmpty_iff] using List.ne_nil_of_mem (hsub b0 hb0)
      have hrw : orphE E2 r = orphE E1 r := (orphE_eqv hE r).symm
      by_cases hgo : share * n < orphE E1 r
      · simp [hc1e, hc2e, hgo, hrw]
      · obtain ⟨b, hb, hp1, hp2⟩ := pick_sim hE ht1 ht2 hu hc1 hsub hdead hlive hext hgo
        simp only [hc1e, hc2e, hgo, hrw, hp1, hp2, Bool.false_eq_true, ↓reduceIte]
        have hlen := List.length_erase_of_mem hb
        refine ih f2 (c1.erase b) (c2.erase b) (r ++ [b]) (by omega) (by omega)
          (hn1.erase b) (hn2.erase b) ?_ ?_ ?_ ?_
        · intro x hx
          obtain ⟨hxb, hx1⟩ := (hn1.mem_erase_iff).mp hx
          exact (hn2.mem_erase_iff).mpr ⟨hxb, hsub x hx1⟩
        · intro x hx hn e he
          obtain ⟨hxb, hx2⟩ := (hn2.mem_erase_iff).mp hx
          refine hdead x hx2 (fun hx1 => hn ((hn1.mem_erase_iff).mpr ⟨hxb, hx1⟩)) e he
        · intro e he h hh hr
          have hr' : h ∉ r ∧ h ≠ b := by simpa [not_or] using hr
          exact (hn1.mem_erase_iff).mpr ⟨hr'.2, hlive e he h hh hr'.1⟩
        · rcases hext with hl | hall
          · exact Or.inl hl
          · refine Or.inr fun x hx => ?_
            obtain ⟨hxb, hx2⟩ := (hn2.mem_erase_iff).mp hx
            exact (hn1.mem_erase_iff).mpr ⟨hxb, hall x hx2⟩

theorem pick_some (E : List (List String)) (tie : String → ℕ × String) {c : List String}
    (r : List String) (hc : c ≠ []) : ∃ b ∈ c, pick E tie c r = some b := by
  obtain ⟨b0, hb0⟩ := argmax_some (fun h => (soleE E r h, tie h)) hc
  by_cases hs : soleE E r b0 = 0
  · obtain ⟨m, hm⟩ := argmax_some (fun h => (coverE E r h, tie h)) hc
    exact ⟨m, argmax_mem hm, by simp only [pick, hb0, hs, hm, ↓reduceIte, Option.getD_some]⟩
  · exact ⟨b0, argmax_mem hb0, by simp only [pick, hb0, hs, ↓reduceIte]⟩

/-- What one run of the loop gives: it extends `r`; at the end, more than `share` of the files
have no expert left or every candidate is removed; it does not stop at a shorter prefix; and
it removes no holder twice. -/
theorem tfLoop_spec (E : List (List String)) (n : ℕ) (share : ℚ) (tie : String → ℕ × String) :
    ∀ (fuel : ℕ) (c r : List String), c.length ≤ fuel →
      r <+: tfLoop E n share tie fuel c r ∧
      (share * n < orphE E (tfLoop E n share tie fuel c r) ∨
        ∀ x ∈ c, x ∈ tfLoop E n share tie fuel c r) ∧
      (∀ i, r.length ≤ i → i < (tfLoop E n share tie fuel c r).length →
        ¬ share * n < orphE E ((tfLoop E n share tie fuel c r).take i)) ∧
      (c.Nodup → r.Nodup → (∀ x ∈ c, x ∉ r) → (tfLoop E n share tie fuel c r).Nodup) := by
  intro fuel
  induction fuel with
  | zero =>
    intro c r hc
    have : c = [] := List.eq_nil_of_length_eq_zero (by omega)
    subst this
    simp only [tfLoop_zero]
    refine ⟨List.prefix_refl r, Or.inr (by simp), fun i h1 h2 => by omega, fun _ h _ => h⟩
  | succ fuel ih =>
    intro c r hc
    rw [tfLoop_succ]
    by_cases hce : c.isEmpty = true
    · have : c = [] := List.isEmpty_iff.mp hce
      subst this
      simp only [List.isEmpty_nil, ↓reduceIte]
      refine ⟨List.prefix_refl r, Or.inr (by simp), fun i h1 h2 => by omega, fun _ h _ => h⟩
    · have hc0 : c ≠ [] := fun h => hce (List.isEmpty_iff.mpr h)
      by_cases hgo : share * n < orphE E r
      · simp only [hce, hgo, Bool.false_eq_true, ↓reduceIte]
        exact ⟨List.prefix_refl r, by simp, fun i h1 h2 => by omega, fun _ h _ => h⟩
      · obtain ⟨b, hb, hp⟩ := pick_some E tie r hc0
        simp only [hce, hgo, hp, Bool.false_eq_true, ↓reduceIte]
        have hlen := List.length_erase_of_mem hb
        obtain ⟨ih1, ih2, ih3, ih4⟩ := ih (c.erase b) (r ++ [b]) (by omega)
        set R := tfLoop E n share tie fuel (c.erase b) (r ++ [b])
        have hpre : r <+: R := (List.prefix_append r [b]).trans ih1
        refine ⟨hpre, ?_, ?_, ?_⟩
        · rcases ih2 with h | h
          · exact Or.inl h
          · refine Or.inr fun x hx => ?_
            by_cases hxb : x = b
            · subst hxb
              exact ih1.subset (List.mem_append_right r List.mem_cons_self)
            · exact h x ((List.mem_erase_of_ne hxb).mpr hx)
        · intro i h1 h2
          by_cases hi : i = r.length
          · subst hi
            rw [← List.prefix_iff_eq_take.mp hpre]
            exact hgo
          · exact ih3 i (by simp; omega) h2
        · intro hnd hnr hdis
          refine ih4 (hnd.erase b) ?_ ?_
          · exact List.nodup_append.mpr ⟨hnr, List.nodup_singleton b,
              fun x hx y hy => by
                rw [List.mem_singleton] at hy
                subst hy
                exact fun h => hdis x (h ▸ hb) hx⟩
          · intro x hx hxr
            obtain ⟨hxb, hxc⟩ := (hnd.mem_erase_iff).mp hx
            rcases List.mem_append.mp hxr with h | h
            · exact hdis x hxc h
            · exact hxb (List.mem_singleton.mp h)


/-! ## From the loop to `truckRemoved` -/

theorem fileExperts_sub {cfg : TruckConfig} {ex : List String} {fh : FileHolders}
    {hc : List (String × ℕ)} {e : List String} (he : fileExperts cfg ex fh hc = some e)
    {h : String} (hh : h ∈ e) : h ∈ (keptHc ex hc).map Prod.fst := by
  unfold fileExperts at he
  simp only at he
  split_ifs at he with h0 h1
  · cases he
    rw [Option.mem_toList] at hh
    exact argmax_mem hh
  · cases he
    exact (List.filter_sublist.map Prod.fst).subset hh

theorem mem_candidates {ex : List String} {fh : FileHolders} {x : String} :
    x ∈ candidates ex fh ↔ (∃ f ∈ fh, x ∈ f.2.map Prod.fst) ∧ ex.contains x = false := by
  simp only [candidates, List.mem_filter, List.mem_dedup, List.mem_flatMap, Bool.not_eq_eq_eq_not,
    Bool.not_true]

theorem candidates_nodup (ex : List String) (fh : FileHolders) : (candidates ex fh).Nodup :=
  (List.nodup_dedup _).filter _

theorem mem_experts {cfg : TruckConfig} {ex : List String} {fh : FileHolders} {e : List String}
    (he : e ∈ experts cfg ex fh) {h : String} (hh : h ∈ e) : h ∈ candidates ex fh := by
  obtain ⟨f, hf, hfe⟩ := List.mem_filterMap.mp he
  obtain ⟨p, hp, rfl⟩ := List.mem_map.mp (fileExperts_sub hfe hh)
  have hp' := List.mem_filter.mp hp
  rw [mem_candidates]
  exact ⟨⟨f, hf, List.mem_map_of_mem hp'.1⟩, by simpa using hp'.2⟩

theorem truckRemoved_of_no_files (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (h : files cfg ex fh = 0) : truckRemoved cfg ex fh = [] := by
  unfold files at h
  simp [truckRemoved, h]

theorem truckRemoved_eq (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (h : files cfg ex fh ≠ 0) :
    truckRemoved cfg ex fh = tfLoop (experts cfg ex fh) (files cfg ex fh) cfg.orphanShare
      (tieKey cfg ex fh) (candidates ex fh).length (candidates ex fh) [] := by
  unfold files at *
  simp [truckRemoved, h]

/-- Two file tables give the same removals when their experts are equivalent, their tie keys
compare in the same way, and the second table has only extra candidates that are no expert. -/
theorem truckRemoved_congr (cfg : TruckConfig) (ex : List String) (fh1 fh2 : FileHolders)
    (hE : EqvE (experts cfg ex fh1) (experts cfg ex fh2))
    (hu : ∀ a b, (tieKey cfg ex fh1 a).1 < (tieKey cfg ex fh1 b).1 ↔
      (tieKey cfg ex fh2 a).1 < (tieKey cfg ex fh2 b).1)
    (hsub : ∀ x ∈ candidates ex fh1, x ∈ candidates ex fh2)
    (hdead : ∀ x ∈ candidates ex fh2, x ∉ candidates ex fh1 → ∀ e ∈ experts cfg ex fh1, x ∉ e)
    (hext : cfg.orphanShare < 1 ∨ ∀ x ∈ candidates ex fh2, x ∈ candidates ex fh1) :
    truckRemoved cfg ex fh1 = truckRemoved cfg ex fh2 := by
  by_cases h0 : files cfg ex fh1 = 0
  · have h0' : files cfg ex fh2 = 0 := by unfold files at *; rw [← hE.length_eq]; exact h0
    rw [truckRemoved_of_no_files cfg ex fh1 h0, truckRemoved_of_no_files cfg ex fh2 h0']
  · have hlen : files cfg ex fh1 = files cfg ex fh2 := hE.length_eq
    rw [truckRemoved_eq cfg ex fh1 h0, truckRemoved_eq cfg ex fh2 (hlen ▸ h0), ← hlen]
    have hn1 := candidates_nodup ex fh1
    exact tfLoop_sim hE _ _ (fun _ => rfl) (fun _ => rfl) hu _ _ _ _ _ le_rfl
      (hn1.subperm (fun x hx => hsub x hx)).length_le hn1 (candidates_nodup ex fh2) hsub hdead
      (fun e he h hh _ => mem_experts he hh)
      (hext.imp (fun hs => ⟨hs, rfl, Nat.pos_of_ne_zero h0⟩) id)

/-- Stop rule: at the end, more than `orphanShare` of the files have no expert left, or every
candidate is removed. -/
theorem truckRemoved_stop (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (h : files cfg ex fh ≠ 0) :
    cfg.orphanShare * files cfg ex fh < orphE (experts cfg ex fh) (truckRemoved cfg ex fh) ∨
      ∀ x ∈ candidates ex fh, x ∈ truckRemoved cfg ex fh := by
  rw [truckRemoved_eq cfg ex fh h]
  exact (tfLoop_spec _ _ _ _ _ _ [] le_rfl).2.1

/-- Stop rule for `orphanShare < 1`: at the end, more than `orphanShare` of the files have no
expert left. -/
theorem truckRemoved_stop_of_lt_one (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (h : files cfg ex fh ≠ 0) (hs : cfg.orphanShare < 1) :
    cfg.orphanShare * files cfg ex fh < orphE (experts cfg ex fh) (truckRemoved cfg ex fh) := by
  rcases truckRemoved_stop cfg ex fh h with h1 | h1
  · exact h1
  · have hfull : orphE (experts cfg ex fh) (truckRemoved cfg ex fh) = files cfg ex fh :=
      orphE_full (fun e he x hx => h1 x (mem_experts he hx))
    rw [hfull]
    have : (0 : ℚ) < files cfg ex fh := by exact_mod_cast Nat.pos_of_ne_zero h
    nlinarith

/-- Greedy minimality: no shorter prefix of the removal order passes the stop share. -/
theorem truckRemoved_prefix (cfg : TruckConfig) (ex : List String) (fh : FileHolders) (i : ℕ)
    (hi : i < truckFactor cfg ex fh) :
    (orphE (experts cfg ex fh) ((truckRemoved cfg ex fh).take i) : ℚ) ≤
      cfg.orphanShare * files cfg ex fh := by
  have h : files cfg ex fh ≠ 0 := fun h0 => by
    rw [truckFactor_of_no_files cfg ex fh h0] at hi
    omega
  unfold truckFactor at hi
  rw [truckRemoved_eq cfg ex fh h] at hi ⊢
  exact not_lt.mp ((tfLoop_spec _ _ _ _ _ _ [] le_rfl).2.2.1 i (Nat.zero_le _) hi)

/-- No holder is removed twice. -/
theorem truckRemoved_nodup (cfg : TruckConfig) (ex : List String) (fh : FileHolders) :
    (truckRemoved cfg ex fh).Nodup := by
  by_cases h : files cfg ex fh = 0
  · rw [truckRemoved_of_no_files cfg ex fh h]
    exact List.nodup_nil
  · rw [truckRemoved_eq cfg ex fh h]
    exact (tfLoop_spec _ _ _ _ _ _ [] le_rfl).2.2.2 (candidates_nodup ex fh) List.nodup_nil
      (fun _ _ h => List.not_mem_nil h)

/-! ## Order of holders and files -/

/-- `fh2` is `fh1` with the files in another order and the holders of each file in another
order. -/
def FilePerm (fh1 fh2 : FileHolders) : Prop :=
  ∃ fh', fh1.Perm fh' ∧ List.Forall₂ (fun a b => a.2.Perm b.2) fh' fh2

theorem sum_forall₂ {α : Type} {R : α → α → Prop} (g : α → ℕ) (hg : ∀ a b, R a b → g a = g b) :
    ∀ {l1 l2 : List α}, List.Forall₂ R l1 l2 → (l1.map g).sum = (l2.map g).sum
  | _, _, List.Forall₂.nil => rfl
  | _, _, List.Forall₂.cons h t => by
    simp only [List.map_cons, List.sum_cons, hg _ _ h, sum_forall₂ g hg t]

theorem exists_forall₂ {α : Type} {R : α → α → Prop} (p q : α → Prop)
    (hpq : ∀ a b, R a b → p a → q b) {l1 l2 : List α} (h : List.Forall₂ R l1 l2) :
    (∃ a ∈ l1, p a) → ∃ b ∈ l2, q b := by
  induction h with
  | nil => exact fun ⟨_, ha, _⟩ => absurd ha List.not_mem_nil
  | cons hab t ih =>
    rintro ⟨x, hx, hpx⟩
    rcases List.mem_cons.mp hx with rfl | hx
    · exact ⟨_, List.mem_cons_self, hpq _ _ hab hpx⟩
    · obtain ⟨y, hy, hqy⟩ := ih ⟨x, hx, hpx⟩
      exact ⟨y, List.mem_cons_of_mem _ hy, hqy⟩

theorem forall₂_filterMap {α β : Type} {R : α → α → Prop} {S : β → β → Prop} (g : α → Option β)
    (P : α → Prop) (hg : ∀ a b, P a → R a b → Option.Rel S (g a) (g b)) {l1 l2 : List α}
    (h : List.Forall₂ R l1 l2) :
    (∀ a ∈ l1, P a) → List.Forall₂ S (l1.filterMap g) (l2.filterMap g) := by
  induction h with
  | nil => exact fun _ => List.Forall₂.nil
  | @cons a b l1 l2 hab t ih =>
    intro hP
    have ih' := ih (fun x hx => hP x (List.mem_cons_of_mem _ hx))
    have hr := hg a b (hP a List.mem_cons_self) hab
    simp only [List.filterMap_cons]
    cases ha : g a <;> cases hb : g b <;> rw [ha, hb] at hr
    · exact ih'
    · cases hr
    · cases hr
    · cases hr with
      | some hs => exact List.Forall₂.cons hs ih'

theorem unitsOf_perm {ex : List String} {fh1 fh2 : FileHolders} (hp : FilePerm fh1 fh2)
    (h : String) : unitsOf ex fh1 h = unitsOf ex fh2 h := by
  obtain ⟨fh', h1, h2⟩ := hp
  unfold unitsOf
  rw [(h1.map _).sum_eq]
  exact sum_forall₂ _ (fun a b hab => (((hab.filter _).filter _).map _).sum_eq) h2

theorem tieKey_congr {cfg : TruckConfig} {ex : List String} {fh1 fh2 : FileHolders}
    (hU : ∀ h, unitsOf ex fh1 h = unitsOf ex fh2 h) : tieKey cfg ex fh1 = tieKey cfg ex fh2 :=
  funext fun h => by simp only [tieKey, hU]

theorem fileExperts_congr {cfg : TruckConfig} {ex : List String} {fh1 fh2 : FileHolders}
    (hU : ∀ h, unitsOf ex fh1 h = unitsOf ex fh2 h) :
    fileExperts cfg ex fh1 = fileExperts cfg ex fh2 := by
  funext hc
  simp only [fileExperts, tieKey_congr (cfg := cfg) hU]

theorem lookup_perm {k k' : List (String × ℕ)} (hp : k.Perm k') :
    (k.map Prod.fst).Nodup → ∀ h, k.lookup h = k'.lookup h := by
  induction hp with
  | nil => intro _ _; rfl
  | cons x p ih =>
    intro hnd h
    rw [List.map_cons, List.nodup_cons] at hnd
    obtain ⟨a, v⟩ := x
    simp only [List.lookup, ih hnd.2 h]
  | swap x y l =>
    intro hnd h
    obtain ⟨a, v⟩ := x
    obtain ⟨b, w⟩ := y
    simp only [List.map_cons, List.nodup_cons, List.mem_cons, not_or] at hnd
    cases hab : h == a <;> cases hbb : h == b <;> simp only [List.lookup, hab, hbb]
    exfalso
    apply hnd.1.1
    rw [beq_iff_eq] at hab hbb
    rw [← hab, ← hbb]
  | trans p1 p2 ih1 ih2 =>
    intro hnd h
    rw [ih1 hnd h, ih2 ((p1.map Prod.fst).nodup_iff.mp hnd) h]

theorem fileExperts_perm (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    {hc hc' : List (String × ℕ)} (hp : hc.Perm hc') (hnd : (hc.map Prod.fst).Nodup) :
    Option.Rel List.Perm (fileExperts cfg ex fh hc) (fileExperts cfg ex fh hc') := by
  have hk : (keptHc ex hc).Perm (keptHc ex hc') := hp.filter _
  have hnk : ((keptHc ex hc).map Prod.fst).Nodup := (List.filter_sublist.map Prod.fst).nodup hnd
  have ht : ((keptHc ex hc).map Prod.snd).sum = ((keptHc ex hc').map Prod.snd).sum :=
    (hk.map _).sum_eq
  have hl := lookup_perm hk hnk
  unfold fileExperts
  simp only [ht, hl]
  generalize ((keptHc ex hc').map Prod.snd).sum = T
  by_cases h0 : T = 0
  · simp only [h0, ↓reduceIte]
    exact Option.Rel.none
  · simp only [h0, ↓reduceIte]
    have he := (hk.filter (fun p => decide (cfg.tau ≤ (p.2 : ℚ) / T))).map Prod.fst
    rw [he.isEmpty_eq]
    split_ifs
    · rw [argmax_mem_eq _ (fun _ => rfl) (fun x => (hk.map Prod.fst).mem_iff)]
      exact Option.Rel.some (List.Perm.refl _)
    · exact Option.Rel.some he

theorem experts_perm (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hp : FilePerm fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup) :
    EqvE (experts cfg ex fh1) (experts cfg ex fh2) := by
  have hF : fileExperts cfg ex fh2 = fileExperts cfg ex fh1 :=
    (fileExperts_congr (unitsOf_perm hp)).symm
  obtain ⟨fh', h1, h2⟩ := hp
  unfold experts
  rw [hF]
  exact ⟨_, h1.filterMap _, forall₂_filterMap _ (fun f => (f.2.map Prod.fst).Nodup)
    (fun a b hnd' hab => fileExperts_perm cfg ex fh1 hab hnd') h2
    (fun f hf => hnd f (h1.mem_iff.mpr hf))⟩

theorem holders_mem_perm {fh1 fh2 : FileHolders} (hp : FilePerm fh1 fh2) (x : String) :
    (∃ f ∈ fh1, x ∈ f.2.map Prod.fst) ↔ (∃ f ∈ fh2, x ∈ f.2.map Prod.fst) := by
  obtain ⟨fh', h1, h2⟩ := hp
  have e1 : (∃ f ∈ fh1, x ∈ f.2.map Prod.fst) ↔ (∃ f ∈ fh', x ∈ f.2.map Prod.fst) := by
    simp only [h1.mem_iff]
  rw [e1]
  constructor
  · exact exists_forall₂ _ _ (fun a b hab hx => ((hab.map Prod.fst).mem_iff).mp hx) h2
  · exact exists_forall₂ _ _ (fun a b hab hx => ((hab.map Prod.fst).mem_iff).mpr hx) h2.flip

/-- Order: a permutation of the files and of the holders inside each file does not change the
removed holders, in removal order. Holder ids are unique inside each file. -/
theorem truckRemoved_perm (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hp : FilePerm fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup) :
    truckRemoved cfg ex fh1 = truckRemoved cfg ex fh2 := by
  have hU := unitsOf_perm (ex := ex) hp
  have hmem : ∀ x, x ∈ candidates ex fh1 ↔ x ∈ candidates ex fh2 := fun x => by
    rw [mem_candidates, mem_candidates, holders_mem_perm hp]
  exact truckRemoved_congr cfg ex fh1 fh2 (experts_perm cfg ex hp hnd)
    (fun a b => by rw [tieKey_congr hU]) (fun x hx => (hmem x).mp hx)
    (fun x hx hn => absurd ((hmem x).mpr hx) hn) (Or.inr fun x hx => (hmem x).mpr hx)

theorem truckFactor_perm (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hp : FilePerm fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup) :
    truckFactor cfg ex fh1 = truckFactor cfg ex fh2 := by
  unfold truckFactor
  rw [truckRemoved_perm cfg ex hp hnd]


/-! ## Scale of units -/

/-- All units multiplied by `k`. -/
def scaleFH (k : ℕ) (fh : FileHolders) : FileHolders :=
  fh.map (fun f => (f.1, f.2.map (fun p => (p.1, k * p.2))))

theorem keptHc_scale (k : ℕ) (ex : List String) (hc : List (String × ℕ)) :
    keptHc ex (hc.map (fun p => (p.1, k * p.2))) = (keptHc ex hc).map (fun p => (p.1, k * p.2)) := by
  simp only [keptHc, List.filter_map]
  rfl

theorem unitsOf_scale (k : ℕ) (ex : List String) (fh : FileHolders) (h : String) :
    unitsOf ex (scaleFH k fh) h = k * unitsOf ex fh h := by
  unfold unitsOf scaleFH
  induction fh with
  | nil => simp
  | cons f fh ih =>
    simp only [List.map_cons, List.sum_cons, ih, mul_add]
    congr 1
    rw [keptHc_scale, List.filter_map, List.map_map]
    simp only [Function.comp_def]
    rw [List.sum_map_mul_left]

theorem lookup_scale (k : ℕ) (hc : List (String × ℕ)) (h : String) :
    (hc.map (fun p => (p.1, k * p.2))).lookup h = (hc.lookup h).map (k * ·) := by
  induction hc with
  | nil => rfl
  | cons p hc ih =>
    obtain ⟨a, v⟩ := p
    simp only [List.map_cons, List.lookup]
    cases h == a <;> simp [ih]

theorem keyLt_scale {k : ℕ} (hk : 0 < k) (a1 b1 a2 b2 : ℕ) (s1 s2 : String) :
    keyLt (k * a1, k * b1, s1) (k * a2, k * b2, s2) = keyLt (a1, b1, s1) (a2, b2, s2) := by
  simp only [keyLt, Nat.mul_lt_mul_left hk, Nat.mul_left_cancel_iff hk]

theorem fileExperts_scale (cfg : TruckConfig) (ex : List String) (fh : FileHolders) {k : ℕ}
    (hk : 0 < k) (hc : List (String × ℕ)) :
    fileExperts cfg ex (scaleFH k fh) (hc.map (fun p => (p.1, k * p.2))) =
      fileExperts cfg ex fh hc := by
  unfold fileExperts
  simp only [keptHc_scale]
  have ht : (((keptHc ex hc).map (fun p => (p.1, k * p.2))).map Prod.snd).sum =
      k * ((keptHc ex hc).map Prod.snd).sum := by
    rw [List.map_map]
    simp only [Function.comp_def]
    rw [List.sum_map_mul_left]
  rw [ht]
  generalize keptHc ex hc = K
  generalize hT : (K.map Prod.snd).sum = T
  by_cases h0 : T = 0
  · simp [h0]
  · have hkT : k * T ≠ 0 := Nat.mul_ne_zero (Nat.pos_iff_ne_zero.mp hk) h0
    simp only [hkT, h0, ↓reduceIte]
    have hkq : (k : ℚ) ≠ 0 := by exact_mod_cast Nat.pos_iff_ne_zero.mp hk
    have hfil : (K.map (fun p => (p.1, k * p.2))).filter
        (fun p => decide (cfg.tau ≤ ((p.2 : ℕ) : ℚ) / ((k * T : ℕ) : ℚ))) =
        (K.filter (fun p => decide (cfg.tau ≤ (p.2 : ℚ) / T))).map (fun p => (p.1, k * p.2)) := by
      rw [List.filter_map]
      congr 1
      apply List.filter_congr
      intro p _
      simp only [Function.comp_apply, Nat.cast_mul]
      rw [mul_div_mul_left _ _ hkq]
    rw [hfil, List.map_map, List.map_map]
    have hfst : (Prod.fst ∘ fun p : String × ℕ => (p.1, k * p.2)) = Prod.fst := rfl
    rw [hfst]
    split_ifs
    · congr 2
      apply argmax_congr
      intro a _ b _
      simp only [lookup_scale, tieKey, unitsOf_scale]
      have hg : ∀ o : Option ℕ, (o.map (k * ·)).getD 0 = k * o.getD 0 := by
        intro o; cases o <;> simp
      have hi : ∀ (c : Bool) (u : ℕ), (if c = true then k * u else 0) = k * (if c = true then u else 0) := by
        intro c u; cases c <;> simp
      rw [hg, hg, hi, hi, keyLt_scale hk]
    · rfl

/-- Scale: multiplying all units by `k > 0` does not change the removed holders. -/
theorem truckRemoved_scale (cfg : TruckConfig) (ex : List String) (fh : FileHolders) {k : ℕ}
    (hk : 0 < k) : truckRemoved cfg ex (scaleFH k fh) = truckRemoved cfg ex fh := by
  have hE : experts cfg ex (scaleFH k fh) = experts cfg ex fh := by
    unfold experts
    conv_lhs => rw [scaleFH, List.filterMap_map]
    congr 1
    funext f
    simp only [Function.comp_apply]
    rw [← scaleFH, fileExperts_scale cfg ex fh hk]
  have hC : candidates ex (scaleFH k fh) = candidates ex fh := by
    simp only [candidates, scaleFH, List.flatMap_map, List.map_map]
    rfl
  symm
  refine truckRemoved_congr cfg ex fh (scaleFH k fh) (by rw [hE]; exact EqvE.refl _) ?_
    (by rw [hC]; exact fun x hx => hx) (by rw [hC]; exact fun x hx hn => absurd hx hn)
    (Or.inr (by rw [hC]; exact fun x hx => hx))
  intro a b
  simp only [tieKey, unitsOf_scale]
  cases cfg.tieUnits <;> simp [Nat.mul_lt_mul_left hk]

theorem truckFactor_scale (cfg : TruckConfig) (ex : List String) (fh : FileHolders) {k : ℕ}
    (hk : 0 < k) : truckFactor cfg ex (scaleFH k fh) = truckFactor cfg ex fh := by
  unfold truckFactor
  rw [truckRemoved_scale cfg ex fh hk]

/-! ## Holders with zero units -/

/-- `b` is the file `a` with holders of zero units added at the end of its holder list. -/
def ZeroAdd (a b : String × List (String × ℕ)) : Prop :=
  ∃ z : List (String × ℕ), b.2 = a.2 ++ z ∧ ∀ p ∈ z, p.2 = 0

theorem keptHc_append (ex : List String) (hc z : List (String × ℕ)) :
    keptHc ex (hc ++ z) = keptHc ex hc ++ keptHc ex z := List.filter_append ..

theorem sum_snd_zero {l : List (String × ℕ)} (hz : ∀ p ∈ l, p.2 = 0) : (l.map Prod.snd).sum = 0 :=
  List.sum_eq_zero (fun x hx => by
    obtain ⟨p, hp, rfl⟩ := List.mem_map.mp hx
    exact hz p hp)

theorem unitsOf_zero {ex : List String} {fh1 fh2 : FileHolders} (hz : List.Forall₂ ZeroAdd fh1 fh2)
    (h : String) : unitsOf ex fh2 h = unitsOf ex fh1 h := by
  unfold unitsOf
  refine (sum_forall₂ _ (fun a b hab => ?_) hz).symm
  obtain ⟨z, hb, hz0⟩ := hab
  simp only [hb, keptHc_append, List.filter_append, List.map_append, List.sum_append]
  rw [sum_snd_zero (l := ((keptHc ex z).filter _)) (fun p hp => hz0 p
    (List.mem_filter.mp (List.mem_filter.mp hp).1).1), Nat.add_zero]

theorem lookup_getD_zero {z : List (String × ℕ)} (hz : ∀ p ∈ z, p.2 = 0) (h : String) :
    (z.lookup h).getD 0 = 0 := by
  induction z with
  | nil => rfl
  | cons p z ih =>
    obtain ⟨a, v⟩ := p
    simp only [List.lookup]
    cases h == a
    · exact ih (fun q hq => hz q (List.mem_cons_of_mem _ hq))
    · simpa using hz (a, v) List.mem_cons_self

theorem lookup_getD_append {z : List (String × ℕ)} (hz : ∀ p ∈ z, p.2 = 0)
    (k : List (String × ℕ)) (h : String) : ((k ++ z).lookup h).getD 0 = (k.lookup h).getD 0 := by
  induction k with
  | nil => exact lookup_getD_zero hz h
  | cons p k ih =>
    obtain ⟨a, v⟩ := p
    simp only [List.cons_append, List.lookup]
    cases h == a
    · exact ih
    · rfl

theorem lookup_none {k : List (String × ℕ)} {h : String} (hh : h ∉ k.map Prod.fst) :
    k.lookup h = none := by
  induction k with
  | nil => rfl
  | cons p k ih =>
    obtain ⟨a, v⟩ := p
    simp only [List.map_cons, List.mem_cons, not_or] at hh
    have : (h == a) = false := by simpa using hh.1
    simp only [List.lookup, this]
    exact ih hh.2

theorem lookup_of_mem {k : List (String × ℕ)} (hnd : (k.map Prod.fst).Nodup) {p : String × ℕ}
    (hp : p ∈ k) : k.lookup p.1 = some p.2 := by
  induction k with
  | nil => exact absurd hp List.not_mem_nil
  | cons q k ih =>
    obtain ⟨a, v⟩ := q
    rw [List.map_cons, List.nodup_cons] at hnd
    rcases List.mem_cons.mp hp with rfl | hp
    · simp [List.lookup]
    · have hne : p.1 ≠ a := fun h => hnd.1 (by rw [← h]; exact List.mem_map.mpr ⟨p, hp, rfl⟩)
      have : (p.1 == a) = false := by simpa using hne
      simp only [List.lookup, this]
      exact ih hnd.2 hp

theorem fileExperts_zero (cfg : TruckConfig) (ex : List String) (fh : FileHolders)
    (htau : 0 < cfg.tau) {hc z : List (String × ℕ)} (hnd : (hc.map Prod.fst).Nodup)
    (hz : ∀ p ∈ z, p.2 = 0) : fileExperts cfg ex fh (hc ++ z) = fileExperts cfg ex fh hc := by
  have hnk : ((keptHc ex hc).map Prod.fst).Nodup := (List.filter_sublist.map Prod.fst).nodup hnd
  unfold fileExperts
  simp only [keptHc_append]
  have hZ : ∀ p ∈ keptHc ex z, p.2 = 0 := fun p hp => hz p (List.mem_filter.mp hp).1
  have hkey := lookup_getD_append hZ (keptHc ex hc)
  generalize keptHc ex z = Z at hZ hkey
  generalize keptHc ex hc = K at hnk hkey
  have ht : ((K ++ Z).map Prod.snd).sum = (K.map Prod.snd).sum := by
    rw [List.map_append, List.sum_append, sum_snd_zero hZ, Nat.add_zero]
  rw [ht]
  generalize hT : (K.map Prod.snd).sum = T
  by_cases h0 : T = 0
  · simp [h0]
  · simp only [h0, ↓reduceIte]
    have hfil : (K ++ Z).filter (fun p => decide (cfg.tau ≤ (p.2 : ℚ) / T)) =
        K.filter (fun p => decide (cfg.tau ≤ (p.2 : ℚ) / T)) := by
      rw [List.filter_append, (List.filter_eq_nil_iff (l := Z)).mpr ?_, List.append_nil]
      intro p hp
      simp [hZ p hp, htau]
    rw [hfil]
    split_ifs
    · congr 2
      simp only [hkey]
      obtain ⟨p, hpK, hp0⟩ : ∃ p ∈ K, 0 < p.2 := by
        by_contra hc
        apply h0
        rw [← hT]
        exact sum_snd_zero (fun p hp => by
          by_contra hne
          exact hc ⟨p, hp, Nat.pos_of_ne_zero hne⟩)
      obtain ⟨b, hb⟩ := argmax_some (fun h => ((K.lookup h).getD 0, tieKey cfg ex fh h))
        (l := K.map Prod.fst) (List.ne_nil_of_mem (List.mem_map_of_mem hpK))
      rw [hb]
      refine argmax_superset _ (fun _ => rfl) hb (l2 := (K ++ Z).map Prod.fst)
        (fun x hx => by rw [List.map_append]; exact List.mem_append_left _ hx) ?_
      intro x _ hx
      rw [← keyLt_iff]
      apply keyLt_of_fst_lt
      have hmax := fst_le_of_kord_le ((argmax_spec _ _ b hb).2 p.1 (List.mem_map_of_mem hpK))
      simp only [lookup_none hx, Option.getD_none, lookup_of_mem hnk hpK, Option.getD_some] at hmax ⊢
      omega
    · rfl

theorem experts_zero (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hz : List.Forall₂ ZeroAdd fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup)
    (htau : 0 < cfg.tau) : EqvE (experts cfg ex fh1) (experts cfg ex fh2) := by
  have hF : fileExperts cfg ex fh2 = fileExperts cfg ex fh1 := fileExperts_congr (unitsOf_zero hz)
  unfold experts
  rw [hF]
  refine ⟨_, List.Perm.refl _, forall₂_filterMap _ (fun f => (f.2.map Prod.fst).Nodup)
    (fun a b hnd' hab => ?_) hz hnd⟩
  obtain ⟨z, hb, hz0⟩ := hab
  simp only [hb, fileExperts_zero cfg ex fh1 htau hnd' hz0]
  cases fileExperts cfg ex fh1 a.2
  · exact Option.Rel.none
  · exact Option.Rel.some (List.Perm.refl _)

/-- Zero units: adding holders with 0 units to the files does not change the removed holders,
for τ > 0 and `orphanShare` < 1. Holder ids are unique inside each file of `fh1`. -/
theorem truckRemoved_add_zeros (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hz : List.Forall₂ ZeroAdd fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup)
    (htau : 0 < cfg.tau) (hs : cfg.orphanShare < 1) :
    truckRemoved cfg ex fh1 = truckRemoved cfg ex fh2 := by
  have hU := unitsOf_zero (ex := ex) hz
  refine truckRemoved_congr cfg ex fh1 fh2 (experts_zero cfg ex hz hnd htau)
    (fun a b => by rw [tieKey_congr hU]) ?_ ?_ (Or.inl hs)
  · intro x hx
    rw [mem_candidates] at hx ⊢
    refine ⟨exists_forall₂ _ _ (fun a b hab hxa => ?_) hz hx.1, hx.2⟩
    obtain ⟨z, hb, _⟩ := hab
    rw [hb, List.map_append]
    exact List.mem_append_left _ hxa
  · exact fun x _ hn e he hxe => hn (mem_experts he hxe)

theorem truckFactor_add_zeros (cfg : TruckConfig) (ex : List String) {fh1 fh2 : FileHolders}
    (hz : List.Forall₂ ZeroAdd fh1 fh2) (hnd : ∀ f ∈ fh1, (f.2.map Prod.fst).Nodup)
    (htau : 0 < cfg.tau) (hs : cfg.orphanShare < 1) :
    truckFactor cfg ex fh1 = truckFactor cfg ex fh2 := by
  unfold truckFactor
  rw [truckRemoved_add_zeros cfg ex hz hnd htau hs]


/-! ## Merge of two holders -/

/-- The Truck Factor has no merge direction. The merge of `b` into `a` in
{f: a 1; g: b 1} lowers it from 2 to 1. The merge of `d` into `a` in
{f0: c 3, b 1; f1: b 2, c 2; f2: a 3, d 3} raises it from 2 to 3. -/
theorem truckFactor_no_merge_direction :
    truckFactor {} [] [("f", [("a", 1)]), ("g", [("b", 1)])] = 2 ∧
    truckFactor {} [] [("f", [("a", 1)]), ("g", [("a", 1)])] = 1 ∧
    truckFactor {} [] [("f0", [("c", 3), ("b", 1)]), ("f1", [("b", 2), ("c", 2)]),
      ("f2", [("a", 3), ("d", 3)])] = 2 ∧
    truckFactor {} [] [("f0", [("c", 3), ("b", 1)]), ("f1", [("b", 2), ("c", 2)]),
      ("f2", [("a", 3 + 3)])] = 3 := by
  decide +kernel


/-- The hypotheses of `truckRemoved_add_zeros` are needed. With `orphanShare = 1`, or with
τ = 0, a holder `z` with 0 units raises the Truck Factor of {f: a 1} from 1 to 2. -/
theorem truckFactor_add_zeros_needs_hyps :
    truckFactor { orphanShare := 1 } [] [("f", [("a", 1)])] = 1 ∧
    truckFactor { orphanShare := 1 } [] [("f", [("a", 1), ("z", 0)])] = 2 ∧
    truckFactor { tau := 0 } [] [("f", [("a", 1)])] = 1 ∧
    truckFactor { tau := 0 } [] [("f", [("a", 1), ("z", 0)])] = 2 := by
  decide +kernel

end Kota
