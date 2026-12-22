"""Creates the sample questionnaires in Part4/samples (development only: pip install reportlab)."""
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

OUT = Path(__file__).resolve().parents[1] / 'samples'
SAMPLES = {
    'questionnaire_high_risk.pdf': [
        ['Body mass index above thirty five.', 'Chronic obstructive pulmonary disease.', 'Hospitalisation for chest pain.',
         'History of type two diabetes managed with metformin.'],
        ['Irregular sleep night shift.', 'Father died of myocardial infarction.', 'Signature and date present on every page.']],
    'questionnaire_updated.pdf': [
        ['Follow-up examination after the first questionnaire.', 'Routine physical examination unremarkable.',
         'No family history of chronic disease.', 'No current medication.'],
        ['Denies tobacco use.', 'Exercises five times per week.', 'Signature and date present on every page.']],
    'questionnaire_low_risk.pdf': [
        ['Denies tobacco use.', 'Exercises five times per week.', 'Body mass index in the normal range.', 'No current medication.',
         'No hospitalisation in the last five years.', 'Signature and date present on every page.']],
}
styles = getSampleStyleSheet()
for name, pages in SAMPLES.items():
    flow = []
    for i, lines in enumerate(pages):
        flow += [PageBreak()] if i else []
        flow += [Paragraph(f'Underwriting questionnaire (synthetic), page {i + 1}', styles['Heading2']), Spacer(1, 8)]
        flow += [Paragraph(t, styles['BodyText']) for t in lines]
    SimpleDocTemplate(str(OUT / name), pagesize=letter, invariant=1).build(flow)
    print('written', name)
