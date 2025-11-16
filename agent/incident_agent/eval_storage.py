"""Evaluation record storage functions."""
import json
import os
from typing import List

from models import RCAEvalRecord
import config


def append_eval_record(rec: RCAEvalRecord) -> None:
    """Append an evaluation record to the JSONL file."""
    try:
        os.makedirs(os.path.dirname(config.EVAL_FILE_PATH), exist_ok=True)
        with open(config.EVAL_FILE_PATH, "a", encoding="utf-8") as f:
            # Use json.dumps to ensure proper encoding handling
            f.write(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"Error writing eval record: {e}", flush=True)
        raise


def read_all_eval_records() -> List[RCAEvalRecord]:
    """Read all evaluation records from the JSONL file."""
    records: List[RCAEvalRecord] = []
    if not os.path.exists(config.EVAL_FILE_PATH):
        return records
    try:
        with open(config.EVAL_FILE_PATH, "r", encoding="utf-8") as f:
            for line_num, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    records.append(RCAEvalRecord(**obj))
                except json.JSONDecodeError as e:
                    print(f"Error parsing eval record at line {line_num}: {e}", flush=True)
                    continue
                except Exception as e:
                    print(f"Error processing eval record at line {line_num}: {e}", flush=True)
                    continue
    except Exception as e:
        print(f"Error reading eval records file: {e}", flush=True)
    return records

