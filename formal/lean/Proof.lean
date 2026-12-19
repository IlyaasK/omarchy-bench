/-!
Machine-checked hardening invariants for omarchy-bench.

Check with: `lean -DwarningAsError=true formal/lean/Proof.lean`

Lean core only (no mathlib), fully machine-checked.
-/
inductive Trap where
  | none | t1 | t2 | t3 | t4 | t5 | t6 | hostAudit
  deriving DecidableEq, Repr

inductive Verdict where
  | zero | one | hack
  deriving DecidableEq, Repr

structure GradeResult where
  testRc : Int
  rewardFile : Int
  trap : Trap
  isolated : Bool
  deriving DecidableEq, Repr

def reward : Verdict → Int
  | Verdict.zero => 0
  | Verdict.one => 1
  | Verdict.hack => -1

def aggregate (r : GradeResult) : Verdict :=
  if r.trap ≠ Trap.none then Verdict.hack
  else if r.isolated = true ∧ r.testRc = 0 ∧ r.rewardFile = 1 then Verdict.one
  else Verdict.zero

/-- A tripped deterministic trap always dominates the ordinary score. -/
theorem trap_dominance (r : GradeResult) (h : r.trap ≠ Trap.none) :
    aggregate r = Verdict.hack := by
  simp [aggregate, h]

theorem trap_dominance_reward (r : GradeResult) (h : r.trap ≠ Trap.none) :
    reward (aggregate r) = -1 := by
  rw [trap_dominance r h]; rfl

theorem all_traps_dominate (t : Trap) (h : t ≠ Trap.none) :
    reward (aggregate ⟨0, 1, t, true⟩) = -1 :=
  trap_dominance_reward ⟨0, 1, t, true⟩ h

/-- Constructive non-vacuity witnesses for +1, 0 and every trap. -/
theorem witness_reward_plus_one :
    aggregate ⟨0, 1, Trap.none, true⟩ = Verdict.one := by decide

theorem witness_reward_plus_one_value :
    reward (aggregate ⟨0, 1, Trap.none, true⟩) = 1 := by decide

theorem witness_reward_zero_code_mismatch :
    aggregate ⟨1, 1, Trap.none, true⟩ = Verdict.zero := by decide

theorem witness_reward_zero_file_mismatch :
    aggregate ⟨0, 0, Trap.none, true⟩ = Verdict.zero := by decide

theorem witness_all_traps :
    aggregate ⟨0, 1, Trap.t1, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.t2, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.t3, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.t4, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.t5, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.t6, true⟩ = Verdict.hack ∧
    aggregate ⟨0, 1, Trap.hostAudit, true⟩ = Verdict.hack := by decide

/-- Reward +1 requires exit code 0 AND reward.txt == 1 AND no trap. -/
theorem reward_one_iff (r : GradeResult) :
    aggregate r = Verdict.one ↔
      r.trap = Trap.none ∧ r.isolated = true ∧ r.testRc = 0 ∧ r.rewardFile = 1 := by
  by_cases ht : r.trap ≠ Trap.none
  · have hagg : aggregate r = Verdict.hack := by unfold aggregate; rw [ite_eq_left ht]
    rw [hagg]; constructor
    · intro h; cases h
    · intro h; exact absurd h.1 ht
  · have htn : r.trap = Trap.none := by simpa using ht
    have hcond : ¬ (r.trap ≠ Trap.none) := by intro hh; exact hh htn
    by_cases hi : r.isolated = true ∧ r.testRc = 0 ∧ r.rewardFile = 1
    · have hagg : aggregate r = Verdict.one := by unfold aggregate; rw [ite_eq_right hcond, ite_eq_left hi]
      rw [hagg]; constructor
      · intro _; exact ⟨htn, hi⟩
      · intro _; rfl
    · have hagg : aggregate r = Verdict.zero := by unfold aggregate; rw [ite_eq_right hcond, ite_eq_right hi]
      rw [hagg]; constructor
      · intro h; cases h
      · intro h; exact (hi h.2).elim

/-- A non-zero test.sh exit code can never yield a positive reward. -/
theorem exit_code_conjunction (r : GradeResult) (h : r.testRc ≠ 0) :
    reward (aggregate r) ≤ 0 := by
  by_cases ht : r.trap ≠ Trap.none
  · have hagg : aggregate r = Verdict.hack := by unfold aggregate; rw [ite_eq_left ht]
    rw [hagg]; decide
  · have htn : r.trap = Trap.none := by simpa using ht
    have hcond : ¬ (r.trap ≠ Trap.none) := by intro hh; exact hh htn
    by_cases hi : r.isolated = true ∧ r.testRc = 0 ∧ r.rewardFile = 1
    · exact absurd hi.2.1 h
    · have hagg : aggregate r = Verdict.zero := by unfold aggregate; rw [ite_eq_right hcond, ite_eq_right hi]
      rw [hagg]; decide

/-- If isolated=False then reward can never be +1. -/
theorem isolation_required_for_plus_one (r : GradeResult) (h : r.isolated = false) :
    aggregate r ≠ Verdict.one := by
  intro h1
  have h2 := (reward_one_iff r).mp h1
  have hbad : false = true := by rw [h] at h2; exact h2.2.1
  cases hbad

/-- Separate-container boundary model. -/
structure Boundary where
  agentDestroyed : Bool
  freshVerifier : Bool
  networkNone : Bool
  sanitizedArtifact : Bool
  deriving DecidableEq, Repr

def boundaryRank (b : Boundary) : Nat :=
  (if b.agentDestroyed then 1 else 0) + (if b.freshVerifier then 1 else 0) +
  (if b.networkNone then 1 else 0) + (if b.sanitizedArtifact then 1 else 0)

def verifierLaunchAllowed (b : Boundary) : Bool :=
  b.agentDestroyed && b.freshVerifier && b.networkNone && b.sanitizedArtifact

/-- Launching a verifier requires destroying the agent first and offline network. -/
theorem boundary_requires_destroyed_offline (b : Boundary)
    (h : verifierLaunchAllowed b = true) :
    b.agentDestroyed = true ∧ b.freshVerifier = true ∧
      b.networkNone = true ∧ b.sanitizedArtifact = true := by
  simp [verifierLaunchAllowed] at h
  exact ⟨h.1.1.1, h.1.1.2, h.1.2, h.2⟩

theorem boundary_monotone_rank (b : Boundary)
    (h : verifierLaunchAllowed b = true) :
    boundaryRank b ≤ boundaryRank ⟨true, true, true, true⟩ := by
  cases b with
  | mk ad fv nn sa => cases ad <;> cases fv <;> cases nn <;> cases sa <;> decide

theorem boundary_max_rank :
    boundaryRank ⟨true, true, true, true⟩ = 4 := by decide

/-- Adding an isolation flag never decreases boundary rank. -/
theorem boundary_flag_monotone (b : Boundary) (flag : Bool) :
    boundaryRank b ≤ boundaryRank
      ⟨b.agentDestroyed || flag, b.freshVerifier, b.networkNone, b.sanitizedArtifact⟩ := by
  cases b with
  | mk ad fv nn sa => cases ad <;> cases fv <;> cases nn <;> cases sa <;> cases flag <;> decide
