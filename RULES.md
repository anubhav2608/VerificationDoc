# Verification rules

> Generated from [`rules.yaml`](rules.yaml) by `python ruledocs.py`. **Do not edit by hand**; change `rules.yaml` and regenerate. A test fails if this file is out of date.

**Config version:** `default@v1+869a6a824f` (recorded on every verdict and in the audit log)

## How rules work

The AI model only reads fields off the documents. Everything below is plain, deterministic code that decides what those fields mean. A rule is either:

- **hard**: if it fails on fields the model read confidently, the case is **rejected**.
- **soft**: if it fails, the case goes to a **human reviewer**.

In both cases, if the failure rests on a field the model read with low confidence, the case goes to a human instead, because it may be a misread rather than fraud.

## Thresholds

| Setting | Value | Allowed range | Meaning |
|---|---|---|---|
| `min_field_conf` | 0.85 | 0.6 to 1.0 | A field the model read below this confidence is treated as possibly misread, so a failure resting on it goes to a human instead of being rejected. |
| `name_match` | 0.85 | 0.7 to 1.0 | Similarity (0 to 1) at which two names count as the same person. Word order and punctuation are ignored. |
| `min_age` | 18 | 0 to 120 | Youngest plausible age for the date of birth on an ID. |
| `max_age` | 100 | 1 to 120 | Oldest plausible age for the date of birth on an ID. |
| `min_grad_age` | 17 | 10 to 40 | Earliest plausible age at graduation. |

## Identity document

| Rule | What it checks | Severity | Status |
|---|---|---|---|
| `id.present_fields` | The ID shows an ID number, a name and a date of birth. | hard | on |
| `id.format` | The ID number is 12 digits and does not start with 0 or 1. | hard | on |
| `id.checksum` 🔒 | The ID number passes its Verhoeff checksum, which catches single-digit tampering and typos. | hard | on |
| `id.dob_plausible` | The date of birth is not in the future and implies an age within the allowed range. | soft | on |
| `decl.id_number` | The ID number on the document equals the one the applicant declared. | hard | on |
| `decl.dob` | The date of birth on the document equals the one the applicant declared. | hard | on |
| `decl.name` | The name on the ID matches the declared name (word order and punctuation ignored). | hard | on |
| `decl.father_name` | The father's name on the ID matches the declared one. Soft, because this field is often misread. | soft | on |

## Registry: identity

| Rule | What it checks | Severity | Status |
|---|---|---|---|
| `registry.identity_exists` 🔒 | The ID number exists in the identity registry. | hard | on |
| `registry.identity_active` 🔒 | The registry record for the ID is active (not revoked). | hard | on |
| `registry.identity_name` | The name on the ID matches the registry record. | hard | on |
| `registry.identity_dob` | The date of birth on the ID matches the registry record. | hard | on |

## Certificate

| Rule | What it checks | Severity | Status |
|---|---|---|---|
| `cert.present_fields` | The certificate shows a name, a certificate number and a graduation year. | hard | on |
| `cert.number_format` | The certificate number looks like CERT-YYYY-NNNNN. | hard | on |
| `cert.number_year` | The year inside the certificate number equals the printed graduation year. | soft | on |
| `cert.year_plausible` | The graduation year is not in the future and falls at a plausible age after birth. | hard | on |
| `decl.cert_name` | The name on the certificate matches the declared name. | hard | on |
| `decl.degree` | The degree on the certificate matches the declared degree. | hard | on |
| `decl.university` | The university on the certificate matches the declared university. | hard | on |
| `decl.graduation_year` | The graduation year on the certificate matches the declared year. | hard | on |
| `decl.certificate_no` | The certificate number matches the declared number. | hard | on |

## Registry: degree

| Rule | What it checks | Severity | Status |
|---|---|---|---|
| `registry.degree_exists` 🔒 | The certificate number exists in the university registry. | hard | on |
| `registry.degree_valid` 🔒 | The registry record for the certificate is valid (not revoked). | hard | on |
| `registry.degree_name` | The name on the certificate matches the registry record. | hard | on |
| `registry.degree_year` | The graduation year on the certificate matches the registry record. | hard | on |
| `registry.degree_university` | The university on the certificate matches the registry record. | hard | on |

## Across documents

| Rule | What it checks | Severity | Status |
|---|---|---|---|
| `xdoc.name_match` | The name on the ID matches the name on the certificate. | hard | on |

## Protected rules 🔒

These cannot be switched off, removed or downgraded to soft; the configuration is rejected on load if they are:

- `id.checksum`: an ID number that fails its checksum is a strong forgery signal
- `registry.identity_exists`: an ID the registry has never issued cannot be trusted
- `registry.identity_active`: revoked identities must never pass
- `registry.degree_exists`: a certificate the university has no record of cannot be trusted
- `registry.degree_valid`: revoked certificates must never pass

## Rule types

Rules in `rules.yaml` are assembled from this fixed set of building blocks. The file can never contain code or expressions.

| Type | Meaning |
|---|---|
| `required_fields` | every listed field was found on the document |
| `pattern` | a field matches an expected format |
| `checksum` | an ID number passes its checksum (Verhoeff) |
| `matches_declared` | a field on the document matches what the applicant declared |
| `age_in_range` | a date of birth implies a plausible age |
| `graduation_plausible` | a graduation year is not in the future and is a plausible age after birth |
| `number_encodes_year` | a certificate number's embedded year equals the printed year |
| `registry_exists` | the record exists in the registry |
| `registry_status` | the registry record has the expected status (e.g. active, valid) |
| `registry_matches` | a field on the document matches the registry record |
| `cross_doc_match` | a field on one document matches the same field on the other |
