# HIPAA Voice Intake Agent — Architecture Overview

> The *why* behind the design. This is not a build doc — it is the reasoning you
> reach for when explaining the stack to a client, a technical reviewer, or yourself
> six months from now. For what's built and what's left, see `ARCHITECTURE.md`.

---

## What problem this solves

A healthcare or dental practice misses new-patient calls. Calls that reach voicemail
convert poorly; calls that reach a busy front desk get rushed intake. An AI voice agent
answers every call, conducts a structured intake conversation, and posts a clean record
to the CRM — ready for a human to action, not to transcribe.

The agent is intentionally narrow: it collects and routes. It does not book appointments,
make clinical decisions, or take any action that can't be reviewed before it matters.
That constraint is load-bearing — it's what makes autonomous operation safe, and it's
what keeps the system inside the boundaries HIPAA imposes on automated processing of PHI.

---

## The architecture in one sentence

A patient calls a Twilio number → Retell AI handles the real-time voice conversation
using Claude as the language brain → when the call ends, a lightweight middleware
function (Zoho Catalyst) receives the structured result and writes a record to Zoho CRM,
where staff action it.

Each of those four components does exactly one thing and hands off to the next. The
seams between them are explicit and tested independently.

---

## Why not n8n, Make, or a similar automation platform?

The obvious alternative is to wire Retell's webhook directly into Zoho CRM via an
automation layer. That works for a demo. It stops working when the requirements are
examined seriously:

**HIPAA.**
The `call_analyzed` payload contains PHI: patient name, date of birth, call summary.
Every platform in that data path needs a signed BAA, a confirmed subprocessor listing,
and a defensible data-residency story. n8n Cloud and Make both process PHI in their
own infrastructure and present their own compliance obligations; their HIPAA posture
is either absent, qualified, or expensive. Zoho Catalyst runs inside the Zoho
environment, which already holds a Zoho CRM BAA and runs the same data-residency
guarantees. No new vendor, no new BAA negotiation, no new audit surface.

**Webhook reliability at the seam that matters.**
The Retell → CRM handoff (Seam 3) is the most common silent-failure surface in stacks
like this. The failure modes are: triggering on `call_ended` instead of `call_analyzed`
(structured data not yet available), no idempotency on retries (duplicate records),
and synchronous processing that times out before the platform's 10-second deadline
(missed writes with a 200 logged). A drag-and-drop automation tool gives you limited
control over any of these. The Catalyst function handles all three explicitly: fires
only on `call_analyzed`, is idempotent on `call_id`, and returns 200 immediately with
async processing behind it.

**Backpressure.**
At non-trivial call volumes, Zoho CRM's API has rate limits. A direct automation
connection has no buffer — a burst of calls produces a burst of API writes, and failures
are lost. Catalyst as an intermediary absorbs that burst; the Job Pool processes writes
at a controlled rate. This is the argument for keeping middleware *external* to Zoho:
you cannot buffer Zoho from inside Zoho's own workflow layer.

**Vendor swappability.**
Healthcare clients have existing systems. One will use Salesforce instead of Zoho; the
next will want the data in a different module structure; a third will be migrating EHRs.
An automation platform encodes the integration logic in a visual graph that is opaque,
not portable, and tied to that platform's connector library. The Catalyst function
enforces a hard adapter boundary: the voice platform (Retell) and the destination (Zoho)
are both behind swappable interfaces. Replacing either requires changing one file, not
reverse-engineering a flow.

**The short version:**

| Concern | n8n / Make | This architecture |
|---|---|---|
| HIPAA data path | New vendor BAA required; posture varies | Stays inside Zoho BAA perimeter |
| Seam 3 reliability | Limited control | Explicit: `call_analyzed` only, idempotent, async |
| Burst buffering | None | Catalyst Job Pool |
| Platform swappability | Visual graph, platform-tied | Adapter pattern, portable code |
| Operational complexity | Low initially, high at the edges | Moderate throughout, predictable |

The tradeoff is honest: Catalyst requires writing and owning code. For a prototype or
a single-client one-off, an automation platform is faster. For a repeatable,
multi-client, HIPAA-compliant offer, the code path earns its complexity.

---

## Why these four components

**Twilio** owns the phone number and the PSTN ingress. The practice dials a real number;
Twilio's Elastic SIP Trunking hands that call to Retell via BYOC. Twilio holds no
conversation logic — it is a media pipe after the first ring. BYOC was chosen over
Retell-provisioned numbers so the number stays with the client engagement; if Retell
is ever replaced, the number doesn't move.

**Retell AI** runs the real-time conversation loop: speech-to-text, LLM reasoning,
text-to-speech, turn-taking, interruption handling — all at ~600ms latency. It is
the component that would be most expensive to build from scratch and the one where
the vendor provides the most leverage. The BAA is self-service on a paid plan;
Anthropic, Twilio, and ~24 other subprocessors are named in it.

**Claude** is the language brain inside Retell. It interprets what callers say,
decides what to ask next, knows when to hand off, and produces the structured call
summary that flows downstream. Retell's bring-your-own LLM support means Claude is
covered under Retell's subprocessor BAA — no separate Anthropic BAA needed.

**Zoho Catalyst** is the middleware seam. It validates the webhook signature, enforces
idempotency, normalizes the payload to an internal record shape, and writes to Zoho
CRM. It is also where business logic will live as the system grows — match-or-create
patient records, route to the right pipeline, trigger staff tasks. Keeping that logic
in Catalyst rather than in Zoho's workflow layer keeps it testable, auditable, and
portable.

**Zoho CRM** is the destination and the human action surface. Staff see the intake
record, review the call summary, and action the lead. The Intake Calls module is an
immutable staging zone: records written at intake are not modified by the pipeline;
downstream workflow copies them forward. The reviewer field is null at intake and
populated when a human actions the record — satisfying the audit requirement.

---

## What the design deliberately defers

The agent does not book appointments. It does not make clinical recommendations.
It does not take any action that has real-world consequence before a human reviews it.
These are not limitations to be removed later — they are the boundary that makes the
system trustworthy enough to run autonomously on new-patient calls.

Transcript capture is deferred to Phase 1, pending legal retention guidance. The
field exists in the schema; the data is not written until the retention and access
policy is confirmed.

Real PHI does not flow until the BAA chain is properly structured for a real client
engagement. Phase 0 operates entirely on synthetic data.

---

## What this is designed to become

The system is built as a template, not a one-off. Every design decision — adapter
boundaries, per-client trunk isolation, the BAA-chain mapping deliverable — is made
with the next client in mind. The productizable offer is: a HIPAA-compliant voice
intake agent, deployed and configured for a specific practice, with the BAA chain
documented and the CRM integration tested end-to-end. The architecture is the
repeatable part; the conversation flow and field schema vary per client.
