### the-primary-keys

# GUS (Grid Upgrade Search)

## Goal
The electric grid is the interconnected system of power plants and transmission lines that delivers electricity to households and businesses across the U.S. When a developer wants to build a new power plant (or battery) and connect it to the grid, the developer must submit an interconnection request to the grid operator for its region. Throughout the U.S. this is usually a Regional Transmission Organization (RTO) or Independent System Operator (ISO). Before approving the request, the operator runs a variety of engineering studies to measure the impact the proposed project would have on the grid. These include power-flow studies, which check whether the new power would overload existing lines and transformers; short-circuit studies, which check whether existing breakers can handle the extra fault current; and stability studies, which check whether the grid stays stable after a disturbance. If a study finds a problem, it lists the **network upgrades** needed to fix it, such as rebuilding a line or replacing a transformer, and the developer is usually bears most of the burden for that cost. The list of projects that are currently waiting for approval is called the **interconnection queue**, or grid queue.

Projects often spend several years the grid queue because requests come in faster than the operaters can study and approve/deny them. Most projects that are submitted to the grid queue actually never get built. Using the Lawrence Berkley National Laboratory (LBNL) "Queued Up" data set, 63% of all requests nationwide, and 68% of PJM requests ended in withdrawal. Only about 13% nationwide and 16% in PJM reached commercial operation. 

A common explanation for this phenomenon is the cost associated with upgrading the network for a new power plant project. If a report comes back that indicates high upgrade cost, the developer may withdraw the project before a final decision is made. The description of these upgrades and their associated costs are described in long pdf reports with varying semantic descriptions, so investigating this is is not as simple as analyzing a dataset, and hard to test at such a large scale.

This project focuses on **PJM** which is the largest grid operator in the U.S., covering 13 states and Washington D.C. PJM is the only RTO that publishes publicly available system impact reports that describe the grid upgrades PJM requires for each project in the grid queue.

Our goal for this project is to build a tool that would help answer the question: "Among proposed projects that reached a system impact report,  are projects whose reports describe major network upgrades more likely to withdraw from the queue?

To explore this, we built a search tool over about 2,000 PJM System Impact Study reports. It finds passages by meaning rather than exact keywords, so users can pull up every report that calls for a certain kind of network upgrade and compare how often those projects withdrew from the queue.

## Data Sources

### 1. Queued Up dataset

Our project-level data comes from Lawrence Berkeley National Laboratory's [**Queued Up**](https://emp.lbl.gov/queues) dataset. Each year LBNL collects interconnection queue data from every major U.S. grid operator and many utilities, cleans it and publishes it in one standard format. Each row is a single interconnection request. The columns include the project's queue ID, status (active, withdrawn, suspended or operational), important dates (when it entered the queue, signed an interconnection agreement, withdrew or began operating), location, fuel type and size in megawatts.

The full file (`data/grid-queue-data.csv`) has 38,201 projects across the U.S. We keep only the **7,666 PJM projects**.

### 2. PJM System Impact Study reports

For each project, PJM publishes a **System Impact Study** report: the engineering study that measures the project's effect on the grid and lists the network upgrades it would require. We find each report through the study link in PJM's public queue list ([`PlanningQueues.xml`](https://www.pjm.com/pjmfiles/media/planning/queues-data/PlanningQueues.xml)) and download it from PJM's [impact studies folder](https://www.pjm.com/pjmfiles/pub/planning/project-queues/impact_studies/). We collect reports for queues **W1 through AG1** (roughly 2014–2020), the last queues studied under PJM's old one-project-at-a-time process. The two datasets are linked by PJM's queue ID (for example, `AD2-038`), which appears in both.

## How Our Project Works

Our project turns thousands of PDF engineering reports into a searchable database, then uses that database to connect what each report says to whether the project was later withdrawn. It works in five stages:

1. **Load the queue data.** We load the LBNL Queued Up file into a Postgres database, keeping only the PJM projects. This gives each project its status, dates, fuel type and size.

2. **Collect the reports.** A script checks PJM's public queue list for each project's System Impact Study and downloads any report we don't already have, or one PJM has updated since our last download.

3. **Read and split the reports.** We extract the text of each report page by page. Scanned pages with no readable text go through OCR. Each report is then split into short, overlapping passages tied to the section heading they came from, so a search result can point to the exact part of the report it matched.

4. **Embed and store.** Each passage is turned into an embedding, a list of numbers that represents its meaning, using Google's Vertex AI. The embeddings are stored in Postgres with the **pgvector** extension, so the database can find passages that are similar in meaning to a search, even when they use different words.

5. **Search and analyze.** For each type of network upgrade (such as rebuilding a line or replacing a transformer), we search each report's upgrade sections for passages that match it, then use SQL to compare withdrawal rates between projects whose reports call for that upgrade and projects whose reports don't. A **Streamlit** dashboard shows these results and lets users search the reports, read a full report and find similar projects.

The first full run was done locally. After that, the database and dashboard run on **Google Cloud** (Cloud SQL and Cloud Run), and scheduled jobs check PJM's site for new or revised reports and process only those.

## Dashboard/Findings
## Dashboard/Findings

### Dashboard Overview

We built an interactive Streamlit dashboard that allows users to explore PJM System Impact Study reports, identify network upgrade requirements, and investigate relationships between infrastructure requirements and project outcomes. The dashboard combines structured project data from LBNL with engineering information extracted from PJM reports.

Rather than manually reviewing thousands of engineering reports, users can search for specific infrastructure requirements, filter projects by their characteristics, and examine PJM's original engineering findings and estimated upgrade costs.

### Dashboard Features

| Feature | Description |
|---|---|
| Semantic Report Search | Searches engineering reports based on meaning rather than exact keywords. |
| Exact Project Lookup | Retrieves reports associated with a specific PJM queue identifier. |
| Project Filters | Filters projects by fuel type, project status, and queue identifier. |
| Report Review | Displays the full report and relevant engineering passages. |
| Similar Reports | Identifies reports containing similar engineering information. |
| Network Upgrade Findings | Summarizes projects causing network upgrades or sharing upgrade costs. |
| Network Upgrade Category Search | Searches for specific categories of transmission infrastructure upgrades. |
| Corpus-Wide Upgrade Analysis | Examines upgrade classifications, similarity scores, and classification threshold sensitivity across the research population. |

### User Manual

The dashboard is designed for researchers, analysts, energy developers, and other users interested in exploring interconnection projects without requiring programming or SQL experience.

#### 1. Semantic Report Search

Enter an engineering description into the search bar and click **Search Reports**. The dashboard converts the query into a vector embedding and retrieves relevant passages based on their semantic similarity.

For the best results, users should phrase their queries as engineering recommendations that would appear in an actual PJM System Impact Study rather than asking broad questions.

| Less Effective Query | Recommended Query |
|---|---|
| Does this project need transmission upgrades? | Rebuild the transmission line to relieve thermal overload. |
| Does this project need a new transformer? | Replace the existing transformer with a higher rated transformer. |
| Are there circuit breaker problems? | Replace overdutied circuit breakers with higher interrupting ratings. |
| Does this project need equipment upgrades? | Replace the line relays and upgrade the relay settings. |
| How expensive are the upgrades? | Estimated cost of required network reinforcements. |
| Does the developer share upgrade costs? | The project is responsible for a portion of the network reinforcement costs. |

Users should focus on one engineering requirement per query and verify the retrieved information against PJM's original report.

#### 2. Exact Project Lookup

To locate a specific project, enter its PJM queue identifier, such as `AD2-038`, and click **Find Project**. Users can then review the associated System Impact Study report, if available.

#### 3. Project Filters

The sidebar allows users to narrow their search by fuel type, project status, and queue identifier.

For example, to investigate transmission upgrades associated with withdrawn solar projects:

1. Select Solar under fuel type.
2. Select Withdrawn under project status.
3. Search for "Reconductor the transmission line with higher capacity conductor."
4. Review the returned reports and engineering passages.

Project characteristics should be specified through the filters rather than included in the semantic search query because these characteristics are stored in the structured dataset and may not appear consistently in the engineering reports.

#### 4. Report Review and Similar Reports

Open a search result to examine the full report, matched passage, and similar reports. Users can investigate PJM's recommended network upgrades, the engineering reasons behind those upgrades, original estimated costs, and project-specific cost responsibilities.

The Similar Reports feature allows users to identify other projects facing comparable engineering requirements or transmission constraints, even when their reports use different terminology.

The dashboard retrieves existing engineering recommendations rather than generating new recommendations or independently estimating construction costs.

#### 5. Network Upgrade Findings

Click **Generate Findings** to examine two types of engineering findings:

- **Projects causing network upgrades:** Projects whose proposed interconnection creates a need for new transmission network reinforcements.
- **Projects sharing upgrade costs:** Projects responsible for a portion of the cost of previously identified network reinforcements.

The dashboard summarizes these findings using Yes, No, and Unclear classifications. An Unclear classification indicates that additional manual review may be necessary.

#### 6. Network Upgrade Category Search

Users can search predefined engineering categories without writing their own queries.

| Upgrade Category | Description |
|---|---|
| Transmission Line Rebuild | Rebuilding or reconductoring transmission lines to address capacity constraints. |
| Transformer and Substation | Replacing transformers, installing additional transformers, or constructing substations. |
| Circuit Breaker | Replacing or installing circuit breakers to address equipment limitations. |
| Terminal Equipment | Upgrading relays, wave traps, switches, line leads, and other terminal equipment. |

Select an upgrade category, adjust the minimum similarity score and number of results, and click **Search Upgrade Category**.

Category searches are restricted to System Reinforcement sections to reduce the likelihood of confusing routine interconnection facilities with broader network upgrades.

#### 7. Corpus-Wide Upgrade Analysis

Select an upgrade category to examine similarity scores across the eligible research population. Users can compare classification thresholds, review sensitivity analysis charts, evaluate semantic classifications against rule-based findings, and export results for manual review.

This feature allows researchers to examine network upgrade requirements across the broader report collection rather than reviewing individual search results.

### Analysis Methodology

To investigate whether network upgrade requirements are associated with project withdrawal, we developed an analytical pipeline in `code/analysis.py`. The analysis combines semantic classification, rule-based validation, and statistical comparisons of project outcomes.

#### Semantic Classification

For each network upgrade category, we calculate the minimum cosine distance between representative engineering queries and eligible passages within a project's System Reinforcement sections.

Our default classification threshold is a cosine distance of 0.29, equivalent to a cosine similarity of 0.71. Projects with distances below this threshold are tagged for the corresponding upgrade category.

We also construct a combined **Any Upgrade** classification that identifies projects tagged in at least one of the four categories.

The representative engineering queries are defined in `code/upgrade_queries.py` and are used in both the dashboard and analytical pipeline.

#### Rule-Based Classification and Validation

In addition to semantic classification, we use a rule-based approach that examines reinforcement sections, explicit statements about upgrade requirements, and project-specific cost allocation percentages.

This approach distinguishes between projects that cause network upgrades and projects that share responsibility for previously identified upgrades.

Comparing semantic classifications against rule-based findings helps us evaluate classification thresholds and identify potentially incorrect or ambiguous matches.

#### Withdrawal Rate Analysis

Our primary analysis compares withdrawal rates between projects tagged for network upgrades and projects not tagged for those upgrades.

**Tagged withdrawal rate:**

Withdrawn tagged projects / (Withdrawn tagged projects + Operational tagged projects)

**Untagged withdrawal rate:**

Withdrawn untagged projects / (Withdrawn untagged projects + Operational untagged projects)

The difference between these withdrawal rates is measured in percentage points. A positive difference indicates that projects tagged for network upgrades have a higher observed withdrawal rate.

Active and suspended projects are excluded from the primary comparison because their final outcomes remain unresolved. Projects without sufficient searchable information are treated as unscored rather than automatically classified as having no upgrades.

#### Sensitivity and Subgroup Analysis

Because semantic classifications depend on the selected similarity threshold, we examine alternative thresholds to determine whether the observed relationships remain consistent.

We also conduct subgroup comparisons based on generation technology, project capacity, and queue entry year. An optional logistic regression specification allows us to examine the relationship between upgrade classifications and withdrawal while accounting for selected project characteristics.

### Findings

The project establishes a framework for connecting unstructured engineering reports with structured interconnection queue outcomes.

The dashboard allows users to investigate individual projects, identify different types of network upgrades, compare similar reports, and examine how classification thresholds influence analytical results.

The analytical pipeline has been tested using synthetic data to evaluate its classification procedures, withdrawal rate calculations, sensitivity analysis, and visualizations. These tests demonstrate the functionality of the analytical workflow but do not constitute empirical evidence about actual PJM project outcomes.

Verified real-data results are needed to determine whether projects whose reports describe major network upgrades exhibit higher withdrawal rates than other projects.

### Interpretation and Limitations

When interpreting dashboard results and analytical findings, users should consider the following:

- Higher similarity scores indicate stronger semantic matches, not necessarily more severe or expensive upgrades.
- A similarity score does not represent the probability that a project requires a network upgrade.
- A report mentioning an upgrade does not necessarily mean that the project is responsible for its entire cost.
- Missing reports do not imply an absence of network upgrade requirements.
- Estimated costs represent PJM's original engineering estimates and may differ from final construction costs.
- Projects withdrawing before reaching the System Impact Study stage may be excluded from the analysis, introducing potential selection bias.
- Observed relationships between network upgrades and project withdrawal represent statistical associations rather than causal effects.

The dashboard should therefore be used as a research and information retrieval tool that helps users locate, compare, and interpret existing engineering information.
## Reproducing the Project

All required packages are listed in `requirements.txt`. The project has three entry points, each run from the project directory: `python code/pipeline.py` builds the database (loading the queue data, downloading the reports, and reading, splitting and embedding their text), `python code/analysis.py` produces the findings and charts, and `streamlit run app.py` launches the dashboard. Below we explain what you need before running them, then the files and functions that make up each step.

### Setup

Running the project requires Python 3.12, Docker, Tesseract OCR, and a Google Cloud project with the Vertex AI API enabled. Sign in to Google Cloud with `gcloud auth application-default login`, then install the packages with `pip install -r requirements.txt`.

Copy `.env.example` to `.env` and fill in the database settings (any name, user and password you choose, with `DB_HOST=localhost` and `DB_PORT=5432`), Google Cloud project ID and region, `EMBEDDING_MODEL=gemini-embedding-001`, and `REPORTS_LOCATION=data/raw/reports`. Start the local Postgres + pgvector database and create the tables with:

```bash
docker compose up -d
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < sql/schema.sql
```

### Building the Database

The two data sources are the LBNL Queued Up dataset and PJM's System Impact Study reports. The LBNL data is in the `data` folder of this repository. The reports total about 1.7 GB, so they are downloaded by the pipeline instead of stored in the repo. Running `python code/pipeline.py` runs the three steps below in order. Each step skips work that is already done, so the pipeline can be stopped and run again at any point. `python code/pipeline.py --limit 20` runs it on 20 reports as a quick test.

### Load the Queue Data

`load_queue.py` reads `data/grid-queue-data.csv`, keeps only the PJM projects, and cleans each row with `clean_row`, which parses the dates and numbers. `load_projects` then writes the cleaned rows to the `projects` table.

### Download the Reports

`fetch_reports.py` reads PJM's public queue list to find the System Impact Study link for each project in queues W1 through AG1. `plan_downloads` compares those links with the reports already saved and downloads only reports that are new or that PJM has updated since the last run.

### Process the Reports

`process_reports.py` turns each downloaded report into rows in the database. `extract_pages` (in `extract_text.py`) reads the text of each page, sending scanned pages with too little text through Tesseract OCR. `chunk_pages` (in `chunk_text.py`) splits the text into short, overlapping passages, each tagged with its section heading and page numbers. `embed_texts` (in `embed_chunks.py`) turns each passage into a 768-dimension vector using Vertex AI. The full text of each report is saved in the `documents` table, and the passages with their vectors are saved in the `chunks` table.

### Running the Analysis

Running `python code/analysis.py` reads from the database and writes result tables and charts to the `artifacts` folder. The main findings come from `reinforcement_status` (in `upgrade_queries.py`), which reads the System Reinforcements section of each report to determine which network upgrades it requires, including reports that list none. `compare_outcomes` then compares withdrawal rates between projects with and without each type of upgrade. As a sensitivity check, `score_all_categories` uses vector search to measure how closely each report matches each upgrade category, and `sensitivity_analysis` shows how the results change with the matching cutoff.

### Running the Dashboard

Running `streamlit run app.py` opens the dashboard, which queries the same database. The functions in `search_queries.py` handle search by meaning, exact project lookup and the upgrade-category search, and `similar_reports.py` finds the reports most similar to a selected one.

## Extensions

The pipeline isn't specific to upgrades. Fetching, text extraction, chunking, embedding and search work on any set of PDF or HTML reports. Only the last step, the rule-based reader of the System Reinforcements section, is tied to our question. That makes the extensions below mostly a matter of new documents or a new reader, not a new system.

### Extending the analysis

- **Location controls and a map.** Our biggest limitation is that we can't separate the upgrade bill from location. Projects in congested parts of the grid may face both higher upgrade bills and other obstacles. The `projects` table already has each project's state, county and point of interconnection. A first step is to map withdrawal and upgrade rates by county and add county to the regression. A fuller version would place each project at its substation (see *Extending the data*) and test whether upgrades cluster in congested areas and whether the gap survives a control for location.
- **Upgrade cost, not just whether there is one.** We record only whether a report lists an upgrade. The dollar amount, and the project's share of it, are in the same section's cost tables. Reading them would show whether withdrawal rises with the size of the bill, which is closer to the economic question than a yes/no flag.
- **Following a project through its studies.** Under PJM's old process, a project went through a Feasibility Study, then a System Impact Study, then a Facilities Study. Running the same pipeline on the other two would show how the upgrade estimate changes between stages, and whether projects withdraw at the stage where it jumps.
- **"Share" projects.** Projects asked to pay part of an earlier project's upgrade withdrew most often: 91%, against 79% for any upgrade. One explanation is that they sit in parts of the grid that are already crowded. The location work above would test it.

### Extending the data

- **Substation locations.** Matching `poi_name` to a public dataset of substation coordinates would give each project a point on the map. That supports the location analysis above and a map layer in the dashboard.
- **Other kinds of documents.** The same method can answer other questions from text, such as environmental reviews or permitting records. That would test an alternative reason for withdrawals: land, permits or local opposition rather than the upgrade bill.
- **Newer projects and other grid operators.** Our reports cover PJM's queues W1 to AG1, under its one-at-a-time study process. PJM now studies projects in clusters, and other grid operators publish similar studies. Running the pipeline on those would show whether the finding holds outside the period and region we studied.
