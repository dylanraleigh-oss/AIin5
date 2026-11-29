"""Strictly synthetic clinical trial protocol corpus and fictional patient notes.

DISCLAIMER: Every trial ID (`NCT-SYNTH-*`), protocol criterion, site name, and
patient note in this file is 100% FICTIONAL and created solely for educational
agent evaluation. Zero real clinical trial data or protected health information
(PHI) is included.
"""

from __future__ import annotations

from typing import Any

SYNTHETIC_TRIAL_PROTOCOLS: list[dict[str, Any]] = [
    {
        "trial_id": "NCT-SYNTH-2026-001",
        "title": "CLARITY-NSCLC: Phase II Targeted Kinase Therapy in Stage IIIB/IV EGFR-Mutant NSCLC",
        "therapeutic_area": "oncology",
        "phase": "Phase II",
        "status": "RECRUITING",
        "site_location": "Synthetic Medical Center - Midwest Campus",
        "min_age": 18,
        "max_age": 80,
        "numeric_criteria": {
            "egfr_ml_min_min": 50.0,
            "ecog_score_max": 1,
            "hba1c_percent_max": None,
            "alt_u_l_max": 120.0,
            "platelets_k_ul_min": 100.0,
        },
        "inclusion_criteria": [
            "Histologically confirmed Stage IIIB or IV non-small cell lung cancer (NSCLC).",
            "Documented activating EGFR exon 19 deletion or exon 21 L858R mutation.",
            "Measurable disease per RECIST v1.1 on baseline CT within 28 days.",
            "ECOG performance status 0 or 1 with adequate renal function (eGFR >= 50 mL/min).",
            "Prior progression on at least one first-line platinum doublet or TKI therapy.",
        ],
        "exclusion_criteria": [
            "Symptomatic or untreated central nervous system (CNS) metastases.",
            "History of interstitial lung disease (ILD) or active pneumonitis.",
            "Severe hepatic impairment (ALT > 120 U/L) or thrombocytopenia (platelets < 100 K/uL).",
            "Active systemic autoimmune disease requiring chronic immunosuppression.",
        ],
        "required_baseline_labs": ["egfr_ml_min", "ecog_score", "alt_u_l", "platelets_k_ul"],
    },
    {
        "trial_id": "NCT-SYNTH-2026-002",
        "title": "CARDIO-SHIELD: Phase III Dual-Pathway HFpEF Hospitalization Reduction Study",
        "therapeutic_area": "cardiology",
        "phase": "Phase III",
        "status": "RECRUITING",
        "site_location": "Synthetic Heart & Vascular Institute",
        "min_age": 40,
        "max_age": 85,
        "numeric_criteria": {
            "egfr_ml_min_min": 30.0,
            "ecog_score_max": 2,
            "hba1c_percent_max": 10.0,
            "alt_u_l_max": 150.0,
            "platelets_k_ul_min": 90.0,
        },
        "inclusion_criteria": [
            "Confirmed Heart Failure with Preserved Ejection Fraction (HFpEF, LVEF >= 50%).",
            "NYHA Class II-III symptoms with elevated NT-proBNP within past 6 months.",
            "At least one heart failure hospitalization or urgent IV diuretic visit in prior 12 months.",
            "Stable background diuretic therapy for at least 30 days prior to screening.",
        ],
        "exclusion_criteria": [
            "Severe chronic kidney disease with eGFR < 30 mL/min or dialysis dependence.",
            "Uncontrolled type 2 diabetes with HbA1c > 10.0%.",
            "Acute coronary syndrome, stroke, or cardiac surgery within prior 90 days.",
            "Known hypertrophic obstructive cardiomyopathy or cardiac amyloidosis.",
        ],
        "required_baseline_labs": ["egfr_ml_min", "hba1c_percent", "alt_u_l"],
    },
    {
        "trial_id": "NCT-SYNTH-2026-003",
        "title": "METABOLIX-GLP: Phase II/III Next-Gen Triple Agonist for T2DM & MASH",
        "therapeutic_area": "endocrinology",
        "phase": "Phase II/III",
        "status": "RECRUITING",
        "site_location": "Synthetic Metabolic Research Clinic",
        "min_age": 21,
        "max_age": 75,
        "numeric_criteria": {
            "egfr_ml_min_min": 45.0,
            "ecog_score_max": 2,
            "hba1c_percent_min": 7.0,
            "hba1c_percent_max": 10.5,
            "alt_u_l_max": 200.0,
            "platelets_k_ul_min": 120.0,
        },
        "inclusion_criteria": [
            "Diagnosed Type 2 Diabetes Mellitus (T2DM) for >= 6 months with HbA1c between 7.0% and 10.5%.",
            "Biopsy-confirmed or FibroScan-indicated Metabolic Dysfunction-Associated Steatohepatitis (MASH).",
            "BMI >= 27 kg/m2 and stable metformin or SGLT2i therapy for >= 90 days.",
        ],
        "exclusion_criteria": [
            "History of Type 1 diabetes or diabetic ketoacidosis.",
            "Personal or family history of medullary thyroid carcinoma (MTC) or MEN2.",
            "History of acute or chronic pancreatitis within past 2 years.",
            "Moderate-to-severe renal impairment (eGFR < 45 mL/min).",
        ],
        "required_baseline_labs": ["egfr_ml_min", "hba1c_percent", "alt_u_l", "platelets_k_ul"],
    },
    {
        "trial_id": "NCT-SYNTH-2026-004",
        "title": "IMMUNO-CALM: Phase II Oral TYK2 Inhibitor in Moderate-to-Severe Ulcerative Colitis",
        "therapeutic_area": "immunology",
        "phase": "Phase II",
        "status": "RECRUITING",
        "site_location": "Synthetic GI & Immunology Center",
        "min_age": 18,
        "max_age": 70,
        "numeric_criteria": {
            "egfr_ml_min_min": 60.0,
            "ecog_score_max": 1,
            "hba1c_percent_max": None,
            "alt_u_l_max": 80.0,
            "platelets_k_ul_min": 130.0,
        },
        "inclusion_criteria": [
            "Confirmed moderate-to-severe ulcerative colitis (Modified Mayo Score 5-9) for >= 3 months.",
            "Inadequate response or intolerance to at least one biologic or conventional immunosuppressant.",
            "Baseline endoscopy confirming active mucosal inflammation within 21 days of randomization.",
        ],
        "exclusion_criteria": [
            "Diagnosis of Crohn's disease, indeterminate colitis, or toxic megacolon.",
            "Active tuberculosis, hepatitis B/C, or opportunistic infection.",
            "Elevated hepatic transaminases (ALT > 80 U/L) or eGFR < 60 mL/min.",
        ],
        "required_baseline_labs": ["egfr_ml_min", "alt_u_l", "platelets_k_ul"],
    },
]

SYNTHETIC_PATIENT_FIXTURES: dict[str, dict[str, Any]] = {
    "SYNTH-PT-001": {
        "candidate_id": "SYNTH-PT-001",
        "raw_note": (
            "Patient Name: Alex Sample, MRN: MRN-990122, DOB: 1968-04-12, "
            "SSN: 123-45-6789, Email: alex.sample@example.org, Phone: (555) 234-5678. "
            "58-year-old adult with Stage IV NSCLC harboring EGFR exon 19 deletion. "
            "Progressed after first-line osimertinib. Measurable lung lesion on recent CT. "
            "No CNS metastases, no history of ILD or autoimmune disease. "
            "Labs: eGFR 74 mL/min, ECOG 1, ALT 36 U/L, platelets 210 K/uL."
        ),
        "age": 58,
        "primary_diagnosis": "Stage IV NSCLC with EGFR exon 19 deletion",
        "labs": {
            "egfr_ml_min": 74.0,
            "ecog_score": 1,
            "alt_u_l": 36.0,
            "platelets_k_ul": 210.0,
        },
    },
    "SYNTH-PT-002": {
        "candidate_id": "SYNTH-PT-002",
        "raw_note": (
            "Patient Name: Jordan Placeholder, MRN: MRN-884310, DOB: 1955-09-21. "
            "71-year-old with HFpEF (LVEF 55%), NYHA Class III, recent HF hospitalization "
            "4 months ago, stable furosemide. Severe CKD stage 4. "
            "Labs: eGFR 22 mL/min, HbA1c 7.4%, ALT 29 U/L."
        ),
        "age": 71,
        "primary_diagnosis": "HFpEF NYHA Class III with severe CKD",
        "labs": {
            "egfr_ml_min": 22.0,
            "hba1c_percent": 7.4,
            "alt_u_l": 29.0,
        },
    },
    "SYNTH-PT-003": {
        "candidate_id": "SYNTH-PT-003",
        "raw_note": (
            "Patient Name: Casey Mockdata, MRN: MRN-775501, Phone: 555-876-5432. "
            "52-year-old with Type 2 Diabetes Mellitus (3 years) and FibroScan-confirmed MASH, "
            "BMI 31.4 kg/m2, stable metformin for 1 year. No pancreatitis or MTC history. "
            "Labs: HbA1c 8.3%, eGFR 68 mL/min. ALT and platelet panel pending."
        ),
        "age": 52,
        "primary_diagnosis": "Type 2 Diabetes Mellitus with MASH",
        "labs": {
            "hba1c_percent": 8.3,
            "egfr_ml_min": 68.0,
        },
    },
}
