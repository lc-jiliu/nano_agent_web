# 🎤 Nano-Agent Pitch & Demo Guide

## 30-Second Pitch

Nano-Agent is an AI system that doesn’t assume resources are free—it **thinks, acts, and spends under budget**.

Every step the agent takes—calling an API, fetching data, or running a model—has a price. The agent decides in real time whether that action is worth paying for.

We connect this to **USDC micropayments on Arc via Circle Gateway**, enabling sub-cent transactions per action.

In our demo:
- the agent runs 400+ steps  
- spends ~$0.24  
- earns ~$0.27  
- and stays profitable  

This model is impossible on Ethereum due to gas costs, but works on Arc.

**We’re not just building smarter agents—we’re building agents that operate inside an economy.**

---

## 🎬 Live Demo Walkthrough

### Step 1 — Open the dashboard

http://127.0.0.1:4402/dashboard

What to highlight:
- live step execution  
- budget consumption in real time  
- decision flow (plan → gather → verify → synth → polish)

---

### Step 2 — Show the economy view

http://127.0.0.1:4402/economy

Highlight:
- per-service spending (data, LLM, verification)  
- total spent vs earned  
- net margin (positive)  
- average cost per action (~$0.0005)

Say:

“Each row here is a priced API call—the agent is literally paying to think.”

---

### Step 3 — Show agent identities

http://127.0.0.1:4402/identities

Explain:
- each agent has its own wallet  
- earns and spends independently  
- builds reputation over time  

Say:

“This is not one AI—it’s a small economy of cooperating agents.”

---

### Step 4 — Explain the payment flow

request → 402 Payment Required  
→ agent signs payment  
→ settlement via Circle Gateway  
→ retry → paid response  

Say:

“We’re using HTTP 402 as a native payment primitive for APIs.”

---

### Step 5 — Show the economics

416 steps  
$0.24 spent  
$0.27 earned  
+15% margin  

Then compare:

Same workload on Ethereum → ~$834 gas  
On Arc → $0.24  

Pause here.

---

### Step 6 — Close

“AI agents only scale if they can operate under real economic constraints.  
Arc makes those constraints cheap enough to matter.”

---

## 🧠 Optional One-Line Closer

“This is what happens when AI meets a real-time API economy.”
