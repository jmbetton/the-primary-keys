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

## Reproducing 

## Dashboard/Findings

## Extensions
