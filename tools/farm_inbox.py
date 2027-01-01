"""Select explicitly sanitized Farm cases from gh issue list JSON."""

import json
import re
import sys
from pathlib import Path

from forge.field_regression import Incident


def main(folder: Path) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    skipped = 0
    for item in json.load(sys.stdin):
        number = int(item["number"])
        if not (
            item["title"].startswith("[Farm field]")
            or any(label["name"] == "field-issue" for label in item["labels"])
        ):
            continue
        body = (item.get("body") or "").replace("\r", "")
        found = re.findall(r"^```json\s*\n(.*?)^\x60{3}\s*$", body, re.M | re.S)
        if len(found) != 1 or "Sanitized for Forge: yes" not in body.splitlines():
            print(f"#{number}: missing sanitization marker or single JSON block")
            skipped += 1
            continue
        try:
            case = Incident.model_validate_json(found[0])
        except ValueError:
            print(f"#{number}: incomplete or invalid evidence")
            skipped += 1
            continue
        case.incident = f"issue-{number}"
        (folder / f"{number}.json").write_text(case.model_dump_json(), encoding="utf-8")
    print(f"Reports needing input: {skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
