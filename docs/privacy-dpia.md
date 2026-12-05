# Privacy, monitoring policy and DPIA template (UU PDP, Law 27/2022)

This is a starting point for the data protection impact assessment (DPIA) that the PRD requires
before the pilot. It describes what the system does by design. The client's legal and HR teams
must review and complete it, especially the open questions on individual-level reports and hosting.

## 1. Processing overview

| Item | Description |
| --- | --- |
| Controller | The retail/café brand operating the stores (client) |
| Processor | The operator of the cloud platform (if hosted by a vendor) |
| Sub-processors (planned) | The hosting provider of the cloud stack (section 7). Cloudflare, which serves the web app and carries browser and edge traffic to the API through its network, so TLS ends at a Cloudflare data centre that may be outside Indonesia. Google (Gemini), for aggregated metrics only |
| Purpose | Operational analytics: staffing coverage, queues, occupancy, customer flow, workplace-policy alerts (phone use, absence from work zone) |
| Not in scope (non-goals) | Face recognition, identifying people by name, theft detection, audio, payroll/HR integration |
| Data subjects | Employees and customers visible to store CCTV |
| Lawful basis (to confirm with counsel) | Legitimate interest / contractual necessity for employees, with a written monitoring policy and consultation; legitimate interest with notice (signage) for customers |

## 2. Data inventory and retention

| Data | Where | Identifiability | Default retention | Control |
| --- | --- | --- | --- | --- |
| Raw video | Edge box only (MediaMTX recording) | High (faces visible) | **14 days** | Never leaves the store; `recordDeleteAfter: 336h` |
| Analysis frames (5–10 fps) | Edge memory only | High, transient | Seconds (ring buffer of about 15 s) | Privacy masks applied first; not persisted |
| Event clips (20 s) and snapshots | Cloud object storage | Low: faces blurred, masked regions removed | **90 days** | Blurred on the edge before upload; signed short-lived URLs; every view audit-logged |
| Structured events, workflow, comments | Cloud PostgreSQL | Pseudonymous (anonymous track IDs) | **13 months** | RBAC per store |
| Analytics (rollups, visits, segments, heatmaps) | Cloud ClickHouse | Pseudonymous or aggregate | **13 months** | Aggregate-first reporting |
| Re-ID appearance embeddings (P1) | Edge memory only | Pseudonymous, same day | **Purged nightly** | Never persisted or uploaded |
| Audit log | Cloud PostgreSQL | Identifies staff users of the system | 2 years (configurable) | Append-only |
| Labeled training data (false positives) | Cloud object storage, restricted | Low (blurred) | 1 year (configurable) | `dataset.manage` permission only |

Retention is configurable per data type (Admin → Retention). A nightly job enforces it.

## 3. Privacy by design controls

1. **No face recognition.** People are anonymous track IDs. Employees and customers are told apart by
   uniform and location (behind the counter), never by identity.
2. **Privacy masks.** Regions such as toilet doors and POS screens are blacked out on the edge before
   any analysis, buffering or live view.
3. **Faces blurred in every stored clip and snapshot.** Head regions come from pose keypoints and
   person boxes, with an optional face detector added. The blur errs toward covering too much.
4. **Data minimisation.** Only events, metrics, anonymous analytics and blurred clips leave the store.
5. **Aggregate-first workforce reporting.** Reports are per shift, zone or day. Individual activity
   timelines are off unless the organization enables the HR policy setting *and* the user holds
   `reports.workforce_individual`. Even then, tracks are shown as daily anonymous keys (E-01, E-02…),
   never names.
6. **Least privilege.** Six roles scoped to org, region or store. HR viewers see aggregate reports but
   no clips. Analysts see customer analytics but no workforce data.
7. **Accountability.** The audit log records every clip view, snapshot view, live view, export, rule
   change, zone and camera change, user and role change, and retention change.
8. **Gemini privacy gate.** Only aggregated metrics and event JSON are sent to Gemini, on any tier. Frames,
   clips and faces are never sent. A code-level gate rejects any binary or image payload.
9. **Hosting.** Deploy the cloud stack in an Indonesian region or on-premise (the options are in section 7).
   Encrypt in transit (TLS for API, NATS and S3) and at rest (disk encryption; camera credentials and channel
   secrets encrypted with application keys).

## 4. Employee monitoring policy (template)

To be issued in writing to employees before the pilot, after consultation with employee representatives:

- **What is monitored:** presence in assigned work zones during shifts, phone use longer than the
  configured threshold during working time (breaks and break rooms excluded), and aggregate activity
  mix. There is no audio, no face recognition, and no monitoring of break rooms or toilets.
- **Why:** to staff rush hours correctly and keep service quality consistent, not to evaluate
  individuals' performance automatically.
- **Human in the loop:** alerts are suggestions. A manager must review the blurred clip before any
  action, and false alerts are marked and used to improve the system.
- **Access:** store manager and above for alerts. HR sees aggregates only unless the written HR policy
  states otherwise.
- **Retention:** as in section 2.
- **Rights:** access, correction and objection requests go to [DPO contact]. Employees can ask whether
  an event concerning them exists and request its review or deletion where lawful.

## 5. Customer notice (signage text, bilingual)

> **Area ini dipantau CCTV untuk analitik operasional (antrean, kepadatan).** Tidak ada pengenalan wajah;
> wajah diburamkan pada rekaman yang disimpan. Info: [link/QR ke kebijakan privasi].
>
> **This area uses CCTV for operational analytics (queues, crowding).** No face recognition; faces are
> blurred in stored footage. Info: [link/QR to privacy policy].

## 6. Risk register (DPIA)

| Risk | Likelihood | Impact | Mitigation | Residual |
| --- | --- | --- | --- | --- |
| Staff perceive surveillance; trust or legal pushback | Medium | High | Written policy, consultation, signage, aggregate-first, no face ID, human review of alerts | Medium |
| Re-identification from clips | Low | Medium | Face blur, masks, short retention, audited access | Low |
| Mislabeling employee/customer leads to an unfair alert | Medium | Medium | Confidence thresholds, label lock, manager correction, review workflow, precision KPI ≥ 85 % | Low |
| Function creep (theft, performance scoring) | Medium | High | Non-goals in the contract, no individual scoring features, audit log reviewed quarterly | Low |
| Data breach in cloud | Low | High | RBAC, encryption, Indonesian hosting, secrets management, pen-test before go-live | Low |
| Personal data stored or processed outside Indonesia (cloud host abroad, Cloudflare network) | Medium | High | Hosting option A or B in section 7; with option C, a UU PDP Article 56 transfer basis confirmed by counsel; Cloudflare limited to transit, listed as a sub-processor | Low with A or B; Medium with C until the transfer basis is confirmed |
| LLM provider processing personal data | Low | Medium | Aggregates only; privacy gate; paid tier recommended for production | Low |

## 7. Open decisions for the client

- [ ] Does HR policy allow individual-level employee reports? (default: **no**)
- [ ] Hosting: which option below, decided by whom and when
- [ ] DPO contact and the data subject request process
- [ ] Confirm the lawful basis per data subject group with counsel

### Hosting options under UU PDP

The cloud stack (API, worker, PostgreSQL, ClickHouse, NATS, Keycloak, object storage) holds the personal data
listed in section 2: events about pseudonymous tracks, blurred clips and snapshots, the audit log, and the names
and e-mail addresses of the people who use the system. Raw video stays on the edge box in every option. The
web app is static files served by Cloudflare at `retail.weaveward.com`, and the API is reached through a
Cloudflare Tunnel; [`operations/deployment.md`](operations/deployment.md) describes that setup, which is the
same for every option.

| Option | Where the personal data is stored | Matches the PRD as written | What it needs |
| --- | --- | --- | --- |
| A. Cloud VM in an Indonesian region | Jakarta, for example AWS `ap-southeast-3`, Google Cloud `asia-southeast2`, or an Indonesian provider | Yes | A provider account and a data processing agreement |
| B. On-premise | A server the client operates, at head office or in a store | Yes | Hardware, power, backups and patching, run by the client |
| C. DigitalOcean Droplet in Singapore (`sgp1`) | Singapore. DigitalOcean has no Indonesian region | No: the PRD requires hosting in an Indonesian region | A transfer basis under UU PDP Article 56 confirmed by counsel, the client's written agreement, and updates to this DPIA and the PRD |

UU PDP Article 56 allows a transfer of personal data outside Indonesia when the destination offers protection
equal to or higher than Indonesian law, otherwise when adequate and binding safeguards are in place, and
otherwise with the consent of the data subjects. The implementing regulation that names countries and standard
clauses was not confirmed as issued when this was written. Government Regulation 71/2019 lets a private-scope
electronic system operator keep data abroad, but that does not remove the Article 56 conditions. Counsel
confirms all of this before option C is chosen.

Whichever option is chosen:

- Cloudflare terminates TLS in its own data centres, which can be outside Indonesia, so it processes the
  traffic in transit. List it as a sub-processor and in the privacy notice
- Object storage stays with the cloud stack. Cloudflare R2 offers no Indonesian jurisdiction, so it is not used
  for clips or snapshots
- Record the decision here and in [`runbook.md`](runbook.md), with the name of the person who made it and the
  date, before the pilot goes live
