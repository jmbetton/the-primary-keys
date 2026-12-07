# Project plan

Agreed plan for the ECO 395M final project. Work is tracked in issues [#1–#12](https://github.com/jmbetton/the-primary-keys/issues); this file is the reference for how the pieces fit together.

**Updated 2026-12-01 (Krueger's design, from class):** each report's text is read with
**PyMuPDF**, page by page. Any page with too few characters (a scanned image) goes through
**Tesseract OCR** instead. The text is then split by **our own chunker** (with overlap),
embedded with **Vertex AI `gemini-embedding-001`**, and stored in Postgres + pgvector along
with each file's name and metadata. The backlog runs **once, locally**. After that
everything runs **on Google Cloud**: two scheduled jobs pick up new or changed reports and
process only those. Every stage sits behind a small function so any part (OCR engine,
chunker, embedding model, storage, database) can be swapped later without touching the
others. This replaces the Document AI Layout Parser version of this plan.

## Context

The final project (presentations **Sat Dec 12**, 1–3pm) must load data into a database,
analyze and visualize it, and use one technology not covered in homework. AI use is
allowed on this project. The group (repo
[`jmbetton/the-primary-keys`](https://github.com/jmbetton/the-primary-keys), public,
collaborators `jmbetton`, `RamyL2022`, `Rhamnos`) picked:

- **Data:** LBNL "Queued Up" interconnection-queue data (already in the repo as
  `data/grid-queue-data.csv`: 38,201 rows, 30 columns; **7,666 PJM rows**).
- **Text corpus:** PJM System Impact Study (SIS) reports, one per project.
- **New technology:**
  - **Vertex AI embeddings** (`gemini-embedding-001`) turn each chunk into a vector
  - **pgvector** stores the vectors and runs the similarity search
  - **PyMuPDF + Tesseract** read the reports, with a per-page quality check
  - **Cloud Scheduler + Cloud Run jobs** keep the database up to date automatically
- **Database:** Postgres + pgvector. Local Docker for development and the backlog run,
  then **Cloud SQL** once the backlog is loaded.
- **Dashboard:** Streamlit.
- **Question:** *Among PJM projects that reached a System Impact Study, are projects
  whose reports describe major network upgrades more likely to withdraw?*

**Checked 2026-11-24:**
- **Join key works.** LBNL `q_id` uses PJM queue positions (`AD2-038`). The report URL
  is `https://www.pjm.com/pjmfiles/pub/planning/project-queues/impact_studies/<id lowercased, no dash>_imp.{pdf|htm}`.
- **Coverage.** A 48-project sample from queues W1–AH1 found a report for 6/6
  operational, 6/7 active and 17/34 withdrawn projects, and 0/4 from AH1. Expect about
  2,000–2,800 reports from queues ~W1–AG1 (about 4,300 PJM rows).

**Checked 2026-12-01** (14 reports found for 30 random W1–AG1 queue IDs):
- 8–71 pages each (median 16), about 0.7 MB per file, all PDF. Every page had a text
  layer (at least ~1,300 characters per page), so Tesseract should rarely be needed.
  The check stays in for robustness.
- Full corpus estimate: ~2,300 reports, ~50,000 pages, ~1.7 GB of files.
- **How often PJM posts:** the newest "last modified" date among the downloaded reports is
  Jan 2023. PJM's old one-project-at-a-time process ended with these queues, so this
  folder now changes only when a report is revised. New reports under PJM's new
  cycle process come out in large batches months apart, on a different page.

## Repo layout (target)

```
the-primary-keys/
  README.md               # the graded report + rerun instructions
  requirements.txt
  Dockerfile              # ONE image for the backlog run and both cloud jobs (Python + tesseract-ocr)
  docker-compose.yml      # local Postgres (pgvector/pgvector:pg17) for development + the backlog run
  .env.example            # DB + GCP + pipeline settings template; real .env gitignored
  data/grid-queue-data.csv            # existing
  sql/schema.sql
  code/
    db.py                 # get_connection() from .env (local Docker or Cloud SQL); registers pgvector
    storage.py            # list / read / write report files in a local folder OR a gs:// bucket
    load_queue.py         # LBNL CSV -> projects table
    fetch_reports.py      # JOB 1 (weekly): PJM site vs. storage -> download only new/changed files
    extract_text.py       # PyMuPDF per page; thin pages -> Tesseract; HTML -> BeautifulSoup
    chunk_text.py         # heading-aware chunks with overlap
    embed_chunks.py       # Vertex AI embeddings (documents + queries)
    process_reports.py    # JOB 2 (daily): storage vs. documents table -> extract, chunk, embed, write
    pipeline.py           # backlog run: load -> fetch -> process, with --limit
    upgrade_queries.py    # the upgrade-category query texts (shared by analysis + app)
    similar_reports.py    # doc-to-doc similarity from chunk vectors
    analysis.py           # SECOND entry point: tagging + withdrawal comparison + charts
    eval_retrieval.py     # labeled-query check of the vector search
  app.py                  # THIRD entry point: streamlit run app.py
  artifacts/              # charts used in README
```

This follows the midterm repo's pattern (`midterm/bevo_big_data`: `code/`,
`artifacts/`, README sections Goal / Data / Findings / Methodology / Limitations).
`eda/eda.py` is Josh's; leave it to him whether it stays or moves to an appendix.

**Swappable parts.** Each stage is one function with a fixed input and output:

| Stage | Function | In → out | Swap example |
|---|---|---|---|
| Storage | `storage.py` | file name ↔ bytes | local folder ↔ bucket |
| Extract | `extract_pages(file_bytes, file_format)` | file → list of (page, text, method) | Tesseract → Document AI OCR |
| Chunk | `chunk_pages(pages)` | pages → list of chunks with heading + offsets | change sizes, split rules |
| Embed | `embed_texts(texts, task)` | texts → vectors | Vertex → a local model |
| Database | `db.py` | connection | local Docker ↔ Cloud SQL |

Each row in the database records which version of each stage made it
(`extractor_version`, `chunker_version`, `embedding_model`). After a swap, the process job
finds the rows made by the old version and redoes only those.

## Database schema (`sql/schema.sql`)

- `projects`: one row per LBNL row for `entity = 'PJM'`. Keep the columns the analysis
  uses: `q_id` (PK), `q_status`, `q_date`, `wd_date`, `on_date`, `ia_date`,
  `IA_phase_clean`, `state`, `county`, `poi_name`, `type_clean`, `mw_1`, `q_year`,
  `developer`.
- `documents`: one row per report file (the "doc name + metadata" table).
  - identity: `document_id` serial PK, `queue_id` FK → `projects`, `file_name` UNIQUE
    (e.g. `ad2038_imp.pdf`), `source_url`, `storage_uri`, `file_format`
  - file metadata: `file_bytes`, `content_md5` (the change check compares this),
    `source_last_modified` (PJM's server date), `pdf_metadata` jsonb (title, author,
    creation/modification dates from PyMuPDF), `page_count`
  - processing: `ocr_pages` int[] (pages that went to Tesseract), `full_text` (shown
    in the dashboard), `extractor_version`, `status` (`processed` / `failed`), `error`,
    `processed_at`
- `chunks`: `chunk_id` bigserial PK, `document_id` FK → `documents` ON DELETE CASCADE,
  `chunk_index`, `section_heading`, `page_start`, `page_end`, `char_start`, `char_end`
  (position in `documents.full_text`, for highlighting), `chunk_text`, `chunker_version`,
  `is_boilerplate` boolean, `word_count` int, `embedding_model`, `embedding vector(768)`,
  `search_text tsvector GENERATED ALWAYS AS (to_tsvector('english', chunk_text)) STORED`.
  - Indexes: HNSW on `embedding` (`vector_cosine_ops`), GIN on `search_text`, b-tree on
    `document_id`.
  - pgvector can index at most 2,000 dimensions, so embeddings are requested at 768
    instead of the model's default 3,072.

Coverage (which projects have a report) is `projects` LEFT JOIN `documents`, so misses
don't need their own table.

All SQL from Python uses `psycopg` with `%(name)s` parameters, never f-strings, as the
rubric requires. Krueger's `class-topics/python_api/loader.py` (named params, TRUNCATE +
one commit) is the in-class pattern to copy for `load_queue.py`.

## Pipeline

```
PJM site ──JOB 1 fetch (weekly)──▶ storage (bucket) ──JOB 2 process (daily)──▶ Postgres + pgvector ──▶ dashboard
                                                       PyMuPDF → per-page check → (Tesseract) → chunker → Vertex
```

1. **Load the queue data** (`load_queue.py`). Read the CSV with `encoding="utf-8-sig"`
   (it has a byte-order mark), filter to PJM, parse dates, insert with `executemany` or
   COPY. Rerunnable via TRUNCATE. LBNL publishes once a year, so this is rerun by hand.
2. **Fetch job** (`fetch_reports.py`, job 1). Compares PJM's set of reports with ours and
   downloads only the difference.
   - SELECT the `q_id`s for queues W1–AG1 → slug (lowercase, no dash) → HEAD
     `…/impact_studies/<slug>_imp.pdf`, then `.htm`; follow redirects; pause ~0.5 s
     between requests
   - if the file isn't in storage, or PJM's `Last-Modified` is newer than the stored
     copy's, GET it and write it to storage with its source URL and `Last-Modified`
     saved as metadata
   - about 4,300 IDs × up to 2 HEAD requests ≈ 1 hour; the first run also downloads
     ~1.7 GB
3. **Process job** (`process_reports.py`, job 2). Compares the files in storage with the
   `documents` table and works only on what's new or changed:
   - new file name → process it
   - same name, different `content_md5` (PJM revised the report) → reprocess it
   - stage version in the row differs from the current one → reprocess it
   - unchanged → skip
   - each file is one transaction: delete its old chunks, update its `documents` row,
     insert the new chunks. A failure marks only that file `failed` with the error,
     and the job moves on.

   For each file it runs:
   1. **Extract** (`extract_text.py`). PyMuPDF reads each page (`page.get_text()`).
      **Quality check per page:** if a page has fewer than `MIN_CHARS_PER_PAGE` characters
      (start at 200; set in `.env`), render it (`page.get_pixmap(dpi=300)`) and read it
      with Tesseract (`pytesseract`). Keep whichever text is longer, and record the page
      in `ocr_pages`. HTML reports (no pages) go through BeautifulSoup instead. Save
      `pdf_metadata` and `full_text`.
   2. **Chunk** (`chunk_text.py`), our own code:
      - split on section headings first (numbered headings like `12.6 System
        Reinforcements` and the known SIS section titles), so a chunk never spans two
        sections
      - within a section, pack whole sentences into windows of ~200 words (~270 tokens);
        each window starts ~32 words (~40 tokens) before the previous one ended, so a
        passage cut at a boundary appears whole in one of them. (200 was picked with
        the retrieval check on the full corpus; it beat 380 and 600 words.)
      - record the heading, page span and character offsets of each chunk; the text sent
        to the embedder is `heading + chunk_text`
   3. **Embed** (`embed_chunks.py`). Vertex AI `gemini-embedding-001` through the
      `google-genai` SDK (`Client(vertexai=True, ...)`), `task_type="RETRIEVAL_DOCUMENT"`,
      `output_dimensionality=768`. Search queries use `task_type="RETRIEVAL_QUERY"`.
      Retry with backoff on rate-limit errors.
   4. **Write** documents row + chunks (pgvector adapter for the vectors).

   After a run, one SQL UPDATE sets `is_boilerplate` on chunks whose normalized text
   appears in more than 20% of documents (the Preface/Introduction template text repeats
   in every SIS). Searches filter `NOT is_boilerplate`. Nothing is deleted.

   Searches also leave out very short chunks with `word_count >= 15` (15 is a placeholder
   until the retrieval check in #8 settles it). A heading with "None" under it ranks high
   on the heading alone, e.g. "Short Circuit: None found to be overdutied" was the top hit
   for "circuit breaker replacement" in a 6-report test. The rows stay, so the "no
   upgrades" check (#8) still counts "System Reinforcements: None". `is_boilerplate` and
   `word_count` are for search only; analysis queries don't filter on them.
4. **Backlog run** (`pipeline.py`): load → fetch → process, all on N reports with
   `--limit N`. Run inside the same Docker image as the cloud jobs (`docker run`, with
   `.env` and GCP credentials mounted), so Tesseract and every library match the cloud.
   The backlog writes files to the bucket and rows to the local Docker Postgres.

## Moving to Google Cloud (after the backlog run)

- **Cloud SQL** for PostgreSQL 17, smallest instance (`db-f1-micro`, 10 GB SSD),
  `CREATE EXTENSION vector;`. Copy the backlog in once: `pg_dump` the local DB →
  restore into Cloud SQL through the Cloud SQL Auth Proxy.
- **One container image** (the `Dockerfile`) in Artifact Registry, used by two
  **Cloud Run jobs**: `fetch-reports` (`python code/fetch_reports.py`) and
  `process-reports` (`python code/process_reports.py`). They reach Cloud SQL through the
  job's Cloud SQL connection; the DB password comes from Secret Manager.
- **Cloud Scheduler:** `fetch-reports` weekly (Sunday night), `process-reports` daily.
  A run with nothing new finishes in seconds.
- **Service account** for the jobs with Cloud SQL Client, Storage Object Admin (the
  bucket), Vertex AI User and Secret Manager Secret Accessor. No key files in the repo.
- **Demo:** drop a report into the bucket, press "Force run" on the `process-reports`
  scheduler job, and show the new report appear in a search.
- Not covered: reports from PJM's new cycle process (a different page and format).
  A README extension.

## Cost (prices checked 2026-12-01)

| Item | Cost |
|---|---|
| PyMuPDF, Tesseract, our chunker | free (open source) |
| Vertex AI embeddings, whole backlog (~22M tokens incl. overlap, \$0.15 per 1M) | ~\$3.30, once |
| Embedding dashboard queries | fractions of a cent |
| Cloud Storage (~1.7 GB) | free tier (5 GB-months in us-central1/east1/west1) |
| Cloud Run jobs | free tier (first 240,000 vCPU-seconds per month) |
| Cloud Scheduler (2 jobs) | free (3 jobs per billing account) |
| **Cloud SQL** `db-f1-micro` + 10 GB SSD (\$0.0105/hour + ~\$0.17/GB-month) | **~\$9.40 per month**, the one ongoing cost |

Everything runs in Josh's GCP project on his 60-day free trial, which lasts past the
presentation, so the costs above come out of the trial credit. Create the Cloud SQL
instance only when the backlog is ready to move, and stop or delete it after grading.

## Analysis (`analysis.py`)

1. **Upgrade categories.** 3–5 query texts in `upgrade_queries.py`, e.g. "new
   substation or transmission line required", "line rebuild or reconductoring due to
   thermal overload", "stability or short-circuit breaker upgrades", "network upgrade
   cost exceeds \$X million". The wording is the group's call.
2. **Project score.** For each category, SQL keeps each project's best non-boilerplate
   chunk (`DISTINCT ON (queue_id) … ORDER BY queue_id, embedding <=> %(q)s`). Tag a
   project when its distance is below a threshold. Set the threshold by reading the
   top/bottom hits, and report how sensitive the results are to it.
   - **Known problem** (seen in a local test): embeddings match the topic, not yes/no.
     "There are no substation reinforcements required" ranks high for "new substation
     required". Handle it before tagging, e.g. drop chunks that say no upgrade is needed,
     or tag only from the cost / System Reinforcements sections.
3. **Outcome.** Withdrawn vs. reached operation, among projects with reports. Exclude
   `active`/`suspended` from the main comparison and report them separately.
4. **Comparison.** Withdrawal rate tagged vs. untagged, overall and within fuel type
   (`type_clean`), size band (`mw_1`) and queue cohort. Optionally a logit with those
   controls. 2–3 charts in `artifacts/`, all in one library (plotly, so the dashboard
   matches).
5. **README limitations to record:**
   - sample selection (only projects that reached the study stage have a report)
   - reports are snapshots and may predate a withdrawal for unrelated reasons
   - PJM-only, old serial queues only
   - the threshold choice
   - correlation, not causation
   - rerunning the pipeline needs a GCP project with billing (see Reproducibility)

## Similar reports (`similar_reports.py`)

Doc-to-doc similarity using the chunk vectors we already have. To find the reports most
like report A:
1. for each non-boilerplate chunk of A, find its ~20 nearest chunks from **other**
   documents with pgvector (`WHERE document_id <> A`; A's own neighboring chunks are
   near-copies because of the overlap)
2. group the hits by document and score each one (e.g. average best-match similarity, or
   how many of A's chunks it matched)
3. the top scores are A's closest relatives

Comparing within the same section (System Reinforcements vs. System Reinforcements)
gives a sharper answer than whole reports. Don't average a report's chunk vectors into one
vector; it blurs reports together. Uses: a "Similar reports" list in the dashboard
pop-up, and optionally a check of whether similar reports had similar outcomes.

## Dashboard (`app.py`)

Streamlit reading Postgres (Cloud SQL through the Cloud SQL Auth Proxy, or a local copy):
- free-text search box → embed the query with Vertex AI (`RETRIEVAL_QUERY`, 768 dims,
  cached with `st.cache_data`) → ranked reports (one row per project) with the
  best-matching passage, project metadata and the PJM link. The app needs GCP
  credentials while it runs.
- each result's report name is a link-style button (`st.button(type="tertiary")`).
  Clicking it opens a **pop-up review window** (`@st.dialog`, `width="large"`) showing:
  - the project's details (status, fuel type, MW, queue date, withdrawal date)
  - the full report text from `documents.full_text`, with the matched passage
    highlighted (`char_start`/`char_end`)
  - "Similar reports" from `similar_reports.py`
  - a button to open the original PJM file in a new tab
- the review stays inside the app, which also covers PJM's site being slow on
  presentation day
- **exact lookup box** next to the search box, for things vector search is bad at:
  queue ID (`AD2-038`), substation/point of interconnection (`Powerton`), or project
  name. Plain SQL on `projects` (`q_id`, `poi_name`, `project_name`) with
  `ILIKE %(pattern)s`. The `%…%` wildcards go into the parameter value in Python, never
  into the SQL string, and a literal `%`/`_` typed by the user is escaped. Matches list
  the same way and open the same pop-up. No GCP call needed.
- filters for fuel type, status and queue
- the findings charts

Reuse `db.py`, `embed_chunks.py` (query embedding) and `upgrade_queries.py`.

## Retrieval check (`eval_retrieval.py`)

About 20 hand-labeled (query → correct queue_id/section) pairs. Report recall@5 for the
vector search vs. a plain keyword baseline (Postgres full-text search on
`chunks.search_text` with `websearch_to_tsquery`). This goes in the README methodology
section as the answer to "why vector search?"

## Reproducibility

The Vertex AI step costs a little and needs GCP access, and the cloud jobs need a GCP
project, so a grader can't rerun everything for free. The README will give the full steps
(APIs to enable, bucket, Cloud SQL, jobs, schedulers, `.env` values). The local parts
(load, fetch, extract, chunk) run with Docker alone. We'll ask Krueger whether also
sharing a `pg_dump` is acceptable.

## GitHub issues (each = branch → PR → merge)

Every member needs **≥2 issues and ≥5 meaningful commits merged to main**. The group
needs ≥30 commits. Owners as of Dec 6:

| # | Issue | Owner |
|---|---|---|
| [#1](https://github.com/jmbetton/the-primary-keys/issues/1) | Repo setup: requirements.txt, .gitignore, `.env.example`, docker-compose, Dockerfile (with Tesseract), GCP project + bucket, README skeleton | Josh |
| [#2](https://github.com/jmbetton/the-primary-keys/issues/2) | `sql/schema.sql` (`projects`, `documents`, `chunks`) + `db.py` + `load_queue.py` | Josh |
| [#3](https://github.com/jmbetton/the-primary-keys/issues/3) | `storage.py` + `fetch_reports.py` (job 1: download only new/changed reports) | Josh |
| [#4](https://github.com/jmbetton/the-primary-keys/issues/4) | `extract_text.py`: PyMuPDF + per-page character check + Tesseract fallback | Josh |
| [#5](https://github.com/jmbetton/the-primary-keys/issues/5) | `chunk_text.py`: heading-aware chunker with overlap + boilerplate flag | Will |
| [#6](https://github.com/jmbetton/the-primary-keys/issues/6) | `embed_chunks.py` (Vertex AI) + HNSW index | Will |
| [#7](https://github.com/jmbetton/the-primary-keys/issues/7) | `process_reports.py` (job 2) + `pipeline.py` backlog run + `--limit` | Will |
| [#14](https://github.com/jmbetton/the-primary-keys/issues/14) | Move to Google Cloud: Cloud SQL, Cloud Run jobs, Cloud Scheduler | open |
| [#8](https://github.com/jmbetton/the-primary-keys/issues/8) | Upgrade query texts + `eval_retrieval.py` labels | Will |
| [#9](https://github.com/jmbetton/the-primary-keys/issues/9) | `analysis.py` + charts | Ramy |
| [#10](https://github.com/jmbetton/the-primary-keys/issues/10) | `app.py` Streamlit dashboard + similar reports | Ramy |
| [#11](https://github.com/jmbetton/the-primary-keys/issues/11) | README: data documentation (LBNL columns used, what's missing, PJM SIS docs) | open |
| [#12](https://github.com/jmbetton/the-primary-keys/issues/12) | README: methodology, findings, limitations, extensions; final black/docstring cleanup pass | all |

## Timeline

- **Tue Dec 1 (class work day):** Krueger described the PyMuPDF → Tesseract → chunker →
  embedder → DB design and the scheduled cloud jobs (this update).
- **By Thu Dec 3 (work day):** issues 1–2 merged; 3–5 in progress; the Docker image
  builds with Tesseract.
- **Dec 6:** GCP settled: Josh's project, 60-day free trial; Vertex AI API on and tested.
- **By Sun Dec 6:** issues 3–7 merged; backlog run done locally.
- **By Tue Dec 8:** Cloud SQL loaded; both cloud jobs and schedulers running; issues
  8–10 first versions.
- **Dec 9–11:** README (11–12), cleanup pass, rehearse a ~10-minute talk including the
  "Force run" demo, test the setup in the room (the app needs internet + GCP
  credentials for search).
- **Sat Dec 12:** present.

## Verification (end to end)

- `docker compose up -d`, then `python code/pipeline.py --limit 20` (inside the job
  image) → `projects` has 7,666 rows (`SELECT count(*)`), the bucket has the 20 files,
  `documents` has 20 `processed` rows with `full_text` and `pdf_metadata`, `chunks` has
  vectors (`SELECT count(*) WHERE embedding IS NOT NULL`).
- Rerunning the same command does nothing new (fetch skips existing files, process skips
  unchanged ones).
- A report whose pages are images (or a PDF printed to image for the test) gets its text
  from Tesseract and its pages listed in `ocr_pages`.
- Consecutive chunks in the same section share ~60 words of text (the overlap).
- `EXPLAIN ANALYZE` on a top-10 `<=>` query shows the HNSW index scan.
- A known query (e.g. "new 500 kV substation required") returns sensible sections
  from the AD2-038-style reports.
- Cloud: a file dropped into the bucket + "Force run" on `process-reports` → its chunks
  appear in Cloud SQL; the job's log shows every other file skipped.
- `python code/analysis.py` writes the charts to `artifacts/`; `streamlit run app.py`
  loads and searches.
- Lookup box: `AD2-038` returns exactly that project; `powerton` (any case) returns the
  Powerton projects; typing `%` doesn't return everything.
- Clean-clone test before the presentation: a fresh clone + README steps reproduces the
  charts. `black --check .` passes; `git grep -n "f\"SELECT\|f'SELECT"` finds nothing.
