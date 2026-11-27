# **GMT Procurement AI MVP: Updated England Implementation Specification**

Your latest answers establish that GMT's procurement operations are based in **England**. The system should therefore use the England-relevant procurement rules as its starting configuration, with the Procurement Act 2023 as the principal regime to assess.

However, two important facts remain unconfirmed: GMT's precise legal status and whether it is operating through an existing framework or dynamic market. The AI must not assume that every GMT procurement automatically falls under the same rules.

The correct implementation approach is to build a **configurable compliance engine**, identify the applicable regime for each procurement, and require human confirmation before the system recommends or executes a procurement route.

## **1. Confirmed configuration and unresolved status**

| Configuration              | Current value           | System treatment                                          |
| -------------------------- | ----------------------- | --------------------------------------------------------- |
| Operating jurisdiction     | England                 | Confirmed                                                 |
| Public-sector procurement  | Yes, as reported        | Provisional legal classification                          |
| Contracting authority type | Other / unknown         | Requires validation                                       |
| Procurement category       | Mixed                   | Classify each contract element                            |
| Delivery destination       | UK                      | Confirmed                                                 |
| Default currency           | GBP                     | Confirmed                                                 |
| Framework / dynamic market | Unknown                 | Ask per project                                           |
| Tender platform            | Find a Tender / unknown | Use Central Digital Platform as the publication reference |
| Estimated value            | Unknown                 | Mandatory before route recommendation                     |
| Email platform             | Google Workspace        | Integration pending                                       |
| Outreach approver          | Procurement manager     | Confirmed for supplier outreach                           |

### **Important legal distinction**

Being described as a public-sector organization does not, by itself, establish that GMT is a contracting authority under the Procurement Act.

Section 2 considers factors including whether the entity is mainly publicly funded, subject to public authority oversight, and whether it operates on a commercial basis. Utilities can have a different classification.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

GOV.UK+1



**Implementation decision:** Store GMT's legal status as `provisional`, with supporting evidence and a confirmation workflow. Do not activate a definitive legal ruleset until an authorized procurement or legal officer confirms the entity's status.

## **2. Updated procurement compliance engine**

I recommend a dedicated module called `procurement_compliance`.

It should operate as a deterministic rules service, not as an LLM making legal decisions.

**Compliance decision workflow**

1. **Establish legal scope**

   Confirm contracting authority status, excluded-authority status and whether the procurement is a utilities contract.
2. **Classify the procurement**

   Goods, services, works, concessions, light-touch or special-regime contracts.
3. **Estimate total contract value**

   Calculate value including VAT and applicable options, extensions and related requirements.
4. **Check the procurement route**

   Check thresholds, exemptions, framework availability, direct award conditions and competition requirements.
5. **Generate a compliance checklist**

   Identify notices, documents, approvals, conflicts, deadlines and publication requirements.
6. **Obtain authorized confirmation**

   Procurement/legal personnel approve the classification and proposed route.

### **Rules the engine must enforce**

**A. Procurement classification**

For mixed procurement, capture individual components and their estimated values, with an overall contract classification and a documented rationale.

Do not assume that mixed goods and services can automatically be treated as one ordinary goods procurement. The correct legal treatment depends on the contract structure and applicable rules.

**B. Contract value**

The value calculation must:

- Include VAT.
- Include relevant options and extensions.
- Capture all lots and related contract elements.
- Prevent artificial contract splitting.
- Preserve the estimate and calculation methodology used at the time of the decision.

A missing estimate should block the final procurement-route recommendation.

**C. Threshold management**

Use a versioned threshold database:

```
procurement_rules
  jurisdiction
  legal_regime
  contract_category
  authority_category
  threshold_amount
  currency
  vat_inclusive
  effective_from
  effective_until
  source_reference
  last_verified_at
  approved_by
```

The current GOV.UK thresholds guidance was updated on 13 July 2026. Thresholds are periodically updated, so the system must use the applicable version for the procurement date rather than rely on a hardcoded number.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

GOV.UK+1



**D. Frameworks and dynamic markets**

Add three possible project routes:

- Open competitive tender.
- Existing eligible framework or dynamic market.
- Other legally permitted route, subject to documented justification and approval.

For frameworks, record the framework owner, legal regime, participating authorities, scope, lot, suppliers, duration, call-off method and applicable terms.

Do not assume that any framework found online can be used by GMT. Its eligibility and call-off rules must be checked.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

GOV.UK+1



## **3. Correct the negotiation model for public procurement**

This is an important change to the original AI Employee design.

The previous idea of allowing the AI to negotiate with suppliers within manager-approved price limits is not sufficient for public procurement.

Under the Procurement Act 2023:

- The open procedure is a single-stage procedure.
- The competitive flexible procedure can include multiple stages, dialogue and negotiation.
- If negotiation is planned, the process must be disclosed in the tender notice and associated documents.
- Suppliers must be treated fairly, with safeguards against giving one supplier an unfair advantage.&#x20;

  [image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

  GOV.UK+1



Therefore, implement two distinct modes:

| Mode                          | AI permissions                                                                                            |
| ----------------------------- | --------------------------------------------------------------------------------------------------------- |
| Preliminary market engagement | Research suppliers, request permitted market information and draft communications under approved controls |
| Formal competitive tender     | Operate only within the published procedure, permitted communication stages and evaluation rules          |

For formal tender negotiation, the system must check that the selected procedure permits it and that the negotiation process has been properly disclosed.

The AI must not privately negotiate with one bidder outside the approved process.

**Technical implementation:** `negotiation_policy` should include:

```
{    "procurement_stage": "preliminary_market_engagement",    "procedure_type": None,    "negotiation_permitted": False,    "negotiation_disclosed": False,    "supplier_participation_rules": {},    "price_limits": {},    "concessions_allowed": [],    "approval_required": True}
```

These fields should be populated from approved procurement documents and policies, not inferred by the AI.

## **4. Central Digital Platform and Google Workspace**

[How to Register and Find a Tender for Public Sector Contracts](https://images.openai.com/static-rsc-4/GQMc1NpAwdoZavG8hecCTgCfprOZFBXeLD1Jt5upmVqHSygbyqdVdwTSkFu9BstarZb1IXV_2a32OOCMhULegb8OR_pacdI-czW8-4lbJxQI4myvyu4DQqeOFBi1VVSkdWGz8Rw-f8DQ7eiq7VcIZXM096Hw5SIl8obnPtE5S0E?purpose=inline)

**Find a Tender**

Official Central Digital Platform

[Open platform](https://www.find-tender.service.gov.uk/?utm_source=chatgpt.com)

Find a Tender is the Central Digital Platform used for publication of notices and other required information under the Procurement Act. It also supports supplier registration and sharing of core supplier information.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

GOV.UK+1



For the MVP, implement:

1. Procurement notice data preparation.
2. Notice validation and approval.
3. Publication checklist.
4. Manual publication workflow.
5. Publication reference and timestamp recording.
6. Evidence of what was published and by whom.

Do not assume that a supported public API or automated publishing integration is available. Validate the platform's current integration options before building direct automation.

### **Google Workspace architecture**

Use Google Workspace for internal operational collaboration, not as the source of truth for procurement compliance.

| Google service | Intended use                                    |
| -------------- | ----------------------------------------------- |
| Gmail          | Approved supplier correspondence                |
| Drive          | Technical documents and controlled tender files |
| Sheets         | Optional import/export and working data         |
| Calendar       | Procurement milestones and deadlines            |

The PostgreSQL database remains the system of record. Drive holds documents, Gmail holds correspondence, and the Central Digital Platform holds official publication records.

## **5. Formal tender evaluation and audit requirements**

The evaluation engine should be separate from the preliminary supplier research engine.

### **Preliminary supplier research**

AI may rank potential suppliers based on capabilities, public information, existing GMT relationships and other evidence.

This ranking is for market intelligence only. It must not become the formal tender ranking.

### **Formal tender evaluation**

The formal evaluation engine must:

- Load the published award criteria and weights.
- Preserve the original tender submissions.
- Assess each tender against the published methodology.
- Keep individual evaluator assessments separate.
- Record evidence supporting every score.
- Flag missing evidence and possible disqualification conditions.
- Support human moderation.
- Preserve final approved scores and reasons.

Award criteria must relate to the contract, be sufficiently clear, measurable and specific, and be proportionate. The assessment methodology and relative importance must be established as required by section 23.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.legislation.gov.uk\&sz=32)

legislation.gov.uk+1



### **Required audit entities**

Add these database tables:

| Table                         | Purpose                                      |
| ----------------------------- | -------------------------------------------- |
| `procurement_classifications` | Legal classification and approval            |
| `contract_value_estimates`    | Value, VAT, options and calculation history  |
| `procurement_routes`          | Route selection and justification            |
| `procurement_rule_versions`   | Versioned legal rules                        |
| `frameworks`                  | Framework and dynamic market records         |
| `tender_notices`              | Notice preparation and publication status    |
| `tender_submissions`          | Original supplier submissions                |
| `award_criteria`              | Published criteria and weights               |
| `evaluation_assessments`      | Evaluator scores and evidence                |
| `evaluation_moderations`      | Moderation decisions and changes             |
| `conflict_declarations`       | Individual conflict-of-interest declarations |
| `assessment_summaries`        | Supplier feedback and reasons                |
| `standstill_records`          | Start/end dates and status                   |
| `publication_records`         | Notice references and publication evidence   |

Conflict-of-interest controls are particularly important. The system should collect declarations from people who can influence procurement decisions, record potential conflicts and track mitigation actions.&#x20;

[image](https://www.google.com/s2/favicons?domain=https://www.gov.uk\&sz=32)

GOV.UK+1



## **6. Updated end-to-end workflow**

**1. Procurement project created**

Manager uploads requirements and defines business need

**2. Requirements extraction and confirmation**

PDF · Excel · Google Sheets · Evidence references

**3. Legal classification and compliance check**

Authority status · Contract type · VAT-inclusive value · Thresholds

Human confirmation

**4. Procurement route selection**

Framework · Open procedure · Competitive flexible procedure · Other permitted route

**5. Market engagement and supplier intelligence**

Supplier research · Eligibility · Conflicts · Market evidence

**6. Tender publication and submission**

Approved documents · Central Digital Platform · Tender deadlines

**7. Formal evaluation and moderation**

Published criteria · Evidence · Scores · Human assessment

**8. Award and transparency**

Assessment summaries · Award notice · Standstill · Contract details notice

**9. Contract management and audit**

Contract documents · Delivery · Performance · Change records

This is the public procurement lifecycle. The earlier RFQ-and-quotation workflow can still be used where appropriate, but it must sit within the legally approved procurement route.

## **7. Remaining blockers and implementation status**

**Resolved**

6 decisions

- England jurisdiction
- UK delivery destination
- GBP default currency
- Google Workspace
- Procurement manager approves outreach
- Public-sector procurement intention\

  **Still required before compliance can be finalized**

  4 blockers

  **1. GMT's exact legal entity**

Company/organization name, legal form and ownership/funding/oversight structure. This is necessary to validate the contracting-authority classification.

**2. Authority category**

Is GMT a local government body, public corporation, NHS body, utility, government-owned company or another organization?

**3. Procurement value and category breakdown**

Estimated value including VAT, broken down into goods, services and works as appropriate.

**4. Framework status**

Whether GMT has an existing framework, dynamic market or other approved purchasing arrangement, and which organization established it.

**Can be resolved during engineering**

Build in parallel

- Google OAuth and Gmail/Drive permissions.
- Central Digital Platform account and publication process.
- Existing supplier records and procurement history.
- Evaluation templates and conflict declaration templates.
- Data retention, information disclosure and records-management policies.

## **8. What I recommend building now**

Do not wait for every answer before development begins.

**Build immediately:**

1. Project, user, roles and permissions.
2. Document ingestion and requirements extraction.
3. Procurement classification and value-estimation forms.
4. Versioned compliance rules engine with an `unconfirmed` status.
5. Supplier intelligence and preliminary market engagement.
6. Tender management and evaluation data structures.
7. Approval workflow and immutable audit history.

**Keep disabled until confirmed:**

- Legal route recommendation.
- Formal tender publication.
- Direct award workflows.
- Formal bidder negotiation.
- Final award authorization.
- Automated contract execution.

The distinction between an AI recommendation and an authorized procurement decision must be enforced in the backend, not merely described in a prompt.

## **9. The last information I need from GMT**

The most useful next step is to identify the actual organization behind GMT. "Other / not sure" is not enough to determine the legal regime.

**GMT legal and procurement identity**
Legal and Procurement Governance

GMT's procurement/legal representative should validate the organization's contracting-authority status, applicable procurement regime and internal procurement policies before the platform is used for a live procurement.

The platform must support this validation by recording the confirmed legal classification, applicable rules, approval records and supporting evidence.

Until validation is complete, the compliance status must remain provisional. The system may support development, testing, document processing and simulated procurement workflows, but must not independently authorize a live procurement route, formal tender publication or contract award.

This gives you the flexibility to build the product now without making unverified legal assumptions part of its architecture.

**One important implementation recommendation:** Have GMT's procurement/legal lead validate the legal classification and procurement policy before the system is used for a live tender. This is a compliance-critical public-sector workflow, so the software should preserve evidence and support decisions rather than claim to provide legal approval.

### **Official references for the engineering and compliance team**

- [Contracting authority definition](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-plan-phase/guidance-contracting-authority-definition-html?utm_source=chatgpt.com)
- [Procurement thresholds](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-define-phase/guidance-thresholds-html?utm_source=chatgpt.com)
- [Competitive tendering procedures](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-define-phase/competitive-tendering-procedures-html?utm_source=chatgpt.com)
- [Frameworks and open frameworks](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-define-phase/guidance-frameworks-html?utm_source=chatgpt.com)
- [Central Digital Platform and publication](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-procure-phase/guidance-central-digital-platform-and-publication-of-information-html?utm_source=chatgpt.com)
- [Below-threshold contracts](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-define-phase/guidance-below-threshold-contracts-html?utm_source=chatgpt.com)
- [Conflicts of interest](https://www.gov.uk/government/publications/procurement-act-2023-guidance-documents-define-phase/guidance-conflicts-of-interest-html?utm_source=chatgpt.com)