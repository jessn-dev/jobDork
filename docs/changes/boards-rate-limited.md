## Fixed — 2026-12-28 — The weekly board check no longer drops employers that only told it to slow down

The Monday check of the built-in employer boards removes a board that has shown
no jobs for three weeks. It counted "rate limited" as no jobs. Workday turned
away more of its requests each week, and by 2026-12-21 it proposed removing 192
of 420 boards, 162 of them only because they were rate limited: Accenture,
Adobe, AT&T and other employers that are still hiring.

A board whose host refused the request is now kept and listed as failing. One
that answers with no jobs, or no longer exists, is still removed after three
weeks.

The list also takes the newest result for each board from the five weekly
checks waiting since November (#181, #186, #189, #196, #198), so 332 of the
420 boards have fresh job counts and countries, and none is removed.
