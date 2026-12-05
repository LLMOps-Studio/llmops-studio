"""Writes the synthetic datasets of the default suites.

The data is synthetic so that it has no licence terms and no personal
data. A fixed seed makes the output the same on each run: a change of the
files is a real change and so makes earlier gate results stale.

Run: python scripts/build_suite_data.py
"""

import json
import random
from pathlib import Path
from typing import ClassVar


class SuiteDataBuilder:
    SEED = 20261204
    ITEMS = 40
    TARGET = Path(__file__).resolve().parent.parent / "datasets" / "suites"

    TICKETS: ClassVar[dict[str, list[str]]] = {
        "billing": [
            "I was charged twice for order {order} this month.",
            "The invoice for order {order} shows the wrong VAT amount.",
            "Please refund the payment for order {order}, I cancelled it.",
        ],
        "shipping": [
            "My parcel for order {order} has not arrived after 10 days.",
            "The tracking page for order {order} has not changed since Monday.",
            "Order {order} was delivered to the wrong address.",
        ],
        "account": [
            "I cannot reset my password, the email never arrives.",
            "Please change the email address on my account.",
            "My account is locked after too many sign-in attempts.",
        ],
        "technical": [
            "The mobile app crashes when I open my order history.",
            "The checkout page shows error 500 for order {order}.",
            "The export to CSV button does nothing in Firefox.",
        ],
    }
    URGENT: ClassVar[list[str]] = [
        "",
        "",
        " This is urgent, I need it today.",
        " Please help quickly.",
    ]

    PRODUCTS: ClassVar[list[str]] = [
        "solar panel",
        "bicycle",
        "coffee machine",
        "desk lamp",
        "kettle",
    ]
    CITIES: ClassVar[list[str]] = [
        "Ankara",
        "Izmir",
        "Bursa",
        "Konya",
        "Antalya",
        "Eskisehir",
        "Kayseri",
    ]

    def __init__(self) -> None:
        self._random = random.Random(self.SEED)

    def build(self) -> None:
        self.TARGET.mkdir(parents=True, exist_ok=True)
        self._write("extraction.jsonl", self.extraction())
        self._write("rag.jsonl", self.rag())
        self._write("chat.jsonl", self.chat())

    def extraction(self) -> list[dict]:
        """Support tickets; the model returns {"category", "priority"}."""
        items = []
        categories = sorted(self.TICKETS)
        for index in range(self.ITEMS):
            category = categories[index % len(categories)]
            template = self._random.choice(self.TICKETS[category])
            order = f"A-{self._random.randint(10000, 99999)}"
            text = template.format(order=order) + self._random.choice(self.URGENT)
            items.append(
                {"id": f"ticket-{index:03d}", "text": text, "category": category}
            )
        return items

    def rag(self) -> list[dict]:
        """A short context with one fact and a question about it."""
        items = []
        for index in range(self.ITEMS):
            product = self._random.choice(self.PRODUCTS)
            city = self._random.choice(self.CITIES)
            hour = self._random.randint(6, 11)
            minutes = self._random.choice(["00", "15", "30", "45"])
            opens = f"{hour:02d}:{minutes}"
            other = self._random.choice([c for c in self.CITIES if c != city])
            context = (
                f"The {product} store in {city} opens at {opens}. "
                f"The {product} store in {other} opens one hour later. "
                "Both stores close at 19:00."
            )
            items.append(
                {
                    "id": f"fact-{index:03d}",
                    "context": context,
                    "question": f"When does the {product} store in {city} open?",
                    "answer": opens,
                }
            )
        return items

    def chat(self) -> list[dict]:
        """Refund questions with a yes/no answer from a fixed policy."""
        items = []
        for index in range(self.ITEMS):
            day = self._random.randint(1, 30)
            calls = self._random.choice([50, 120, 300, 480, 520, 900, 1500])
            eligible = day <= 14 and calls <= 500
            items.append(
                {
                    "id": f"refund-{index:03d}",
                    "question": (
                        f"I cancel my subscription on day {day} after {calls} "
                        "API calls. Do I get a full refund?"
                    ),
                    "label": "yes" if eligible else "no",
                }
            )
        return items

    def _write(self, name: str, items: list[dict]) -> None:
        lines = [json.dumps(item, ensure_ascii=False) for item in items]
        (self.TARGET / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    SuiteDataBuilder().build()
