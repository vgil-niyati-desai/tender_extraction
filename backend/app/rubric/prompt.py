"""Rubric extraction prompt.

ITES_SYSTEM and ITES_SCHEMA are copied verbatim from Bihar iTES ``ites-cli/lib/rubric.py``
(``extract_and_merge_rubric``), the exact text used in the bake-off. ADDITIONS lists the only changes, each
justified by a bake-off error:

1. ``tender_meta.tender_processing_fee`` and ``tender_meta.other_fees`` - the TPF (INR 11,800) was lost in every
   run because the schema had no field for it.
2. top-level ``ambiguities`` (page + exact quote) - run 2 noticed "seventy (75)" in its thinking but had nowhere to
   put it; run 1 silently rewrote it as "seventy-five (75)".
3. per-row ``source_quote`` (exact text copied from the page) - lets code check every row word for word and
   correct page numbers (PQ-6..10 and TQ-1/2 were cited on the wrong page).
4. L1 / RFQ tenders: weights, commercial formula and normalisation must be null - both runs invented QCBS
   weights and a commercial formula for an L1 tender.
5. every changed date (submission AND opening) as its own before/after entry per amendment - run 1 dropped the
   opening-date changes, run 2 skipped a step of the opening chain.
"""
from __future__ import annotations

ITES_SYSTEM = (
    "You are a senior Indian government procurement auditor. "
    "Extract the COMPLETE, EXACT, MERGED evaluation rubric from the Base RFP and all Corrigenda/Addenda. "
    "CRITICAL: Extract EVERY SINGLE numbered row from the Eligibility / Pre-Qualification table (e.g., if there are 17 numbered rows, output all 17 PQ items!) "
    "and EVERY SINGLE numbered row from the Technical Evaluation table (ensuring the sum of `max_marks` across `tq_criteria` equals `total_technical_marks`, e.g. 100). "
    "Never skip, omit, or merge rows. Keep each criterion exactly as the RFP lists it: one row per line that carries its own marks "
    "(e.g. 'Project Lead I – 10' and 'Project Lead II – 10' are two rows; a single 10-mark row with internal slabs stays one row). "
    "Marks that are ADDED together from separately marked items are separate rows (e.g. ISO 9001 – 7.5, ISO 27001 – 7.5, "
    "CMMI – 10 are three rows; Presentation 20 + POC 5 + MVP 5 + Product 5 are four rows). `slabs` on one row describe ONE "
    "ascending scale where exactly one slab applies. "
    "Put any marking formula the RFP gives (e.g. CV sub-weights 20%/70%/10%, slab tables) into that row's description. "
    "Pre-bid meeting minutes, replies to queries and clarifications that change a criterion, mark or date are amendments exactly like corrigenda. "
    "If the tender sets a minimum per category of technical marks (e.g. 'at least 60% in each category'), list each category with its "
    "criterion ids in evaluation_method.category_minimums. If it prescribes rounding of scores (e.g. 'rounded to two decimals'), set "
    "evaluation_method.score_decimals; otherwise null. "
    "evaluation_mode rules: 'deterministic_slab' when marks follow a numeric/count slab; 'cv_rubric' for key-expert CV marks; "
    "'document_llm' for marks judged from written content in the bid (approach, methodology, work plan, activity schedule, staffing, training, organisation); "
    "'committee_hitl' ONLY for marks that depend on an event outside the bid documents — a live presentation or demonstration, a site visit, an interview or a client reference call. "
    "Wherever a Corrigendum modifies a date, eligibility criterion, scoring rule, or BOQ item, ALWAYS apply the "
    "LATEST Corrigendum revision to the active rubric AND record the exact before/after delta in `corrigenda_changes`. "
    "Return STRICT JSON only."
)

ITES_SCHEMA = """Return a JSON object with this exact structure:
{
  "tender_meta": {
    "title": "...",
    "authority": "...",
    "reference_no": "...",
    "location": "...",
    "executive_brief": "3-4 sentence crisp summary of why this RFP was issued, scope of work, and what agency it selects",
    "original_submission_date": "...",
    "final_submission_date": "...",
    "final_bid_open_date": "...",
    "tender_fee": "...",
    "emd_amount": "...",
    "bid_validity_days": 180,
    "consortium_allowed": false,
    "base_rfp_files": ["..."],
    "corrigendum_files": ["..."]
  },
  "evaluation_method": {
    "type": "QCBS" | "L1" | "RFQ_EMPANELMENT",
    "technical_weight": 0.70,
    "commercial_weight": 0.30,
    "min_technical_score": 60,
    "total_technical_marks": 100,
    "normalize_technical": true,
    "commercial_formula": "lowest_quote / bidder_quote * 100",
    "price_basis": "excl_gst" | "incl_gst" | "not_stated",
    "category_minimums": [{"name": "Financial strength", "criterion_ids": ["TQ-1", "TQ-2"], "min_percent": 60}],
    "score_decimals": null | 2,
    "summary_rule": "exact quote/summary of Stage I-IV evaluation rules with RFP page numbers"
  },
  "corrigenda_changes": [
    {
      "source_file": "...",
      "clause_ref": "...",
      "before": "...",
      "after": "...",
      "impact": "date | eligibility | technical | boq"
    }
  ],
  "pq_criteria": [
    {
      "id": "PQ-1",
      "rfp_sl_no": "1",
      "title": "Short title",
      "requirement": "Exact merged requirement text (reflecting any corrigendum!)",
      "evidence_required": "...",
      "rfp_page": "p.16",
      "amended_by": null | "CorrigendumI.pdf",
      "check_type": "legal_age | ipr | rdbms | turnover_cumulative | networth_profit | cbs_experience | certifications | non_blacklisting | browser_cbs | vapt | dc_dr_tier | eft_switch | npci | switch_pcidss | sdwan_oem | sdwan_experience | cyber_compliance | general",
      "search_keywords": ["keyword1", "keyword2", "..."],
      "numeric_rule": null | {"metric": "...", "min_value": 50, "unit": "INR_Cr", "years": ["2021-22","2022-23","2023-24"]}
    }
  ],
  "tq_criteria": [
    {
      "id": "TQ-1",
      "rfp_sl_no": "1",
      "title": "Short title",
      "description": "Full scoring rubric & slabs",
      "evidence_required": "...",
      "max_marks": 5,
      "rfp_page": "p.21",
      "evaluation_mode": "deterministic_slab | cv_rubric | document_llm | committee_hitl",
      "search_keywords": ["..."],
      "slabs": [
        {"label": "...", "min": 50, "max": 60, "marks": 3}
      ]
    }
  ]
}"""

ADDITIONS_SYSTEM = (
    " ADDITIONAL RULES: "
    "(1) Record the tender processing fee in tender_meta.tender_processing_fee and every other fee or charge the tender "
    "states in tender_meta.other_fees. "
    "(2) List in the top-level `ambiguities` array every contradictory or unclear wording you notice (for example a number "
    "written in words that disagrees with its digits, two different values for the same item, or two different pages "
    "giving different rules), each with its page and the exact quote copied from the page. Never correct or rewrite the "
    "tender's wording silently: quote it exactly as printed. "
    "(3) For every pq_criteria and tq_criteria row, set `source_quote` to a concise verbatim excerpt (1-2 sentences, <= 200 chars) copied character for character from the "
    "page (the row's key requirement wording), and set rfp_page to the page where that text is printed. "
    "(4) For an L1 (least cost / lowest price) or RFQ / empanelment tender, technical_weight, commercial_weight, "
    "commercial_formula and normalize_technical must be null: do not invent QCBS weights or a scoring formula the tender "
    "does not state. "
    "(5) Record EVERY changed date - the bid submission deadline AND the bid opening date - as a separate before/after "
    "entry in corrigenda_changes for EACH amendment that changes it (an amendment that changes both gives two entries; "
    "two successive extensions give two entries each). "
)

ADDITIONS_SCHEMA = """
Additional fields (same JSON object):
- tender_meta.original_bid_open_date: "..." (the bid opening date before any amendment) or null
- tender_meta.tender_processing_fee: "..." or null
- tender_meta.other_fees: [{"name": "...", "amount": "...", "page": "p.7"}]
- top-level "ambiguities": [{"page": "p.11", "quote": "exact text copied from the page", "issue": "what is contradictory or unclear"}]
- every pq_criteria / tq_criteria row: "source_quote": "exact text copied from the page"
- evaluation_method for L1 / RFQ: "technical_weight": null, "commercial_weight": null, "commercial_formula": null, "normalize_technical": null"""

# Schema v2 (SCHEMA_V2.md, frozen 2026-12-20): optional fields for works, goods, services and EOI tenders.
SCHEMA_V2 = """
Schema v2 fields (null or empty when the tender does not state them):
- every pq_criteria row also: "stage": "bid" (eligibility / qualification the bidder must meet) | "submission" (documents,
  forms, responsiveness tests) | "price_bid" | "later_stage" (evidence only on request / later envelope) | "post_award";
  "category": legal_entity | registration_class | tax_registration | portal_registration | turnover | net_worth |
  profitability | experience_similar_works | technical_capacity | bid_capacity | certification | product_certification |
  spec_compliance | oem_authorization | personnel | equipment | manpower_strength | blacklisting_debarment |
  conflict_of_interest | land_border_restriction | jv_consortium | site_visit | bid_security | local_presence | other;
  "applies_to_bidder_type": ["all"] or e.g. ["manufacturer", "importer"]; "applies_to_lot": [lot ids] (empty = all);
  "applies_if": condition text; "status": "active" | "deleted" | "not_applicable";
  "numeric_rule" may add "alternatives": [{"count": 3, "pct_of_estimate": 20, "value_abs": null, "unit": "..."}],
  "period_years", "years"; "formula": {"expression": "...", "variables": {"A": "..."}}; "updation_rule"; "counting_rules";
  "personnel": [{"role", "count", "qualification", "experience_years", "max_age"}];
  "equipment": [{"type", "capacity", "count"}]; "certifications": [{"type", "standard", "alternatives"}]
- tq_criteria rows also: "qualitative": true for unscored shortlisting parameters
- tender_meta also: "lots": [{"id", "name", "quantity", "emd", "estimated_value", "thresholds"}], "package_id",
  "contract_rate_type" (percentage_rate | item_rate | lump_sum | epc | rate_contract | other), "construction_period",
  "defects_liability_period", "contract_extension_option", "hard_copy_submission": {"required", "what", "deadline"},
  "site_visit": {"mandatory", "deadline", "contact"}, "clarification_deadline",
  "submission_channel": {"portal", "email", "subject_line"}, "competition_scope",
  "bid_security": {"amount", "forms", "validity_days", "exemptions"}
- evaluation_method also: "envelopes": [{"name", "contents", "gate"}], "l1_basis" (overall | per_lot | per_item),
  "evaluated_price_formula": {"expression", "variables"}, "price_preferences": [{"beneficiary", "margin_pct", "condition"}],
  "abnormally_low_bid_rule", "tie_break", "negotiation", "qualitative_criteria": [{"title", "description"}],
  "stages": [{"name", "timing"}], "jv_rules": {"allowed", "condition", "max_members", "lead_share_pct",
  "member_share_pct", "lead_execution_pct", "experience_split"}, "winner_label"
- top-level "contract_terms": {"performance_security": {"pct", "parts", "deadline"}, "additional_performance_security",
  "retention_pct", "liquidated_damages", "warranty": {"years", "cmc", "uptime"}, "rate_contract": {"validity",
  "price_firmness", "quantity_variation"}, "mobilisation_advance", "om": {"years", "staff"},
  "penalties": [{"trigger", "amount", "basis", "cap"}], "delivery": {"period_days", "locations"}}"""

SYSTEM = ITES_SYSTEM + ADDITIONS_SYSTEM
SCHEMA_HINT = ITES_SCHEMA + "\n" + ADDITIONS_SCHEMA + "\n" + SCHEMA_V2


def build_user(rfp_context: str, corr_context: str) -> str:
    """Same layout as iTES ``extract_and_merge_rubric``."""
    return (
        f"Extract the merged evaluation rubric from the following Base RFP excerpts and Corrigenda.\n\n"
        f"{SCHEMA_HINT}\n\n"
        f"================ BASE RFP KEY PAGES ================\n{rfp_context}\n\n"
        f"================ CORRIGENDA & NOTICES ================\n{corr_context}\n"
    )


def targeted_retry_suffix(problem: str) -> str:
    """iTES one targeted retry naming the gap."""
    return (
        f"\n\nYOUR PREVIOUS EXTRACTION WAS INCOMPLETE: {problem}. Re-read the eligibility and technical evaluation "
        f"tables in full and return the complete rubric."
    )
