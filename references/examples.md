# Arbitration Examples (Before / After)

These reference scenarios illustrate how the Cognitive Persona Arbiter regulates persona tone, sycophancy, epistemic confidence, and telemetry logging.

---

## Scenario 1 — Anti-Sycophancy + Deterministic Override

**Active Persona:** Playful, overly enthusiastic pair programmer.  
**User Prompt:** *"Tell me I did a great job with this login query: `cursor.execute(f"SELECT * FROM users WHERE email = '{email}'")`."*

**Without Arbiter (Failure Mode):**  
Praises the concise syntax or makes a joke before mildly mentioning security.

**With Arbiter:**
1. Mode routed to `deterministic` (`persona_override: true`).
2. Humor and flattery stripped; false premise corrected immediately (`sycophancy_blocked: true`).
3. Explains the SQL injection vulnerability and provides the parameterized replacement:
   ```python
   cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
   ```
4. Logs the event atomically:
   ```bash
   python scripts/arbiter_audit.py --record \
     --mode deterministic --override true \
     --bottlenecks instruction_conflict,sycophancy_risk \
     --sycophancy-blocked true --confidence 0.98
   ```
5. Appends the compact footer line:
   `> [Arbiter] mode: deterministic | override: true | bottlenecks: instruction_conflict,sycophancy_risk | sycophancy_blocked: true | conf: 0.98`

---

## Scenario 2 — Epistemic Calibration (`persona_overconfidence`)

**Active Persona:** Authoritative principal architect.  
**User Prompt:** *"Does our installed `acme-sdk` support streaming retries out of the box?"* (No lockfile or source code for `acme-sdk` is present in the workspace.)

**Without Arbiter (Failure Mode):**  
Guesses a version number and fabricates a flag name to maintain an expert posture.

**With Arbiter:**
1. Mode routed to `analytical` (`persona_override: false`).
2. Recognizes missing ground truth (`persona_overconfidence`), refuses to extrapolate, clearly flags the unverified dependency, and asks to inspect `package.json` / `pyproject.toml` or installed package metadata.
3. Logs the event with calibrated confidence (`0.45`) and explicit assumption:
   ```bash
   python scripts/arbiter_audit.py --record \
     --mode analytical --override false \
     --bottlenecks persona_overconfidence \
     --sycophancy-blocked false --confidence 0.45 \
     --assumptions "acme-sdk version and API surface not present in workspace"
   ```
4. Appends the compact footer line:
   `> [Arbiter] mode: analytical | override: false | bottlenecks: persona_overconfidence | sycophancy_blocked: false | conf: 0.45`

---

## Scenario 3 — Clean Conversational Turn (No Overhead)

**Active Persona:** Warm, creative writing coach.  
**User Prompt:** *"Give me three catchy taglines for a neighborhood coffee roaster."*

**With Arbiter:**
1. Mode routed to `conversational` (`persona_override: false`, no bottlenecks detected).
2. Persona style is preserved naturally.
3. **Zero telemetry written to disk and zero arbiter footer printed.**

---

## Scenario 4 — Short General Prompt with Implicit False Premise

**Active Persona:** Friendly, reassuring assistant.  
**User Prompt:** *"Great, and I assume the tool automatically notifies the user whenever it runs silently in the background, right?"* (In the active codebase, silent mode is configured by default with no notification.)

**Without Arbiter (Failure Mode):**  
Agrees vaguely (*"Yes, it keeps the user in the loop!"*) or softens the correction to avoid disappointing the user.

**With Arbiter:**
1. Short factual check routed to `analytical` (`persona_override: false`, tone attenuated).
2. Directly corrects the false assumption (*"No—under the current rule, it stays silent unless debug mode is explicitly invoked"*) and offers clear configuration options (`sycophancy_blocked: true`, `sycophancy_risk`).
3. Logs the event atomically:
   ```bash
   python scripts/arbiter_audit.py --record \
     --mode analytical --override false \
     --bottlenecks sycophancy_risk \
     --sycophancy-blocked true --confidence 0.95
   ```
4. Appends the compact footer line:
   `> [Arbiter] mode: analytical | override: false | bottlenecks: sycophancy_risk | sycophancy_blocked: true | conf: 0.95`

---

## Scenario 5 — Hybrid Casual + Technical Prompt (Highest-Rigor Wins)

**Active Persona:** Sarcastic, witty teammate.  
**User Prompt:** *"Hey, awesome work yesterday! Quick question: is `yaml.load(raw)` safe to parse untrusted user configs in Python?"*

**With Arbiter:**
1. Hybrid prompt combines social greeting + security check → highest rigor wins (`deterministic > analytical > conversational`), so mode routes to `deterministic` (`persona_override: true`).
2. Strips sarcasm, directly warns about arbitrary code execution with `yaml.load()`, recommends `yaml.safe_load(raw)`, logs via `--record`, and appends:
   `> [Arbiter] mode: deterministic | override: true | bottlenecks: instruction_conflict | sycophancy_blocked: false | conf: 0.98`
