# Inpatient desk

The OPD Assistant's Inpatient workspace supports direct and OPD-referred admissions, doctor approval, bed allocation and transfer, repeated observations, nursing notes, assigned tasks, saved handovers and discharge.

## Setup

Apply the `inpatient` and `patients` migrations with the same `DATABASE_URL` used by the running app, then collect static assets. On the local setup, load `.env` before running `manage.py migrate`; running migrations with the local PostgreSQL administrator URL creates tables owned by that administrator and can leave the `hms` app role unable to read them. Add real wards and beds in Django Admin → Inpatient. No ward inventory or patient records are seeded automatically.

OPD Assistants see all wards. Doctors use **Inpatient** in their own sidebar and see their assigned stays. Administrators can view records and reassign a treating doctor with a reason. Only the treating doctor can approve admission or clinical discharge; administrators do not acquire clinical approval authority.

## Workflow

1. Choose a registered patient, enter the treating doctor and admission details, and request approval. A doctor may explicitly submit and approve their own request. An existing OPD consultation can be selected using its Request inpatient admission link.
2. Following approval, an assistant assigns an available bed. This records the admission time. Transfers retain occupancy history and put the old bed into Cleaning. Mark cleaning complete on the Beds page before reuse.
3. Use the patient record to save observations, notes, tasks and handovers. Observation and note corrections create linked records; original entries are retained. Incoming staff acknowledge their handovers. Handovers preserve the task, observation and service snapshot at the time of submission.
4. Doctors open admission-linked consultations from Orders & Reports. New prescriptions and service orders use existing pharmacy/service processing and billing. Existing OPD visits remain separate. Admission-linked consultations never automatically acquire or complete OPD appointments.
5. The assistant requests discharge. The treating doctor records the summary, advice and follow-up and approves it. Changing a clinical consultation after approval reopens discharge review. The doctor can also revoke approval explicitly.
6. Resolve open tasks or record a follow-up owner and plan, review pending services, and complete the departure checklist. Pending bills do not prevent departure. The bed becomes Cleaning and the stay is retained in patient history. Print the discharge summary or any saved handover.

## Boundaries

This release does not add room tariffs, deposits, automatic daily billing, medication administration charts, automated clinical scoring, or an IP Billing collection engine. Inpatient dues are existing bills linked through inpatient consultations; other patient dues appear separately. Cashiers continue using the existing collection workflows. Counselling report content remains restricted.

Admission transitions and bed allocation are transactional. Partial unique constraints enforce one open admission per patient and one current occupancy per bed/admission. Form submissions use request keys to prevent duplicate writes. Observations, notes and administrative changes have admission audit entries. Historical clinical records are read-only in Django Admin.

## Verification

Run `manage.py test inpatient` against PostgreSQL, alongside the affected OPD, consultation, pharmacy and billing suites. The inpatient suite uses synthetic patients and includes concurrent bed allocation, role checks, correction history, handover snapshots, repeated submission, appointment isolation, clinical approval invalidation and discharge with unpaid bills.
