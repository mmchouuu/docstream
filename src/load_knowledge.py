"""API-only loading: python -m src.load_knowledge --manifest data/p2-verification/manifest.json."""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from src.ai_integration.client import AIClient, AIError
from src.ai_integration.knowledge import index_manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/ingestion/manifest.json"))
    parser.add_argument("--limit", type=int, default=0, help="Limit loading for a small smoke test")
    parser.add_argument("--question", help="Run one grounded query and save its response")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    try:
        if args.limit < 0:
            raise ValueError("limit must be nonnegative")
        client = AIClient(os.getenv("AI_API_KEY") or os.getenv("API_KEY") or "")
        state = index_manifest(client, args.manifest, limit=args.limit)
        if args.question:
            answer = client.answer(args.question, state["store_name"], state["articles"],
                                   model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
            output = args.manifest.parent / "assistant_response.json"
            output.write_text(json.dumps(answer, indent=2, ensure_ascii=False), encoding="utf-8")
            print(answer["text"])
        return 0
    except (AIError, ValueError, OSError, KeyError) as error:
        logging.error("%s", error)
        return 1


if __name__ == "__main__":
    sys.exit(main())
