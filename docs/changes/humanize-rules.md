## Changed — 2026-12-28 — Ollama-tuned humanizer rules for AI-written resumes, letters and reviews

Tightened the shared writing rules appended to AI prompts (`humanize.RULES`)
for local Ollama models (Gemma and Qwen): anchored rules to JSON text values
only, added positive sentence-structure and rhythm targets, banned
participle-tail clauses (", resulting in...", ", thereby...", ", ensuring...",
", demonstrating..."), throat-clearing openers and corporate buzzwords, and
synced the post-generation tell checker (`humanize.PATTERNS`) to flag them.
