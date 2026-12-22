"""
make_sample_data.py
-------------------
Generates the SYNTHETIC policy data used by train_underwriting_model.py.

Why synthetic: the Part II database holds the logical schema and the real public
lake data, but no real policyholders (real policy and medical data are protected
health information and are not available to the project).  The generator therefore
creates contracts with the columns of the Part II tables and one underwriting
document per contract, whose OCR text is stored in Document.ExtractedMetadata.

Outputs (in --out, default data/):
    contract_sample.csv  one row per contract: Contract / ContractBenefit /
                         ContractPremium / Party attributes + 12-month claim outcome
    document_ocr.csv     one OCR-processed questionnaire or medical record per contract

How the claim outcome is simulated
    * every contract is placed in a REAL county of the lake (lake_data/), and the
      county's real diabetes and obesity prevalence raise the claim probability;
    * age, number of benefits and payment mode also matter;
    * a "narrative severity" factor (smoking, diabetes, hospital stays ...) is NOT in
      any structured column: it is only written in the document text, with noise.
      A model can only use it by reading the unstructured text.

Run:    python make_sample_data.py --out data --contracts 12000 --seed 42
"""
import argparse
import os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))

# Four narrative severity levels. Each level draws from its own phrase bank with a
# characteristic vocabulary - exactly how a real OCR corpus behaves: the words that
# separate a clean questionnaire from a diabetic smoker are stable across documents.
LEVEL_PHRASES = {
    0: ["denies tobacco use", "no family history of chronic disease",
        "exercises five times per week", "body mass index in the normal range",
        "no current medication", "denies alcohol use",
        "routine physical examination unremarkable",
        "no hospitalisation in the last five years"],
    1: ["social smoker on weekends", "mild asthma controlled with an inhaler",
        "slightly overweight", "family history of high cholesterol",
        "exercises once a week", "seasonal allergy only",
        "no current medication", "desk based occupation"],
    2: ["overweight with body mass index near thirty", "elevated cholesterol",
        "sedentary occupation", "family history of diabetes", "frequent mental distress",
        "former smoker ten pack year history", "sleeps less than six hours",
        "occasional high blood pressure readings"],
    3: ["current smoker one pack per day",
        "history of type two diabetes managed with metformin",
        "chronic obstructive pulmonary disease", "hospitalisation for chest pain",
        "body mass index above thirty five", "irregular sleep night shift",
        "exposed to dust at the construction site",
        "father died of myocardial infarction"],
}
BOILERPLATE = ["Applicant appeared in person at the branch office",
               "Identity documents verified by the agent",
               "Questionnaire completed in English",
               "Signature and date present on every page",
               "Reviewed by the underwriting unit"]


def make_text(rng, level):
    level = int(level)
    bank = LEVEL_PHRASES[level]
    k = int(rng.integers(4, len(bank) + 1))
    picks = rng.choice(bank, size=k, replace=False)
    filler = rng.choice(BOILERPLATE, size=2, replace=False)
    sentences = [f"{p.capitalize()}." for p in picks] + [f"{f}." for f in filler]
    rng.shuffle(sentences)
    return " ".join(sentences)


def county_table():
    """Real counties of the lake with their diabetes and obesity prevalence."""
    obs = pd.read_csv(os.path.join(HERE, 'lake_data', 'indicatorobservation.csv'), dtype={'CountyFIPS': str})
    wide = obs[obs.IndicatorID.isin(['PLACES_DIABETES', 'PLACES_OBESITY'])]         .pivot_table(index='CountyFIPS', columns='IndicatorID', values='Value')
    return wide.dropna().reset_index()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--contracts", type=int, default=12000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    n = args.contracts

    counties = county_table()
    ch = counties.iloc[rng.integers(0, len(counties), n)].reset_index(drop=True)

    age = np.clip(rng.normal(44, 14, n), 18, 79).round(0).astype(int)
    gender = rng.choice(["F", "M"], n, p=[0.52, 0.48])
    lob = rng.choice(["Life", "AH", "Flex"], n, p=[0.45, 0.35, 0.20])
    account_type = np.where(lob == "Flex", "Group",
                            rng.choice(["Individual", "Group"], n, p=[0.75, 0.25]))
    payment = rng.choice(["Monthly", "Quarterly", "Annual"], n, p=[0.55, 0.25, 0.20])
    benefit_count = rng.integers(1, 5, n)
    coverage = np.round(rng.lognormal(10.4, 0.7, n), 0)
    annual_premium = np.clip(np.round(coverage * rng.uniform(0.012, 0.045, n)
                                      + rng.normal(300, 80, n), 2), 120, None)

    # latent claim propensity (logistic model)
    nl = rng.normal(0, 1, n)                      # narrative severity: only in the text
    z = (-2.55
         + 0.036 * (age - 44)
         + 0.120 * (ch["PLACES_DIABETES"].values - 11)
         + 0.030 * (ch["PLACES_OBESITY"].values - 37)
         + 0.95 * nl
         + 0.28 * (benefit_count - 2)
         + np.where(payment == "Monthly", 0.10, 0.0)
         + rng.normal(0, 0.38, n))
    claim_flag = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(int)

    # OCR text: the narrative level with transcription noise
    level = np.digitize(nl + rng.normal(0, 0.30, n), [-0.80, -0.10, 0.55])
    docs = [make_text(rng, l) for l in level]

    contract = pd.DataFrame({
        "ContractID": [f"C-{i:07d}" for i in range(1, n + 1)],
        "LineOfBusiness": lob, "InsuredAge": age, "Gender": gender,
        "AccountType": account_type, "PaymentMode": payment,
        "BenefitCount": benefit_count, "CoverageAmount": coverage,
        "AnnualPremium": annual_premium, "CountyFIPS": ch["CountyFIPS"].values,
        "ClaimOccurred": claim_flag,
    })
    contract.to_csv(os.path.join(args.out, "contract_sample.csv"), index=False)

    pd.DataFrame({
        "DocumentID": [f"D-{i:07d}" for i in range(1, n + 1)],
        "ContractID": contract["ContractID"],
        "DocumentType": rng.choice(["UnderwritingQuestionnaire", "MedicalRecord"], n, p=[0.8, 0.2]),
        "PageCount": rng.integers(1, 9, n),
        "OCRConfidence": np.round(rng.uniform(0.82, 0.99, n), 3),
        "ExtractedText": docs,
    }).to_csv(os.path.join(args.out, "document_ocr.csv"), index=False)

    print(f"contracts={n} counties={contract.CountyFIPS.nunique()} claim_rate={claim_flag.mean():.3f}")


if __name__ == "__main__":
    main()
