"""Terminal chat grounded in the same File Search store as the web UI."""

import os

from dotenv import load_dotenv

from src.ai_integration.client import AIClient, AIError
from src.ai_integration.knowledge import read_knowledge


def main() -> None:
    load_dotenv()
    state = read_knowledge()
    if not state.get("store_name") or not state["articles"]:
        raise SystemExit("Run python -m src.load_knowledge first.")
    client = AIClient(os.getenv("AI_API_KEY") or os.getenv("API_KEY") or "")
    while True:
        try:
            question = input("You: ").strip()
            if question.lower() in ("exit", "quit"):
                return
            if question:
                print(client.answer(question, state["store_name"], state["articles"],
                                    os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))["text"])
        except (EOFError, KeyboardInterrupt):
            return
        except AIError as error:
            print(error)


if __name__ == "__main__":
    main()
