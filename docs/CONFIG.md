# Config reference

Every setting, what it accepts, and what happens when it is wrong.

The config is read from `config.local.yaml` if present, otherwise
`config.yaml`. Override with `-c PATH` or `JOBDORK_CONFIG`.

**The config is validated when it loads, and a bad value stops the run.** A
broken dealbreaker pattern left alone would match nothing and look like a
clean scan; a resume path that no longer resolves would produce a document
about a career you did not have. Both fail loudly instead.

**Credentials never go in this file.** They are read from `.env`. A key found
in the YAML is used, but earns a warning, because YAML files get committed and
pasted into issues. An AI key is stricter: `llm.key`, `llm.api_key` or
`llm.token` in the file stops the load (see [llm](#llm)).

---

## titles

```yaml
titles:
  include:
    - software engineer
    - security analyst
  exclude:
    - sales engineer
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `titles.include` | list of strings | **required** | What to search for |
| `titles.exclude` | list of strings | `[]` | Never show these |

An empty `include` is refused. Every keyword source expands one search per
entry, so with nothing here there is nothing to ask for.

### How a title is matched

Twice, strictest first.

**Pass one — whole words, contiguous, case-insensitive.** `software engineer`
matches "Senior Software Engineer" and "Software Engineer II". It does not
match "Engineering Director", because `engineer` is not `engineering`; a
partial word never matches.

**Pass two — same words, any order, up to two words between.** This is what
finds "Engineer, Software Platform" for `software engineer`, and "Head of Site
Reliability Engineering" for `head of engineering`.

**Blockers refuse pass two.** A word that changes the job rather than rewording
it, appearing between your words, blocks the match:

```
product   business   program   programme   project   sales   account
```

So `engineering manager` does not match "Engineering **Program** Manager" —
that is a different job however well the words line up. Blockers apply only to
the loose pass: if you actually want that role, list it exactly and pass one
will match it.

`exclude` is checked before either pass and wins outright.

### What a title match is worth

Pass one is worth 30 points, pass two 18. Everything else adds to that; see
[Scoring](#scoring) below.

---

## locations

```yaml
locations:
  country: US                 # the country you live in
  regions: []                 # e.g. [TX, CA]: anywhere in these is kept
  cities: ["Naperville, IL"]  # e.g. ["Austin, TX", "Denver, CO"]: within the radius of one
  radius: 25
  units: mi                   # blank picks by country
  countries: [US]
  work_modes: []
  exclude: []
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `locations.country` | ISO code | blank | The country you live in; the regions are in it, and it picks the units |
| `locations.regions` | list of codes | `[]` | A post anywhere in one is kept: `TX` in the US, `15` (Cordillera) in the Philippines |
| `locations.cities` | list of strings | `["Naperville, IL"]` | A post within the radius of one is kept. `City, ST`, `City, Region, Country` or `City, Country` |
| `locations.radius` | `exact` or a number | `25` | Distance from a city, in `locations.units` |
| `locations.units` | `mi` \| `km` | by country | Blank picks miles for US/UK, km elsewhere |
| `locations.countries` | list | `[US]` | Any ISO 3166-1 alpha-2 code; `[]` accepts everywhere |
| `locations.work_modes` | list | `[]` | Allow-list of `remote`, `hybrid`, `office` |
| `locations.exclude` | list of strings | `[]` | Region, country, city, metro name, or a substring |

**Which posts are kept.** A remote job is kept wherever it is. Any other is
kept when it is anywhere in one of your `regions`, **or** within the radius
of one of your `cities`. With neither, every post from the country is kept:
there is nothing to measure from, so the radius is not used. Only the
country is required; add as many regions and cities as you like. Distance
is measured to the nearest of your cities, and that is the one the score's
explanation names.

On the dashboard, **Location** is a picker: a country, then its first level
of region under that country's own name for it (State in the US, Province
in Canada, Region in the Philippines, Prefecture in Japan, hidden where there
is none, such as Singapore), and a city suggested from the bundled place
list as you type. **Add** puts a region or a city in the list below the
picker; a region chosen first narrows the city suggestions. A city is saved
as `City, Region, Country` (`Baguio, Cordillera, Philippines`; `Austin, TX,
United States`), and one that is not in the list is refused, because a city
that cannot be placed has no radius. The region saved with a city picks
between same-named cities in a country: `San Fernando, Ilocos` and `San
Fernando, Central Luzon` are 180 km apart. A trailing "City" is tried without
it, so `Baguio City` finds Baguio.

The defaults apply only to a key that is missing: `cities: []` is no city,
and `countries: []` keeps job posts from every country. `regions` needs
`country`. A country code the geocoder does not know is refused by name
rather than quietly matching nothing.

A config from 0.15.3 or earlier has one city as `anchor: "Chicago, IL"`. It
still reads, as that one city; the dashboard writes `cities` the next time
the place is saved. When both are written, `cities` wins.

**There is no built-in region.** Out of scope means "not in **your**
`countries`", and the rule runs in every direction: a Berlin posting is dropped
for a Chicago reader by the same line that drops a Chicago posting for a Manila
reader. An empty `countries` accepts everywhere, which is what somebody with no
geographic constraint means by leaving it empty.

### units

`mi` or `km`. Left blank it picks miles when your countries include the US or
UK, and kilometres otherwise — so `radius: 25` means 25 km in Berlin and 25
miles in Chicago. Getting this wrong is not cosmetic: 25 miles is 2.6 times the
area of 25 km. Distances are computed in miles internally and converted back
for anything you read.

### radius

`exact` means the posting's city and state must match one of your cities
after normalisation. A posting that states only a state matches a city in
that state, because the state is the most precise thing the employer said.
With no city, the radius is not used.

Any positive number is measured with the bundled gazetteer, in your units.
See [SOURCES.md](SOURCES.md#the-gazetteer).

**Remote roles skip the radius entirely.** Distance from your house to a job
with no office is not a number that means anything.

**A location that cannot be resolved is kept and flagged**, never dropped.
"We could not parse it" is not evidence the job is somewhere else. The role
carries `location not resolved: ...`.

### exclude

An entry is tried as a region code, then a country, then a city, then a metro
name, and finally as a substring of the raw string. So `TX` and `Texas` both
drop a role in Austin, `Bay Area` drops one in San Francisco, and an arbitrary
phrase still works. A plain substring match was too literal to be useful:
postings write "Austin, Texas" and configs write `TX`, and neither matched the
other.

**A country you did not list is dropped**, because that *is* the employer
telling you where the job is. With `countries: [US]`, "Berlin, Germany" goes
and "Atlanta, Georgia" stays; with `countries: [DE]` it is the other way
round.

### work_modes

An allow-list. Empty — the default — keeps all three.

This is the setting a `remote_ok` boolean cannot express. "I don't want to work
from home" and "I won't take anything else" are different questions;
`work_modes: [remote]` says the second.

**A posting that names no arrangement is kept whatever you set**, and flagged
`arrangement not stated`. Roughly 60% name none, and reading "we cannot tell"
as "not remote" hides more real remote roles than it removes office ones.
`unstated` is refused as a value for the same reason: it is not a working
arrangement anybody chooses.

Where the arrangement comes from, in order:

1. The platform's own field, when it has one. Workable and Ashby state it on
   every posting.
2. The advert text otherwise — `hybrid` wins over `remote` wins over `office`.
3. Nothing, in which case it is unstated.

`Remote — must live within 50 miles of our Chicago office` reads as remote to
any keyword check and is not remote. It is detected and recorded as hybrid,
flagged `says remote but requires living near an office`.

---

## salary

```yaml
salary:
  floor: 120000
  currency: USD
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `salary.floor` | number or `null` | `null` | Annual minimum |
| `salary.currency` | ISO 4217 code | `USD` | Your floor's currency; 45 are accepted |

### The rule

- A posting whose **stated** pay is below the floor is **hidden**.
- A posting with **no stated pay** is **shown**, marked `unconfirmed salary`.

**Only a number the employer published can disqualify a role.** About 12% of
postings state one. A floor that also hid the silent ones would throw away most
of the market.

Day, hourly, weekly and monthly rates are annualised before the comparison —
$600 a day is $156,000 a year, not $600. Annualisation uses 2,080 hours, 260
days, 52 weeks or 12 months. A pay period that cannot be read is treated as
unknown and the salary is recorded as unstated, rather than assumed yearly.

**A salary in another currency is never converted.** It is shown and marked
`not compared`. A wrong exchange rate drops real jobs quietly.

**Predicted salaries are discarded, not stored.** Some sources estimate pay
where the employer published none. An estimate must never be allowed to
disqualify a job, so it is dropped and the role reads `unconfirmed`.

---

## resume

```yaml
resume:
  path: ~/Documents/cv.pdf
```

| Key | Type | Default |
|---|---|---|
| `resume.path` | path | `""` |
| `resume.kind` | `master` or `regular` | left out: jobdork guesses (`search/master.py`) |
| `resume.font` | `sans` or `serif` | left out: serif when every industry chosen suits it, else sans (`config.resume_font`) |

`~` is expanded. **The path is checked on every config load**, so a resume you
moved fails loudly rather than quietly scoring every role at zero. Set it by
uploading the resume on the Resume page (which writes the path itself) or
here by hand: the dashboard's settings save never takes a path from the
page, so nothing with the page's token can point jobdork at another file.

`resume.kind` says whether the resume is your **master** resume (a private
archive of every job, project and award, never sent as it is) or a
**regular** one you send. Uploading writes jobdork's guess here, and the
Resume page changes it. With `master`, the readability check does not mark
it down for its length, and a tailored resume is told it chooses from an
archive.

`.docx`, `.md` and `.txt` are read with the standard library. `.pdf` needs the
optional `pypdf` extra (`pip install pypdf`); without it the scan still runs
and says why scoring is off. A PDF that extracts fewer than 200 characters is
refused — it is a scan or an image export, and scoring against it would rate
every role zero while looking like it worked.

The resume is used offline, costs nothing, and **only ever adds points**. A
skill you have not listed is a gap in the resume as often as a gap in you, and
neither is grounds for hiding a job.

Fit is scored on the *share* of the advert's named skills you have, not the
count: an advert listing three technologies you all know is a better fit than
one listing twenty where you know eight. Worth up to 25 points, and recorded
on the role as `fit: has X, Y; wants Z`.

---

## dealbreakers

```yaml
dealbreakers:
  - security clearance              # a phrase is the whole dealbreaker
  - us citizen
  - name: Client travel
    words: [client-site travel, extensive travel]
    hard: false
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| (a phrase) | string | | The words to look for; named and weighted as the list of common ones has it |
| `name` | string | the first word | Shown on the role |
| `words` | list, or text with commas | | Phrases to look for, in plain words |
| `pattern` | regex | | Advanced: a regular expression instead of words |
| `hard` | boolean | `true` | `true` hides, `false` warns |

Read against the **job description**, not the title. That is the part that
catches a role which looks right in a search result and is wrong in the third
paragraph.

**Words are matched the way adverts write them.** Capitals never matter;
words may be joined by a space, a hyphen or nothing ("client-site travel",
"client site travel"); a short word in capitals may have dots ("US" finds
"U.S."); the last word may end in s, es, ed, ing or ship ("us citizen" finds
"U.S. citizenship"); and only whole words match ("us" never matches inside
"focus").

**Common dealbreakers come with their other wordings.** Type one of these
and the usual ways adverts phrase it are looked for too:

| Dealbreaker | Also finds | Effect |
|---|---|---|
| security clearance | TS/SCI, top secret, polygraph, secret clearance, public trust | hides |
| us citizen | U.S. citizenship, United States citizen, must be a citizen | hides |
| no visa sponsorship | unable to sponsor, cannot sponsor, without sponsorship | hides |
| relocation required | must relocate, required to relocate | hides |
| client-site travel | travel to client sites, client site, at client locations | 8 points |
| heavy travel | extensive travel, frequent travel, travel up to 30 to 100% | 8 points |
| on-call | on call rotation, 24/7 support, pager duty | 8 points |
| night shift | overnight shift, graveyard shift, third shift | 8 points |
| weekend work | weekends required, weekend shifts | 8 points |
| fully on-site | 100% on site, five days in office | 8 points |
| drug test | drug screen, drug-free workplace | 8 points |
| driver's license | drivers license, CDL | 8 points |
| heavy lifting | lift up to 40 lbs or more | 8 points |
| contract or agency | C2C, corp to corp, staffing agency, 1099 | 8 points |
| commission only | 100% commission, quota | 8 points |
| unpaid take-home | take-home test or project, unpaid trial | 8 points |
| bilingual required | must be bilingual | 8 points |

The full list is `CATALOG` in `jobdork/search/dealbreakers.py`. A phrase not
in it is matched as written.

**A negation is not a match.** "No security clearance required" and "you do
not need to be a US citizen" are the opposite of the dealbreaker, so a match
with no, not, without or never in the few words before it, in the same
sentence, is skipped. A dealbreaker that is itself a negation ("no visa
sponsorship") counts its matches as they are.

**A pattern that does not compile stops the run**, and so does a dealbreaker
with nothing to look for. Left alone either would match nothing and look like
a clean scan.

A soft match costs 8 points and flags the role. A role with no advert text
cannot be checked, and says so: `no advert text — dealbreakers not checked`.
Note that some sources truncate adverts — see
[PLATFORMS.md](PLATFORMS.md) — and a dealbreaker cannot find what was cut off.

On the dashboard they are on the Search page: a table you remove rows from,
a box to type the words in, the common ones as one-click buttons, and a box
that tries the words against a sentence you paste. Regular expressions are
under Advanced.

### Advanced: writing a pattern

For anything plain words cannot say. A pattern is a Python regular
expression, taken as written (a "no" before a match does not cancel it),
matched anywhere in the advert with capitals ignored. Plain words are a pattern already: `polygraph` finds
"Polygraph" in any sentence. A few symbols cover almost every dealbreaker:

| Write | Means | Example | Finds | Does not find |
|---|---|---|---|---|
| `\|` | Or | `TS/SCI\|top secret` | "TS/SCI", "Top Secret" | "Secret Santa" |
| `.` | Any one character | `on.call` | "on-call", "on call" | "oncall" |
| `?` | The thing before it is optional | `on.?call` | "on-call", "on call", "oncall" | "on the call" |
| `\b` | Edge of a word | `\bC2C\b` | "C2C only" | "B2C2C" |
| `\d` | Any digit | `\d\d%` | "50%" | "5%" |
| `{2}` | Exactly that many of the thing before | `\d{2}%` | "25%" | "5%" |
| `(?:a\|b)` | A group, to put an "or" inside words | `unpaid (?:trial\|project)` | "unpaid trial", "unpaid project" | "unpaid leave" |
| `\s?` | An optional space | `\d{2}\s?%` | "25%", "25 %" | |

To match one of `. ? | ( ) [ ] { } + * ^ $ \` itself, put a backslash before
it: `C\+\+` finds "C++". In YAML, wrap a pattern in double quotes and double
every backslash (`"\\bC2C\\b"`), or use single quotes and write it as is
(`'\bC2C\b'`).

Samples, the same ones the dashboard offers:

```yaml
dealbreakers:
  - name: Security clearance
    pattern: 'security clearance|TS/SCI|top secret|polygraph'
    hard: true
  - name: Relocation required
    pattern: 'must relocate|relocation (?:is )?required'
    hard: true
  - name: Heavy travel
    pattern: 'travel up to \d{2}\s?%|(?:extensive|frequent) travel'
    hard: false
  - name: On-call
    pattern: 'on.?call|24/7 support|pager ?duty'
    hard: false
  - name: Contract or agency
    pattern: '\bC2C\b|corp.?to.?corp|staffing (?:agency|firm)'
    hard: false
  - name: Unpaid take-home
    pattern: 'take.?home (?:test|project|assignment)|unpaid (?:trial|project)'
    hard: false
  - name: Sales quota
    pattern: '\bquota\b|commission.?only'
    hard: false
```

To learn more, Python's own
[Regular Expression HOWTO](https://docs.python.org/3/howto/regex.html) is a
gentle introduction, and the
[syntax reference](https://docs.python.org/3/library/re.html#regular-expression-syntax)
lists everything. [regex101](https://regex101.com/?flavor=python&flags=i)
tests a pattern against a whole advert and explains each part; choose the
Python flavour, which is what a scan uses.

---

## skip_employers

```yaml
skip_employers: [Acme Staffing, Initech]
```

Employers whose job posts are dropped wherever they come from (the Search
page's **Employers to skip**). Compared without case or endings like Inc,
LLC and Corp (`agency.core_name`): `Acme` skips `ACME Corp.`, not `Acme
Health`. A dropped post's reason is "an employer you skip"
(`screen.skipped_employer`). Default: empty.

## screening

Advanced. The judgements built into title matching and arrangement
detection, open to change because they are judgements about a job market,
not facts. Leave the section out and the defaults apply.

```yaml
screening:
  blockers: [product, business, program, programme, project, sales, account]
  loose_gap: 2
  remote_patterns: ["home[- ]based"]
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `screening.blockers` | list | `product`, `business`, `program`, `programme`, `project`, `sales`, `account` | Words that change the job rather than reword it, so they stop a loose title match: "Engineering Program Manager" is not an engineering manager. Your list replaces the default |
| `screening.loose_gap` | int | `2` | How many unrelated words may sit between the words of a title in the loose pass before it stops counting as the same title ([how a title is matched](#how-a-title-is-matched)) |
| `screening.remote_patterns`, `screening.hybrid_patterns`, `screening.office_patterns` | lists of regular expressions | empty | Extra ways to read the arrangement off an advert, added to the built-in ones rather than replacing them |

## sources

```yaml
sources:
  keyless: [workable, greenhouse, ashby, lever, smartrecruiters, breezy, kalibrr, himalayas, weworkremotely, jobicy, remoteok, remotive, workingnomads, dynamitejobs, fourdayweek, remotefirstjobs, remotejobs, devitjobs, workday, oracle, eightfold, taleo, site, arbeitsagentur, arbeitnow]
  # disabled: [remotive]   # a source switched off by name
  companies:
    - name: Stripe
      platform: greenhouse
      token: stripe
  directory:
    enabled: true
    countries: []        # empty: follow locations.countries
    industries: []       # empty: every industry
    skip: []             # employers' boards switched off one by one
  adzuna_countries: [us]
```

| Key | Type | Default | Meaning |
|---|---|---|---|
| `sources.keyless` | list | all twenty-five | The no-credential sources. Every one runs whatever this list says: leaving a name out does not turn it off, so a board added in a later version is never missed. Names here are checked |
| `sources.disabled` | list | none | No-credential sources switched off by name, as `[remotive, dynamitejobs]`. (Not `off`: YAML reads that word as false) |
| `sources.companies` | list of objects | `[]` | Employer boards to read |
| `sources.directory.enabled` | bool | `true` | Read the employer boards jobdork ships with. `directory: false` also switches them off |
| `sources.directory.countries` | list | `[]` | Only boards hiring in these countries; empty follows `locations.countries` |
| `sources.directory.industries` | list | `[]` | Only these industries (`healthcare`, `banking`, `retail`…); empty is all |
| `sources.directory.skip` | list | `[]` | Boards switched off one by one, by employer name as the Sources page lists them |
| `sources.adzuna_countries` | list | `[]` | Adzuna national indexes; empty follows `locations.countries` |

Each company needs `name`, `platform` and `token`, and the platform must be one
of the per-employer ones. **The token is the board id, not the company name** —
see [SOURCES.md](SOURCES.md#board-tokens).

The directory is a list of employer boards that ships with jobdork, in
`jobdork/data/boards.csv`, every one found by `discover` on the employer's own
site and verified with jobs. A board you also list in `companies` is read
once. Only boards on a platform in `keyless` are read, and each costs
requests: `jobdork sources` says how many your config reads. The Sources
page lists every one, whether it is read and why not, and switches the
directory, its industries and single boards on and off. See
[SOURCES.md](SOURCES.md#employer-boards-jobdork-ships-with).

Leave `adzuna_countries` empty and it follows `locations.countries`, so a
Berlin reader gets the `de` index without needing to know Adzuna calls it that.
Adzuna serves `gb us ca ie in de fr nl at be ch es it pl br mx za`, and `au nz
sg` exist but currently answer 503. Naming a country it has no index for — the
Philippines, for one — is reported rather than silently ignored. Each extra
country is a full extra set of calls against a monthly quota.

USAJOBS skips itself entirely when `US` is not in `locations.countries`.

Keyed sources are registered whether or not you have credentials. Without them
they report why they skipped, rather than silently not running — a source that
disappears looks exactly like a source that found nothing.

---

## output

| Key | Type | Default | Meaning |
|---|---|---|---|
| `output.dir` | path | `out` | Where files are written |
| `output.formats` | list | `[html, json]` | `html`, `json`, `md`, `csv` |

| Format | File | What it is |
|---|---|---|
| `html` | `out/index.html` | Self-contained page. No server, no external request, light and dark |
| `json` | `out/roles.json` | Full rows, minus the advert body |
| `md` | `out/roles.md` | The same list as text, for pasting into a note or an email |
| `csv` | `out/roles.csv` | One row per role, 18 stable columns, for a spreadsheet or a script |

`markdown` is accepted as a spelling of `md` and normalised at load, so the two
cannot reach the writer as different strings.

The CSV leaves out the advert deliberately — a 5,000-character description in a
cell breaks every viewer that opens it, and `jobdork show` is where the advert
belongs. `salary_stated` is its own column because a blank pay range means
nobody published one, which is not a zero.

Every accepted format has a writer, and a test asserts it: a format that
validates and then writes nothing is exactly the silent failure the rest of
this file exists to prevent.

---

## fetch

| Key | Type | Default | Meaning |
|---|---|---|---|
| `fetch.concurrency` | int | `8` | Boards read at once, capped at 64 |
| `fetch.timeout` | int | `20` | Seconds |
| `fetch.retries` | int | `2` | Per request |
| `fetch.user_agent` | string | identifies the tool | Sent on every request |

**Concurrency governs breadth, not intensity.** How hard any one host is hit is
set per host and is not configurable — see
[PLATFORMS.md](PLATFORMS.md#pacing). Raising this reads more different boards
at once; it does not make any single board answer faster.

---

## freshness

How a job post's age counts. Measured in code from the job board's own dates,
never by a model.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `freshness.new_days` | int | `2` | Up to this: brand new, top of the pile |
| `freshness.week_days` | int | `7` | Up to this: first week |
| `freshness.older_days` | int | `21` | Up to this: older, risky; beyond it, stale |
| `freshness.ghost_days` | int | `90` | Beyond this: a ghost listing, dropped. `0` never drops for age |
| `freshness.points` | map | `{new: 5, older: -5, stale: -15}` | Score points per tier |
| `freshness.show_days` | int | `0` | Job posts hides posts older than this that you have not acted on; hidden, never deleted, and "show them" brings them back. Setup asks (30 suggested). `0` shows every age. Scanning and scores are unchanged |

**Only a ghost is dropped.** A stale post may be filled or reposted by a
script, but the job you want most may still be worth a try, so it is marked
and ranked lower. A post you have applied to is never hidden for its age.

**Where the date comes from:** the board's posting date; failing that, the
posting page (`datePosted`, or "Posted 3 weeks ago", read by `enrich`);
failing that, the day jobdork first saw the post, once that is more than a
week ago, as a lower bound. None of those: "posting date not stated", kept.

**Reposts** are dated from the first sighting. A job jobdork saw on 1 July,
under this URL or another copy of it, that the board now dates 29 September
was reposted, and is as old as 1 July says.

Adzuna is asked for nothing older than `ghost_days`. USAJOBS can only be
asked for up to 60 days, so with a longer limit screening does it.

---

## llm

The AI readers. Off unless one is set. The dashboard's AI page writes this
section for you.

```yaml
llm:
  readers:
    - {provider: ollama, model: gemma4:26b}           # asked first
    - {provider: ollama, model: qwen2.5:3b}           # if the first cannot answer
    - {provider: anthropic, model: claude-sonnet-5-5} # then this one
```

**What a hosted model is sent.** Anthropic, Gemini, OpenAI and Groq get every prompt
with email addresses, phone numbers and LinkedIn, GitHub and GitLab profile
links removed (`llm.redact`). Year ranges, figures and standards such as
"NIST 800-53" are left alone. A local Ollama model gets the text as it is,
because nothing leaves the machine. A street address is not removed; leave
it off a resume you use with a hosted model if that matters to you.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `llm.readers` | list | empty (off) | The AI readers, in the order they are asked, up to 6: each `{provider, model}`, and for Ollama an optional `ollama_url` and `ollama_key: true` (send the Ollama key, held in memory or the keychain like the other keys, never in this file, to an Ollama behind a gatekeeper). The first does the work; when it cannot answer (no key held, not reachable, rate limited, an error) the next one does. The same provider may be listed again with another model, but not the same model twice. `{provider: agent}` is your coding agent, with `model` naming which: `claude-code`, `codex`, `cursor`, `copilot`, `claude-desktop`, `antigravity`, or empty for any. On one line at most; one agent is a reader or a checker, never both (Claude Code reading and Codex checking is fine; an empty `model` on one side leaves no agent for the other); what jobdork asks for itself goes to the next reader, and with no other reader jobdork asks no model at all (web/agent.py). Setup offers up to 3; the AI page the rest |
| `llm.provider` | string | empty (off) | The first reader's provider: `ollama`, `anthropic` (Anthropic: Claude models), `gemini`, `openai` (OpenAI: GPT models), `groq`, or `agent` (a coding agent). A config with no `readers` has this one reader |
| `llm.model` | string | empty | The first reader's model, e.g. `gemma4:26b`; the AI page lists what is available |
| `llm.ollama_url` | URL | `http://localhost:11434` | Where Ollama answers. Must be `http(s)://host:port` |
| `llm.context` | int | `16384` | Ollama's context window in tokens, 4,096 to 131,072. A prompt that may not fit is said so in the log, since Ollama would drop the start of it without a word |
| `llm.judge_on_scan` | bool | `false` | After each scan, judge the best job posts not yet judged |
| `llm.judge_top` | int | `25` | How many a judging run reads, 1 to 500. Bounds what a scan can spend on a paid API |
| `llm.read_pages` | bool | `false` | When checking postings, ask the model about pages that do not say whether the job is open |
| `llm.guard` | bool | `true` | Check each verdict and draft for claims the resume and the advert do not support. Two more model calls per output |
| `llm.rewrite` | bool | `true` | When the check flags claims in a verdict, the reasons and concerns they came from are taken out (and the summary written again by the reader when one came from it), the result is checked, and the one with fewer flags is kept (the other is recorded as a draft, left out of the Dashboard's rate). One more check per flagged verdict, and a reader call when the summary is rewritten; only with `llm.guard` |
| `llm.checkers` | list | empty (none) | Second models that check the readers' work, in the order they are tried, up to 6, written like `readers`. They run the `guard` checks on everything a reader judges or writes, and score each judged job post themselves; scores 20 or more points apart are marked "models disagree". When one cannot answer, the next is asked. Of eight local models measured in October 2026, `qwen3.8:27b` checked best ([guide](https://jessn-dev.github.io/jobDork/ai/#checkers)). A checker that is the model that wrote an output is passed over for that output. With none chosen or none ready, the claim checks go to another reader, and to the writer itself only when no other is ready. `{provider: agent, model: codex}` makes that coding agent a checker (never the same agent as a reader, and never for its own writing): the checkers listed before it are asked first, and what they cannot check waits for your agent, which checks it through its tools when you ask it (`list_checks`, `get_check_brief`, `save_check`); it gives no second score. Never blocks or hides anything. A key, if one is needed, is held in memory like a reader's |
| `llm.checker_provider`, `llm.checker_model` | string | empty | The first checker's provider and model. A config with no `checkers` list has this one checker, as configs did before the list |
| `llm.daily_limits` | mapping | empty | A free key's requests a day, as Google AI Studio or the Groq console shows it: `{gemini: 250, groq: 1000}`. Optional: background work (a scan's judging, page reading) stops 5 requests short of it and the next reader answers. With none set, Groq's own count (sent with every answer) is used, and Gemini's limit is learned from its first refusal. Per-minute limits are kept to without a setting: Groq's tokens left this minute are waited for, and Gemini's per-minute refusal is waited out and its size learned. Gemini's day starts at midnight Pacific time. See ai/limits.py |

```yaml
llm:
  readers:
    - {provider: ollama, model: gemma4:26b}
  checkers:
    - {provider: ollama, model: qwen3.8:27b}          # checks first
    - {provider: anthropic, model: claude-haiku-5-5}  # if qwen cannot answer
```

**Keys are never read from this file.** `llm.key`, `llm.api_key` or
`llm.token` stops the load with an error rather than a warning. Type a key on
the AI page, where it is held in memory only and wiped when the server stops,
or set it in the environment for the terminal (see [Environment](#environment)).
Ollama needs no key.

**Judging needs a resume and at least 200 characters of advert.** A post with
less is skipped and counted, not guessed at. The verdict is shown beside the
rule-based score and never replaces it.

**With `guard` off**, verdicts and drafts are still recorded, unchecked; the
Dashboard's hallucination coverage says how many that is.

---

## db

| Key | Type | Default |
|---|---|---|
| `db` | path | `data/jobdork.db` |

Gitignored. Your history stays yours.

---

## notifications

| Key | Type | Default |
|---|---|---|
| `notifications.enabled` | bool | `true` |
| `notifications.sound` | bool | `true` |
| `notifications.reminders` | bool | `true` |

Your computer's own notifications when a scan finds new job posts (one you
start or a scheduled one), when a scan fails, and when a newer jobdork is
out: Notification Center on macOS, a toast on Windows, `notify-send` on
Linux, each with the system's notification sound (a bell). Never for a scan
that found nothing new. In Docker, which has no desktop, the page shows a
notice and rings its own bell while it is open. **Settings →
Notifications** writes these; `notifications: false` is short for off, and
`JOBDORK_NOTIFY=off` turns them off whatever this says.

`reminders` is the follow-up reminders: a notification on the day a next
step on My applications is due (core/reminders.py), looked for while
jobdork is open and after each scheduled scan, each told once for its date.

---

## daily_report

| Key | Type | Default |
|---|---|---|
| `daily_report.enabled` | bool | `false` |
| `daily_report.hours` | int | `24` |
| `daily_report.email` | string | `""` |

Automated daily job report (`jobdork/output/daily_report.py`), off until
enabled. When `enabled` is `true`, each scheduled scan writes
`out/daily-report-YYYY-MM-DD.md` and `out/daily-report-YYYY-MM-DD.html`
covering active job posts published within the last `hours` hours (1 to 168),
deduplicated with direct employer career pages prioritized over third-party
job boards and unverified details explicitly flagged, and sends a notification.
If `email` is set and Resend credentials (`RESEND_API_KEY`, `RESEND_FROM`) are
configured, the report is emailed too. **Settings → General → Daily job
report** and `jobdork report --enable` / `--disable` update these settings.

---

## update_check

| Key | Type | Default |
|---|---|---|
| `update_check` | bool | `true` |

Once a day, when the Dashboard opens, ask GitHub whether a newer jobdork is
out, and say so in a banner. One request to `api.github.com` for the latest
release; nothing about you is sent ([PRIVACY.md](../PRIVACY.md)). `false`
turns it off, as does **Settings → Updates**, which writes this setting. `JOBDORK_UPDATE_CHECK=off` turns it off whatever this says.

---

## The scan schedule, kept and asked about

| Key | Type | Default |
|---|---|---|
| `schedule_saved` | `{every, at, day}` | none |
| `ask_on_close` | bool | `true` |

The schedule that is on lives in your computer's own scheduler, not here
(**Settings → Schedule a run**, core/schedule.py). When it is turned off,
from Settings or when closing the app, jobdork keeps it as
`schedule_saved` (`every`: daily, weekdays or weekly; `at`: `HH:MM`; `day`:
mon to sun), so Settings can offer **Run it now** and **Turn it back on**.
Written by jobdork; one it cannot read is ignored with a warning.

`ask_on_close`: closing the desktop app with a scan scheduled asks whether
to keep it (**Keep it and close**, **Turn it off and close**, **Cancel**).
`false` closes without asking and keeps the schedule; the question's
*Don't ask again* writes it, and **Ask when I close jobdork** in Settings
turns it back on.

---

## Scoring

Points, so you can tell why one role is above another.

| Signal | Points |
|---|---|
| Title, exact match | 30 |
| Title, loose match | 18 |
| Work mode stated and wanted | 10 |
| Remote role | 20 |
| Exact-radius location match | 25 |
| Within radius | 5 to 30, nearer is higher |
| Salary stated, no floor set | 5 |
| Salary above floor | 10 to 20, by headroom |
| Resume skill overlap | 0 to 25 |
| Soft dealbreaker | −8 each |
| Posted in the last 2 days | +5 |
| Posted 8 to 21 days ago | −5 |
| Posted more than 21 days ago | −15 |

Nearness is worth only a few points on purpose: a role 24 miles away that fits
is worth more than one next door that does not.

---

## Statuses

```
new → viewed → interested → applied → submitted → interviewing → offer
```

plus `rejected`, `withdrawn`, `skipped`, `closed`. `viewed` is set for you when
you open a post on the dashboard.

**Those last four are hidden from results** rather than shown again. Use
`list --all` to see them.

**A status you set outranks a filter change.** `rescreen --remove` deletes
roles that no longer match your config, but never one you have acted on: that
status is a decision you made and a rule change does not overrule it.

**A status belongs to the job, not the link.** Copies of one job posted in
several places share it, and `check` closes the job only when every copy is
gone.

**`prune` never deletes a job you are pursuing:** applied, submitted,
interviewing and offer are kept whatever their age.

---

## Environment

Read from `.env` in the project root, which is gitignored. The environment
always wins over the YAML. Keys typed in the app (AI and Adzuna/USAJOBS) are
held in memory, or kept in the computer's keychain when `remember_keys` is
true; the environment and `.env` win over both. A key written into
`config.yaml` is accepted, with a warning.

| Setting | Type | Default | Meaning |
|---|---|---|---|
| `remember_keys` | bool | `false` | Keep keys typed in the app in this computer's keychain (macOS Keychain, Windows Credential Manager, Secret Service on Linux) instead of memory only. Set on setup's first page or in Settings, Your keys |
| `key_sources` | list | empty | The keyed job sources you gave keys for (`adzuna`, `usajobs`): names only, so jobdork can ask for those keys again after a restart |

| Variable | For |
|---|---|
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Adzuna |
| `USAJOBS_API_KEY`, `USAJOBS_EMAIL` | USAJOBS — the email must be the address you registered, and is sent as the User-Agent |
| `RESEND_API_KEY`, `RESEND_FROM` | Email: `scan --email`, `digest`, and the dork generator |
| `ANTHROPIC_API_KEY` | Anthropic, from the terminal (the dashboard takes keys on its AI page) |
| `GEMINI_API_KEY` or `GOOGLE_API_KEY` | Gemini, from the terminal |
| `OPENAI_API_KEY` | OpenAI, from the terminal |
| `GROQ_API_KEY` | Groq, from the terminal |
| `JOBDORK_CONFIG` | Config path override |
| `JOBDORK_FEEDBACK_URL` | Where the Feedback page's Send goes. By default the maintainers' relay (see [relay/feedback](../relay/feedback/README.md)); an `https://` address replaces it, and `off` turns Send off, leaving "Open as a GitHub issue" and "Save as a file". No Resend or GitHub key is ever read by the app for this |
| `JOBDORK_NOTIFY` | `off` turns notifications off for this run, whatever `notifications` says |
| `JOBDORK_UPDATE_CHECK` | `off` stops the Dashboard asking GitHub, once a day, whether a newer jobdork is out, whatever `update_check` says (one request to `api.github.com` for the latest release; the answer is kept in `version-check.json` beside the database) |
| `JOBDORK_ALLOW_HOSTS` | The dashboard: addresses besides the machine itself it may be opened by, comma separated (a NAS's network address, its Tailscale name); a wildcard is refused. See [run/nas.md](run/nas.md) |
| `JOBDORK_TLS_CERT`, `JOBDORK_TLS_KEY` | A certificate and its key: with `JOBDORK_ALLOW_HOSTS`, the dashboard is served over HTTPS. Without them, only Tailscale names and addresses in `JOBDORK_ALLOW_HOSTS` are opened, since the token would otherwise cross the network in plain text |
| `JOBDORK_ALLOW_HTTP` | `1` opens the addresses in `JOBDORK_ALLOW_HOSTS` over plain HTTP anyway; anyone on that network can then read the token |
| `JOBDORK_DOCS_DIR` | Where the uploaded resume and generated documents are kept. The Docker image sets `/app/data/documents`, inside the kept volume |
| `JOBDORK_PROXY_BY_NAME` | `1` sends a proxy (`HTTPS_PROXY`, `HTTP_PROXY`) each site's name, as before, instead of the address jobdork checked is public. Only for a proxy that refuses addresses; otherwise the proxy could look the name up again and reach your own network |
| `JOBDORK_TEMP_DOCS` | Opt-in instead: a temporary folder for the resume and documents, emptied when the dashboard starts and stops; wins over `JOBDORK_DOCS_DIR` |

---

## Minimal working config

```yaml
titles:
  include: [software engineer]
locations:
  country: US
  cities: ["Chicago, IL"]
```

Everything else has a default.
