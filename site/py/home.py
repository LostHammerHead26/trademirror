"""What the Overview asks you to do next: one action, plus the one after it.

Pure function on the finished report. Fixed order, so it never picks by profit or loss:
add trades, tag recent trades, look back at last week's commitment, choose a new one.
"""
from __future__ import annotations


def _s(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def steps(report):
    """Everything waiting for you, most useful first. Empty when you're up to date."""
    if not report["trades"]:
        return [{"id": "add", "title": "Add your tradebook", "text": "There are no closed trades in this data yet.", "button": "Add file"}]
    out = []
    n = len(report["tagging"]["recent"])
    if n:
        out.append({"id": "tag", "title": f"Tag {_s(n, 'recent trade')}", "button": "Start tagging",
                    "text": "Two taps each. You see the result only after tagging, so it can't sway your answer."})
    c = report.get("commitments")
    if report["source"] == "sample" or not c or c["active"]:
        return out                      # commitments are judged on your own trades only
    if c["review"]:
        out.append({"id": "review", "title": "Look back at last week's commitment", "text": f"{c['review']['text']}.", "button": "Review it"})
    else:
        week = "this week" if c["weeks"].get("current") else "next week"
        out.append({"id": "choose", "title": f"Choose one commitment for {week}", "button": "Choose one",
                    "text": "One thing to hold yourself to, Monday to Friday."})
    return out
