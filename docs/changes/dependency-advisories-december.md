## Security — 2026-12-28 — pypdf 7.4.2, OpenSSL and filelock updated for published advisories

- **pypdf 6.21.4 to 7.4.2** (CVE-2026-150312): a crafted PDF could make it use
  very large amounts of memory. jobdork reads your resume with it, in the app,
  the CLI and the Docker image. The lowest version accepted is now 7.2.0,
  where it is fixed.
- **The Docker image's base** moves to the current `python:3.14-alpine`, for
  OpenSSL's CVE-2026-124709, and the image now also installs Alpine's fixed
  busybox (CVE-2026-124747) and sqlite (CVE-2026-119586), which that base does
  not carry yet.
- **filelock 4.2.4 to 4.7.0** (30 advisories, fixed by 4.3.0). Only CI's tools
  use it; it is in no installer and not in the image. CI's Python 3.10 test job
  keeps 4.1.0, because filelock 4.3.0 and later need Python 3.11.
- **Pillow 13.0.0** has an advisory with no fixed release yet
  (CVE-2026-137940, a crash in `ImageMath`). The security check accepts that
  one advisory, with the reason beside it in `docker.yml`: the build uses
  Pillow only to resize jobdork's own icon, never calls `ImageMath`, and the
  app does not import Pillow.

These advisories had stopped the `security` and `image` checks, and so every
pull request, since December.
