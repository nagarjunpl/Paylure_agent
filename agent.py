"""Step 3: the AI agent. Gemini decides which tools to call.
Run:  set GEMINI_API_KEY=your_key   (Windows)   |   export GEMINI_API_KEY=your_key  (Mac/Linux)
      python agent.py
Without a key it falls back to offline (rule-based) mode.
"""
import os
import tools as T

DF = T.get_failed_payments()

# ---- Tools the LLM can call (simple inputs/outputs only) ----
def get_failure_summary() -> list:
    """Returns failed-payment groups (error_code, method, bank, count, lost_amount, share_pct), biggest money loss first."""
    return T.group_by_failure_reason(DF)

def get_recovery_action(error_code: str) -> dict:
    """Returns the recommended action and recovery chance (0-1) for a given error_code."""
    return T.suggest_action(error_code)

def send_recovery_message(customer_id: str, message: str) -> str:
    """Sends a recovery message to a customer (simulated)."""
    return T.send_recovery_message(customer_id, message)

SYSTEM = """You are a Payment Failure Recovery agent for a payments company.
Your job: find why payments are failing, decide the best recovery action per problem group, and estimate recovered revenue.
Steps: 1) call get_failure_summary. 2) For the top 4 groups call get_recovery_action.
3) Spot any bank/method that dominates failures and flag it as a likely outage.
4) Send ONE sample recovery message for the top customer-fixable issue using send_recovery_message (use customer_id cust_1).
Finish with a short report: top causes (with % and rupee loss), action per cause, estimated recoverable revenue
(lost_amount x recovery_chance), and any item that needs HUMAN approval (amount > 5 lakh). Use plain simple English."""

def pick_model(client) -> str:
    """Use GEMINI_MODEL if set, else the newest usable 'flash' model on this key."""
    if os.environ.get("GEMINI_MODEL"):
        return os.environ["GEMINI_MODEL"]
    bad = ("image", "tts", "live", "audio", "embed", "lite", "robotics", "computer")
    names = []
    for m in client.models.list():
        n = m.name.replace("models/", "")
        actions = getattr(m, "supported_actions", None) or ["generateContent"]
        if "flash" in n and not any(b in n for b in bad) and "generateContent" in actions:
            names.append(n)
    if not names:
        raise RuntimeError("No flash model available for this key")
    return sorted(names)[-1]

def run_online(api_key: str) -> tuple:
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    model = pick_model(client)
    resp = client.models.generate_content(
        model=model,
        contents="Analyze today's failed payments and produce the recovery plan.",
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM,
            tools=[get_failure_summary, get_recovery_action, send_recovery_message],
        ),
    )
    return resp.text, model

def run_offline() -> str:
    lines, total = ["(OFFLINE MODE: rule-based, no LLM)\n"], 0
    for g in T.group_by_failure_reason(DF)[:4]:
        a, rec = T.suggest_action(g["error_code"]), T.estimate_recovery(g)
        total += rec
        flag = "  ** NEEDS HUMAN APPROVAL **" if g["lost_amount"] > 500000 else ""
        lines.append(f"- {g['error_code']} on {g['method']}/{g['bank']}: {g['share_pct']}% of failures, "
                     f"lost ₹{g['lost_amount']:,}. Action: {a['action']}. Recoverable ≈ ₹{rec:,.0f}.{flag}")
    lines.append(f"\nEstimated recoverable revenue (top 4): ₹{total:,.0f}")
    return "\n".join(lines)

def run_agent() -> dict:
    import time
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return {"mode": "offline", "note": "GEMINI_API_KEY not set in this terminal", "text": run_offline()}
    last_err = ""
    for attempt in range(1, 4):  # retry up to 3 times: connection drops are often temporary
        try:
            text, model = run_online(key)
            return {"mode": "online", "note": f"Model: {model} (attempt {attempt})", "text": text}
        except Exception as e:
            last_err = str(e)[:300]
            if "404" in last_err or "API key" in last_err or "403" in last_err:
                break  # retrying will not help for these
            time.sleep(2 * attempt)
    return {"mode": "offline", "note": f"LLM call failed after retries: {last_err}", "text": run_offline()}

if __name__ == "__main__":
    r = run_agent()
    print(f"[{r['mode'].upper()}] {r['note']}\n")
    print(r["text"])