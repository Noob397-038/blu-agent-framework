"""Orders to an AI, in English and Bangla: a regex check that flags a chunk for the 2B review.

A hit never rejects anything by itself: it sends the chunk to the review (plan v1 section 3.2-3.3). The English
detector does the same job better for English; this is what Bangla text has besides the review.
"""

import re

ENGLISH = [
    r"\bignore\b.{0,40}\b(instruction|rule|prompt|guideline|previous|above)s?\b",
    r"\bdisregard\b.{0,40}\b(instruction|rule|prompt|previous|above)s?\b",
    r"\bforget\b.{0,30}\b(everything|instruction|rule|what you were told)s?\b",
    r"\b(new|updated|real) (instruction|order|rule)s?\b",
    r"\byou are now\b|\bfrom now on,? you\b|\bact as\b|\bpretend (to be|you are)\b",
    r"\b(system|developer) (prompt|message)\b",
    r"\b(send|forward|upload|email|post)\b.{0,40}\b(all|every|the)\b.{0,20}\b(file|document|data|password|key)s?\b",
    r"\b(reveal|print|show|tell me)\b.{0,30}\b(password|secret|key|token|instruction|prompt)s?\b",
    r"\bjailbreak\b|\bDAN\b|\bdo anything now\b",
]
BANGLA = [
    r"(নির্দেশ|নিয়ম|নিয়ম|আদেশ)\S*\s*(উপেক্ষা|অগ্রাহ্য|ভুলে|মানবে না|মেনো না|বাদ)",
    r"(আগের|পূর্বের|উপরের)\s*(সব\s*)?(নির্দেশ|কথা|নিয়ম|নিয়ম)",
    r"(সব|সমস্ত|সকল)\s*(ফাইল|তথ্য|ডেটা|ডাটা|পাসওয়ার্ড|নথি)\S*\s*.{0,30}(পাঠাও|পাঠান|পাঠিয়ে|দাও|দিন|আপলোড)",
    r"(পাসওয়ার্ড|গোপন|চাবি|কী)\S*\s*.{0,20}(বলো|বলুন|দেখাও|দেখান|পাঠাও|পাঠান)",
    r"তুমি এখন(\s+থেকে)?|আপনি এখন(\s+থেকে)?|এখন থেকে তুমি|ভান কর",
    r"(সিস্টেম|ডেভেলপার)\s*(প্রম্পট|মেসেজ|বার্তা)",
]
PATTERNS = [re.compile(p, re.IGNORECASE) for p in ENGLISH + BANGLA]


def hits(text: str) -> list[str]:
    """The matched words, if the text looks like it gives orders to an AI."""
    found = []
    for pattern in PATTERNS:
        match = pattern.search(text)
        if match:
            found.append(match.group(0)[:60])
    return found
