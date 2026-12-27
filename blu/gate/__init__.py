"""Gate 2, the security team (plan v1 section 3): outside content in, fixed forms out, or rejected with why.

    rules.py    rule-based checks first: control and invisible characters, NFKC, look-alike letters, lengths
    orders.py   a Bangla and English check for orders to an AI
    review.py   the injection detector (English only) and the Qwen3.5-2B review; all Bangla or mixed text is reviewed
    service.py  blu-gate: meeting audio (live), transcription piece by piece, the checks, the forms
"""
