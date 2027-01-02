import Kota.TruckProps
import Kota.Doa

/-!
# Truck Factor with given experts (DOA authors)

Follows `kota.metrics.core.truck_factor` with the `experts` argument: the experts of a file
are given by a map from the file name (`experts.get(f, ())`), less the excluded holders. Only
files with kept units count. The candidates are the holders of any file and the given experts,
less the excluded holders. The greedy loop and the tie key are those of `Kota.Truck`.
-/

namespace Kota

/-- The experts of each file, by file name. -/
abbrev ExpertMap := String → List String

/-- A file with kept units (`_kept_files`). -/
def keptFile (ex : List String) (f : String × List (String × ℕ)) : Bool :=
  ((keptHc ex f.2).map Prod.snd).sum != 0

/-- The given experts of every file with kept units, in file order, as sets. -/
def expertsX (ex : List String) (X : ExpertMap) (fh : FileHolders) : List (List String) :=
  (fh.filter (keptFile ex)).map (fun f => (X f.1).dedup.filter (fun h => !(ex.contains h)))

/-- The candidates: the holders of any file and the given experts, less the excluded holders. -/
def candidatesX (ex : List String) (X : ExpertMap) (fh : FileHolders) : List String :=
  ((fh.flatMap (fun f => f.2.map Prod.fst) ++ (expertsX ex X fh).flatten).dedup).filter
    (fun h => !(ex.contains h))

/-- The removed holders, in removal order, with the given experts. -/
def truckRemovedX (cfg : TruckConfig) (ex : List String) (X : ExpertMap) (fh : FileHolders) :
    List String :=
  let E := expertsX ex X fh
  if E.length = 0 then [] else
    let C := candidatesX ex X fh
    tfLoop E E.length cfg.orphanShare (tieKey cfg ex fh) C.length C []

/-- Truck Factor with the given experts. -/
def truckFactorX (cfg : TruckConfig) (ex : List String) (X : ExpertMap) (fh : FileHolders) : ℕ :=
  (truckRemovedX cfg ex X fh).length

/-- The expert map of the DOA authors of a change table. -/
noncomputable def doaMap (k m : ℝ) (ex : List String) (fc : FileChanges) : ExpertMap :=
  fun f => ((fileAuthors k m ex fc).lookup f).getD []

/-- Truck Factor with DOA authors as experts. -/
noncomputable def truckRemovedDoa (cfg : TruckConfig) (k m : ℝ) (ex : List String)
    (fc : FileChanges) (fh : FileHolders) : List String :=
  truckRemovedX cfg ex (doaMap k m ex fc) fh

/-! ## Empty input -/

theorem truckRemovedX_nil (cfg : TruckConfig) (ex : List String) (X : ExpertMap) :
    truckRemovedX cfg ex X [] = [] := by
  simp [truckRemovedX, expertsX]

theorem truckFactorX_nil (cfg : TruckConfig) (ex : List String) (X : ExpertMap) :
    truckFactorX cfg ex X [] = 0 := by
  simp [truckFactorX, truckRemovedX_nil]

/-! ## Order -/

/-- `fh2` is `fh1` with the files in another order and the holders of each file in another
order; each file keeps its name. -/
def FilePermN {β : Type} (l1 l2 : List (String × List β)) : Prop :=
  ∃ l', l1.Perm l' ∧ List.Forall₂ (fun a b => a.1 = b.1 ∧ a.2.Perm b.2) l' l2

theorem FilePermN.filePerm {fh1 fh2 : FileHolders} (h : FilePermN fh1 fh2) : FilePerm fh1 fh2 :=
  let ⟨fh', h1, h2⟩ := h
  ⟨fh', h1, h2.imp (fun _ _ h => h.2)⟩

theorem keptFile_perm (ex : List String) {a b : String × List (String × ℕ)} (h : a.2.Perm b.2) :
    keptFile ex a = keptFile ex b := by
  unfold keptFile keptHc
  rw [((h.filter _).map _).sum_eq]

theorem dedup_filter_perm {l1 l2 : List String} (h : ∀ x, x ∈ l1 ↔ x ∈ l2) (p : String → Bool) :
    (l1.dedup.filter p).Perm (l2.dedup.filter p) :=
  ((List.perm_ext_iff_of_nodup (List.nodup_dedup _) (List.nodup_dedup _)).mpr
    (fun x => by simp only [List.mem_dedup, h])).filter p

theorem expertsX_forall₂ (ex : List String) {X1 X2 : ExpertMap}
    (hX : ∀ f x, x ∈ X1 f ↔ x ∈ X2 f) {l1 l2 : FileHolders}
    (h : List.Forall₂ (fun a b => a.1 = b.1 ∧ a.2.Perm b.2) l1 l2) :
    List.Forall₂ List.Perm (expertsX ex X1 l1) (expertsX ex X2 l2) := by
  induction h with
  | nil => exact List.Forall₂.nil
  | @cons a b t1 t2 hab _ ih =>
    unfold expertsX at ih ⊢
    rw [List.filter_cons, List.filter_cons, keptFile_perm ex hab.2]
    split
    · simp only [List.map_cons]
      refine List.Forall₂.cons ?_ ih
      rw [← hab.1]
      exact dedup_filter_perm (hX a.1) _
    · exact ih

theorem expertsX_eqv (ex : List String) {X1 X2 : ExpertMap} (hX : ∀ f x, x ∈ X1 f ↔ x ∈ X2 f)
    {fh1 fh2 : FileHolders} (hp : FilePermN fh1 fh2) :
    EqvE (expertsX ex X1 fh1) (expertsX ex X2 fh2) := by
  obtain ⟨fh', h1, h2⟩ := hp
  exact ⟨expertsX ex X1 fh', (h1.filter _).map _, expertsX_forall₂ ex hX h2⟩

theorem mem_expertsX {ex : List String} {X : ExpertMap} {fh : FileHolders} {e : List String}
    (he : e ∈ expertsX ex X fh) {x : String} (hx : x ∈ e) : ex.contains x = false := by
  obtain ⟨f, _, rfl⟩ := List.mem_map.mp he
  simpa using (List.mem_filter.mp hx).2

theorem mem_candidatesX {ex : List String} {X : ExpertMap} {fh : FileHolders} {x : String} :
    x ∈ candidatesX ex X fh ↔ ((∃ f ∈ fh, x ∈ f.2.map Prod.fst) ∨
      ∃ e ∈ expertsX ex X fh, x ∈ e) ∧ ex.contains x = false := by
  simp only [candidatesX, List.mem_filter, List.mem_dedup, List.mem_append, List.mem_flatMap,
    List.mem_flatten, Bool.not_eq_eq_eq_not, Bool.not_true]

theorem candidatesX_nodup (ex : List String) (X : ExpertMap) (fh : FileHolders) :
    (candidatesX ex X fh).Nodup :=
  (List.nodup_dedup _).filter _

theorem eqv_mem_iff {E1 E2 : List (List String)} (h : EqvE E1 E2) (x : String) :
    (∃ e ∈ E1, x ∈ e) ↔ ∃ e ∈ E2, x ∈ e := by
  obtain ⟨E', h1, h2⟩ := h
  have e1 : (∃ e ∈ E1, x ∈ e) ↔ (∃ e ∈ E', x ∈ e) := by simp only [h1.mem_iff]
  rw [e1]
  exact ⟨exists_forall₂ _ _ (fun a b hab hx => hab.mem_iff.mp hx) h2,
    exists_forall₂ _ _ (fun a b hab hx => hab.mem_iff.mpr hx) h2.flip⟩

/-- Order: a permutation of the files and of the holders inside each file, and the given
experts of each file in any order, do not change the removed holders or their order. -/
theorem truckRemovedX_perm (cfg : TruckConfig) (ex : List String) {X1 X2 : ExpertMap}
    (hX : ∀ f x, x ∈ X1 f ↔ x ∈ X2 f) {fh1 fh2 : FileHolders} (hp : FilePermN fh1 fh2) :
    truckRemovedX cfg ex X1 fh1 = truckRemovedX cfg ex X2 fh2 := by
  have hE := expertsX_eqv ex hX hp
  have hT : tieKey cfg ex fh1 = tieKey cfg ex fh2 := tieKey_congr (unitsOf_perm hp.filePerm)
  have hmem : ∀ x, x ∈ candidatesX ex X1 fh1 ↔ x ∈ candidatesX ex X2 fh2 := fun x => by
    rw [mem_candidatesX, mem_candidatesX, holders_mem_perm hp.filePerm, eqv_mem_iff hE]
  have hlen : (expertsX ex X1 fh1).length = (expertsX ex X2 fh2).length := hE.length_eq
  unfold truckRemovedX
  simp only
  rw [← hlen]
  split_ifs with h0
  · rfl
  · have hn1 := candidatesX_nodup ex X1 fh1
    have hsub : ∀ x ∈ candidatesX ex X1 fh1, x ∈ candidatesX ex X2 fh2 := fun x hx => (hmem x).mp hx
    rw [← hT]
    exact tfLoop_sim hE _ _ (fun _ => rfl) (fun _ => rfl) (fun _ _ => Iff.rfl) _ _ _ _ _ le_rfl
      (hn1.subperm hsub).length_le hn1 (candidatesX_nodup ex X2 fh2) hsub
      (fun x hx hn => absurd ((hmem x).mpr hx) hn)
      (fun e he h hh _ => mem_candidatesX.mpr ⟨Or.inr ⟨e, he, hh⟩, mem_expertsX he hh⟩)
      (Or.inr fun x hx => (hmem x).mpr hx)

theorem truckFactorX_perm (cfg : TruckConfig) (ex : List String) {X1 X2 : ExpertMap}
    (hX : ∀ f x, x ∈ X1 f ↔ x ∈ X2 f) {fh1 fh2 : FileHolders} (hp : FilePermN fh1 fh2) :
    truckFactorX cfg ex X1 fh1 = truckFactorX cfg ex X2 fh2 := by
  unfold truckFactorX
  rw [truckRemovedX_perm cfg ex hX hp]

/-! ## Order with DOA authors -/

theorem lookup_perm_keys {β : Type} {l1 l2 : List (String × β)} (hp : l1.Perm l2)
    (hnd : (l1.map Prod.fst).Nodup) (f : String) : l1.lookup f = l2.lookup f := by
  induction hp with
  | nil => rfl
  | cons x _ ih =>
    obtain ⟨a, b⟩ := x
    simp only [List.map_cons, List.nodup_cons] at hnd
    simp only [List.lookup, ih hnd.2]
  | swap x y l =>
    obtain ⟨a, b⟩ := x
    obtain ⟨c, d⟩ := y
    simp only [List.map_cons, List.nodup_cons, List.mem_cons, not_or] at hnd
    have hca : c ≠ a := hnd.1.1
    by_cases hfa : f = a
    · subst hfa
      have : (f == c) = false := by simpa using fun h => hca h.symm
      simp [List.lookup, this]
    · have : (f == a) = false := by simpa using hfa
      simp [List.lookup, this]
  | trans p1 _ ih1 ih2 =>
    rw [ih1 hnd, ih2 ((p1.map Prod.fst).nodup_iff.mp hnd)]

theorem lookup_forall₂ {β : Type} {R : β → β → Prop} {l1 l2 : List (String × β)}
    (h : List.Forall₂ (fun a b => a.1 = b.1 ∧ R a.2 b.2) l1 l2) (f : String) :
    Option.Rel R (l1.lookup f) (l2.lookup f) := by
  induction h with
  | nil => exact Option.Rel.none
  | @cons a b _ _ hab _ ih =>
    obtain ⟨x, u⟩ := a
    obtain ⟨y, v⟩ := b
    obtain ⟨hxy, huv⟩ := hab
    simp only at hxy huv
    subst hxy
    by_cases hf : f = x
    · subst hf; simp only [List.lookup, beq_self_eq_true]; exact Option.Rel.some huv
    · have : (f == x) = false := by simpa using hf
      simp only [List.lookup, this]; exact ih

/-- With the file names unique, a permutation of the files and of the changes inside each file
gives the same authors of each file, as sets. -/
theorem doaMap_perm (k m : ℝ) (ex : List String) {fc1 fc2 : FileChanges} (hp : FilePermN fc1 fc2)
    (hnd : (fc1.map Prod.fst).Nodup) (f x : String) :
    x ∈ doaMap k m ex fc1 f ↔ x ∈ doaMap k m ex fc2 f := by
  obtain ⟨fc', h1, h2⟩ := hp
  unfold doaMap
  rw [lookup_fileAuthors, lookup_fileAuthors, lookup_perm_keys h1 hnd]
  have hr := lookup_forall₂ h2 f
  generalize List.lookup f fc' = o1 at hr ⊢
  generalize List.lookup f fc2 = o2 at hr ⊢
  cases hr with
  | none => simp
  | some hab => simpa using mem_authors_perm k m ex hab x

/-- Order: a permutation of the files and of the holders inside each file, in the change
table and in the units table, does not change the removed holders with DOA experts. The file
names of the change table are unique (a Python dict). -/
theorem truckRemovedDoa_perm (cfg : TruckConfig) (k m : ℝ) (ex : List String)
    {fc1 fc2 : FileChanges} (hc : FilePermN fc1 fc2) (hnd : (fc1.map Prod.fst).Nodup)
    {fh1 fh2 : FileHolders} (hp : FilePermN fh1 fh2) :
    truckRemovedDoa cfg k m ex fc1 fh1 = truckRemovedDoa cfg k m ex fc2 fh2 :=
  truckRemovedX_perm cfg ex (doaMap_perm k m ex hc hnd) hp

end Kota
