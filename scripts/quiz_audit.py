#!/usr/bin/env python3
"""Check the questions themselves: every topic, several visits, no model and no network.

    python scripts/quiz_audit.py                      # this checkout
    python scripts/quiz_audit.py --repo /other/checkout
"""
from __future__ import annotations

import argparse
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

LANGUAGES = ("Spanish", "French", "Hindi")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--visits", type=int, default=6, help="lessons on the same topic")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    sys.path.insert(0, args.repo)
    from fluent_ai import agent, curriculum, state

    random.seed(args.seed)
    count, by_language = Counter(), defaultdict(Counter)
    for language in LANGUAGES:
        starter = curriculum._topic_to_lesson(curriculum._load_language(language.lower())["generic"])
        for level, topics in curriculum.topics_by_level(language).items():
            for topic in topics:
                bank = curriculum.topic_lesson(language, level, topic)
                count["topics"] += 1
                empty = level not in ("A1", "A2") and bank["vocabulary"] == starter["vocabulary"]
                count["empty"] += empty
                by_language[language]["empty"] += empty
                learner = state.default_state(language)
                learner["active_language"] = language
                learner["preferences"]["daily_quiz_questions"] = 6
                lesson = {"language": language, "level": level, "topic": topic, "focus_skill": bank["focus_skill"], "difficulty": "steady",
                          "vocabulary": bank["vocabulary"], "examples": bank["examples"], "source": "openai"}
                own = {agent.normalize(text) for pair in [*bank["vocabulary"], *bank["examples"]] for text in pair}
                words = {agent.normalize(word) for word, _meaning in bank["vocabulary"]}
                meanings = {agent.normalize(meaning): agent.normalize(word) for word, meaning in bank["vocabulary"]}
                asked, previous = set(), None
                for _visit in range(args.visits):
                    quiz = agent.generate_quiz(learner, lesson)
                    texts = [f" {agent.normalize(' '.join([q['prompt'], *q.get('choices', [])]))} " for q in quiz]
                    prompts = {q["prompt"] for q in quiz}
                    count["repeat pairs"] += previous is not None
                    count["same quiz again"] += prompts == previous
                    previous = prompts
                    for index, q in enumerate(quiz):
                        answer = agent.normalize(q["answer"])
                        asked.add(meanings.get(answer, answer))
                        if q["type"] == "multiple_choice":
                            count["choice"] += 1
                            wrong = [agent.normalize(choice) for choice in q["choices"] if choice != q["answer"]]
                            same_script = [w for w in wrong if w in own and (w in meanings) == (answer in meanings)]
                            count["giveaway"] += len(same_script) < 2
                        elif not q["prompt"].startswith("Write one short"):
                            count["typed"] += 1
                            count["leaked"] += any(f" {answer} " in text for other, text in enumerate(texts) if other != index)
                count["words"] += len(words)
                count["words asked"] += len(words & asked)

    def share(part: str, whole: str) -> str:
        return f"{100 * count[part] / max(1, count[whole]):.1f}%"

    print(f"topics that silently serve beginner starter words: {count['empty']} of {count['topics']}", {k: v["empty"] for k, v in by_language.items()})
    print("typed answers that can be copied from another question:", share("leaked", "typed"))
    print("multiple choice with fewer than two believable wrong options:", share("giveaway", "choice"))
    print(f"lesson words ever asked in {args.visits} visits:", share("words asked", "words"))
    print("same quiz twice in a row:", share("same quiz again", "repeat pairs"))


if __name__ == "__main__":
    main()
