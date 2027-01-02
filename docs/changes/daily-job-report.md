## Added — 2027-01-01 — Optional automated daily job report

Users can now enable or disable an automated daily job report from **Settings**,
`config.yaml`, or the CLI (`jobdork report --enable` / `--disable`):

- **Scheduled delivery and notification.** Off by default. When enabled, every
  scheduled scan writes `out/daily-report-YYYY-MM-DD.md` and `.html` and sends
  a notification when the report is ready (clicking it opens the report dialog).
  A one-click **Schedule weekdays at 8:00 AM** button in **Settings** (or
  `jobdork report --enable --weekdays-8am`) configures the recurring weekday
  schedule.
- **Last 24 hours, active posts only.** Filters out closed and settled listings
  and keeps postings published within the configured window (default 24 hours,
  up to 168 hours).
- **Deduplicated, employer career pages first.** Collapses duplicate listings
  and prefers the direct employer career page copy over third-party job boards,
  grouping direct employer pages above job boards.
- **Key qualifications and unverified flags.** Lists required/preferred
  certifications, matched and missing resume skills, and AI notes, while
  explicitly flagging unstated salary, unstated work arrangement, missing
  posting dates, short adverts, staffing agency posts, aggregator listings
  missing from the employer's own board, and flagged AI claims.
