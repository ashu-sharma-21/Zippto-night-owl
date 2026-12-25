# Zippto Night Owl: are late-night orders making or losing money?

**Answer:** night orders lose ₹21.52 each once night-store cost is included (day: +₹97.17).
Stop free night delivery, keep nights in Bengaluru (Mumbai on probation), close them in Gurugram and Hyderabad.

| Deliverable | Where |
|---|---|
| Report with 1-page CFO memo | [report/Zippto_Night_Owl_Report.pdf](report/Zippto_Night_Owl_Report.pdf) |
| SQL (cleaning, model, 12 questions) | [sql/](sql) |
| Experiment, scenarios, forecast | [src/analysis.py](src/analysis.py) |
| Dashboard (Streamlit) | [dashboard/app.py](dashboard/app.py) |
| Independent re-check of the 12 answers | [tests/test_numbers.py](tests/test_numbers.py) |

## How it fits together
```
data/raw/*.csv ─▶ sql/01_clean ─▶ sql/02_model ─▶ sql/03_questions ─▶ outputs/answers.json
                                        │
                                        ├─▶ src/analysis.py ─▶ outputs/*.csv ─▶ src/build_report.py ─▶ PDF
                                        └─▶ data/clean/ ─────▶ dashboard/app.py
```

## Run it
```bash
# put the dataset files in data/raw/
pip install -r requirements-analysis.txt
python src/run_pipeline.py     # cleaning, data-quality log, 12 answers
python src/analysis.py         # experiment, habit test, scenarios, forecast
python tests/test_numbers.py   # recompute the answers from raw files in pandas
python src/build_report.py     # PDF (uses DejaVu fonts)

pip install -r requirements.txt
streamlit run dashboard/app.py
```
The dashboard reads the cleaned files committed in `data/clean/`, so it runs without the raw data.

## Key choices
- Night = 00:00-04:00 IST. `legacy_pos` stamps are UTC and are shifted by 5h30m.
- A refund counts against its parent order's time, not the refund row's time.
- Night store cost includes idle store-nights and is spread over that store's night orders.
- Margin follows the cost-sheet formula; refund treatments are stress-tested in the report.

Built with an AI assistant; see "AI judgment" in the report.
