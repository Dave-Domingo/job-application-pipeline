# scripts/check_prompt_sync.py
#
# Deterministic check that the schematic sections embedded verbatim in
# cover_letter_writer.md and cover_letter_reviser.md haven't drifted
# apart. Both files embed §0, §6-§10, the Validated Quality Example, and
# Forbidden Claims and Claim Boundaries as a deliberate copy (see the
# header comment in cover_letter_reviser.md for why — each model call
# only sees its own prompt, so a one-line "follow the writer's rules"
# instruction doesn't actually work). A manual copy is an accepted MVP
# tradeoff, not a long-term architecture choice.
#
# This script exists because "remember to update both files" is exactly
# the kind of thing this project has repeatedly found unreliable to rely
# on — same reason word counts and em-dash checks are computed in Python
# instead of trusted from a model's self-report. Run this after editing
# either prompt file, before testing.
#
# Usage: python scripts/check_prompt_sync.py
# Exit code 0 if in sync, 1 if drifted (prints exactly what differs).

import re
import sys
from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_WRITER_PATH = _PROMPTS_DIR / "cover_letter_writer.md"
_REVISER_PATH = _PROMPTS_DIR / "cover_letter_reviser.md"

# Headers that must appear, in order, in both files with identical
# content between them. "### §N. Title" sections plus the two "## "
# sections that are also shared verbatim.
_SHARED_HEADERS = [
    "### §0. Philosophy",
    "### §6. Letter Length",
    "### §7. Section Construction Protocol",
    "### §8. Voice and Style",
    "### §9. The Five AI Writing Traps",
    "### §10. Bounded Elaboration and Confirmation Workflow",
    "## Validated Quality Example",
    "## Forbidden Claims and Claim Boundaries",
]

# Bounds the last real section's extent — not itself compared. Without
# these, the last section in _SHARED_HEADERS has no terminator and
# silently captures everything to EOF, including content that was never
# meant to be identical (Output Schema differs by design, and the
# reviser has a "Revision-Specific Protocol" section with no counterpart
# in the writer prompt sitting between the shared content and the
# "Final check" line).
_END_BOUNDARIES = [
    "## Revision-Specific Protocol",
    "**Final check before writing the draft",
]


def _extract_sections(text: str, headers: list[str]) -> dict[str, str]:
    """
    Returns {header: content_between_this_header_and_the_next_match}.
    Content extends until the next header in _SHARED_HEADERS OR the next
    heading of equal-or-higher level, whichever comes first.
    """
    sections = {}
    for i, header in enumerate(headers):
        start = text.find(header)
        if start == -1:
            sections[header] = None
            continue
        start += len(header)
        # Section ends at whichever boundary (next header, or the fixed
        # end-of-shared-content marker for the last header) appears
        # soonest after this header.
        candidate_positions = [
            pos for pos in (text.find(b, start) for b in headers[i + 1:] + _END_BOUNDARIES)
            if pos != -1
        ]
        end = min(candidate_positions) if candidate_positions else len(text)
        sections[header] = text[start:end].strip()
    return sections


def main() -> int:
    writer_text = _WRITER_PATH.read_text(encoding="utf-8")
    reviser_text = _REVISER_PATH.read_text(encoding="utf-8")

    writer_sections = _extract_sections(writer_text, _SHARED_HEADERS)
    reviser_sections = _extract_sections(reviser_text, _SHARED_HEADERS)

    mismatches = []
    for header in _SHARED_HEADERS:
        w = writer_sections.get(header)
        r = reviser_sections.get(header)
        if w is None:
            mismatches.append(f"  '{header}': missing from cover_letter_writer.md")
            continue
        if r is None:
            mismatches.append(f"  '{header}': missing from cover_letter_reviser.md")
            continue
        if w != r:
            # Find first differing line for a useful pointer, not just "differs"
            w_lines = w.splitlines()
            r_lines = r.splitlines()
            first_diff = next(
                (i for i in range(min(len(w_lines), len(r_lines))) if w_lines[i] != r_lines[i]),
                min(len(w_lines), len(r_lines)),
            )
            mismatches.append(
                f"  '{header}': content differs starting near line {first_diff} of the section\n"
                f"    writer:   {w_lines[first_diff] if first_diff < len(w_lines) else '(section ends here)'}\n"
                f"    reviser:  {r_lines[first_diff] if first_diff < len(r_lines) else '(section ends here)'}"
            )

    if mismatches:
        print("PROMPT SYNC CHECK FAILED — cover_letter_writer.md and cover_letter_reviser.md "
              "have drifted apart in sections that must stay identical:\n")
        print("\n".join(mismatches))
        print("\nFix: copy the correct version of each mismatched section into both files.")
        return 1

    print(f"Prompt sync check passed — {len(_SHARED_HEADERS)} shared sections "
          "are identical between cover_letter_writer.md and cover_letter_reviser.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
