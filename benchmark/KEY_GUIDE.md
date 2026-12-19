# How to build a tender answer key

CONTEXT
We are benchmarking an LLM pipeline that extracts a tender's evaluation rubric (eligibility/pre-qualification criteria, technical scoring rows with marks, slabs and CV sub-marks, evaluation method, key dates/fees, and changes made by corrigenda/addenda/pre-bid minutes/extensions). You are writing the ANSWER KEY that the pipeline's output will be scored against, so it must be exactly right and traceable to the documents. The pipeline's output must never be used to build the key; do NOT call LLMThing or any model API, and do NOT look at ~/apps/tender-extraction (the code) or any rubric.json produced by other tools. Read the documents yourself.

WHERE THINGS ARE (on ani-oracle)
- Tender files (copies, read-only for you): ~/apps/tender-extraction-bakeoff/sources/<tender>/
- Official evaluation results for context only (tech summaries etc.): ~/apps/tender-extraction-bakeoff/sources/<tender>/_official_results/ — useful to cross-check the marking scheme (e.g. max marks per criterion), but the key must come from the tender documents.
- Write the key to: ~/apps/tender-extraction-bakeoff/keys/<tender>.json
- Example of the style (for one tender, older narrower format): ~/apps/tender-extraction-bakeoff/answer_key.json
- Never modify anything under ~/apps/bihar-ites.
TOOLS on ani-oracle: pdftotext -f N -l N -layout file.pdf - ; pdfinfo; pdftoppm -f N -l N -r 150 -png file.pdf /tmp/x ; python3. For SCANNED pages (no text layer): render the page to PNG with pdftoppm and read the image yourself with your file-reading tool (it shows images). Page numbers are 1-based PDF page indexes of the file (not printed page labels).

KEY FORMAT (JSON). Every fact carries file + page + an exact quote copied from the page (for typed pages the quote must be findable with pdftotext on that page after whitespace normalisation; for scanned pages, your faithful transcription and set "scanned": true).
{
  "tender_id": "...",
  "built_by": "hand (agent reading documents); no model output used",
  "files": [{"name": "...", "role": "base_rfp|amendment|prebid_minutes|extension_notice|notice|boq|duplicate|other", "pages": N, "scanned_pages": [..] or "all"|"none", "notes": "..."}],
  "meta": {
    "title": {...}, "authority": {...}, "reference_no": {...},
    "emd_amount": {...}, "tender_fee": {...}, "processing_fee": {...} (or other fee types, as a list "other_fees"),
    "bid_validity_days": {...},
    "original_submission_date": {...}, "final_submission_date": {...},
    "original_bid_open_date": {...}, "final_bid_open_date": {...}
    // each: {"value": "...", "alt": ["other acceptable spellings"], "file": "...", "page": N, "quote": "...", "scanned": false}
    // if the tender does not state it: {"value": null, "not_stated": true, "note": "where you looked"}
  },
  "evaluation_method": {"type": "QCBS|L1|RFQ_EMPANELMENT|LCS|other", "technical_weight": x|null, "commercial_weight": x|null, "min_technical_score": x|null, "total_technical_marks": x|null, "category_minimums": [...], "commercial_formula": "...|null", "evidence": [{"file","page","quote"}], "notes": "..."},
  "amendments": [ {"source_file": "...", "page": N, "field": "what changed (e.g. bid submission deadline, PQ clause 3 turnover, TQ row 4 marks)", "before": "...", "after": "...", "quote_after": "...", "applies_to": "PQ-3|TQ-2|meta.final_submission_date|..."} ],
  "amendment_notes": "which amendments change only dates, which change criteria; duplicates; order of issue",
  "ambiguities": [ {"file","page","quote","issue": "e.g. number in words disagrees with digits; two clauses conflict"} ],
  "pq_criteria": [ {"sl": "RFP's own serial", "title": "...", "file": "...", "pages": [N,..], "quote": "exact excerpt of the requirement (>= 8 words)", "key_facts": ["fact|alternative spelling", ...], "numeric": [{"metric": "...", "value": x, "unit": "INR_Cr|years|count|..."}], "amended_by": null|"file", "final_text_after_amendment": "...|null"} ],
  "tq_criteria": [ {"sl": "...", "title": "...", "max_marks": x, "file": "...", "pages": [..], "quote": "...", "slabs": [{"label": "...", "marks": x}], "parts": [{"label": "...", "marks": x}], "cv_roles": [{"role": "...", "marks": x, "sub": [{"label": "...", "marks": x}]}], "amended_by": null|"file"} ],
  "traps": ["things a careless extractor would get wrong in this tender, with page refs"],
  "scoring_notes": "anything a scorer must know (e.g. criteria split across tables, rows that are informational only)"
}
RULES
- Include EVERY eligibility/pre-qualification row and EVERY technical scoring row exactly as the RFP numbers them. If there are no technical marks (pure L1/RFQ), tq_criteria is [] and say so in scoring_notes.
- Apply every amendment: key facts and marks must reflect the LATEST amendment; record each change in "amendments" with before/after. Date-only extensions: record each date change (submission AND opening) per notice.
- Technical marks must add up to total_technical_marks; if the RFP's own numbers do not add up, record that as an ambiguity, do not "fix" it.
- Numbers exactly as printed (INR amounts, years, counts, percentages).
- If something is genuinely unreadable or unclear, say so in the field's note; never guess.
