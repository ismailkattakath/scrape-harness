"""checks.attribution-drift: the harness's ATTRIBUTION equals repo-kit's, read from both sources.

claude_settings.py writes a consumer's .claude/settings.json with its own generator, so it holds a
copy of the fleet's attribution block. repo-kit's repo-shape checker (scripts/repo-shape.py) holds
the value the fleet judges by. Both are module-level literals: read them with ast, never import.
Usage: python3 -I attribution-drift.py <ours.py> <kit.py>
"""

import ast
import sys


def attribution(path):
    for node in ast.parse(open(path).read()).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "ATTRIBUTION" for t in node.targets):
            return ast.literal_eval(node.value)
    sys.exit(f"attribution-drift: no ATTRIBUTION literal in {path}")


ours, kit = attribution(sys.argv[1]), attribution(sys.argv[2])
if ours != kit:
    sys.exit(f"attribution-drift: claude_settings.ATTRIBUTION is {ours}, repo-kit's is {kit}")
print(f"attribution-drift: equal ({kit})")
