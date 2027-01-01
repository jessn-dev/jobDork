## Fixed — 2026-12-31 — AI answers that cannot be read are asked for again, and weak models are named

A user's hallucination rate stood near 25%. Their log said a model "did not
answer in JSON" and that the next one was asked, but not which model answered
instead, nor that the models chosen were ones we had measured as poor.

- **Asked once more.** An answer that is not JSON is asked for a second time,
  with the wanted form spelled out, before the next reader is tried. Answers
  wrapped in a code block or in the model's own reasoning are now read. One cut
  off at its length limit says so and is not repeated.
- **Weak models are named.** The AI page and the Dashboard say so when a chosen
  local model did badly in [AI-MODELS.md](AI-MODELS.md) (`gpt-oss:20b`, for one),
  with the rate and the model to use instead. Nothing is switched off.
- **Who wrote, who checked**, new on the Dashboard: the rate for each pair of
  models, and how much was never checked.
- **Problem reports say more about the AI**: the models chosen, how often each
  answered or failed and at what, and the rate of each pair. AI failures keep a
  place among the warnings however many others there are. The log says how long
  a bad answer was and why it ended, never what it said, because it can quote
  your resume and reports are public.
